"""Nhận dạng từng lượt và điều phối lệnh; I/O thuộc worker, không thuộc UI."""
import math
import json
import time
from uuid import uuid4
from vaa.config import validate_config
from vaa.vision.detector import ColorDetector, Detection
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

    def process(self, frame, frame_index, media_ms, *, record=True, product_id=None, report_multiple=False, direct_color=False, record_kind="detection"):
        if self.state == "fault":
            raise RuntimeError("Không xử lý tiếp một phiên đã lỗi.")
        try:
            if type(frame_index) is not int or frame_index <= self.last_frame:
                raise ValueError("Frame index phải tăng nghiêm ngặt.")
            if type(media_ms) not in (int, float) or not math.isfinite(media_ms) or media_ms < 0 or media_ms < self.last_media_ms:
                raise ValueError("Thời gian video phải hữu hạn, không âm và không lùi.")
            result = self.detector.detect(frame, report_multiple=report_multiple, direct_color=direct_color)
            passage = self.tracker.update(result, allow_unknown=not report_multiple, count_candidate=record)
            self.last_frame, self.last_media_ms = frame_index, media_ms
            if self.state != "running" or passage is None or not record:
                return result, None
            effective_product_id = product_id if product_id is not None else (uuid4().hex if report_multiple else None)
            event_id = self.journal.record(record_kind, frame_index=frame_index, media_ms=media_ms, detection=passage, product_id=effective_product_id)
            return result, event_id
        except Exception as error:
            self.state = "fault"
            self.tracker.block_until_clear()
            self.journal.record("error", reason=str(error))
            raise


