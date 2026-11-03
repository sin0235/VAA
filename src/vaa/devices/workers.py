"""I/O ngoài UI thread; preview giữ tối đa một frame, serial có ACK, watchdog và tín hiệu cảm biến."""
from threading import Lock, Event
from dataclasses import dataclass
from queue import Queue, Empty, Full
import json
import logging
import secrets
import time
from pathlib import Path
import cv2
import serial
from PySide6.QtCore import QObject, QThread, QTimer, Signal, QStandardPaths
from vaa.config import DEFAULTS, validate_config
from vaa.live import LiveRecognition
from vaa.devices.discovery import camera_backend_name, discover_cameras, discover_serial_ports
from vaa.devices.handshake import FirmwareHandshake, LineDecoder, command_packet, parse_reply, parse_sensor, FIRMWARE_VERSION
from vaa.devices.programmer import ArduinoProgrammer

log = logging.getLogger(__name__)
AUTO_BACKGROUND_FRAME = 15  # chờ camera ổn định phơi sáng rồi tự lấy nền


class DiscoveryWorker(QThread):
    found = Signal(object, object, str)

    def run(self):
        cameras, ports, errors = [], [], []
        log.info("device.discovery.begin")
        try:
            cameras = discover_cameras()
        except Exception as error:
            errors.append(f"Camera: {error}")
        try:
            ports = discover_serial_ports()
        except Exception as error:
            errors.append(f"USB: {error}")
        log.info("device.discovery.complete cameras=%d serial=%d errors=%s",len(cameras),len(ports),errors)
        self.found.emit(cameras, ports, "; ".join(errors))


@dataclass(frozen=True)
class CameraFrame:
    image: object
    detection: object
    running: bool
    calibrated: bool
    testing: bool = False


