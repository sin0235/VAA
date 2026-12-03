"""Một vật trong ROI, chỉ đếm lại sau chuỗi frame nền trống."""
from vaa.config import COLORS
from vaa.vision.detector import Detection


class PassageTracker:
    def __init__(self, stable_frames, exit_frames):
        if type(stable_frames) is not int or type(exit_frames) is not int or stable_frames < 1 or exit_frames < 1:
            raise ValueError("Số frame ổn định/rời vùng phải là số nguyên dương.")
        self.stable_frames = stable_frames
        self.exit_frames = exit_frames
        self.candidate = None
        self.streak = 0
        self.empty_frames = 0
        self.blocked = False
        self.score_sum = 0.0

    def block_until_clear(self):
        self.blocked = True
        self.candidate = None
        self.streak = self.empty_frames = 0
        self.score_sum = 0.0

    def reset_for_product(self):
        self.blocked = False
        self.candidate = None
        self.streak = 0
        self.score_sum = 0.0

    def update(self, detection, *, allow_unknown=True, count_candidate=True):
        if not isinstance(detection, Detection) or detection.label not in (*COLORS, "Không rõ", None) or not 0 <= detection.score <= 1:
            raise ValueError("Kết quả nhận diện không hợp lệ.")
        if (detection.reason == "multiple_objects" or (not allow_unknown and detection.label == "Không rõ")
                or (not count_candidate and detection.label is not None)):
            self.empty_frames = 0
            self.candidate = None
            self.streak = 0
            self.score_sum = 0.0
            return None
        if detection.label is None:
            self.empty_frames += 1
            self.candidate = None
            self.streak = 0
            self.score_sum = 0.0
            if self.empty_frames >= self.exit_frames:
                self.blocked = False
            return None
        self.empty_frames = 0
        if self.blocked:
            return None
        if self.candidate != detection.label:
            self.candidate = detection.label
            self.streak = 0
            self.score_sum = 0.0
        self.streak += 1
        self.score_sum += detection.score
        if self.streak < self.stable_frames:
            return None
        self.blocked = True
        return Detection(detection.label, self.score_sum / self.streak, detection.bbox,
                         detection.reason, detection.score_type)