class ProductCycle:
    """Một lượt nhận dạng/phát xung; không suy ra vị trí gạt hoặc hoàn tất cơ khí."""
    COLORS = {"Đỏ":"RED", "Xanh dương":"BLUE", "Vàng":"YELLOW"}

    def __init__(self, journal, exit_frames, sort_mode):
        self.journal, self.exit_frames = journal, exit_frames
        self.sort_mode = sort_mode
        self.state, self.stage = "STOPPED", "IDLE"
        self.sensors = {1:None, 2:None}
        self.sensor_session = None
        self.sequence = 0
        self.empty_frames = 0
        self.product_id = None
        self.pending = None
        self.deadline = None
        self.outbox = []
        self.inflight = {}
        self.counted_event_id = self.pulsed_product_id = None
        self.message = "Lấy nền, chờ cảm biến trống rồi Start."

    def _clear_queues(self):
        self.inflight.clear()

    @property
    def ready(self):
        return (self.state == "STOPPED" and self.sensor_session is not None
                and all(value is False for value in self.sensors.values())
                and self.empty_frames >= self.exit_frames)

    def command(self, action, product_id=None, *, dispatched_token=None, item=None):
        token = dispatched_token or uuid4().hex
        self.pending = {"action":action, "token":token, "product_id":product_id, "command_id":None, "item":item}
        self.journal.record("command_requested", product_id=product_id, reason=json.dumps({"action":action,"token":token}))
        if dispatched_token is None:
            self.outbox.append({"action":action, "token":token, "product_id":product_id, "command_id":None})

    def request_start(self):
        if not self.ready:
            raise ValueError("Chưa sẵn sàng: cần nền hợp lệ, ROI trống và trạng thái hai cảm biến của phiên hiện tại.")
        self._clear_queues()
        self.counted_event_id = None
        self.state, self.stage = "STARTING", "IDLE"
        self.message = "Đang chờ Arduino xác nhận lệnh START."
        self.command("START")

    def stop(self, reason="Người vận hành nhấn Stop.", fault=False, *, dispatched_token=None):
        self.outbox.clear()
        self._clear_queues()
        self.counted_event_id = None
        if self.product_id:
            self.journal.record("unconfirmed", product_id=self.product_id, reason=reason)
        self.product_id = None
        self.stage, self.deadline = "IDLE", None
        self.state = "FAULT" if fault else "STOPPING"
        self.message = reason
        self.journal.record("fault" if fault else "operator_stop", reason=reason)
        self.command("STOP", dispatched_token=dispatched_token)

    def fail(self, reason):
        if self.state != "FAULT":
            self.stop(reason, fault=True)

    def skip_product(self, reason):
        if self.product_id:
            self.journal.record("unconfirmed", product_id=self.product_id, reason=reason)
        self.product_id = None
        self.stage, self.deadline = "IDLE", None
        self.message = reason

    def _count_at_sensor(self, item, reason):
        detection = Detection(label=item["label"], score=item["score"], reason=reason, score_type=item["score_type"])
        self.counted_event_id = self.journal.record(
            "detection", detection=detection, product_id=item["product_id"], command_id=item["command_id"],
            frame_index=item["frame_index"], media_ms=item["media_ms"],
        )

    def hardware(self, event, now=None):
        now = time.monotonic() if now is None else now
        self.counted_event_id = self.pulsed_product_id = None
        kind = event.get("kind")
        if kind == "disconnected":
            self.sensors = {1:None, 2:None}
            self.sensor_session = None
            self.sequence = 0
            self._clear_queues()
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
                self._clear_queues()
            if sequence <= self.sequence:
                return
            self.sequence = sequence
            previous = self.sensors[sensor]
            self.sensors[sensor] = active
            if previous != active:
                self.journal.record(kind, product_id=self.product_id, reason=f"sensor={sensor}; active={int(active)}; sequence={sequence}; session={session}")
            self.finish_if_clear()
            return
        if kind in ("arrived", "pulsed", "passed"):
            if self.state != "RUNNING" or event.get("session") != self.sensor_session:
                return
            command_id = event["command_id"]
            item = self.inflight.get(command_id)
            if item is None:
                return
            station, pin = {"Đỏ": ("D7", "D2"), "Xanh dương": ("D8", "D3"), "Vàng": ("D8", "D4")}[item["label"]]
            red_passes = self.sort_mode == "signals" and item["label"] == "Đỏ"
            if kind == "passed":
                if not red_passes or not item["arrived"] or event["point"] != "D8":
                    self.fail("Arduino báo vật đi qua D8 sai lượt.")
                elif not item["passed"]:
                    item["passed"] = True
                    self.journal.record("pass_through", product_id=item["product_id"], command_id=command_id,
                                        reason="Vật đỏ đi qua D8 trong chế độ chỉ xuất tín hiệu.")
                    if item["pulsed"]:
                        del self.inflight[command_id]
                return
            if kind == "arrived":
                if event["point"] != station:
                    self.fail("Arduino báo vật đến sai trạm.")
                elif not item["arrived"]:
                    item["arrived"] = True
                    self._count_at_sensor(item, f"Vật tới {station}.")
                    self.message = f"Đã đếm {item['label']} tại {station}."
            elif event["point"] != pin or not item["arrived"]:
                self.fail("Arduino báo xung không khớp lượt vật.")
            elif not item["pulsed"]:
                item["pulsed"] = True
                self.pulsed_product_id = item["product_id"]
                self.journal.record("pulse_ack", product_id=self.pulsed_product_id, command_id=command_id,
                                    reason=f"Arduino hoàn tất xung {pin}.")
                if not red_passes or item["passed"]:
                    del self.inflight[command_id]
            return
        if kind not in ("sent", "ack", "skipped") or not self.pending:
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
        action, product_id, item = self.pending["action"], self.pending["product_id"], self.pending.get("item")
        self.pending = None
        if kind == "skipped":
            reason = event.get("reason", "SKIPPED")
            self.skip_product(f"Bỏ qua lượt {action} ({reason}); giữ băng chạy tiếp.")
            return
        kind_ack = "command_queued" if item is not None else "pulse_ack"
        self.journal.record(kind_ack, product_id=product_id, command_id=command_id,
                            reason=json.dumps({"action":action,"token":event["token"],"session":event["session"]}))
        if action == "START" and self.state == "STARTING":
            self._clear_queues()
            self.state = "RUNNING"
            self.stage = "IDLE"
            self.message = ("Đang chạy · Chỉ xuất tín hiệu. Cả ba màu đi qua D8." if self.sort_mode == "signals"
                            else "Đang chạy · D7 gạt đỏ, D8 gạt xanh, vàng đi thẳng.")
        elif action == "STOP":
            self._clear_queues()
            if self.state != "FAULT":
                self.state = "STOPPED"
                self.message = "Arduino đã phát xong xung STOP trên D6."
            self.empty_frames = 0
        elif self.state == "RUNNING" and product_id == self.product_id:
            if item is not None:
                self.inflight[command_id] = {**item, "command_id": command_id, "arrived": False, "pulsed": False, "passed": False}
            self.journal.record("recognition_closed", product_id=self.product_id,
                                reason="Arduino đã xếp vật vào hàng đợi 2 trạm; chờ cảm biến D7/D8 để đếm và đẩy.")
            self.product_id, self.deadline = None, None
            self.stage = "IDLE"
            station = "D7" if (item and item["label"] == "Đỏ") else "D8"
            label_text = item["label"] if item else action
            self.message = f"Đã xếp {label_text} vào hàng đợi · chờ tới cảm biến {station} để đếm."

    def color(self, row):
        if self.state != "RUNNING" or self.stage != "IDLE":
            return
        action = self.COLORS.get(row["label"])
        if action is None:
            self.message = "Không xác định màu; bỏ qua, băng chạy tiếp."
            return
        self.product_id = row["product_id"] or uuid4().hex
        self.stage, self.deadline = "COMMAND_PENDING", None
        station = "D7" if row["label"] == "Đỏ" else "D8"
        self.message = f"Camera chốt {row['label']} · gửi hàng đợi (đếm khi tới {station})."
        item = {key: row[key] for key in ("label", "score", "score_type", "frame_index", "media_ms")}
        item["product_id"] = self.product_id
        self.command(action, self.product_id, item=item)

    def observe(self, detection, now=None):
        now = time.monotonic() if now is None else now
        self.empty_frames = self.empty_frames + 1 if detection.label is None else 0
        if self.deadline is not None and now > self.deadline:
            if self.stage == "WAIT_CLEAR":
                self.journal.record("recognition_closed", product_id=self.product_id, reason="Hết thời gian chờ vùng trống; sẵn sàng vật kế tiếp.")
                self.product_id, self.deadline, self.stage = None, None, "IDLE"
                self.message = "Chờ vật kế tiếp · xanh dương đi cuối băng tải."
            else:
                self.skip_product("Quá 10 giây chưa chốt màu; bỏ qua lượt, băng chạy tiếp.")
        self.finish_if_clear()

    def finish_if_clear(self):
        if (self.state == "RUNNING" and self.stage == "WAIT_CLEAR" and all(value is False for value in self.sensors.values())
                and self.empty_frames >= self.exit_frames):
            self.journal.record("recognition_closed", product_id=self.product_id, reason="ACK và vùng trống; chưa xác nhận về khay.")
            self.product_id, self.deadline = None, None
            self.stage = "IDLE"
            self.message = "Chờ vật kế tiếp · xanh dương đi cuối băng tải."

    def take_commands(self):
        commands, self.outbox = self.outbox, []
        return commands
