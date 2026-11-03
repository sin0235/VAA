"""Pipeline thật dùng trên thread camera; không phụ thuộc Qt hoặc serial."""
import hashlib
from pathlib import Path
from vaa.app import RecognitionSession, ProductCycle
from vaa.config import COLORS, config_hash, validate_config
from vaa.journal import Journal
from vaa.vision.detector import ColorDetector


class LiveRecognition:
    def __init__(self, config, database):
        self.config = validate_config(config)
        self.database = Path(database)
        self.journal = None
        self.session = None
        self.cycle = None
        self.hardware_mode = False
        self.camera_test = False
        self.sensor_cache = {}

    def snapshot(self, kind, row=None):
        return {"kind": kind, "row": dict(row) if row is not None else None,
                "counts": self.journal.counts() if self.journal else dict.fromkeys((*COLORS, "Không rõ"), 0),
                "session_id": self.journal.session_id if self.journal else None,
                "camera_test": self.camera_test,
                "pulse_count": self.journal.pulse_count() if self.journal else 0,
                "cycle": {"state":self.cycle.state, "stage":self.cycle.stage, "product_id":self.cycle.product_id,
                          "sensors":dict(self.cycle.sensors), "ready":self.cycle.ready, "message":self.cycle.message} if self.cycle else None,
                "commands": self.cycle.take_commands() if self.cycle else [],
                "running": self.session is not None and self.session.state == "running" and (not self.hardware_mode or self.cycle.state == "RUNNING"),
                "calibrated": self.session is not None and self.session.state != "fault"}

    def calibrate(self, background):
        if self.camera_test:
            raise ValueError("Dừng test camera trước khi lấy lại nền.")
        if self.hardware_mode and self.cycle and self.cycle.state != "STOPPED":
            raise ValueError("Nhấn Stop và chờ ACK trước khi lấy lại nền.")
        if self.session is not None and self.session.state == "running":
            raise ValueError("Dừng nhận diện trước khi lấy lại nền trống.")
        ColorDetector._validate_frame(background)
        if self.journal is None:
            self.database.parent.mkdir(parents=True, exist_ok=True)
            self.journal = Journal(self.database, config_hash(self.config))
        session = RecognitionSession(self.config, background, self.journal)
        self.journal.record("calibration", reason=f"Ảnh nền trống sha256={hashlib.sha256(background.tobytes()).hexdigest()}")
        self.session = session
        self.cycle = ProductCycle(self.journal, self.config["exit_frames"])
        for event in sorted(self.sensor_cache.values(), key=lambda event:event["sequence"]):
            self.cycle.hardware({**event, "kind":"snapshot"})
        return self.snapshot("calibrated")

    def start(self):
        if self.camera_test:
            raise ValueError("Dừng test camera trước khi bắt đầu nhận diện theo lượt.")
        if self.session is None:
            raise ValueError("Chưa lấy nền trống từ camera.")
        self.hardware_mode = False
        self.session.start()
        return self.snapshot("started")

    def set_camera_test(self, enabled):
        if type(enabled) is not bool:
            raise ValueError("Trạng thái test camera không hợp lệ.")
        if enabled:
            if self.session is None or self.session.state == "fault":
                raise ValueError("Kết nối camera và lấy nền trống trước khi test.")
            if self.session.state == "running" or self.cycle.state != "STOPPED":
                raise ValueError("Dừng vận hành trước khi test camera.")
            self.hardware_mode = False
        self.camera_test = enabled
        return self.snapshot("camera_test")

    def request_start(self):
        if self.camera_test:
            raise ValueError("Dừng test camera trước khi Start hệ thống.")
        if self.session is None or self.session.state == "fault":
            raise ValueError("Chưa lấy nền hợp lệ từ camera.")
        self.cycle.request_start()
        self.hardware_mode = True
        self.session.start()
        return self.snapshot("starting")

    def hardware(self, event):
        if event["kind"] == "disconnected":
            self.sensor_cache.clear()
        elif event["kind"] in ("sensor", "snapshot"):
            if self.sensor_cache and next(iter(self.sensor_cache.values()))["session"] != event["session"]:
                self.sensor_cache.clear()
            self.sensor_cache[event["sensor"]] = dict(event)
        accepted_ack = None
        if self.cycle:
            pending = dict(self.cycle.pending) if self.cycle.pending else None
            self.cycle.hardware(event)
            if event["kind"] == "ack" and pending and self.cycle.pending is None:
                accepted_ack = pending
            if self.hardware_mode and self.cycle.state in ("FAULT", "STOPPED", "STOPPING"):
                self.session.stop()
        snapshot = self.snapshot("hardware")
        snapshot["hardware_ack"] = accepted_ack
        return snapshot

    def stop(self):
        if self.camera_test:
            return self.set_camera_test(False)
        if self.cycle and (self.hardware_mode or self.cycle.state != "STOPPED"):
            self.cycle.stop()
        if self.session is not None:
            self.session.stop()
        return self.snapshot("stopped")

    def fail(self, reason):
        if self.cycle and not self.camera_test:
            self.cycle.fail(reason)
        self.camera_test = False
        if self.session and self.session.state == "running":
            self.session.stop()
        event = self.snapshot("command_error")
        event["message"] = reason
        return event

    def process(self, frame, index, media_ms):
        if self.session is None or self.session.state == "fault":
            return None, None
        self.session.detector.single_object = self.session.state == "running"
        eligible = not self.hardware_mode or (self.cycle.state == "RUNNING" and self.cycle.stage == "WAIT_COLOR")
        previous = (self.cycle.state, self.cycle.stage, self.cycle.ready)
        detection, event_id = self.session.process(frame, index, media_ms,
                record=eligible, product_id=self.cycle.product_id if self.hardware_mode else None)
        self.cycle.observe(detection)
        if event_id is not None:
            row = self.journal.event(event_id)
            if self.hardware_mode:
                self.cycle.color(row)
                if self.cycle.state == "FAULT":
                    self.session.stop()
            return detection, self.snapshot("detection", row)
        current = (self.cycle.state, self.cycle.stage, self.cycle.ready)
        if self.cycle.state == "FAULT" and self.session.state == "running":
            self.session.stop()
        return detection, self.snapshot("cycle") if current != previous else None

    def reset_counts(self):
        if self.journal is not None:
            self.journal.reset_counts()
        return self.snapshot("reset")

    def export_csv(self, path):
        if self.journal is None:
            raise ValueError("Chưa có nhật ký để xuất.")
        self.journal.export_csv(path)
        return self.snapshot("exported")

    def close(self, reason="Đóng hoặc ngắt camera trước khi lượt nhận dạng kết thúc."):
        try:
            if self.cycle is not None and self.cycle.product_id is not None:
                pending = self.cycle.pending
                self.journal.record("unconfirmed", product_id=self.cycle.product_id,
                                    command_id=pending["command_id"] if pending else None, reason=reason)
            if self.session is not None:
                self.session.stop()
        finally:
            journal, self.journal, self.session = self.journal, None, None
            self.cycle = None
            self.hardware_mode = False
            self.camera_test = False
            if journal is not None:
                journal.close()
