"""Điều phối thật với detector/SQLite; dữ liệu ảnh chỉ là fixture kiểm thử."""
import tempfile
import sqlite3
from contextlib import closing
import json
from pathlib import Path
import unittest
import numpy as np
from vaa.config import validate_config
from vaa.live import LiveRecognition

SESSION = "0123456789abcdef"

def frame(color=None):
    image = np.full((120,160,3),40,np.uint8)
    if color is not None:
        image[30:70,50:90] = color
    return image


class CycleTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.runtime = LiveRecognition(validate_config({"x":0,"y":0,"width":100,"height":100,"area":100,"frames":2,"exit_frames":2}),Path(self.tmp.name)/"live.sqlite3")
        self.index, self.sequence, self.command_id = 0, 0, 0
        self.runtime.calibrate(frame())
        self.sensor(1,False,"snapshot")
        self.sensor(2,False,"snapshot")
        self.feed(frame(),2)

    def tearDown(self):
        self.runtime.close()
        self.tmp.cleanup()

    def sensor(self, sensor, active, kind="sensor"):
        self.sequence += 1
        return self.runtime.hardware({"kind":kind,"sensor":sensor,"active":active,"sequence":self.sequence,"session":SESSION})

    def feed(self, image, count=1):
        events = []
        for _ in range(count):
            _, event = self.runtime.process(image,self.index,self.index*50)
            self.index += 1
            if event:
                events.append(event)
        return events

    def ack(self, command):
        self.command_id += 1
        event = {"action":command["action"],"token":command["token"],"command_id":self.command_id,"session":SESSION}
        self.runtime.hardware({**event,"kind":"sent"})
        return self.runtime.hardware({**event,"kind":"ack"})

    def start(self):
        event = self.runtime.request_start()
        self.assertFalse(event["running"])
        self.assertEqual(event["cycle"]["state"],"STARTING")
        ack = self.ack(event["commands"][0])
        self.assertTrue(ack["running"])
        self.feed(frame(),2)

    def test_two_same_colors_require_ack_and_clear_and_have_distinct_ids(self):
        self.start()
        product_ids = []
        for _ in range(2):
            self.sensor(1,True)
            events = self.feed(frame((255,0,0)),8)
            detections = [event for event in events if event["kind"]=="detection"]
            self.assertEqual(len(detections),1)
            event = detections[0]
            product_ids.append(event["row"]["product_id"])
            self.assertEqual(event["commands"][0]["action"],"BLUE")
            self.assertEqual(self.runtime.cycle.stage,"COMMAND_PENDING")
            self.sensor(1,False)
            self.feed(frame(),3)
            self.assertEqual(self.runtime.cycle.stage,"COMMAND_PENDING")
            self.ack(event["commands"][0])
            self.assertEqual(self.runtime.cycle.stage,"IDLE")
        self.assertNotEqual(*product_ids)
        self.assertEqual(self.runtime.journal.counts()["Xanh dương"],2)
        self.assertEqual(self.runtime.journal.pulse_count(),2)
        self.assertFalse(any(row["kind"]=="completion" for row in self.runtime.journal.rows()))

    def test_no_sensor_no_count_or_color_command(self):
        self.start()
        self.assertFalse([event for event in self.feed(frame((0,0,255)),8) if event["kind"]=="detection"])
        self.assertEqual(sum(self.runtime.journal.counts().values()),0)

    def test_initial_active_snapshot_is_not_an_entry(self):
        self.sensor(1,True,"snapshot")
        self.assertIsNone(self.runtime.cycle.product_id)
        with self.assertRaises(ValueError):
            self.runtime.request_start()
        self.sensor(1,False)
        self.assertTrue(self.runtime.cycle.ready)

    def test_second_entry_before_ack_faults_without_overwriting(self):
        self.start()
        self.sensor(1,True)
        first_id = self.runtime.cycle.product_id
        self.sensor(1,False)
        event = self.sensor(1,True)
        self.assertEqual(event["cycle"]["state"],"FAULT")
        self.assertFalse(event["running"])
        self.assertEqual([command["action"] for command in event["commands"]],["STOP"])
        self.assertTrue(any(row["kind"]=="unconfirmed" and row["product_id"]==first_id for row in self.runtime.journal.rows()))

    def test_stop_ignores_late_color_ack_and_requires_explicit_recovery(self):
        self.start()
        self.sensor(1,True)
        detection = self.feed(frame((0,0,255)),2)[0]
        old_command = detection["commands"][0]
        stop = self.runtime.stop()["commands"][0]
        self.ack(old_command)
        self.assertEqual(self.runtime.cycle.state,"STOPPING")
        self.assertEqual(self.runtime.journal.pulse_count(),0)
        self.ack(stop)
        self.assertEqual(self.runtime.cycle.state,"STOPPED")
        self.assertFalse(self.runtime.cycle.ready)

    def test_unknown_stops_without_color_pulse(self):
        self.start()
        self.sensor(1,True)
        event = self.feed(frame((0,255,0)),2)[0]
        self.assertEqual(event["row"]["label"],"Không rõ")
        self.assertEqual(event["cycle"]["state"],"FAULT")
        self.assertEqual([command["action"] for command in event["commands"]],["STOP"])

    def test_duplicate_sequence_and_unassigned_sensor_two_do_not_open_product(self):
        self.start()
        self.sensor(2,True)
        self.assertIsNone(self.runtime.cycle.product_id)
        self.sensor(1,True)
        product_id = self.runtime.cycle.product_id
        self.runtime.hardware({"kind":"sensor","sensor":1,"active":True,"sequence":self.sequence,"session":SESSION})
        self.assertEqual(self.runtime.cycle.product_id,product_id)
        self.assertEqual(self.runtime.cycle.state,"RUNNING")

    def test_disconnect_requires_new_snapshot_and_stops(self):
        self.start()
        self.sensor(1,True)
        event = self.runtime.hardware({"kind":"disconnected","message":"USB rút"})
        self.assertFalse(event["running"])
        self.assertEqual(event["cycle"]["sensors"],{1:None,2:None})
        self.assertFalse(event["cycle"]["ready"])

    def test_timeout_does_not_invent_detection_or_completion(self):
        self.start()
        self.sequence += 1
        self.runtime.cycle.hardware({"kind":"sensor","sensor":1,"active":True,"sequence":self.sequence,"session":SESSION},now=0)
        self.runtime.cycle.observe(self.runtime.session.detector.detect(frame()),now=10.01)
        self.assertEqual(self.runtime.cycle.state,"FAULT")
        self.assertEqual(sum(self.runtime.journal.counts().values()),0)

    def test_wrong_session_id_or_action_ack_does_not_unlock(self):
        self.start()
        self.sensor(1,True)
        event = self.feed(frame((0,0,255)),2)[0]
        command = event["commands"][0]
        packet={"kind":"sent","action":command["action"],"token":command["token"],"command_id":100,"session":SESSION}
        self.runtime.hardware(packet)
        for changes in ({"session":"f"*16},{"command_id":101},{"action":"BLUE"},{"token":"old"}):
            self.runtime.hardware({**packet,"kind":"ack",**changes})
            self.assertEqual(self.runtime.cycle.stage,"COMMAND_PENDING")
        self.runtime.hardware({**packet,"kind":"ack"})
        self.assertEqual(self.runtime.cycle.stage,"WAIT_CLEAR")

    def test_rejected_start_can_be_recovered_with_stop_ack(self):
        self.runtime.cycle.empty_frames=0
        with self.assertRaises(ValueError):
            self.runtime.request_start()
        self.runtime.fail("Không đủ điều kiện Start")
        self.assertEqual(self.runtime.cycle.state,"FAULT")
        stop=self.runtime.stop()["commands"][0]
        self.ack(stop)
        self.feed(frame(),2)
        self.assertTrue(self.runtime.cycle.ready)

    def test_recalibration_cannot_clear_fault_without_stop(self):
        self.start()
        self.sensor(1,True)
        self.feed(frame((0,255,0)),2)
        with self.assertRaises(ValueError):
            self.runtime.calibrate(frame())

    def saved_events(self, product_id):
        with closing(sqlite3.connect(Path(self.tmp.name)/"live.sqlite3")) as connection, connection:
            connection.row_factory=sqlite3.Row
            return [dict(row) for row in connection.execute("SELECT * FROM events WHERE product_id=? ORDER BY id",(product_id,))]

    def test_close_records_unconfirmed_once_and_does_not_request_stop(self):
        self.start()
        self.sensor(1,True)
        product_id=self.runtime.cycle.product_id
        self.runtime.close("Ngắt camera giữa lượt kiểm thử.")
        self.runtime.close()
        events=self.saved_events(product_id)
        self.assertEqual([row["kind"] for row in events],["product_opened","unconfirmed"])
        self.assertEqual(events[-1]["reason"],"Ngắt camera giữa lượt kiểm thử.")
        with closing(sqlite3.connect(Path(self.tmp.name)/"live.sqlite3")) as connection, connection:
            actions=[json.loads(row[0])["action"] for row in connection.execute("SELECT reason FROM events WHERE kind='command_requested'")]
        self.assertEqual(actions,["START"])

    def test_close_while_waiting_color_ack_records_command_id(self):
        self.start()
        self.sensor(1,True)
        detection=self.feed(frame((0,0,255)),2)[0]
        command=detection["commands"][0]
        self.runtime.hardware({"kind":"sent","session":SESSION,"token":command["token"],"action":"RED","command_id":23})
        product_id=self.runtime.cycle.product_id
        self.runtime.close()
        events=self.saved_events(product_id)
        self.assertEqual(events[-1]["kind"],"unconfirmed")
        self.assertEqual(events[-1]["command_id"],23)
        self.assertFalse(any(row["kind"]=="pulse_ack" for row in events))

    def test_close_after_ack_keeps_pulse_and_marks_unfinished_clear(self):
        self.start()
        self.sensor(1,True)
        detection=self.feed(frame((255,0,0)),2)[0]
        self.ack(detection["commands"][0])
        product_id=self.runtime.cycle.product_id
        self.runtime.close()
        events=self.saved_events(product_id)
        self.assertEqual(sum(row["kind"]=="pulse_ack" for row in events),1)
        self.assertEqual(events[-1]["kind"],"unconfirmed")

    def test_close_after_explicit_stop_does_not_duplicate_unconfirmed(self):
        self.start()
        self.sensor(1,True)
        product_id=self.runtime.cycle.product_id
        self.runtime.stop()
        self.runtime.close()
        self.assertEqual(sum(row["kind"]=="unconfirmed" for row in self.saved_events(product_id)),1)
