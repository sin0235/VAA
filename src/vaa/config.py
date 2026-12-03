"""Một nơi kiểm tra cấu hình cho cả UI và replay."""
import copy
import hashlib
import json
import os
import tempfile
from pathlib import Path

COLORS = ("Đỏ", "Xanh dương", "Vàng")
SORT_MODES = {"physical": "Gạt thật", "signals": "Chỉ xuất tín hiệu"}
DEFAULTS = {
    "camera": 0, "camera_identity": "", "resolution": "640 × 480", "port": "", "baud": "115200",
    "x": 35, "y": 15, "width": 30, "height": 62,
    "area": 500, "frames": 3,
    "Đỏ": (170, 10, 100, 255, 70, 255),
    "Xanh dương": (85, 130, 80, 255, 60, 255),
    "Vàng": (20, 34, 100, 255, 80, 255),
    "background_delta": 25, "min_coverage": 0.6,
    "min_margin": 0.15, "exit_frames": 3,
    "push_delay_ms": 0, "push_duration_ms": 350, "sort_mode": "physical",
}


def validate_config(values):
    if not isinstance(values, dict):
        raise ValueError("Cấu hình phải là một object JSON.")
    if not all(isinstance(key, str) for key in values):
        raise ValueError("Tên khóa cấu hình phải là chuỗi.")
    extra = set(values) - set(DEFAULTS)
    if extra:
        raise ValueError(f"Khóa cấu hình không được hỗ trợ: {sorted(extra)}")
    result = copy.deepcopy(DEFAULTS)
    result.update(values)
    if not isinstance(result["sort_mode"], str) or result["sort_mode"] not in SORT_MODES:
        raise ValueError("Chế độ phân loại không hợp lệ.")
    bounds = {"camera": (0, 100000), "x": (0, 100), "y": (0, 100),
              "width": (1, 100), "height": (1, 100), "area": (1, 10000000),
              "frames": (1, 60), "background_delta": (1, 255), "exit_frames": (1, 60),
              "push_delay_ms": (0, 3000), "push_duration_ms": (50, 2000)}
    for key, (low, high) in bounds.items():
        value = result[key]
        if type(value) is not int or not low <= value <= high:
            raise ValueError(f"{key} phải là số nguyên trong [{low}, {high}].")
    if result["x"] + result["width"] > 100 or result["y"] + result["height"] > 100:
        raise ValueError("Vùng nhận diện vượt khung ảnh. X + rộng và Y + cao phải ≤ 100%.")
    for color in COLORS:
        value = result[color]
        if not isinstance(value, (list, tuple)) or len(value) != 6:
            raise ValueError(f"Ngưỡng {color} phải có 6 số nguyên.")
        for index, number in enumerate(value):
            if type(number) is not int or not 0 <= number <= (179 if index < 2 else 255):
                raise ValueError(f"Ngưỡng {color} nằm ngoài miền HSV.")
        if value[2] > value[3] or value[4] > value[5]:
            raise ValueError(f"Ngưỡng {color}: S min/V min phải ≤ S max/V max.")
        result[color] = tuple(value)
    if result["resolution"] not in ("640 × 480", "1280 × 720", "1920 × 1080"):
        raise ValueError("Độ phân giải chưa được hỗ trợ.")
    if result["baud"] not in ("9600", "19200", "38400", "57600", "115200"):
        raise ValueError("Baud rate chưa được hỗ trợ.")
    if not isinstance(result["port"], str) or len(result["port"]) > 256 or any(ord(c) < 32 for c in result["port"]):
        raise ValueError("Tên cổng Arduino không hợp lệ.")
    result["port"] = result["port"].strip()
    if not isinstance(result["camera_identity"], str) or len(result["camera_identity"]) > 4096 or any(ord(c) < 32 for c in result["camera_identity"]):
        raise ValueError("Mã thiết bị camera không hợp lệ.")
    for key in ("min_coverage", "min_margin"):
        value = result[key]
        if type(value) not in (int, float) or not 0 <= value <= 1:
            raise ValueError(f"{key} phải nằm trong [0, 1].")
    return result


def config_hash(values):
    data = json.dumps(validate_config(values), sort_keys=True, ensure_ascii=False).encode()
    return hashlib.sha256(data).hexdigest()


def atomic_write(path, data):
    """Ghi hoàn tất trước khi thay file cũ, không để file dở dang."""
    path = Path(path)
    descriptor, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def save_config(path, values):
    payload = {"schema_version": 1, "values": validate_config(values)}
    atomic_write(path, (json.dumps(payload, ensure_ascii=False, indent=2) + "\n").encode())


def load_config(path):
    with Path(path).open(encoding="utf-8") as stream:
        payload = json.load(stream)
    if not isinstance(payload, dict) or set(payload) != {"schema_version", "values"} or type(payload["schema_version"]) is not int or payload["schema_version"] != 1:
        raise ValueError("Phiên bản hoặc cấu trúc file cấu hình không được hỗ trợ.")
    return validate_config(payload["values"])
