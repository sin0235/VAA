"""I/O ngoài UI thread; preview giữ tối đa một frame, serial không phát lệnh."""
from threading import Lock, Event
from dataclasses import dataclass
from queue import Queue, Empty, Full
import json
import time
from pathlib import Path
import cv2
import serial
from PySide6.QtCore import QObject, QThread, QTimer, Signal, QStandardPaths
from vaa.config import DEFAULTS, validate_config
from vaa.live import LiveRecognition
from vaa.devices.discovery import discover_cameras, discover_serial_ports


class DiscoveryWorker(QThread):
    found = Signal(object, object, str)

    def run(self):
        cameras, ports, errors = [], [], []
        try:
            cameras = discover_cameras()
        except Exception as error:
            errors.append(f"Camera: {error}")
        try:
            ports = discover_serial_ports()
        except Exception as error:
            errors.append(f"USB: {error}")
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
        if command not in ("calibrate", "start", "stop", "reset", "export"):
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
            capture = cv2.VideoCapture(self.device.index, self.device.backend)
            if not capture.isOpened():
                raise OSError("Không mở được camera; kiểm tra quyền truy cập hoặc ứng dụng đang sử dụng.")
            width, height = (int(value.strip()) for value in self.config["resolution"].split("×"))
            capture.set(cv2.CAP_PROP_FRAME_WIDTH, width)
            capture.set(cv2.CAP_PROP_FRAME_HEIGHT, height)
            first, index, origin = True, 0, time.monotonic()
            while not self.isInterruptionRequested():
                ok, frame = capture.read()
                if not ok or frame is None or not frame.size:
                    raise OSError("Không nhận được frame; camera có thể đã ngắt kết nối.")
                if first:
                    h, w = frame.shape[:2]
                    self.status.emit("open", f"Camera đang mở · {w} × {h}")
                    first = False
                if self.stop_requested.is_set():
                    while True:
                        try:
                            self.commands.get_nowait()
                        except Empty:
                            break
                    self.publish(runtime.stop())
                    self.stop_requested.clear()
                while not self.commands.empty():
                    command, payload = self.commands.get_nowait()
                    try:
                        if command == "calibrate":
                            event = runtime.calibrate(frame)
                        elif command == "start":
                            event = runtime.start()
                        elif command == "reset":
                            event = runtime.reset_counts()
                        else:
                            event = runtime.export_csv(payload)
                    except (ValueError, OSError) as error:
                        event = runtime.snapshot("command_error")
                        event["message"] = str(error)
                    self.publish(event)
                try:
                    detection, event = runtime.process(frame, index, (time.monotonic() - origin) * 1000)
                except ValueError as error:
                    detection = None
                    event = runtime.snapshot("recognition_error")
                    event["message"] = str(error)
                if event is not None:
                    self.publish(event)
                running = runtime.session is not None and runtime.session.state == "running"
                calibrated = runtime.session is not None and runtime.session.state != "fault"
                with self._lock:
                    self._frame = CameraFrame(frame, detection, running, calibrated)
                index += 1
                self.msleep(5)
        except Exception as error:
            if not self.isInterruptionRequested():
                self.status.emit("error", str(error))
        finally:
            try:
                runtime.close()
            except Exception as error:
                self.status.emit("error", f"Không hoàn tất nhật ký: {error}")
            finally:
                if capture is not None:
                    capture.release()


class SerialWorker(QThread):
    status = Signal(str, str)

    def __init__(self, port, baud):
        super().__init__()
        self.port, self.baud = port, baud

    def run(self):
        connection = None
        try:
            connection = serial.Serial(port=None, baudrate=int(self.baud), timeout=.1, write_timeout=.1)
            connection.dtr = False
            connection.rts = False
            connection.port = self.port
            connection.open()
            self.status.emit("open", "USB đã mở · chưa xác nhận firmware")
            while not self.isInterruptionRequested():
                connection.read(256)
                self.msleep(30)
        except Exception as error:
            if not self.isInterruptionRequested():
                self.status.emit("error", f"Không truy cập được cổng USB: {error}")
        finally:
            if connection is not None:
                connection.close()


class DeviceConnections(QObject):
    status = Signal(str, str, str)
    recognition = Signal(object)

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
