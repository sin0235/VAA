"""I/O ngoài UI thread; preview giữ tối đa một frame, serial không phát lệnh."""
from threading import Lock
import cv2
import serial
from PySide6.QtCore import QObject, QThread, QTimer, Signal
from vaa.config import validate_config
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


class CameraWorker(QThread):
    status = Signal(str, str)

    def __init__(self, device, resolution):
        super().__init__()
        self.device = device
        self.resolution = resolution
        self._lock = Lock()
        self._frame = None

    def take_frame(self):
        with self._lock:
            frame, self._frame = self._frame, None
        return frame

    def run(self):
        capture = None
        try:
            capture = cv2.VideoCapture(self.device.index, self.device.backend)
            if not capture.isOpened():
                raise OSError("Không mở được camera; kiểm tra quyền truy cập hoặc ứng dụng đang sử dụng.")
            width, height = (int(value.strip()) for value in self.resolution.split("×"))
            capture.set(cv2.CAP_PROP_FRAME_WIDTH, width)
            capture.set(cv2.CAP_PROP_FRAME_HEIGHT, height)
            first = True
            while not self.isInterruptionRequested():
                ok, frame = capture.read()
                if not ok or frame is None or not frame.size:
                    raise OSError("Không nhận được frame; camera có thể đã ngắt kết nối.")
                if first:
                    h, w = frame.shape[:2]
                    self.status.emit("open", f"Camera đang mở · {w} × {h}")
                    first = False
                with self._lock:
                    self._frame = frame
                self.msleep(5)
        except Exception as error:
            if not self.isInterruptionRequested():
                self.status.emit("error", str(error))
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

    def __init__(self, parent=None):
        super().__init__(parent)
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
        self.desired = {"camera": (selected, values["resolution"]) if selected else None,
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
                worker.deleteLater()
                self.workers[kind] = None
                if self.keys[kind] == desired and not worker.isInterruptionRequested():
                    self.failed.add((kind, desired))
                self.keys[kind] = None
                if desired is None:
                    self.status.emit(kind, "closed", "Chưa kết nối")
            if desired is None or (kind, desired) in self.failed:
                continue
            worker = CameraWorker(*desired) if kind == "camera" else SerialWorker(*desired)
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

    def disconnect(self):
        self.desired = {"camera": None, "serial": None}
        self.failed.clear()
        for kind, worker in self.workers.items():
            if worker is None:
                self.status.emit(kind, "closed", "Chưa kết nối")
        self.reconcile()

    def busy(self):
        return any(worker is not None and worker.isRunning() for worker in self.workers.values())
