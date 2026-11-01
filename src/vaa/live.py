"""Pipeline thật dùng trên thread camera; không phụ thuộc Qt hoặc serial."""
import hashlib
from pathlib import Path
from vaa.app import RecognitionSession
from vaa.config import COLORS, config_hash, validate_config
from vaa.journal import Journal
from vaa.vision.detector import ColorDetector


class LiveRecognition:
    def __init__(self, config, database):
        self.config = validate_config(config)
        self.database = Path(database)
        self.journal = None
        self.session = None

    def snapshot(self, kind, row=None):
        return {"kind": kind, "row": dict(row) if row is not None else None,
                "counts": self.journal.counts() if self.journal else dict.fromkeys((*COLORS, "Không rõ"), 0),
                "session_id": self.journal.session_id if self.journal else None,
                "running": self.session is not None and self.session.state == "running",
                "calibrated": self.session is not None and self.session.state != "fault"}

    def calibrate(self, background):
        if self.session is not None and self.session.state == "running":
            raise ValueError("Dừng nhận diện trước khi lấy lại nền trống.")
        ColorDetector._validate_frame(background)
        if self.journal is None:
            self.database.parent.mkdir(parents=True, exist_ok=True)
            self.journal = Journal(self.database, config_hash(self.config))
        session = RecognitionSession(self.config, background, self.journal)
        self.journal.record("calibration", reason=f"Ảnh nền trống sha256={hashlib.sha256(background.tobytes()).hexdigest()}")
        self.session = session
        return self.snapshot("calibrated")

    def start(self):
        if self.session is None:
            raise ValueError("Chưa lấy nền trống từ camera.")
        self.session.start()
        return self.snapshot("started")

    def stop(self):
        if self.session is not None:
            self.session.stop()
        return self.snapshot("stopped")

    def process(self, frame, index, media_ms):
        if self.session is None or self.session.state != "running":
            return None, None
        detection, event_id = self.session.process(frame, index, media_ms)
        event = self.snapshot("detection", self.journal.event(event_id)) if event_id is not None else None
        return detection, event

    def reset_counts(self):
        if self.journal is not None:
            self.journal.reset_counts()
        return self.snapshot("reset")

    def export_csv(self, path):
        if self.journal is None:
            raise ValueError("Chưa có nhật ký để xuất.")
        target = Path(path).resolve()
        database = self.database.resolve()
        if target == database or str(target) in {str(database) + suffix for suffix in ("-journal", "-wal", "-shm")}:
            raise ValueError("Không được ghi CSV đè lên cơ sở dữ liệu nhật ký.")
        self.journal.export_csv(target)
        return self.snapshot("exported")

    def close(self):
        try:
            if self.session is not None:
                self.session.stop()
        finally:
            journal, self.journal, self.session = self.journal, None, None
            if journal is not None:
                journal.close()