class CameraWorker(QThread):
    status = Signal(str, str)

    def __init__(self, device, config, database):
        super().__init__()
        self.device = device
        self.config = validate_config(config)
        self.database = database
        self._lock = Lock()
        self._frame = None
        self.commands = Queue(maxsize=8)
        self.events = Queue(maxsize=128)
        self.stop_requested = Event()

    def take_frame(self):
        with self._lock:
            frame, self._frame = self._frame, None
        return frame

    def take_events(self):
        events = []
        while True:
            try:
                events.append(self.events.get_nowait())
            except Empty:
                return events

    def submit(self, command, payload=None):
        if command not in ("calibrate", "start", "stop", "reset", "export", "hardware", "prepare_start", "fail", "camera_test"):
            raise ValueError("Lệnh nhận diện không hợp lệ.")
        if command == "stop":
            self.stop_requested.set()
            return
        try:
            self.commands.put_nowait((command, payload))
        except Full:
            raise ValueError("Đang xử lý nhiều thao tác; hãy chờ rồi thử lại.") from None

    def publish(self, event):
        try:
            self.events.put_nowait(event)
        except Full:
            raise RuntimeError("UI không nhận kịp sự kiện. Đã dừng camera; nhật ký đã ghi vẫn được giữ.") from None

    def run(self):
        capture = None
        runtime = LiveRecognition(self.config, self.database)
        close_reason = "Đã đóng hoặc ngắt camera theo yêu cầu."
        try:
            backend_name = camera_backend_name(self.device.backend)
            log.info("camera.open.begin name=%s index=%s backend=%s(%s) requested=%s",self.device.name if hasattr(self.device,"name") else "video",self.device.index,backend_name,self.device.backend,self.config["resolution"])
            started_at = time.monotonic()
            capture = cv2.VideoCapture(self.device.index, self.device.backend)
            log.info("camera.open.result opened=%s elapsed_ms=%.1f",capture.isOpened(),(time.monotonic()-started_at)*1000)
            if not capture.isOpened():
                raise OSError(f"Không mở được camera bằng {backend_name} (index={self.device.index}). Xem app.log; kiểm tra camera đang bị ứng dụng khác giữ hoặc quyền camera Windows.")
            width, height = (int(value.strip()) for value in self.config["resolution"].split("×"))
            width_ok = capture.set(cv2.CAP_PROP_FRAME_WIDTH, width)
            height_ok = capture.set(cv2.CAP_PROP_FRAME_HEIGHT, height)
            log.info("camera.resolution.request width=%s height=%s accepted_width=%s accepted_height=%s",width,height,width_ok,height_ok)
            log.debug("camera.read.first.begin")
            first, index, origin = True, 0, time.monotonic()
            while not self.isInterruptionRequested():
                ok, frame = capture.read()
                if not ok or frame is None or not frame.size:
                    raise OSError(f"Camera {backend_name} mở được nhưng đọc frame thất bại (frame={index}). Xem app.log và lỗi OpenCV trong terminal debug.")
                if first:
                    h, w = frame.shape[:2]
                    log.info("camera.first_frame shape=%s dtype=%s backend=%s elapsed_ms=%.1f",frame.shape,frame.dtype,backend_name,(time.monotonic()-started_at)*1000)
                    self.status.emit("open", f"Camera đang mở · {w} × {h} · {backend_name}")
                    first = False
                if self.stop_requested.is_set():
                    while True:
                        try:
                            self.commands.get_nowait()
                        except Empty:
                            break
                    log.info("recognition.stop requested")
                    self.publish(runtime.stop())
                    self.stop_requested.clear()
                if index == AUTO_BACKGROUND_FRAME and runtime.session is None:
                    # shortcut: giả định ROI trống lúc mở camera; có vật thì nhấn Lấy nền trống để chụp lại.
                    try:
                        self.publish(runtime.calibrate(frame))
                    except (ValueError, OSError):
                        log.exception("recognition.auto_calibrate.failed")
                while not self.commands.empty():
                    command, payload = self.commands.get_nowait()
                    (log.debug if command == "hardware" else log.info)("recognition.command %s",command)
                    try:
                        if command == "calibrate":
                            event = runtime.calibrate(frame)
                        elif command == "camera_test":
                            event = runtime.set_camera_test(payload)
                        elif command == "hardware":
                            event = runtime.hardware(payload)
                        elif command == "prepare_start":
                            event = runtime.request_start()
                        elif command == "fail":
                            event = runtime.fail(payload)
                        elif command == "start":
                            event = runtime.start()
                        elif command == "reset":
                            event = runtime.reset_counts()
                        else:
                            event = runtime.export_csv(payload)
                    except (ValueError, OSError) as error:
                        log.exception("recognition.command.failed command=%s",command)
                        event = runtime.fail(str(error))
                    self.publish(event)
                try:
                    detection, event = runtime.process(frame, index, (time.monotonic() - origin) * 1000)
                except ValueError as error:
                    log.exception("recognition.frame.failed index=%s",index)
                    detection = None
                    event = runtime.fail(str(error))
                    event["kind"] = "recognition_error"
                if event is not None:
                    log.debug("recognition.event kind=%s counts=%s",event["kind"],event["counts"])
                    self.publish(event)
                running = runtime.session is not None and runtime.session.state == "running" and (not runtime.hardware_mode or runtime.cycle.state == "RUNNING")
                calibrated = runtime.session is not None and runtime.session.state != "fault"
                with self._lock:
                    self._frame = CameraFrame(frame, detection, running, calibrated, runtime.camera_test)
                index += 1
                self.msleep(5)
        except Exception as error:
            close_reason = f"Camera dừng do lỗi: {error}"
            log.exception("camera.worker.failed interrupted=%s",self.isInterruptionRequested())
            if not self.isInterruptionRequested():
                self.status.emit("error", str(error))
        finally:
            try:
                runtime.close(close_reason)
            except Exception as error:
                log.exception("journal.close.failed")
                self.status.emit("error", f"Không hoàn tất nhật ký: {error}")
            finally:
                if capture is not None:
                    capture.release()
                log.info("camera.closed index=%s",self.device.index)


