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


def live_bench(seconds, camera_index, camera_backend, port, resolution=None, *, no_start=False, signals_only=False):
    """Chạy worker thật qua CLI và ghi nhật ký của lần thử vào thư mục tạm."""
    import tempfile
    import time
    from PySide6.QtCore import QCoreApplication
    from vaa.config import DEFAULTS, validate_config
    from vaa.devices.discovery import discover_cameras, discover_serial_ports
    from vaa.devices.workers import DeviceConnections

    app = QCoreApplication.instance() or QCoreApplication([])
    cameras = discover_cameras()
    camera = next((item for item in cameras
                   if item.index == camera_index and item.backend == camera_backend), None)
    if camera is None:
        raise ValueError("Không tìm thấy camera có index/backend đã chọn. Chạy không có --live-camera để liệt kê thiết bị.")
    ports = discover_serial_ports() if port else []
    settings = {"camera_identity": camera.identity, "port": port or "",
                "sort_mode": "signals" if signals_only else DEFAULTS["sort_mode"]}
    if resolution:
        width, height = map(int, resolution.split("x"))
        default_width, default_height = map(int, DEFAULTS["resolution"].split("×"))
        settings.update(resolution=f"{width} × {height}",
                        area=round(DEFAULTS["area"] * width * height / (default_width * default_height)))
    values = validate_config(settings)
    origin = time.monotonic()

    def emit(event_name, **fields):
        print(json.dumps({"event": event_name, "elapsed_ms": round((time.monotonic() - origin) * 1000),
                          **fields}, ensure_ascii=False), flush=True)

    with tempfile.TemporaryDirectory(prefix="vaa-bench-") as temp_dir:
        manager = DeviceConnections(database=Path(temp_dir) / "bench.sqlite3",
                                    auto_calibrate=False, auto_program=not no_start)
        state = None
        failed = serial_failed = camera_failed = False
        frames = products = 0
        opened = attempted_start = calibration_requested = False
        clear_since = None
        last_trace = 0.0
        last_detection = None
        sensor_levels = {}
        stop_acknowledged = False

        def on_status(device, status, message):
            nonlocal failed, serial_failed, camera_failed
            emit("device", device=device, status=status, message=message)
            if status == "error":
                failed = True
                serial_failed |= device == "serial"
                camera_failed |= device == "camera"

        def on_hardware(packet):
            nonlocal stop_acknowledged
            kind = packet["kind"]
            if kind == "ack" and packet["action"] in ("START", "STOP"):
                stop_acknowledged = packet["action"] == "STOP"
            changed = False
            if kind in ("sensor", "snapshot"):
                number, active = packet["sensor"], packet["active"]
                changed = sensor_levels.get(number) != active
                sensor_levels[number] = active
            if changed or kind in ("sensor", "sent", "ack", "arrived", "pulsed", "passed", "disconnected"):
                emit("arduino", **{k: v for k, v in packet.items() if k not in ("session", "token")})

        def on_recognition(events):
            nonlocal state, products, failed
            for event in events:
                cycle = event.get("cycle")
                if event["kind"] == "calibrated":
                    emit("camera_calibrated")
                if cycle:
                    current = (cycle["state"], cycle["stage"], cycle["ready"])
                    if current != state:
                        state = current
                        emit("cycle", state=state[0], stage=state[1], ready=state[2],
                             sensors=cycle["sensors"], message=cycle["message"])
                row = event.get("row")
                if row is not None and event["kind"] == "detection":
                    products += 1
                    emit("product", **{key: row.get(key) for key in
                                       ("product_id", "label", "score", "frame_index", "media_ms")})
                if event["kind"] in ("command_error", "recognition_error"):
                    emit("error", message=event["message"])
                    failed = True
                if cycle and cycle["state"] == "FAULT":
                    failed = True

        manager.status.connect(on_status)
        manager.hardware.connect(on_hardware)
        manager.recognition.connect(on_recognition)

        def step():
            nonlocal opened, frames, last_trace, last_detection
            app.processEvents()
            sample = manager.take_frame()
            now = time.monotonic()
            if sample is None:
                return
            manager.touch_camera()
            frames += 1
            if not opened:
                opened = True
                height, width = sample.image.shape[:2]
                emit("camera_roi", detector="background_difference_hsv", width=width, height=height,
                     index=sample.device_index, backend=sample.backend, requested_backend=camera.backend,
                     roi_percent={key: values[key] for key in ("x", "y", "width", "height")},
                     background_delta=values["background_delta"], min_area=values["area"], stable_frames=values["frames"])
            item = sample.detection
            if item is None:
                return
            signature = (item.reason, item.label, item.candidate_count)
            interval = 5.0 if item.reason == "background" else 1.0
            if (signature != last_detection and now - last_trace >= 0.2) or now - last_trace >= interval:
                last_detection, last_trace = signature, now
                center = None
                if item.bbox:
                    x, y, w, h = item.bbox
                    center = (x + w // 2, y + h // 2)
                emit("camera_frame", frame=sample.index, reason=item.reason, label=item.label,
                     score=item.score, bbox=item.bbox, center=center, candidate_count=item.candidate_count,
                     candidates=item.candidate_boxes, foreground_pixels=item.foreground_pixels,
                     processing_ms=round(sample.processing_ms, 2))

        emit("bench_started", seconds=seconds, serial_port=port, no_start=no_start, sort_mode=values["sort_mode"],
             message="Để ROI và D7/D8 trống khi lấy nền.")
        try:
            manager.configure(values, cameras, ports)
            deadline = time.monotonic() + seconds
            while time.monotonic() < deadline:
                step()
                now = time.monotonic()
                serial_worker = manager.workers["serial"]
                sensor_clear = (serial_worker and serial_worker.ready and len(sensor_levels) == 2
                                and not any(sensor_levels.values()))
                if opened and not camera_failed and (not port or serial_failed or sensor_clear):
                    if clear_since is None:
                        clear_since = now
                else:
                    clear_since = None
                if clear_since is not None and now - clear_since >= 1.5:
                    if not calibration_requested:
                        manager.submit("calibrate")
                        calibration_requested = True
                    if port and not no_start and not failed and not attempted_start and state == ("STOPPED", "IDLE", True):
                        manager.start_system()
                        attempted_start = True
                time.sleep(0.01)
        except KeyboardInterrupt:
            emit("interrupt")
        finally:
            if manager.system_requested:
                manager.stop_system()
                stop_deadline = time.monotonic() + 2
                while time.monotonic() < stop_deadline:
                    step()
                    if state and state[0] == "STOPPED":
                        break
                    time.sleep(0.01)
            manager.disconnect(already_stopped=stop_acknowledged or bool(state and state[0] == "STOPPED"))
            while manager.busy():
                app.processEvents()
                time.sleep(0.02)
        emit("bench_summary", frames=frames, products=products, attempted_start=attempted_start, failed=failed)
        return 1 if failed or not calibration_requested or (port and not no_start and not attempted_start) else 0


def pulse_relay(port, color):
    """Kích một xung kiểm tra qua firmware khi băng dừng."""
    import time
    from PySide6.QtCore import QCoreApplication
    from vaa.devices.workers import SerialWorker

    action, pin = {"red": ("TEST_R", "D2"), "blue": ("TEST_B", "D3"), "yellow": ("TEST_Y", "D4")}[color]
    app = QCoreApplication.instance() or QCoreApplication([])
    worker = SerialWorker(port, "115200", auto_program=False)
    sensors = {}
    errors = []
    sent = confirmed = False

    def on_status(status, message):
        print(f"{status}: {message}", flush=True)
        if status == "error":
            errors.append(message)

    def on_event(event):
        nonlocal confirmed
        if event["kind"] in ("sensor", "snapshot"):
            sensors[event["sensor"]] = event["active"]
        if event["kind"] == "ack" and event["action"] == action:
            confirmed = True

    worker.status.connect(on_status)
    worker.event.connect(on_event)
    worker.start()
    try:
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline and not errors and not confirmed:
            app.processEvents()
            if worker.ready and len(sensors) == 2 and not sent:
                if any(sensors.values()):
                    print("D7 hoặc D8 đang có vật. Firmware chưa nhận lệnh test.", flush=True)
                    return 1
                worker.submit(action)
                sent = True
            time.sleep(.01)
        if confirmed:
            print(f"Arduino ACK {pin}: đã hoàn tất xung test. D5 không phát xung START.", flush=True)
            return 0
        if not errors:
            print(f"Không có ACK cho xung test {pin}.", flush=True)
        return 1
    finally:
        worker.requestInterruption()
        worker.wait(2500)


def main():
    parser = argparse.ArgumentParser(description="Liệt kê thiết bị hoặc chẩn đoán VAA qua CLI.")
    parser.add_argument("--output", type=Path, help="Lưu JSON; mặc định chỉ in terminal")
    parser.add_argument("--live-camera", type=int, metavar="SECONDS", help="Chẩn đoán camera thật trong thời gian chỉ định")
    parser.add_argument("--camera-index", type=int)
    parser.add_argument("--camera-backend", type=int)
    parser.add_argument("--resolution", choices=("640x480", "1280x720", "1920x1080"), help="Độ phân giải chỉ dùng trong lượt thử CLI")
    parser.add_argument("--port", help="Kết nối cổng Arduino và chạy kiểm tra chu kỳ thật nếu vùng trống")
    parser.add_argument("--signals-only", action="store_true", help="Theo dõi vật đỏ qua D8 khi chưa có xi lanh gạt")
    parser.add_argument("--no-start", action="store_true", help="Đọc camera và D7/D8, không gửi lệnh START")
    parser.add_argument("--pulse-relay", choices=("red", "blue", "yellow"),
                        help="Kích một xung relay thật khi băng dừng và D7/D8 đều trống")
    args = parser.parse_args()
    if args.signals_only and (not args.port or args.live_camera is None or args.no_start or args.pulse_relay):
        parser.error("--signals-only cần --live-camera và --port ở chế độ chạy.")
    if args.pulse_relay:
        if not args.port or any(value is not None for value in
                                 (args.live_camera, args.camera_index, args.camera_backend, args.resolution, args.output)) or args.no_start:
            parser.error("--pulse-relay cần --port và chạy riêng với các chế độ khác")
        return pulse_relay(args.port, args.pulse_relay)
    if args.live_camera is not None:
        if not 1 <= args.live_camera <= 3600 or args.camera_index is None or args.camera_backend is None or args.output:
            parser.error("--live-camera cần 1–3600 giây, --camera-index và --camera-backend")
        try:
            return live_bench(args.live_camera, args.camera_index, args.camera_backend, args.port,
                              args.resolution, no_start=args.no_start, signals_only=args.signals_only)
        except ValueError as error:
            parser.error(str(error))
    if args.port or args.no_start or args.resolution or args.camera_index is not None or args.camera_backend is not None:
        parser.error("Tùy chọn camera/Arduino yêu cầu --live-camera")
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
    sys.exit(main())
