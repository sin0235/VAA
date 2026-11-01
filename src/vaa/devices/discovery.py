"""Liệt kê metadata hệ điều hành, không mở camera hoặc gửi byte serial."""
from dataclasses import dataclass
import sys
import cv2
from cv2_enumerate_cameras import enumerate_cameras
from serial.tools import list_ports


@dataclass(frozen=True)
class CameraDevice:
    identity: str
    name: str
    index: int
    backend: int
    path: str


@dataclass(frozen=True)
class SerialDevice:
    port: str
    name: str


def discover_cameras():
    backend = cv2.CAP_MSMF if sys.platform == "win32" else cv2.CAP_AVFOUNDATION if sys.platform == "darwin" else cv2.CAP_V4L2
    found = {}
    for item in enumerate_cameras(backend):
        path = str(item.path or "")
        identity = f"{item.backend}:{path or item.index}"
        name = f"{item.name or 'Camera'} · {path or f'camera {item.index}'}"
        found[identity] = CameraDevice(identity, name, int(item.index), int(item.backend), path)
    return sorted(found.values(), key=lambda item: item.name.casefold())


def discover_serial_ports():
    result = []
    for item in list_ports.comports():
        if sys.platform.startswith("linux") and item.vid is None and not item.device.startswith(("/dev/ttyUSB", "/dev/ttyACM")):
            continue
        description = item.description if item.description and item.description != "n/a" else "Cổng nối tiếp"
        usb = f" · USB {item.vid:04X}:{item.pid:04X}" if item.vid is not None and item.pid is not None else ""
        result.append(SerialDevice(item.device, f"{description} · {item.device}{usb}"))
    return sorted(result, key=lambda item: item.port)
