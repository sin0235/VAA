"""Chạy pipeline thật trên dữ liệu ảnh/video, không thay detector hay database."""
from contextlib import closing
import sqlite3
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace
import unittest
import cv2
import numpy as np
from PySide6.QtCore import QCoreApplication
from vaa.config import validate_config
from vaa.devices.workers import CameraWorker
from vaa.journal import Journal
from vaa.live import LiveRecognition


def config():
    return validate_config({"x":0,"y":0,"width":100,"height":100,"area":100,"frames":2,"exit_frames":2})


def frame(color=None):
    image = np.full((120,160,3), 40, np.uint8)
    if color is not None:
        image[30:70,50:90] = color
    return image


class LiveTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "live.sqlite3"
        self.runtime = LiveRecognition(config(), self.path)
        self.index = 0

    def tearDown(self):
        if self.runtime.journal is not None:
            self.runtime.journal.close()
        self.tmp.cleanup()

    def feed(self, image, n=1):
        events = []
        for _ in range(n):
            _, event = self.runtime.process(image,self.index,self.index*50)
            self.index += 1
            if event:
                events.append(event)
        return events

    def test_start_without_background_has_no_results_or_database(self):
        with self.assertRaises(ValueError):
            self.runtime.start()
        self.assertEqual(self.runtime.process(frame(),0,0),(None,None))
        self.assertFalse(self.path.exists())
        self.assertEqual(sum(self.runtime.snapshot("idle")["counts"].values()),0)

    def test_background_start_counts_stop_and_reset_preserves_log(self):
        ready = self.runtime.calibrate(frame())
        self.assertTrue(ready["calibrated"])
        self.runtime.start()
        self.feed(frame(),2)
        events = self.feed(frame((0,0,255)),20)
        self.assertEqual(len(events),1)
        self.assertEqual(events[0]["row"]["label"],"Đỏ")
        self.assertEqual(events[0]["counts"]["Đỏ"],1)
        self.runtime.stop()
        self.assertFalse(self.feed(frame((255,0,0)),5))
        before = len(self.runtime.journal.rows())
        self.runtime.reset_counts()
        self.assertEqual(len(self.runtime.journal.rows()),before+1)
        self.assertEqual(sum(self.runtime.journal.counts().values()),0)

    def test_sensor_gate_does_not_count_without_trigger(self):
        self.runtime.calibrate(frame())
        self.runtime.start()
        self.runtime.session.sensor_required = True
        self.feed(frame(), 2)
        self.assertFalse(self.feed(frame((0,0,255)), 3))
        self.assertEqual(sum(self.runtime.journal.counts().values()), 0)
        self.feed(frame(), 2)
        self.runtime.session.sensor_pending = True
        events = self.feed(frame((255,0,0)), 3)
        self.assertEqual(len(events), 1)
        self.assertFalse(self.runtime.session.sensor_pending)
        self.feed(frame(), 2)
        self.assertFalse(self.feed(frame((0,0,255)), 3))

    def test_recalibration_while_running_rejected_and_idle_preserves_count(self):
        self.runtime.calibrate(frame())
        self.runtime.start()
        with self.assertRaises(ValueError):
            self.runtime.calibrate(frame())
        self.feed(frame(),2)
        self.feed(frame((255,0,0)),2)
        self.runtime.stop()
        session_id = self.runtime.journal.session_id
        self.runtime.calibrate(frame())
        self.assertEqual(self.runtime.journal.session_id,session_id)
        self.assertEqual(self.runtime.journal.counts()["Xanh dương"],1)

    def test_recognition_error_requires_new_background(self):
        self.runtime.calibrate(frame())
        self.runtime.start()
        self.feed(frame(),2)
        multiple = frame((0,0,255))
        multiple[80:110,110:140] = (255,0,0)
        with self.assertRaises(ValueError):
            self.feed(multiple)
        self.assertFalse(self.runtime.snapshot("error")["calibrated"])
        self.assertFalse(self.feed(frame((0,0,255)),5))
        self.runtime.calibrate(frame())
        self.assertTrue(self.runtime.snapshot("ready")["calibrated"])

    def test_export_after_source_closed_and_no_database_overwrite(self):
        self.runtime.calibrate(frame())
        self.runtime.start()
        self.feed(frame(),2)
        self.feed(frame((0,0,255)),2)
        session_id = self.runtime.journal.session_id
        self.runtime.close()
        self.runtime.journal = None
        target = Path(self.tmp.name) / "export.csv"
        Journal.export_saved_session(self.path,session_id,target)
        self.assertIn("foreground_color_coverage",target.read_text(encoding="utf-8-sig"))
        previous = self.path.read_bytes()
        with self.assertRaises(ValueError):
            Journal.export_saved_session(self.path,session_id,self.path)
        self.assertEqual(self.path.read_bytes(),previous)


class StreamTests(unittest.TestCase):
    def test_event_overflow_reports_instead_of_dropping(self):
        source = SimpleNamespace(index=0, backend=cv2.CAP_ANY)
        worker = CameraWorker(source, config(), ":memory:")
        for index in range(128):
            worker.publish({"index":index})
        with self.assertRaises(RuntimeError):
            worker.publish({"index":128})
        self.assertEqual(len(worker.take_events()),128)

    def test_qthread_opencv_video_to_real_sqlite_events(self):
        app = QCoreApplication.instance() or QCoreApplication([])
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            video, database = root/"source.avi", root/"stream.sqlite3"
            writer = cv2.VideoWriter(str(video),cv2.VideoWriter_fourcc(*"MJPG"),20,(160,120))
            self.assertTrue(writer.isOpened())
            images = [frame()]*60
            for color in ((0,0,255),(0,0,255),(255,0,0),(0,255,0)):
                images += [frame(color)]*12 + [frame()]*12
            images += [frame()]*100
            for image in images:
                writer.write(image)
            writer.release()
            source = SimpleNamespace(index=str(video),backend=cv2.CAP_ANY)
            worker = CameraWorker(source,config(),database)
            worker.start()
            events, calibrated, started = [], False, False
            deadline = time.monotonic()+8
            try:
                while time.monotonic()<deadline and worker.isRunning():
                    app.processEvents()
                    sample = worker.take_frame()
                    if sample is not None and not calibrated:
                        worker.submit("calibrate")
                        calibrated = True
                    batch = worker.take_events()
                    events.extend(batch)
                    if any(event["kind"]=="calibrated" for event in batch) and not started:
                        worker.submit("start")
                        started = True
                    if sum(event["kind"]=="detection" for event in events)==4:
                        break
                    time.sleep(.005)
            finally:
                worker.requestInterruption()
                self.assertTrue(worker.wait(2000))
            events.extend(worker.take_events())
            detections = [event for event in events if event["kind"]=="detection"]
            self.assertEqual([event["row"]["label"] for event in detections],["Đỏ","Đỏ","Xanh dương","Không rõ"])
            self.assertEqual(detections[-1]["counts"],{"Đỏ":2,"Xanh dương":1,"Vàng":0,"Không rõ":1})
            with closing(sqlite3.connect(database)) as connection:
                self.assertEqual(connection.execute("SELECT COUNT(*) FROM events WHERE kind='detection'").fetchone()[0],4)


if __name__ == "__main__":
    unittest.main()
