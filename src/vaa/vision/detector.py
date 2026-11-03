"""Baseline HSV, foreground được lấy từ ảnh nền trống độc lập với màu."""
from dataclasses import dataclass
import math
import cv2
import numpy as np
from vaa.config import COLORS, validate_config


@dataclass(frozen=True)
class Detection:
    label: str | None
    score: float = 0.0
    bbox: tuple[int, int, int, int] | None = None
    reason: str = "background"
    score_type: str = "foreground_color_coverage"


class ColorDetector:
    def __init__(self, config, background):
        self.config = validate_config(config)
        self._validate_frame(background)
        self.background = background.copy()
        self.single_object = True

    @staticmethod
    def _validate_frame(frame):
        if not isinstance(frame, np.ndarray) or frame.dtype != np.uint8 or frame.ndim != 3 or frame.shape[2] != 3 or not frame.size:
            raise ValueError("Ảnh phải là BGR uint8 có ba kênh và không rỗng.")

    def detect(self, frame):
        self._validate_frame(frame)
        if frame.shape != self.background.shape:
            raise ValueError("Kích thước frame khác ảnh nền; cần hiệu chỉnh lại nền.")
        cfg = self.config
        height, width = frame.shape[:2]
        left, top = int(width * cfg["x"] / 100), int(height * cfg["y"] / 100)
        right = math.ceil(width * (cfg["x"] + cfg["width"]) / 100)
        bottom = math.ceil(height * (cfg["y"] + cfg["height"]) / 100)
        crop = frame[top:bottom, left:right]
        background = self.background[top:bottom, left:right]
        difference = cv2.absdiff(crop, background).max(axis=2)
        mask = np.uint8(difference > cfg["background_delta"]) * 255
        mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
        count, components, stats, _ = cv2.connectedComponentsWithStats(mask)
        objects = [i for i in range(1, count) if stats[i, cv2.CC_STAT_AREA] >= cfg["area"]]
        if not objects:
            return Detection(None)
        if len(objects) > 1:
            if self.single_object:
                raise ValueError("Có nhiều vật trong ROI; baseline một vật cần khoảng trống giữa các lượt.")
            # Chưa chạy hoặc đang test: lấy vật lớn nhất để xem màu, không khóa phiên chỉ vì bàn tay/bóng.
            objects = [max(objects, key=lambda i: stats[i, cv2.CC_STAT_AREA])]
        component = objects[0]
        foreground = components == component
        hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
        scores = {}
        for color in COLORS:
            h0, h1, s0, s1, v0, v1 = cfg[color]
            if h0 <= h1:
                color_mask = cv2.inRange(hsv, (h0, s0, v0), (h1, s1, v1))
            else:
                color_mask = cv2.inRange(hsv, (h0, s0, v0), (179, s1, v1)) | cv2.inRange(hsv, (0, s0, v0), (h1, s1, v1))
            scores[color] = float(np.count_nonzero((color_mask > 0) & foreground) / np.count_nonzero(foreground))
        ranked = sorted(scores, key=scores.get, reverse=True)
        label, runner_up = ranked[:2]
        score = scores[label]
        accepted = score > scores[runner_up] and score >= cfg["min_coverage"] and score - scores[runner_up] >= cfg["min_margin"]
        x, y, w, h, _ = (int(value) for value in stats[component])
        return Detection(label if accepted else "Không rõ", score, (left+x, top+y, w, h),
                         "matched" if accepted else "insufficient_color_margin")
