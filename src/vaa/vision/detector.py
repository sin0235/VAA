"""Nhận diện màu kết hợp HSV và CIELAB, khử nhiễu và hỗ trợ chế độ không phụ thuộc nền tĩnh."""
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
    regions: tuple[tuple[int, int, int, int], ...] = ()
    candidate_count: int = 0
    candidate_boxes: tuple[tuple[int, int, int, int], ...] = ()
    foreground_pixels: int = 0


class ColorDetector:
    def __init__(self, config, background):
        self.config = validate_config(config)
        self._validate_frame(background)
        self.background = background.copy()
        self.single_object = True
        self._lab_prototypes = self._build_lab_prototypes(self.config)

    @staticmethod
    def _build_lab_prototypes(cfg):
        prototypes = np.zeros((len(COLORS), 2), dtype=np.float32)
        for index, color in enumerate(COLORS):
            h0, h1, s0, s1, v0, v1 = cfg[color]
            if h0 <= h1:
                hues = np.arange(h0, h1 + 1, dtype=np.uint8)
            else:
                hues = np.concatenate([
                    np.arange(h0, 180, dtype=np.uint8),
                    np.arange(0, h1 + 1, dtype=np.uint8),
                ])
            s_mid = int(round((max(s0, 140) + s1) / 2)) if s1 >= 140 else int(round((s0 + s1) / 2))
            v_mid = int(round((max(v0, 140) + v1) / 2)) if v1 >= 140 else int(round((v0 + v1) / 2))
            hsv_samples = np.zeros((1, len(hues), 3), dtype=np.uint8)
            hsv_samples[0, :, 0] = hues
            hsv_samples[0, :, 1] = min(255, max(0, s_mid))
            hsv_samples[0, :, 2] = min(255, max(0, v_mid))
            bgr_samples = cv2.cvtColor(hsv_samples, cv2.COLOR_HSV2BGR)
            lab_samples = cv2.cvtColor(bgr_samples, cv2.COLOR_BGR2Lab)[0, :, 1:3].astype(np.float32)
            prototypes[index] = np.median(lab_samples, axis=0)
        return prototypes

    @staticmethod
    def _validate_frame(frame):
        if not isinstance(frame, np.ndarray) or frame.dtype != np.uint8 or frame.ndim != 3 or frame.shape[2] != 3 or not frame.size:
            raise ValueError("Ảnh phải là BGR uint8 có ba kênh và không rỗng.")

    @staticmethod
    def _circularity(binary_mask):
        contours, _ = cv2.findContours(binary_mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        if not contours:
            return 0.0
        contour = max(contours, key=cv2.contourArea)
        area = cv2.contourArea(contour)
        perimeter = cv2.arcLength(contour, True)
        if perimeter <= 0:
            return 0.0
        return float(4.0 * math.pi * area / (perimeter * perimeter))

    @staticmethod
    def _hsv_color_mask(hsv, bounds):
        h0, h1, s0, s1, v0, v1 = bounds
        if h0 <= h1:
            return cv2.inRange(hsv, (h0, s0, v0), (h1, s1, v1))
        return cv2.inRange(hsv, (h0, s0, v0), (179, s1, v1)) | cv2.inRange(hsv, (0, s0, v0), (h1, s1, v1))

    def _classify_lab(self, lab_ab, min_chromatic, cfg):
        """Phân loại dự phòng bằng CIELAB (a*, b*) khi ánh sáng làm trôi nhẹ ngoài dải HSV."""
        if len(lab_ab) < min_chromatic:
            return None, 0.0
        chroma = np.hypot(lab_ab[:, 0] - 128.0, lab_ab[:, 1] - 128.0)
        vivid = lab_ab[chroma >= 24.0]
        if len(vivid) < min_chromatic:
            return None, 0.0
        if float(np.hypot(np.std(vivid[:, 0]), np.std(vivid[:, 1]))) > 30.0:
            return None, 0.0
        median_ab = np.median(vivid, axis=0)
        center_dists = np.linalg.norm(self._lab_prototypes - median_ab, axis=1)
        order = np.argsort(center_dists)
        best_idx, second_idx = int(order[0]), int(order[1])
        if center_dists[best_idx] > 42.0 or (center_dists[second_idx] - center_dists[best_idx]) < 16.0:
            return None, 0.0
        pixel_dists = np.linalg.norm(vivid[:, None, :] - self._lab_prototypes[None, :, :], axis=2)
        nearest = np.argmin(pixel_dists, axis=1)
        min_d = pixel_dists[np.arange(len(vivid)), nearest]
        counts = np.bincount(nearest[min_d <= 48.0], minlength=len(COLORS))
        ratios = counts / float(len(vivid))
        best_ratio = float(ratios[best_idx])
        second_ratio = float(ratios[second_idx])
        if best_ratio > second_ratio and best_ratio >= cfg["min_coverage"] and best_ratio - second_ratio >= cfg["min_margin"]:
            return COLORS[best_idx], best_ratio
        return None, best_ratio

    def _detect_direct(self, crop, left, top, cfg, *, report_multiple=False):
        """Phát hiện trực tiếp mặt tròn màu trong HSV + CIELAB, bỏ phụ thuộc trừ nền tĩnh RGB."""
        denoised = cv2.GaussianBlur(crop, (5, 5), 0)
        hsv = cv2.cvtColor(denoised, cv2.COLOR_BGR2HSV)
        lab_ab = cv2.cvtColor(denoised, cv2.COLOR_BGR2Lab)[:, :, 1:3].astype(np.float32)

        color_masks = [self._hsv_color_mask(hsv, cfg[color]) for color in COLORS]
        hsv_union = color_masks[0] | color_masks[1] | color_masks[2]

        # Bắt thêm pixel có sắc độ CIELAB gần 1 trong 3 màu chuẩn (cứu vật thiếu sáng/trôi sáng nhẹ)
        chroma = np.hypot(lab_ab[:, :, 0] - 128.0, lab_ab[:, :, 1] - 128.0)
        dists = np.linalg.norm(lab_ab[:, :, None, :] - self._lab_prototypes[None, None, :, :], axis=3)
        min_dist = np.min(dists, axis=2)
        lab_target = np.uint8((chroma >= 26.0) & (min_dist <= 38.0)) * 255

        raw_mask = hsv_union | lab_target
        open_kernel = np.ones((5, 5), np.uint8) if min(crop.shape[:2]) >= 80 else np.ones((3, 3), np.uint8)
        foreground_mask = cv2.morphologyEx(raw_mask, cv2.MORPH_OPEN, open_kernel)
        gap_kernel = min(15, max(5, 2 * (min(crop.shape[:2]) // 50) + 1))
        closed_mask = cv2.morphologyEx(foreground_mask, cv2.MORPH_CLOSE, np.ones((gap_kernel, gap_kernel), np.uint8))

        count, components, stats, _ = cv2.connectedComponentsWithStats(closed_mask)
        labels = components[foreground_mask > 0]
        areas = np.bincount(labels, minlength=count)
        min_area = max(1, int(cfg["area"] * 0.5))
        objects = [i for i in range(1, count) if areas[i] >= min_area]
        if not objects:
            return Detection(None)

        min_s = min(cfg[color][2] for color in COLORS)
        min_v = min(cfg[color][4] for color in COLORS)
        chromatic_mask = (hsv[:, :, 1] >= min_s) & (hsv[:, :, 2] >= min_v) & (foreground_mask > 0)
        chromatic_areas = np.bincount(components[chromatic_mask], minlength=count)
        min_chromatic = max(1, int(cfg["area"] * 0.4))
        denominators = np.where(chromatic_areas >= min_chromatic, chromatic_areas, np.maximum(areas, 1))
        coverage = np.zeros((len(COLORS), count))
        for index in range(len(COLORS)):
            hits = components[(color_masks[index] > 0) & (foreground_mask > 0)]
            coverage[index] = np.bincount(hits, minlength=count) / denominators

        # Loại mảnh rìa quá dẹt (không phải mặt tròn) nếu còn vùng tròn lớn hơn
        if len(objects) > 1:
            primary = max(objects, key=areas.__getitem__)
            p_color = int(np.argmax(coverage[:, primary]))
            filtered = []
            for idx in objects:
                if idx == primary:
                    filtered.append(idx)
                    continue
                c_ranked = sorted(coverage[:, idx], reverse=True)
                c_clear = c_ranked[0] >= cfg["min_coverage"] and c_ranked[0] - c_ranked[1] >= cfg["min_margin"]
                c_color = int(np.argmax(coverage[:, idx]))
                # Nếu cùng màu với vùng chính hoặc mảnh rìa dẹt nhỏ -> thuộc cùng vật / phản quang
                if (c_color == p_color and areas[idx] * 2 < areas[primary]) or (
                    not c_clear and self._circularity(np.uint8(components == idx) * 255) < 0.35
                ):
                    continue
                filtered.append(idx)
            objects = filtered

        candidate_boxes = tuple((left + int(x), top + int(y), int(w), int(h))
                                for x, y, w, h, _ in stats[objects])
        candidate_count = len(candidate_boxes)

        if len(objects) > 1:
            if report_multiple:
                regions = tuple((left + int(x), top + int(y), int(w), int(h))
                                for x, y, w, h, _ in stats[objects])
                return Detection("Không rõ", reason="multiple_objects", regions=regions,
                                 candidate_count=candidate_count, candidate_boxes=candidate_boxes,
                                 foreground_pixels=int(areas[objects].sum()))
            if self.single_object:
                raise ValueError("Có nhiều vật trong ROI; baseline một vật cần khoảng trống giữa các lượt.")
            objects = [max(objects, key=areas.__getitem__)]

        component = objects[0]
        scores = dict(zip(COLORS, map(float, coverage[:, component])))
        ranked = sorted(scores, key=scores.get, reverse=True)
        label, runner_up = ranked[:2]
        score = scores[label]
        accepted = score > scores[runner_up] and score >= cfg["min_coverage"] and score - scores[runner_up] >= cfg["min_margin"]
        reason = "matched" if accepted else "insufficient_color_margin"
        if not accepted:
            comp_mask = (components == component) & (foreground_mask > 0)
            lab_label, lab_score = self._classify_lab(lab_ab[comp_mask], min_chromatic, cfg)
            if lab_label is not None:
                label, score, accepted, reason = lab_label, lab_score, True, "matched_lab"

        x, y, w, h, _ = (int(value) for value in stats[component])
        return Detection(label if accepted else "Không rõ", score, (left+x, top+y, w, h),
                         reason,
                         candidate_count=candidate_count, candidate_boxes=candidate_boxes,
                         foreground_pixels=int(areas[component]))

    def detect(self, frame, *, report_multiple=False, direct_color=False):
        self._validate_frame(frame)
        if frame.shape != self.background.shape:
            raise ValueError("Kích thước frame khác ảnh nền; cần hiệu chỉnh lại nền.")
        cfg = self.config
        height, width = frame.shape[:2]
        left, top = int(width * cfg["x"] / 100), int(height * cfg["y"] / 100)
        right = math.ceil(width * (cfg["x"] + cfg["width"]) / 100)
        bottom = math.ceil(height * (cfg["y"] + cfg["height"]) / 100)
        crop = frame[top:bottom, left:right]
        if direct_color:
            return self._detect_direct(crop, left, top, cfg, report_multiple=report_multiple)

        background = self.background[top:bottom, left:right]
        difference = cv2.absdiff(crop, background).max(axis=2)
        mask = np.uint8(difference > cfg["background_delta"]) * 255
        foreground_mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
        gap_kernel = min(15, max(3, 2 * (min(crop.shape[:2]) // 60) + 1))
        mask = cv2.morphologyEx(foreground_mask, cv2.MORPH_CLOSE, np.ones((gap_kernel, gap_kernel), np.uint8))
        count, components, stats, _ = cv2.connectedComponentsWithStats(mask)
        labels = components[foreground_mask > 0]
        areas = np.bincount(labels, minlength=count)
        objects = [i for i in range(1, count) if areas[i] >= cfg["area"]]
        if not objects:
            return Detection(None)

        hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
        min_s = min(cfg[color][2] for color in COLORS)
        min_v = min(cfg[color][4] for color in COLORS)
        chromatic_mask = (hsv[:, :, 1] >= min_s) & (hsv[:, :, 2] >= min_v) & (foreground_mask > 0)
        chromatic_areas = np.bincount(components[chromatic_mask], minlength=count)
        min_chromatic = max(1, int(cfg["area"] * 0.4))
        denominators = np.where(chromatic_areas >= min_chromatic, chromatic_areas, np.maximum(areas, 1))
        coverage = np.zeros((len(COLORS), count))
        for index, color in enumerate(COLORS):
            color_mask = self._hsv_color_mask(hsv, cfg[color])
            hits = components[(color_mask > 0) & (foreground_mask > 0)]
            coverage[index] = np.bincount(hits, minlength=count) / denominators

        candidate_boxes = tuple((left + int(x), top + int(y), int(w), int(h))
                                for x, y, w, h, _ in stats[objects])
        candidate_count = len(candidate_boxes)
        if report_multiple and candidate_count > 1:
            primary = max(objects, key=areas.__getitem__)
            px, py, pw, ph, _ = (int(v) for v in stats[primary])
            p_ranked = sorted(coverage[:, primary], reverse=True)
            p_clear = p_ranked[0] >= cfg["min_coverage"] and p_ranked[0] - p_ranked[1] >= cfg["min_margin"]
            p_color = int(np.argmax(coverage[:, primary])) if p_clear else -1

            def is_separate_object(idx):
                if idx == primary:
                    return True
                c_ranked = sorted(coverage[:, idx], reverse=True)
                c_clear = c_ranked[0] >= cfg["min_coverage"] and c_ranked[0] - c_ranked[1] >= cfg["min_margin"]
                c_color = int(np.argmax(coverage[:, idx])) if c_clear else -1
                if areas[idx] * 4 < areas[primary] and not c_clear:
                    return False
                if not c_clear and self._circularity(np.uint8(components == idx) * 255) < 0.35:
                    return False
                x, y, w, h, _ = (int(v) for v in stats[idx])
                dx = max(0, max(x - (px + pw), px - (x + w)))
                dy = max(0, max(y - (py + ph), py - (y + h)))
                if max(dx, dy) <= gap_kernel and not (c_clear and c_color != p_color):
                    return False
                return True

            objects = [i for i in objects if is_separate_object(i)]
            if len(objects) > 1 and not any(max(coverage[:, i]) >= cfg["min_coverage"] for i in objects):
                objects = [primary]

        if len(objects) > 1:
            if report_multiple:
                regions = tuple((left + int(x), top + int(y), int(w), int(h))
                                for x, y, w, h, _ in stats[objects])
                return Detection("Không rõ", reason="multiple_objects", regions=regions,
                                 candidate_count=candidate_count, candidate_boxes=candidate_boxes,
                                 foreground_pixels=int(areas[objects].sum()))
            if self.single_object:
                raise ValueError("Có nhiều vật trong ROI; baseline một vật cần khoảng trống giữa các lượt.")
            objects = [max(objects, key=areas.__getitem__)]

        component = objects[0]
        scores = dict(zip(COLORS, map(float, coverage[:, component])))
        ranked = sorted(scores, key=scores.get, reverse=True)
        label, runner_up = ranked[:2]
        score = scores[label]
        accepted = score > scores[runner_up] and score >= cfg["min_coverage"] and score - scores[runner_up] >= cfg["min_margin"]
        reason = "matched" if accepted else "insufficient_color_margin"
        if not accepted:
            lab_crop = cv2.cvtColor(crop, cv2.COLOR_BGR2Lab)
            comp_mask = (components == component) & (foreground_mask > 0)
            lab_label, lab_score = self._classify_lab(lab_crop[comp_mask][:, 1:3].astype(np.float32), min_chromatic, cfg)
            if lab_label is not None:
                label, score, accepted, reason = lab_label, lab_score, True, "matched_lab"

        x, y, w, h, _ = (int(value) for value in stats[component])
        return Detection(label if accepted else "Không rõ", score, (left+x, top+y, w, h),
                         reason,
                         candidate_count=candidate_count, candidate_boxes=candidate_boxes,
                         foreground_pixels=int(areas[component]))
