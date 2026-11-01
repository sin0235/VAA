"""Điều phối replay/offline. Không có lệnh điều khiển Arduino."""
import math
from vaa.config import validate_config
from vaa.vision.detector import ColorDetector
from vaa.vision.passages import PassageTracker


class RecognitionSession:
    def __init__(self, config, background, journal):
        self.config = validate_config(config)
        self.detector = ColorDetector(self.config, background)
        self.tracker = PassageTracker(self.config["frames"], self.config["exit_frames"])
        self.journal = journal
        self.state = "stopped"
        self.sensor_required = False
        self.sensor_pending = False
        self.last_frame = -1
        self.last_media_ms = -1.0

    def start(self):
        if self.state == "fault":
            raise RuntimeError("Phiên đang lỗi. Tạo phiên mới sau khi kiểm tra nguồn ảnh/nền/nhật ký.")
        if self.state == "running":
            return
        try:
            self.journal.record("start", reason="Bắt đầu nhận diện; không phát tín hiệu điều khiển.")
        except Exception:
            self.state = "fault"
            raise
        self.tracker.block_until_clear()
        self.sensor_pending = False
        self.state = "running"

    def stop(self):
        if self.state != "running":
            return
        self.state = "stopped"
        self.tracker.block_until_clear()
        try:
            self.journal.record("stop", reason="Dừng nhận diện; không điều khiển phần cứng.")
        except Exception:
            self.state = "fault"
            raise

    def process(self, frame, frame_index, media_ms):
        if self.state == "fault":
            raise RuntimeError("Không xử lý tiếp một phiên đã lỗi.")
        try:
            if type(frame_index) is not int or frame_index <= self.last_frame:
                raise ValueError("Frame index phải tăng nghiêm ngặt.")
            if type(media_ms) not in (int, float) or not math.isfinite(media_ms) or media_ms < 0 or media_ms < self.last_media_ms:
                raise ValueError("Thời gian video phải hữu hạn, không âm và không lùi.")
            result = self.detector.detect(frame)
            passage = self.tracker.update(result)
            self.last_frame, self.last_media_ms = frame_index, media_ms
            if self.state != "running" or passage is None or (self.sensor_required and not self.sensor_pending):
                return result, None
            self.sensor_pending = False
            event_id = self.journal.record("detection", frame_index=frame_index, media_ms=media_ms, detection=passage)
            return result, event_id
        except Exception as error:
            self.state = "fault"
            self.tracker.block_until_clear()
            self.journal.record("error", reason=str(error))
            raise
