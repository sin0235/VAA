"""Nhận dạng từng lượt và điều phối lệnh; I/O thuộc worker, không thuộc UI."""
import math
import json
import time
from uuid import uuid4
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

    def process(self, frame, frame_index, media_ms, *, record=True, product_id=None):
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
            if self.state != "running" or passage is None or not record:
                return result, None
            event_id = self.journal.record("detection", frame_index=frame_index, media_ms=media_ms, detection=passage, product_id=product_id)
            return result, event_id
        except Exception as error:
            self.state = "fault"
            self.tracker.block_until_clear()
            self.journal.record("error", reason=str(error))
            raise


class ProductCycle:
    """Một lượt nhận dạng/phát xung; không suy ra vị trí gạt hoặc hoàn tất cơ khí."""
    COLORS = {"Đỏ":"RED", "Xanh dương":"BLUE", "Vàng":"YELLOW"}

    def __init__(self, journal, exit_frames):
        self.journal, self.exit_frames = journal, exit_frames
        self.state, self.stage = "STOPPED", "IDLE"
        self.sensors = {1:None, 2:None}
        self.sensor_session = None
        self.sequence = 0
        self.empty_frames = 0
        self.product_id = None
        self.pending = None
        self.deadline = None
        self.outbox = []
        self.message = "Lấy nền, chờ cảm biến trống rồi Start."

    @property
    def ready(self):
        return (self.state == "STOPPED" and self.sensor_session is not None
                and all(value is not None for value in self.sensors.values())
                and self.sensors[1] is False and self.empty_frames >= self.exit_frames)

    def command(self, action, product_id=None):
        token = uuid4().hex
        self.pending = {"action":action, "token":token, "product_id":product_id, "command_id":None}
        self.journal.record("command_requested", product_id=product_id, reason=json.dumps({"action":action,"token":token}))
        self.outbox.append(dict(self.pending))

    def request_start(self):
        if not self.ready:
            raise ValueError("Chưa sẵn sàng: cần nền hợp lệ, ROI trống và trạng thái hai cảm biến của phiên hiện tại.")
        self.state, self.stage = "STARTING", "IDLE"
        self.message = "Đang chờ ACK START; PLC chưa có phản hồi RUN."
        self.command("START")

    def stop(self, reason="Người vận hành nhấn Stop.", fault=False):
        self.outbox.clear()
        if self.product_id:
            self.journal.record("unconfirmed", product_id=self.product_id, reason=reason)
        self.product_id = None
        self.stage, self.deadline = "IDLE", None
        self.state = "FAULT" if fault else "STOPPING"
        self.message = reason
        self.journal.record("fault" if fault else "operator_stop", reason=reason)
        self.command("STOP")

    def fail(self, reason):
        if self.state != "FAULT":
            self.stop(reason, fault=True)

    def hardware(self, event, now=None):
        now = time.monotonic() if now is None else now
        kind = event.get("kind")
        if kind == "disconnected":
            self.sensors = {1:None, 2:None}
            self.sensor_session = None
            self.sequence = 0
            if self.state in ("RUNNING", "STARTING", "STOPPING"):
                self.fail(event.get("message", "Mất Arduino."))
            return
        if kind in ("sensor", "snapshot"):
            sensor, active, sequence = event.get("sensor"), event.get("active"), event.get("sequence")
            session = event.get("session")
            if type(sensor) is not int or sensor not in self.sensors or type(active) is not bool or type(sequence) is not int or sequence < 1 or not isinstance(session,str):
                raise ValueError("Sự kiện cảm biến không hợp lệ.")
            if self.sensor_session != session:
                if kind != "snapshot":
                    return
                if self.state in ("STARTING", "RUNNING"):
                    self.fail("Phiên Arduino đổi khi đang chạy; kiểm tra vật rồi Stop để khôi phục.")
                self.sensor_session, self.sequence = session, 0
                self.sensors = {1:None, 2:None}
            if sequence <= self.sequence:
                return
            self.sequence = sequence
            previous = self.sensors[sensor]
            self.sensors[sensor] = active
            if previous != active:
                self.journal.record(kind, product_id=self.product_id, reason=f"sensor={sensor}; active={int(active)}; sequence={sequence}; session={session}")
            if sensor == 1 and active and previous is not True and self.state in ("STARTING", "RUNNING"):
                if kind == "snapshot" or self.state == "STARTING" or self.stage != "IDLE":
                    self.fail("Vật đến khi chưa sẵn sàng hoặc thiếu cạnh cảm biến; hãy Stop và kiểm tra vùng.")
                    return
                self.product_id = uuid4().hex
                self.stage, self.deadline = "WAIT_COLOR", now + 10
                self.journal.record("product_opened", product_id=self.product_id, reason=f"sensor_sequence={sequence}")
                self.message = "Đang chờ màu ổn định."
            self.finish_if_clear()
            return
        if kind not in ("sent", "ack") or not self.pending:
            return
        if event.get("token") != self.pending["token"] or event.get("action") != self.pending["action"]:
            return
        command_id = event.get("command_id")
        if type(command_id) is not int or not 1 <= command_id <= 2147483647:
            raise ValueError("ID phản hồi Arduino không hợp lệ.")
        if event.get("session") != self.sensor_session:
            return
        if kind == "sent":
            self.pending["command_id"] = command_id
            self.journal.record("command_sent", product_id=self.pending["product_id"], command_id=command_id, reason=json.dumps({"action":self.pending["action"],"token":event["token"],"session":event["session"]}))
            return
        if self.pending["command_id"] != command_id:
            return
        action, product_id = self.pending["action"], self.pending["product_id"]
        self.pending = None
        self.journal.record("pulse_ack", product_id=product_id, command_id=command_id, reason=json.dumps({"action":action,"token":event["token"],"session":event["session"]}))
        if action == "START" and self.state == "STARTING":
            self.state = "RUNNING"
            self.message = "Chờ vật · PLC chưa có phản hồi RUN."
        elif action == "STOP":
            if self.state != "FAULT":
                self.state = "STOPPED"
            self.empty_frames = 0
        elif self.state == "RUNNING" and product_id == self.product_id:
            self.stage, self.deadline = "WAIT_CLEAR", now + 10
            self.message = "Đã phát xung · chờ ROI và cảm biến đầu trống."
            self.finish_if_clear()

    def color(self, row):
        if self.state != "RUNNING" or self.stage != "WAIT_COLOR" or row["product_id"] != self.product_id:
            return
        action = self.COLORS.get(row["label"])
        if action is None:
            self.fail("Không xác định màu; không phát relay màu, đã yêu cầu STOP.")
            return
        self.stage, self.deadline = "COMMAND_PENDING", None
        self.message = "Đang chờ ACK xung màu."
        self.command(action, self.product_id)

    def observe(self, detection, now=None):
        now = time.monotonic() if now is None else now
        self.empty_frames = self.empty_frames + 1 if detection.label is None else 0
        if self.deadline is not None and now > self.deadline:
            self.fail("Quá 10 giây chờ màu hoặc chờ vùng trống; kiểm tra vật, ROI và cảm biến.")
        self.finish_if_clear()

    def finish_if_clear(self):
        if (self.state == "RUNNING" and self.stage == "WAIT_CLEAR" and self.sensors[1] is False
                and self.empty_frames >= self.exit_frames):
            self.journal.record("recognition_closed", product_id=self.product_id, reason="ACK và vùng trống; chưa xác nhận về khay.")
            self.product_id, self.deadline = None, None
            self.stage = "IDLE"
            self.message = "Chờ vật kế tiếp · xanh dương đi cuối băng tải."

    def take_commands(self):
        commands, self.outbox = self.outbox, []
        return commands