class SerialWorker(QThread):
    status = Signal(str, str)
    event = Signal(object)

    def __init__(self, port, baud):
        super().__init__()
        self.port, self.baud = port, baud
        self.commands = Queue(maxsize=16)
        self.stop_requested = Event()
        self.ready = False
        self.lease = 0
        self.last_received = 0
        self.stop_token = None
        self.stop_lock = Lock()

    def submit(self, action, token=None):
        if not self.ready:
            raise ValueError("Arduino chưa xác nhận firmware.")
        if action == "STOP":
            with self.stop_lock:
                self.stop_token = token
                self.stop_requested.set()
            return
        command_packet("0"*16, 1, action)
        try:
            self.commands.put_nowait((action, token))
        except Full:
            self.stop_requested.set()
            raise ValueError("Hàng đợi Arduino đầy; đang dừng hệ thống.") from None

    def run(self):
        connection = None
        nonce = secrets.token_hex(8)
        command_id = 0
        try:
            if int(self.baud) != 9600:
                raise ValueError("Firmware hệ thống dùng 9600 baud; chọn lại 9600.")
            for attempt in range(2):
                decoder, initial = LineDecoder(), []
                connection = serial.Serial(self.port, 9600, timeout=.05, write_timeout=.5)
                self.status.emit("open", f"{self.port}: đang xác nhận firmware…")
                handshake = FirmwareHandshake(nonce, time.monotonic())
                while not self.isInterruptionRequested() and not handshake.timed_out(time.monotonic()):
                    request = handshake.request(time.monotonic())
                    if request:
                        self.write(connection, request)
                    data = connection.read(256)
                    initial.extend(decoder.feed(data))
                    initial = initial[-16:]
                    if handshake.feed(data):
                        break
                if self.isInterruptionRequested():
                    return
                if handshake.verified:
                    initial = [line for line in initial if not line.startswith(b"VAA_BOOT ")]
                    break
                connection.close()
                connection = None
                if attempt:
                    raise OSError("Đã nạp nhưng firmware không phản hồi; xem app.log.")
                workspace = Path(QStandardPaths.writableLocation(QStandardPaths.AppLocalDataLocation))/"arduino"
                ArduinoProgrammer(workspace, lambda text: self.status.emit("programming", text), self.isInterruptionRequested).upload(self.port)
                nonce = secrets.token_hex(8)
            self.ready = True
            self.status.emit("ready", f"{self.port}: firmware {FIRMWARE_VERSION} · cảm biến D7/D8 · relay D2–D6")
            pending, running = None, False
            next_ping = 0
            sensor_sequence = 0
            self.last_received = time.monotonic()
            while not self.isInterruptionRequested():
                now = time.monotonic()
                if now - self.last_received > 1.5:
                    raise OSError("Arduino không gửi trạng thái cảm biến trong 1,5 giây; kiểm tra USB/firmware.")
                if running and now > self.lease:
                    raise OSError("Không có frame camera mới; đã dừng hệ thống.")
                if now >= next_ping:
                    self.write(connection, f"VAA_PING {nonce}\n".encode())
                    next_ping = now + .4
                if self.stop_requested.is_set():
                    with self.stop_lock:
                        stop_token = self.stop_token
                        self.stop_requested.clear()
                    while not self.commands.empty():
                        self.commands.get_nowait()
                    pending = None
                    running = False
                    action, token = "STOP", stop_token
                elif pending is None:
                    try:
                        action, token = self.commands.get_nowait()
                    except Empty:
                        action = None
                else:
                    action = None
                if action:
                    if action == "START" and now > self.lease:
                        raise OSError("Camera chưa có frame mới để Start.")
                    command_id += 1
                    self.write(connection, command_packet(nonce, command_id, action))
                    pending = (command_id, action, token, now + 1.5)
                    self.event.emit({"kind":"sent", "action":action, "token":token, "command_id":command_id, "session":nonce})
                lines, initial = initial + decoder.feed(connection.read(256)), []
                for line in lines:
                    reply = parse_reply(line, nonce)
                    if reply and pending and reply[1] == pending[0]:
                        _, expected, token, _ = pending
                        if reply[0] != "VAA_ACK" or reply[2] != expected:
                            raise OSError(f"Arduino từ chối {expected}: {reply[2]}")
                        running = expected == "START" or (running and expected != "STOP")
                        self.event.emit({"kind":"ack", "action":expected, "token":token, "command_id":reply[1], "session":nonce})
                        pending = None
                    sensor_event = parse_sensor(line, nonce)
                    if sensor_event and sensor_event["sequence"] > sensor_sequence:
                        sensor_sequence = sensor_event["sequence"]
                        self.last_received = time.monotonic()
                        self.event.emit(sensor_event)
                    if line.startswith(b"VAA_BOOT "):
                        raise OSError("Arduino đã reset; kết nối lại và kiểm tra vật trước khi Start.")
                    if line.startswith(f"VAA_FAULT {nonce} ".encode()):
                        raise OSError("Arduino báo watchdog; hệ thống đã dừng.")
                if pending and time.monotonic() > pending[3]:
                    raise OSError("Arduino không ACK lệnh; không tự gửi lặp xung relay.")
        except Exception as error:
            log.exception("serial.worker.failed port=%s", self.port)
            self.status.emit("error", str(error))
        finally:
            self.ready = False
            if connection is not None and connection.is_open:
                try:
                    self.write(connection, command_packet(nonce, command_id+1, "STOP"))
                    connection.flush()
                    self.msleep(180)
                except Exception:
                    log.exception("serial.stop_on_close.failed")
                connection.close()

    @staticmethod
    def write(connection, packet):
        if connection.write(packet) != len(packet):
            raise OSError("Không gửi đủ gói serial.")


