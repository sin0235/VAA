"""Log chẩn đoán cục bộ; không ghi ảnh hoặc byte serial nhận được."""
import argparse
import hashlib
import json
import logging
from logging.handlers import RotatingFileHandler
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
import platform
import sys
import threading
from PySide6.QtCore import QStandardPaths

LOGGER = logging.getLogger("vaa")


def log_path():
    return Path(QStandardPaths.writableLocation(QStandardPaths.AppLocalDataLocation)) / "logs" / "app.log"


def environment_report():
    import cv2
    packages = {}
    for name in ("vaa-color-sorter", "PySide6-Essentials", "numpy", "opencv-python-headless", "cv2-enumerate-cameras", "pyserial"):
        try:
            packages[name] = version(name)
        except PackageNotFoundError:
            packages[name] = "not installed"
    worker = Path(__file__).parent / "devices" / "workers.py"
    return {"platform":platform.platform(), "python":sys.version, "executable":sys.executable,
            "worker_source":str(worker), "worker_sha256":hashlib.sha256(worker.read_bytes()).hexdigest() if worker.is_file() else None,
            "packages":packages, "opencv_backends":list(cv2.videoio_registry.getBackends()),
            "camera_backends":list(cv2.videoio_registry.getCameraBackends())}


def configure_logging(debug=False, path=None):
    target = Path(path) if path is not None else log_path()
    LOGGER.setLevel(logging.DEBUG if debug else logging.INFO)
    LOGGER.propagate = False
    for handler in LOGGER.handlers[:]:
        LOGGER.removeHandler(handler)
        handler.close()
    formatter = logging.Formatter("%(asctime)s %(levelname)s [%(threadName)s] %(name)s: %(message)s")
    console = logging.StreamHandler()
    console.setFormatter(formatter)
    console.setLevel(logging.DEBUG if debug else logging.WARNING)
    LOGGER.addHandler(console)
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        file_handler = RotatingFileHandler(target, maxBytes=2_000_000, backupCount=2, encoding="utf-8")
        file_handler.setFormatter(formatter)
        LOGGER.addHandler(file_handler)
    except OSError:
        LOGGER.exception("Không tạo được file log %s; tiếp tục ghi ra terminal", target)
    LOGGER.info("app.start debug=%s log=%s environment=%s", debug, target, json.dumps(environment_report(),ensure_ascii=False))
    if debug:
        import cv2
        LOGGER.debug("OpenCV build information:\n%s", cv2.getBuildInformation())
    return target


def install_exception_hooks():
    original = sys.excepthook

    def exception_hook(kind, value, traceback):
        if not issubclass(kind, KeyboardInterrupt):
            LOGGER.critical("Unhandled Python/Qt exception", exc_info=(kind,value,traceback))
        original(kind,value,traceback)

    sys.excepthook = exception_hook
    original_thread = threading.excepthook

    def thread_hook(args):
        LOGGER.critical("Unhandled thread exception", exc_info=(args.exc_type,args.exc_value,args.exc_traceback))
        original_thread(args)

    threading.excepthook = thread_hook


def main():
    parser = argparse.ArgumentParser(description="Thu metadata chẩn đoán, không mở camera hay cổng serial.")
    parser.add_argument("--output", type=Path, help="Lưu JSON; mặc định chỉ in terminal")
    args = parser.parse_args()
    from vaa.devices.discovery import discover_cameras, discover_serial_ports
    from dataclasses import asdict
    report = environment_report()
    for name, discover in (("cameras",discover_cameras),("serial_ports",discover_serial_ports)):
        try:
            report[name] = [asdict(item) for item in discover()]
        except Exception as error:
            report[name] = {"error":str(error)}
    content = json.dumps(report,ensure_ascii=False,indent=2)
    if args.output:
        from vaa.config import atomic_write
        atomic_write(args.output,(content+"\n").encode("utf-8"))
    print(content)


if __name__ == "__main__":
    main()
