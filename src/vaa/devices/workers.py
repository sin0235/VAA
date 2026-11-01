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
from vaa.devices.handshake import FirmwareHandshake, LineDecoder, command_packet, parse_reply
from vaa.devices.programmer import ArduinoProgrammer

log = logging.getLogger(__name__)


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
        self.sensor_deadline = None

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
        if command not in ("calibrate", "start", "stop", "reset", "export", "sensor", "hardware_start", "hardware_ack"):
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
                while not self.commands.empty():
                    command, payload = self.commands.get_nowait()
                    log.info("recognition.command %s",command)
                    try:
                        if command == "calibrate":
                            event = runtime.calibrate(frame)
                        elif command == "hardware_ack":
                            if runtime.journal:
                                runtime.journal.record("hardware_ack", reason=json.dumps(payload))
                            event = runtime.snapshot("hardware_ack")
                        elif command == "sensor":
                            if runtime.journal:
                                runtime.journal.record("sensor", reason=json.dumps(payload))
                            if runtime.session and runtime.session.state == "running" and payload["sensor"] == 1 and payload["active"]:
                                if runtime.session.sensor_pending:
                                    raise ValueError("Vật kế tiếp đến khi vật trước chưa có kết quả; hãy Stop kiểm tra.")
                                runtime.session.sensor_pending = True
                                self.sensor_deadline = time.monotonic() + 10
                            event = runtime.snapshot("sensor")
                        elif command == "hardware_start":
                            event = runtime.start()
                            runtime.session.sensor_required = True
                        elif command == "start":
                            event = runtime.start()
                        elif command == "reset":
                            event = runtime.reset_counts()
                        else:
                            event = runtime.export_csv(payload)
                    except (ValueError, OSError) as error:
                        log.exception("recognition.command.failed command=%s",command)
                        event = runtime.snapshot("command_error")
                        event["message"] = str(error)
                    self.publish(event)
                if runtime.session and runtime.session.sensor_required and runtime.session.sensor_pending and self.sensor_deadline is not None and time.monotonic() > self.sensor_deadline:
                    runtime.stop()
                    runtime.session.sensor_pending = False
                    fault = runtime.snapshot("command_error")
                    fault["message"] = "Quá 10 giây sau cảm biến đầu chưa có kết quả màu; đã dừng. Kiểm tra ROI và chiều băng tải."
                    self.publish(fault)
                try:
                    detection, event = runtime.process(frame, index, (time.monotonic() - origin) * 1000)
                except ValueError as error:
                    log.exception("recognition.frame.failed index=%s",index)
                    detection = None
                    event = runtime.snapshot("recognition_error")
                    event["message"] = str(error)
                if event is not None:
                    log.debug("recognition.event kind=%s counts=%s",event["kind"],event["counts"])
                    self.publish(event)
                running = runtime.session is not None and runtime.session.state == "running"
                calibrated = runtime.session is not None and runtime.session.state != "fault"
                with self._lock:
                    self._frame = CameraFrame(frame, detection, running, calibrated)
                index += 1
                self.msleep(5)
        except Exception as error:
            log.exception("camera.worker.failed interrupted=%s",self.isInterruptionRequested())
            if not self.isInterruptionRequested():
                self.status.emit("error", str(error))
        finally:
            try:
                runtime.close()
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

    def submit(self, action, token=None):
        if not self.ready:
            raise ValueError("Arduino chưa xác nhận firmware.")
        if action == "STOP":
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
                connection = serial.Serial(self.port, 9600, timeout=.05, write_timeout=.5)
                self.status.emit("open", f"{self.port}: đang xác nhận firmware…")
                handshake = FirmwareHandshake(nonce, time.monotonic())
                while not self.isInterruptionRequested() and not handshake.timed_out(time.monotonic()):
                    request = handshake.request(time.monotonic())
                    if request:
                        self.write(connection, request)
                    if handshake.feed(connection.read(256)):
                        break
                if self.isInterruptionRequested():
                    return
                if handshake.verified:
                    break
                connection.close()
                connection = None
                if attempt:
                    raise OSError("Đã nạp nhưng firmware không phản hồi; xem app.log.")
                workspace = Path(QStandardPaths.writableLocation(QStandardPaths.AppLocalDataLocation))/"arduino"
                ArduinoProgrammer(workspace, lambda text: self.status.emit("programming", text), self.isInterruptionRequested).upload(self.port)
                nonce = secrets.token_hex(8)
            self.ready = True
            self.status.emit("ready", f"{self.port}: firmware 2.0.0 · cảm biến D7/D8 · relay D2–D6")
            decoder, pending, running = LineDecoder(), None, False
            next_ping = 0
            sensor_sequence = 0
            while not self.isInterruptionRequested():
                now = time.monotonic()
                if running and now > self.lease:
                    raise OSError("Không có frame camera mới; đã dừng hệ thống.")
                if now >= next_ping:
                    self.write(connection, f"VAA_PING {nonce}\n".encode())
                    next_ping = now + .4
                if self.stop_requested.is_set():
                    self.stop_requested.clear()
                    while not self.commands.empty():
                        self.commands.get_nowait()
                    pending = None
                    running = False
                    action, token = "STOP", None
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
                for line in decoder.feed(connection.read(256)):
                    reply = parse_reply(line, nonce)
                    if reply and pending and reply[1] == pending[0]:
                        _, expected, token, _ = pending
                        if reply[0] != "VAA_ACK" or reply[2] != expected:
                            raise OSError(f"Arduino từ chối {expected}: {reply[2]}")
                        running = expected == "START" or (running and expected != "STOP")
                        self.event.emit({"kind":"ack", "action":expected, "token":token})
                        pending = None
                    fields = line.split()
                    if len(fields) == 5 and fields[:2] == [b"VAA_SENSOR", nonce.encode()]:
                        if fields[2].isdigit() and fields[3] in (b"1",b"2") and fields[4] in (b"0",b"1"):
                            sequence = int(fields[2])
                            if sequence > sensor_sequence:
                                sensor_sequence = sequence
                                self.event.emit({"kind":"sensor", "sensor":int(fields[3]), "active":fields[4]==b"1"})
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
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.reconcile)
        self.timer.start(50)

    def configure(self, values, cameras, ports):
        values = validate_config(values)
        log.info("device.configure camera_identity=%s port=%s baud=%s resolution=%s",values["camera_identity"],values["port"],values["baud"],values["resolution"])
        selected = next((item for item in cameras if item.identity == values["camera_identity"]), None)
        if values["camera_identity"] and selected is None:
            raise ValueError("Camera đã chọn không còn trong danh sách. Hãy làm mới thiết bị.")
        if values["port"] and not any(item.port == values["port"] for item in ports):
            raise ValueError("Cổng USB đã chọn không còn trong danh sách. Hãy làm mới thiết bị.")
        camera_values = {**values, "port": "", "baud": DEFAULTS["baud"]}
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
                    continue
                if kind == "camera":
                    self.recognition.emit(worker.take_events())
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
                worker.event.connect(self.hardware.emit)
            self.workers[kind], self.keys[kind] = worker, desired
            worker.status.connect(lambda state, text, k=kind, w=worker: self.report(k, w, state, text))
            self.status.emit(kind, "opening", "Đang mở thiết bị…")
            worker.start()

    def report(self, kind, worker, state, text):
        if self.workers[kind] is worker and self.keys[kind] == self.desired[kind]:
            self.status.emit(kind, state, text)

    def take_frame(self):
        worker = self.workers["camera"]
        if worker is None or not worker.isRunning() or worker.isInterruptionRequested() or self.keys["camera"] != self.desired["camera"]:
            return None
        return worker.take_frame()

    def take_events(self):
        worker = self.workers["camera"]
        return worker.take_events() if worker is not None else []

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
        self.desired["camera"] = None
        self.reconcile()

    def disconnect(self):
        self.desired = {"camera": None, "serial": None}
        self.failed.clear()
        for kind, worker in self.workers.items():
            if worker is None:
                self.status.emit(kind, "closed", "Chưa kết nối")
        self.reconcile()

    def busy(self):
        return any(worker is not None and worker.isRunning() for worker in self.workers.values())
