"""Proof bằng ảnh/video tổng hợp; không phải benchmark camera thực tế."""
import csv
from contextlib import closing
import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import cv2
import numpy as np
from vaa.app import RecognitionSession
from vaa.config import DEFAULTS, config_hash, load_config, save_config, validate_config
from vaa.journal import Journal
from vaa.replay import replay
from vaa.vision.detector import ColorDetector, Detection
from vaa.vision.passages import PassageTracker


def configuration(**changes):
    return validate_config({"x": 0, "y": 0, "width": 100, "height": 100,
                            "area": 100, "frames": 2, "exit_frames": 2, **changes})


def image(color=None):
    frame = np.full((120, 160, 3), 40, dtype=np.uint8)
    if color is not None:
        frame[30:70, 50:90] = color
    return frame


class ConfigTests(unittest.TestCase):
    def test_valid_roundtrip_and_stable_hash(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.json"
            save_config(path, DEFAULTS)
            self.assertEqual(load_config(path), validate_config(DEFAULTS))
            self.assertEqual(config_hash(load_config(path)), config_hash(DEFAULTS))

    def test_reject_types_ranges_schema_and_unknown_fields(self):
        for bad in ({"x": True}, {"width": 101}, {"x": 90, "width": 20},
                    {"Đỏ": (180, 0, 0, 255, 0, 255)}, {"Đỏ": (0, 10, 255, 1, 0, 255)},
                    {"min_coverage": float("nan")}, {"min_margin": True},
                    {"port": "COM3\nSTART"}, {"extra": 1}, {"frames": 0}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                validate_config(bad)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.json"
            for payload in ({"schema_version": True, "values": {}}, {"schema_version": 2, "values": {}}, []):
                path.write_text(json.dumps(payload))
                with self.assertRaises(ValueError):
                    load_config(path)

    def test_failed_validation_or_replace_preserves_previous_file(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.json"
            save_config(path, DEFAULTS)
            previous = path.read_bytes()
            with self.assertRaises(ValueError):
                save_config(path, {"frames": 0})
            with patch("vaa.config.os.replace", side_effect=OSError("disk")):
                with self.assertRaises(OSError):
                    save_config(path, configuration())
            self.assertEqual(previous, path.read_bytes())
            self.assertEqual(list(Path(directory).iterdir()), [path])


class DetectorTests(unittest.TestCase):
    def setUp(self):
        self.detector = ColorDetector(configuration(), image())

    def test_colors_background_and_unknown(self):
        for bgr, label in [((0, 0, 255), "Đỏ"), ((255, 0, 0), "Xanh dương"),
                           ((0, 255, 255), "Vàng"), ((0, 255, 0), "Không rõ"),
                           ((0, 0, 0), "Không rõ")]:
            with self.subTest(label=label):
                detection = self.detector.detect(image(bgr))
                self.assertEqual(detection.label, label)
                self.assertEqual(detection.bbox, (50, 30, 40, 40))
                self.assertEqual(detection.score_type, "foreground_color_coverage")
        self.assertIsNone(self.detector.detect(image()).label)

    def test_cyan_is_blue_and_conveyor_green_is_not_target(self):
        self.assertEqual(self.detector.detect(image((255, 255, 0))).label, "Xanh dương")
        self.assertEqual(self.detector.detect(image((0, 255, 0))).label, "Không rõ")

    def test_tied_masks_are_unknown_even_with_zero_margin(self):
        config = configuration(min_margin=0)
        config["Xanh dương"] = config["Đỏ"]
        detector = ColorDetector(config, image())
        self.assertEqual(detector.detect(image((0, 0, 255))).label, "Không rõ")

    def test_red_wrap_and_roi_offset(self):
        bgr = tuple(int(x) for x in cv2.cvtColor(np.uint8([[[175, 255, 255]]]), cv2.COLOR_HSV2BGR)[0, 0])
        detector = ColorDetector(configuration(x=25, y=10, width=50, height=80), image())
        self.assertEqual(detector.detect(image(bgr)).label, "Đỏ")
        self.assertEqual(detector.detect(image(bgr)).bbox, (50, 30, 40, 40))

    def test_ambiguous_color_and_multiple_objects(self):
        frame = image((0, 0, 255))
        frame[30:70, 70:90] = (255, 0, 0)
        result = self.detector.detect(frame)
        self.assertEqual(result.label, "Không rõ")
        self.assertAlmostEqual(result.score, 0.5)
        frame = image((0, 0, 255))
        frame[80:100, 110:140] = (0, 255, 0)
        with self.assertRaisesRegex(ValueError, "nhiều vật"):
            self.detector.detect(frame)
        self.detector.single_object = False
        self.assertIsNotNone(self.detector.detect(frame).label)

    def test_invalid_frame_or_changed_size(self):
        for frame in (None, np.zeros((10, 10), np.uint8), np.zeros((120, 160, 3), float), np.zeros((60, 80, 3), np.uint8)):
            with self.subTest(frame=type(frame)), self.assertRaises(ValueError):
                self.detector.detect(frame)


class PassageTests(unittest.TestCase):
    def test_stable_once_then_two_same_colors_with_gap(self):
        tracker = PassageTracker(2, 2)
        red = Detection("Đỏ", .9)
        self.assertIsNone(tracker.update(red))
        self.assertEqual(tracker.update(red).label, "Đỏ")
        for _ in range(20):
            self.assertIsNone(tracker.update(red))
        tracker.update(Detection(None))
        self.assertIsNone(tracker.update(red))
        tracker.update(Detection(None))
        tracker.update(Detection(None))
        self.assertIsNone(tracker.update(red))
        self.assertEqual(tracker.update(red).label, "Đỏ")

    def test_flicker_unknown_and_score_average(self):
        tracker = PassageTracker(2, 2)
        self.assertIsNone(tracker.update(Detection("Đỏ", .9)))
        self.assertIsNone(tracker.update(Detection("Xanh dương", .7)))
        self.assertIsNone(tracker.update(Detection("Không rõ", .3)))
        event = tracker.update(Detection("Không rõ", .5))
        self.assertEqual(event.label, "Không rõ")
        self.assertAlmostEqual(event.score, .4)


class SessionTests(unittest.TestCase):
    def setUp(self):
        self.journal = Journal(":memory:", config_hash(configuration()))
        self.session = RecognitionSession(configuration(), image(), self.journal)
        self.index = 0

    def tearDown(self):
        self.journal.close()

    def feed(self, frame, number=1):
        events = []
        for _ in range(number):
            _, event = self.session.process(frame, self.index, self.index * 50)
            self.index += 1
            if event is not None:
                events.append(event)
        return events

    def test_start_stop_requires_empty_then_no_old_object_recount(self):
        self.session.start()
        self.assertFalse(self.feed(image((0, 0, 255)), 4))
        self.feed(image(), 2)
        self.assertEqual(len(self.feed(image((0, 0, 255)), 20)), 1)
        self.session.stop()
        self.session.start()
        self.assertFalse(self.feed(image((0, 0, 255)), 5))
        self.feed(image(), 2)
        self.assertEqual(len(self.feed(image((0, 0, 255)), 2)), 1)
        self.assertEqual(self.journal.counts()["Đỏ"], 2)

    def test_stopped_frames_not_counted_and_reset_preserves_history(self):
        self.assertFalse(self.feed(image((255, 0, 0)), 5))
        self.session.start()
        self.feed(image(), 2)
        self.feed(image((255, 0, 0)), 2)
        before = len(self.journal.rows())
        self.journal.reset_counts()
        self.assertEqual(sum(self.journal.counts().values()), 0)
        self.assertEqual(len(self.journal.rows()), before + 1)

    def test_invalid_order_or_detection_fault_stops_session(self):
        self.session.start()
        self.feed(image())
        with self.assertRaisesRegex(ValueError, "tăng"):
            self.session.process(image(), 0, 1)
        self.assertEqual(self.session.state, "fault")
        with self.assertRaises(RuntimeError):
            self.session.start()
        self.assertEqual(self.journal.rows()[-1]["kind"], "error")

    def test_log_failure_not_silently_counted_or_retried(self):
        self.session.start()
        self.feed(image(), 2)
        self.feed(image((0, 0, 255)))
        with patch.object(self.journal, "record", side_effect=sqlite3.OperationalError("disk full")):
            with self.assertRaises(sqlite3.Error):
                self.feed(image((0, 0, 255)))
        self.assertEqual(self.session.state, "fault")
        self.assertEqual(sum(self.journal.counts().values()), 0)


class ReplayTests(unittest.TestCase):
    def test_real_video_pipeline_cli_and_persistence(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            background, video = root / "background.png", root / "input.avi"
            cv2.imwrite(str(background), image())
            writer = cv2.VideoWriter(str(video), cv2.VideoWriter_fourcc(*"MJPG"), 20, (160, 120))
            self.assertTrue(writer.isOpened())
            frames = [image()] * 3
            for color in [(0, 0, 255), (0, 0, 255), (255, 0, 0), (0, 255, 0)]:
                frames += [image(color)] * 4 + [image()] * 3
            for frame in frames:
                writer.write(frame)
            writer.release()
            config = root / "config.json"
            save_config(config, configuration())
            database, exported = root / "journal.sqlite3", root / "journal.csv"
            command = [sys.executable, "-m", "vaa.replay", str(video), "--background", str(background),
                       "--config", str(config), "--database", str(database), "--csv", str(exported)]
            completed = subprocess.run(command, capture_output=True, text=True)
            self.assertEqual(completed.returncode, 0, completed.stderr)
            result = json.loads(completed.stdout)
            self.assertEqual(result["frames"], len(frames))
            self.assertEqual(result["counts"], {"Đỏ": 2, "Xanh dương": 1, "Vàng": 0, "Không rõ": 1})
            self.assertFalse(result["hardware_output"])
            with exported.open(encoding="utf-8-sig", newline="") as stream:
                rows = list(csv.DictReader(stream))
            self.assertEqual(sum(row["kind"] == "detection" for row in rows), 4)
            with closing(sqlite3.connect(database)) as connection:
                self.assertEqual(connection.execute("SELECT COUNT(*) FROM events WHERE kind='detection'").fetchone()[0], 4)
            second = replay(video, background, configuration(), database)
            self.assertNotEqual(result["session_id"], second["session_id"])
            self.assertEqual(result["counts"], second["counts"])
            with closing(sqlite3.connect(database)) as connection:
                self.assertEqual(connection.execute("SELECT COUNT(*) FROM events WHERE kind='detection'").fetchone()[0], 8)
            old_bytes = config.read_bytes()
            bad = command.copy()
            bad[bad.index("--csv") + 1] = str(config)
            rejected = subprocess.run(bad, capture_output=True, text=True)
            self.assertNotEqual(rejected.returncode, 0)
            self.assertEqual(config.read_bytes(), old_bytes)

    def test_csv_formula_escaped_and_failed_export_preserves_target(self):
        journal = Journal(":memory:", "test")
        try:
            journal.record("error", reason="=1+2")
            with tempfile.TemporaryDirectory() as directory:
                target = Path(directory) / "log.csv"
                journal.export_csv(target)
                self.assertIn("'=1+2", target.read_text(encoding="utf-8-sig"))
                old = target.read_bytes()
                with patch("vaa.config.os.replace", side_effect=OSError("disk")):
                    with self.assertRaises(OSError):
                        journal.export_csv(target)
                self.assertEqual(target.read_bytes(), old)
        finally:
            journal.close()


if __name__ == "__main__":
    unittest.main()
