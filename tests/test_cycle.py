"""Điều phối thật với detector/SQLite cho mô hình 2 trạm độc lập (Camera -> D7 Đỏ -> D8 Xanh -> Vàng đi thẳng)."""
import tempfile
import sqlite3
from contextlib import closing
from pathlib import Path
import unittest
import numpy as np
from vaa.config import validate_config
from vaa.live import LiveRecognition

SESSION = "0123456789abcdef"

def frame(color=None):
    image = np.full((120, 160, 3), 40, np.uint8)
    if color is not None:
        image[30:70, 50:90] = color
    return image


class CycleTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.runtime = LiveRecognition(
            validate_config({"x": 0, "y": 0, "width": 100, "height": 100, "area": 100, "frames": 2, "exit_frames": 2, "sort_mode": "signals"}),
            Path(self.tmp.name) / "live.sqlite3",
        )
        self.index, self.sequence, self.command_id = 0, 0, 0
        self.runtime.calibrate(frame())
        self.sensor(1, False, "snapshot")
        self.sensor(2, False, "snapshot")
        self.feed(frame(), 2)

    def tearDown(self):
        self.runtime.close()
        self.tmp.cleanup()

    def sensor(self, sensor, active, kind="sensor"):
        self.sequence += 1
        return self.runtime.hardware({"kind": kind, "sensor": sensor, "active": active, "sequence": self.sequence, "session": SESSION})

    def station(self, kind, command_id, point):
        return self.runtime.hardware({"kind": kind, "command_id": command_id, "point": point, "session": SESSION})

    def feed(self, image, count=1):
        events = []
        for _ in range(count):
            _, event = self.runtime.process(image, self.index, self.index * 50)
            self.index += 1
            if event:
                events.append(event)
        return events

    def ack(self, command):
        self.command_id += 1
        event = {"action": command["action"], "token": command["token"], "command_id": self.command_id, "session": SESSION}
        self.runtime.hardware({**event, "kind": "sent"})
        return self.runtime.hardware({**event, "kind": "ack"})

    def start(self):
        event = self.runtime.request_start()
        self.assertFalse(event["running"])
        self.assertEqual(event["cycle"]["state"], "STARTING")
        ack = self.ack(event["commands"][0])
        self.assertTrue(ack["running"])
        self.feed(frame(), 2)

    def test_camera_queues_without_counting_until_sensor_triggers(self):
        self.start()
        product_ids = []
        for _ in range(2):
            events = self.feed(frame((255, 0, 0)), 4)
            queued = [event for event in events if event["commands"]]
            self.assertEqual(len(queued), 1)
            event = queued[0]
            self.assertEqual(event["kind"], "cycle")
            self.assertEqual(event["commands"][0]["action"], "BLUE")
            product_ids.append(event["commands"][0]["product_id"])
            self.assertEqual(self.runtime.cycle.stage, "COMMAND_PENDING")
            self.ack(event["commands"][0])
            self.assertEqual(self.runtime.cycle.stage, "IDLE")
            self.feed(frame(), 3)
        self.assertNotEqual(*product_ids)
        # Qua camera chỉ hiển thị màu và xếp hàng đợi, chưa tăng bộ đếm
        self.assertEqual(self.runtime.journal.counts()["Xanh dương"], 0)
        self.assertEqual(self.runtime.journal.pulse_count(), 0)

        # Vật 1 đi qua D7 (chưa đếm) -> tới D8 mới tăng bộ đếm lên 1
        d7 = self.sensor(1, True)
        self.assertEqual(d7["kind"], "hardware")
        self.assertEqual(self.runtime.journal.counts()["Xanh dương"], 0)
        self.sensor(1, False)
        d8 = self.sensor(2, True)
        self.assertEqual(d8["kind"], "hardware")
        self.assertEqual(self.runtime.journal.counts()["Xanh dương"], 0)
        d8 = self.station("arrived", 2, "D8")
        self.assertEqual(d8["kind"], "detection")
        self.assertEqual(d8["row"]["label"], "Xanh dương")
        self.assertEqual(d8["row"]["product_id"], product_ids[0])
        camera_row = next(row for row in self.runtime.journal.rows()
                          if row["kind"] == "queued" and row["product_id"] == product_ids[0])
        self.assertEqual(d8["row"]["frame_index"], camera_row["frame_index"])
        self.assertEqual(d8["row"]["media_ms"], camera_row["media_ms"])
        self.assertEqual(self.runtime.journal.counts()["Xanh dương"], 1)
        self.station("arrived", 2, "D8")
        self.assertEqual(self.runtime.journal.counts()["Xanh dương"], 1)
        self.assertEqual(self.runtime.journal.pulse_count(), 0)
        pulse = self.station("pulsed", 2, "D3")
        self.assertEqual(pulse["hardware_ack"]["product_id"], product_ids[0])
        self.station("pulsed", 2, "D3")
        self.assertEqual(self.runtime.journal.pulse_count(), 1)
        self.sensor(2, False)

        # Vật 2 qua D7 -> tới D8 mới tăng bộ đếm lên 2
        self.sensor(1, True)
        self.sensor(1, False)
        self.sensor(2, True)
        d8_2 = self.station("arrived", 3, "D8")
        self.assertEqual(d8_2["kind"], "detection")
        self.assertEqual(d8_2["row"]["product_id"], product_ids[1])
        self.assertEqual(self.runtime.journal.counts()["Xanh dương"], 2)

    def test_start_uses_calibrated_background_with_connected_arduino(self):
        belt = frame()
        belt[:] = (95, 98, 15)
        self.runtime.calibrate(belt)
        self.assertEqual(self.runtime.session.detector.detect(belt, direct_color=True).label, "Xanh dương")
        self.feed(belt, 3)
        self.assertTrue(self.runtime.cycle.ready)

        occupied = belt.copy()
        occupied[30:70, 50:90] = (0, 0, 255)
        self.feed(occupied)
        self.assertFalse(self.runtime.cycle.ready)
        self.feed(belt, 1)
        self.assertFalse(self.runtime.cycle.ready)
        self.feed(belt, 1)
        self.assertTrue(self.runtime.cycle.ready)

    def test_signals_mode_stops_on_stable_color_change_without_clear_roi(self):
        self.start()
        first = next(e["commands"][0] for e in self.feed(frame((0, 0, 255)), 3) if e["commands"])
        self.ack(first)
        self.feed(frame((255, 0, 0)))
        self.feed(frame((0, 0, 255)))
        self.assertEqual(self.runtime.cycle.state, "RUNNING")
        events = self.feed(frame((255, 0, 0)), 2)
        fault = events[-1]
        self.assertEqual(fault["cycle"]["state"], "FAULT")
        self.assertIn("ROI_UNSEPARATED", fault["message"])
        self.assertEqual([cmd["action"] for cmd in fault["commands"]], ["STOP"])
        self.assertEqual([row["label"] for row in self.runtime.journal.rows() if row["kind"] == "queued"], ["Đỏ"])

    def test_back_to_back_red_blue_yellow_count_at_their_own_sensors(self):
        self.start()
        # 3 vật đi qua camera liên tiếp: Đỏ, Xanh dương, Vàng
        for bgr, action in [((0, 0, 255), "RED"), ((255, 0, 0), "BLUE"), ((0, 255, 255), "YELLOW")]:
            queued = [e for e in self.feed(frame(bgr), 3) if e["commands"]]
            self.assertEqual(len(queued), 1)
            self.assertEqual(queued[0]["commands"][0]["action"], action)
            self.ack(queued[0]["commands"][0])
            self.feed(frame(), 3)
        # Chưa vật nào tới cảm biến => cả 3 bộ đếm đều là 0
        counts = self.runtime.journal.counts()
        self.assertEqual((counts["Đỏ"], counts["Xanh dương"], counts["Vàng"]), (0, 0, 0))

        # Đỏ tới D7 => đếm Đỏ ngay tại D7
        self.sensor(1, True)
        self.sensor(1, False)
        ev = self.station("arrived", 2, "D7")
        self.assertEqual(ev["kind"], "detection")
        self.assertEqual(ev["row"]["label"], "Đỏ")
        self.station("pulsed", 2, "D2")
        passed = self.station("passed", 2, "D8")
        self.assertEqual(passed["kind"], "hardware")
        self.assertIsNone(passed["hardware_ack"])
        self.assertEqual(self.runtime.journal.rows()[-1]["kind"], "pass_through")
        self.assertEqual(self.runtime.journal.rows()[-1]["product_id"], ev["row"]["product_id"])
        self.station("passed", 2, "D8")
        self.assertEqual(sum(row["kind"] == "pass_through" for row in self.runtime.journal.rows()), 1)
        counts = self.runtime.journal.counts()
        self.assertEqual((counts["Đỏ"], counts["Xanh dương"], counts["Vàng"]), (1, 0, 0))

        # Xanh dương qua D7 => chưa đếm; qua D8 => đếm Xanh dương
        ev = self.sensor(1, True)
        self.sensor(1, False)
        self.assertEqual(ev["kind"], "hardware")
        self.assertEqual(self.runtime.journal.counts()["Xanh dương"], 0)
        self.sensor(2, True)
        self.sensor(2, False)
        ev = self.station("arrived", 3, "D8")
        self.assertEqual(ev["kind"], "detection")
        self.assertEqual(ev["row"]["label"], "Xanh dương")
        counts = self.runtime.journal.counts()
        self.assertEqual((counts["Đỏ"], counts["Xanh dương"], counts["Vàng"]), (1, 1, 0))

        # Vàng qua D7 => chưa đếm; qua D8 => đếm Vàng đi thẳng
        ev = self.sensor(1, True)
        self.sensor(1, False)
        self.assertEqual(ev["kind"], "hardware")
        self.assertEqual(self.runtime.journal.counts()["Vàng"], 0)
        self.sensor(2, True)
        self.sensor(2, False)
        ev = self.station("arrived", 4, "D8")
        self.assertEqual(ev["kind"], "detection")
        self.assertEqual(ev["row"]["label"], "Vàng")
        counts = self.runtime.journal.counts()
        self.assertEqual((counts["Đỏ"], counts["Xanh dương"], counts["Vàng"]), (1, 1, 1))

    def test_short_ambiguity_never_sends_color_or_stop(self):
        self.start()
        ambiguous = frame((0, 0, 255))
        ambiguous[80:110, 110:140] = (255, 0, 0)
        self.assertFalse(self.feed(ambiguous, 3))
        self.assertEqual(self.runtime.cycle.stage, "IDLE")
        queued = self.feed(frame((0, 0, 255)), 2)[0]
        self.assertEqual(queued["commands"][0]["action"], "RED")

    def test_sustained_ambiguity_keeps_running_without_recording_color(self):
        self.start()
        ambiguous = frame((0, 0, 255))
        ambiguous[80:110, 110:140] = (255, 0, 0)
        events = self.feed(ambiguous, 10)
        self.assertEqual(self.runtime.cycle.state, "RUNNING")
        self.assertEqual(self.runtime.cycle.stage, "IDLE")
        self.assertIn("Nhiều vùng", self.runtime.cycle.message)
        self.assertEqual(sum(self.runtime.journal.counts().values()), 0)
        self.assertEqual([cmd["action"] for event in events for cmd in event["commands"]], [])

    def test_dispatched_stop_uses_the_same_ack_without_a_second_command(self):
        self.start()
        event = self.runtime.stop("live-stop")
        self.assertEqual(event["commands"], [])
        self.assertEqual(event["cycle"]["state"], "STOPPING")
        ack = self.ack({"action": "STOP", "token": "live-stop"})
        self.assertEqual(ack["cycle"]["state"], "STOPPED")

    def test_initial_active_snapshot_blocks_start_until_clear(self):
        self.sensor(1, True, "snapshot")
        self.assertIsNone(self.runtime.cycle.product_id)
        with self.assertRaises(ValueError):
            self.runtime.request_start()
        self.sensor(1, False)
        self.assertTrue(self.runtime.cycle.ready)

    def test_stop_clears_sensor_queues_and_ignores_late_color_ack(self):
        self.start()
        queued = self.feed(frame((0, 0, 255)), 2)[0]
        old_command = queued["commands"][0]
        stop = self.runtime.stop()["commands"][0]
        self.ack(old_command)
        self.assertEqual(self.runtime.cycle.state, "STOPPING")
        self.assertEqual(self.runtime.journal.pulse_count(), 0)
        self.ack(stop)
        self.assertEqual(self.runtime.cycle.state, "STOPPED")
        self.assertFalse(self.runtime.cycle.ready)
        self.assertEqual(self.runtime.cycle.inflight, {})

    def test_waits_for_a_valid_color_after_an_unclear_region(self):
        self.start()
        events = self.feed(frame((0, 255, 0)), 4)
        self.assertFalse([event for event in events if event["commands"]])
        self.assertEqual(self.runtime.cycle.stage, "IDLE")
        event = self.feed(frame((0, 0, 255)), 2)[0]
        self.assertEqual([command["action"] for command in event["commands"]], ["RED"])
        self.assertEqual(self.runtime.journal.counts()["Đỏ"], 0)

    def test_disconnect_requires_new_snapshot_and_stops(self):
        self.start()
        event = self.runtime.hardware({"kind": "disconnected", "message": "USB rút"})
        self.assertFalse(event["running"])
        self.assertEqual(event["cycle"]["sensors"], {1: None, 2: None})
        self.assertFalse(event["cycle"]["ready"])

    def test_wrong_session_id_or_action_ack_does_not_unlock(self):
        self.start()
        event = self.feed(frame((0, 0, 255)), 2)[0]
        command = event["commands"][0]
        packet = {"kind": "sent", "action": command["action"], "token": command["token"], "command_id": 100, "session": SESSION}
        self.runtime.hardware(packet)
        for changes in ({"session": "f" * 16}, {"command_id": 101}, {"action": "BLUE"}, {"token": "old"}):
            self.runtime.hardware({**packet, "kind": "ack", **changes})
            self.assertEqual(self.runtime.cycle.stage, "COMMAND_PENDING")
        self.runtime.hardware({**packet, "kind": "ack"})
        self.assertEqual(self.runtime.cycle.stage, "IDLE")

    def test_rejected_start_can_be_recovered_with_stop_ack(self):
        self.runtime.cycle.empty_frames = 0
        with self.assertRaises(ValueError):
            self.runtime.request_start()
        self.runtime.fail("Không đủ điều kiện Start")
        self.assertEqual(self.runtime.cycle.state, "FAULT")
        stop = self.runtime.stop()["commands"][0]
        self.ack(stop)
        self.feed(frame(), 2)
        self.assertTrue(self.runtime.cycle.ready)

    def test_recalibration_cannot_clear_fault_without_stop(self):
        self.start()
        self.runtime.fail("Lỗi kiểm thử.")
        with self.assertRaises(ValueError):
            self.runtime.calibrate(frame())

    def saved_events(self, product_id):
        with closing(sqlite3.connect(Path(self.tmp.name) / "live.sqlite3")) as connection, connection:
            connection.row_factory = sqlite3.Row
            return [dict(row) for row in connection.execute("SELECT * FROM events WHERE product_id=? ORDER BY id", (product_id,))]

    def test_close_while_waiting_color_ack_records_command_id(self):
        self.start()
        queued = self.feed(frame((0, 0, 255)), 2)[0]
        command = queued["commands"][0]
        self.runtime.hardware({"kind": "sent", "session": SESSION, "token": command["token"], "action": "RED", "command_id": 23})
        product_id = self.runtime.cycle.product_id
        self.runtime.close()
        events = self.saved_events(product_id)
        self.assertEqual(events[-1]["kind"], "unconfirmed")
        self.assertEqual(events[-1]["command_id"], 23)
        self.assertFalse(any(row["kind"] == "pulse_ack" for row in events))

    def test_arduino_skipped_event_keeps_running(self):
        self.start()
        queued = self.feed(frame((255, 0, 0)), 2)[0]
        cmd = queued["commands"][0]
        self.command_id += 1
        base = {"action": cmd["action"], "token": cmd["token"], "command_id": self.command_id, "session": SESSION}
        self.runtime.hardware({**base, "kind": "sent"})
        res = self.runtime.hardware({**base, "kind": "skipped", "reason": "PRODUCT_TIMEOUT"})
        self.assertEqual(res["cycle"]["state"], "RUNNING")
        self.assertEqual(res["cycle"]["stage"], "IDLE")
        self.assertEqual(res["commands"], [])