class DeviceConnections(QObject):
    status = Signal(str, str, str)
    recognition = Signal(object)
    hardware = Signal(object)

    def __init__(self, parent=None, database=None):
        super().__init__(parent)
        self.database = database or Path(QStandardPaths.writableLocation(QStandardPaths.AppLocalDataLocation)) / "live.sqlite3"
        self.workers = {"camera": None, "serial": None}
        self.keys = {"camera": None, "serial": None}
        self.desired = {"camera": None, "serial": None}
        self.failed = set()
        self.system_requested = False
        self.camera_test_requested = False
        self.sensor_events = {}
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.reconcile)
        self.timer.start(50)

    def configure(self, values, cameras, ports):
        values = validate_config(values)
        if self.camera_test_requested and values["port"]:
            raise ValueError("Dừng test camera trước khi kết nối Arduino.")
        log.info("device.configure camera_identity=%s port=%s baud=%s resolution=%s",values["camera_identity"],values["port"],values["baud"],values["resolution"])
        selected = next((item for item in cameras if item.identity == values["camera_identity"]), None)
        if values["camera_identity"] and selected is None:
            raise ValueError("Camera đã chọn không còn trong danh sách. Hãy làm mới thiết bị.")
        if values["port"] and not any(item.port == values["port"] for item in ports):
            raise ValueError("Cổng USB đã chọn không còn trong danh sách. Hãy làm mới thiết bị.")
        camera_values = {**values, "port": "", "baud": DEFAULTS["baud"]}
        if self.system_requested or self.camera_test_requested:
            self.stop_system()
        self.desired = {"camera": (selected, json.dumps(camera_values, sort_keys=True)) if selected else None,
                        "serial": (values["port"], values["baud"]) if values["port"] else None}
        self.failed.clear()
        self.reconcile()

    def reconcile(self):
        for kind in self.workers:
            worker, desired = self.workers[kind], self.desired[kind]
            if worker is not None:
                if self.keys[kind] != desired:
                    worker.requestInterruption()
                if worker.isRunning():
                    if kind == "camera":
                        events = self.route_events(worker.take_events())
                        if events:
                            self.recognition.emit(events)
                    continue
                if kind == "camera":
                    self.camera_test_requested = False
                    self.recognition.emit(self.route_events(worker.take_events(), allow_controls=False))
                worker.deleteLater()
                self.workers[kind] = None
                if self.keys[kind] == desired and not worker.isInterruptionRequested():
                    self.failed.add((kind, desired))
                self.keys[kind] = None
                if desired is None:
                    self.status.emit(kind, "closed", "Chưa kết nối")
            if desired is None or (kind, desired) in self.failed:
                continue
            worker = CameraWorker(desired[0], json.loads(desired[1]), self.database) if kind == "camera" else SerialWorker(*desired)
            if kind == "serial":
                self.invalidate_serial("Đang mở phiên Arduino mới.")
                worker.event.connect(lambda event, w=worker: self.hardware_report(w, event))
            else:
                for event in sorted(self.sensor_events.values(), key=lambda event:event["sequence"]):
                    worker.submit("hardware", {**event,"kind":"snapshot"})
            self.workers[kind], self.keys[kind] = worker, desired
            worker.status.connect(lambda state, text, k=kind, w=worker: self.report(k, w, state, text))
            self.status.emit(kind, "opening", "Đang mở thiết bị…")
            worker.start()

    def report(self, kind, worker, state, text):
        if self.workers[kind] is worker and self.keys[kind] == self.desired[kind]:
            if state == "error":
                self.stop_system(text)
            if kind == "camera" and state != "open":
                self.camera_test_requested = False
            if kind == "serial" and state != "ready":
                self.invalidate_serial(text)
            self.status.emit(kind, state, text)

    def invalidate_serial(self, message):
        self.sensor_events.clear()
        camera = self.workers["camera"]
        if camera and camera.isRunning() and not camera.isInterruptionRequested():
            try:
                camera.submit("hardware", {"kind":"disconnected", "message":message})
            except ValueError:
                camera.requestInterruption()

    def hardware_report(self, worker, event):
        if self.workers["serial"] is not worker or self.keys["serial"] != self.desired["serial"] or worker.isInterruptionRequested():
            return
        if event["kind"] in ("snapshot", "sensor"):
            self.sensor_events[event["sensor"]] = event
        camera = self.workers["camera"]
        if camera and camera.isRunning() and not camera.isInterruptionRequested():
            try:
                camera.submit("hardware", event)
            except ValueError as error:
                self.stop_system(str(error))
                camera.requestInterruption()
                self.status.emit("camera", "error", str(error))
        self.hardware.emit(event)

    def route_events(self, events, allow_controls=True):
        if any(event["kind"] in ("command_error", "recognition_error")
               or (event.get("cycle") or {}).get("state") == "FAULT" for event in events):
            self.system_requested = False
            self.camera_test_requested = False
        for event in events:
            if event["kind"] == "camera_test" and not event["camera_test"]:
                self.camera_test_requested = False
            for command in event.get("commands", []):
                if not allow_controls or (command["action"] != "STOP" and not self.system_requested):
                    continue
                try:
                    self.actuate(command["action"], command["token"])
                except ValueError as error:
                    if command["action"] != "STOP":
                        self.stop_system(str(error))
        return events

    def start_system(self):
        if self.camera_test_requested:
            raise ValueError("Dừng test camera trước khi Start hệ thống.")
        if self.system_requested:
            raise ValueError("Đã có yêu cầu Start; hãy chờ phản hồi.")
        serial_worker = self.workers["serial"]
        if not serial_worker or not serial_worker.ready or serial_worker.isInterruptionRequested():
            raise ValueError("Arduino chưa xác nhận firmware.")
        if time.monotonic() > serial_worker.lease:
            raise ValueError("Camera chưa có frame mới; kiểm tra camera trước khi Start.")
        if len(self.sensor_events) != 2 or time.monotonic() - serial_worker.last_received > 1.5:
            raise ValueError("Chưa có trạng thái mới của hai cảm biến; hãy chờ Arduino.")
        self.submit("prepare_start")
        self.system_requested = True

    def start_camera_test(self):
        if self.system_requested or self.workers["serial"] is not None or self.desired["serial"] is not None:
            raise ValueError("Ngắt Arduino và chờ đóng cổng trước khi test riêng camera.")
        self.submit("camera_test", True)
        self.camera_test_requested = True

    def stop_camera_test(self):
        self.submit("camera_test", False)

    def stop_system(self, reason=None):
        self.system_requested = False
        if self.camera_test_requested:
            camera = self.workers["camera"]
            if camera and camera.isRunning() and not camera.isInterruptionRequested():
                try:
                    camera.submit("fail", reason) if reason else camera.submit("camera_test", False)
                except ValueError:
                    camera.requestInterruption()
            else:
                self.camera_test_requested = False
            return
        camera = self.workers["camera"]
        if camera and camera.isRunning() and not camera.isInterruptionRequested():
            try:
                camera.submit("fail", reason) if reason else camera.submit("stop")
            except ValueError:
                camera.requestInterruption()
        worker = self.workers["serial"]
        if worker and worker.ready and worker.isRunning():
            worker.submit("STOP")

    def take_frame(self):
        worker = self.workers["camera"]
        if worker is None or not worker.isRunning() or worker.isInterruptionRequested() or self.keys["camera"] != self.desired["camera"]:
            return None
        return worker.take_frame()

    def take_events(self):
        worker = self.workers["camera"]
        return self.route_events(worker.take_events()) if worker is not None else []

    def submit(self, command, payload=None):
        worker = self.workers["camera"]
        if worker is None or not worker.isRunning() or worker.isInterruptionRequested() or self.keys["camera"] != self.desired["camera"]:
            raise ValueError("Camera chưa kết nối.")
        worker.submit(command, payload)

    def actuate(self, action, token=None):
        worker = self.workers["serial"]
        if worker is None or not worker.isRunning() or worker.isInterruptionRequested() or self.keys["serial"] != self.desired["serial"]:
            raise ValueError("Arduino chưa kết nối.")
        worker.submit(action, token)

    def touch_camera(self):
        worker = self.workers["serial"]
        if worker:
            worker.lease = time.monotonic() + 1.5

    def disconnect_camera(self):
        self.stop_system()
        self.desired["camera"] = None
        self.reconcile()

    def disconnect(self):
        self.stop_system()
        self.invalidate_serial("Đã ngắt Arduino.")
        self.desired = {"camera": None, "serial": None}
        self.failed.clear()
        for kind, worker in self.workers.items():
            if worker is None:
                self.status.emit(kind, "closed", "Chưa kết nối")
        self.reconcile()

    def busy(self):
        return any(worker is not None and worker.isRunning() for worker in self.workers.values())
