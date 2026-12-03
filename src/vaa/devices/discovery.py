"""Liệt kê metadata hệ điều hành, không mở camera hoặc gửi byte serial."""
from dataclasses import dataclass
import sys
import logging
import cv2
from cv2_enumerate_cameras import enumerate_cameras
from serial.tools import list_ports

log = logging.getLogger(__name__)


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


def camera_backend_name(backend):
    return {cv2.CAP_ANY:"Auto",cv2.CAP_MSMF:"MSMF",cv2.CAP_DSHOW:"DirectShow",
            cv2.CAP_AVFOUNDATION:"AVFoundation",cv2.CAP_V4L2:"V4L2"}.get(backend,str(backend))


def discover_cameras():
    backends = (cv2.CAP_MSMF,cv2.CAP_DSHOW) if sys.platform == "win32" else (cv2.CAP_AVFOUNDATION,) if sys.platform == "darwin" else (cv2.CAP_V4L2,)
    found, errors = {}, []
    for backend in backends:
        backend_name = camera_backend_name(backend)
        try:
            log.info("camera.scan.begin backend=%s(%s)",backend_name,backend)
            items = enumerate_cameras(backend)
            for item in items:
                path = str(item.path or "")
                identity = f"{item.backend}:{path or item.index}"
                name = f"{item.name or 'Camera'} · {backend_name} · {path or f'camera {item.index}'}"
                device = CameraDevice(identity,name,int(item.index),int(item.backend),path)
                found[identity] = device
                log.info("camera.scan.device %r",device)
        except Exception as error:
            log.exception("camera.scan.failed backend=%s",backend_name)
            errors.append(f"{backend_name}: {error}")
    if errors and not found:
        raise OSError("; ".join(errors))
    log.info("camera.scan.complete devices=%d errors=%s",len(found),errors)
    return sorted(found.values(),key=lambda item:item.name.casefold())


def directshow_fallback(camera, devices):
    if camera is None or camera.backend != cv2.CAP_MSMF:
        return None
    path, separator, _ = camera.path.casefold().partition("#{")
    if not path or not separator:
        return None
    matches = [item for item in devices if item.backend == cv2.CAP_DSHOW
               and item.path.casefold().partition("#{")[:2] == (path, separator)]
    return matches[0] if len(matches) == 1 else None


def discover_serial_ports():
    result = []
    log.info("serial.scan.begin")
    for item in list_ports.comports():
        if sys.platform.startswith("linux") and item.vid is None and not item.device.startswith(("/dev/ttyUSB", "/dev/ttyACM")):
            continue
        description = item.description if item.description and item.description != "n/a" else "Cổng nối tiếp"
        usb = f" · USB {item.vid:04X}:{item.pid:04X}" if item.vid is not None and item.pid is not None else ""
        result.append(SerialDevice(item.device, f"{description} · {item.device}{usb}"))
        log.info("serial.scan.device port=%s description=%s vid=%s pid=%s",item.device,description,item.vid,item.pid)
    log.info("serial.scan.complete devices=%d",len(result))
    return sorted(result, key=lambda item: item.port)
