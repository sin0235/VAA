"""Test camera dùng detector thật, không mở thiết bị hoặc phát lệnh điều khiển."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
import numpy as np
from PySide6.QtCore import QCoreApplication
from vaa.config import validate_config
from vaa.devices.workers import DeviceConnections
from vaa.live import LiveRecognition


def frame(color=None):
    image=np.full((120,160,3),40,np.uint8)
    if color is not None:
        image[30:70,50:90]=color
    return image


class CameraTestTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.runtime=LiveRecognition(validate_config({"x":0,"y":0,"width":100,"height":100,"area":100}),Path(self.tmp.name)/"test.sqlite3")

    def tearDown(self):
        self.runtime.close()
        self.tmp.cleanup()

    def test_requires_background(self):
        with self.assertRaises(ValueError):
            self.runtime.set_camera_test(True)

    def test_colors_live_without_sensor_counts_or_commands(self):
        self.runtime.calibrate(frame())
        event=self.runtime.set_camera_test(True)
        self.assertTrue(event["camera_test"])
        self.assertFalse(event["running"])
        self.assertEqual(event["commands"],[])
        for index,(color,name) in enumerate((((0,0,255),"Đỏ"),((255,0,0),"Xanh dương"),((0,255,255),"Vàng"),((0,255,0),"Không rõ"),(None,None))):
            detection,event=self.runtime.process(frame(color),index,index*50)
            self.assertEqual(detection.label,name)
            if name:
                self.assertIsNotNone(detection.bbox)
            self.assertFalse(event and event["commands"])
        self.assertEqual(self.runtime.session.state,"stopped")
        self.assertEqual(sum(self.runtime.journal.counts().values()),0)
        self.assertEqual(self.runtime.journal.pulse_count(),0)
        self.assertEqual([row["kind"] for row in self.runtime.journal.rows()],["calibration"])
        stopped=self.runtime.stop()
        self.assertFalse(stopped["camera_test"])
        self.assertEqual(stopped["commands"],[])

    def test_blocks_start_and_recalibrate_during_test(self):
        self.runtime.calibrate(frame())
        self.runtime.set_camera_test(True)
        for action in (self.runtime.start,self.runtime.request_start,lambda:self.runtime.calibrate(frame())):
            with self.assertRaises(ValueError):
                action()
        self.assertEqual(self.runtime.snapshot("test")["commands"],[])

    def test_detection_error_does_not_generate_stop_relay(self):
        self.runtime.calibrate(frame())
        self.runtime.set_camera_test(True)
        multiple=frame((0,0,255))
        multiple[80:110,110:140]=(255,0,0)
        detection,_=self.runtime.process(multiple,0,0)
        self.assertEqual(detection.label,"Đỏ")
        self.assertTrue(self.runtime.camera_test)
        with self.assertRaises(ValueError):
            self.runtime.process(np.zeros((10,10,3),np.uint8),1,50)
        error=self.runtime.fail("Khung hình lỗi")
        self.assertFalse(error["camera_test"])
        self.assertEqual(error["commands"],[])
        self.assertEqual(error["cycle"]["state"],"STOPPED")
        self.runtime.calibrate(frame())
        self.assertTrue(self.runtime.snapshot("idle")["calibrated"])

    def test_multiple_objects_still_fault_while_running(self):
        self.runtime.calibrate(frame())
        self.runtime.start()
        multiple=frame((0,0,255))
        multiple[80:110,110:140]=(255,0,0)
        with self.assertRaisesRegex(ValueError,"nhiều vật"):
            self.runtime.process(multiple,0,0)


class CameraTestConnectionTests(unittest.TestCase):
    def setUp(self):
        self.app=QCoreApplication.instance() or QCoreApplication([])
        self.manager=DeviceConnections(database=":memory:")
        self.manager.timer.stop()

    def test_never_connects_or_actuates_during_camera_test(self):
        with patch.object(self.manager,"submit") as submit, patch.object(self.manager,"actuate") as actuate:
            self.manager.start_camera_test()
            submit.assert_called_once_with("camera_test",True)
            with self.assertRaises(ValueError):
                self.manager.start_system()
            with patch("vaa.devices.workers.SerialWorker") as serial:
                with self.assertRaises(ValueError):
                    self.manager.configure(validate_config({"port":"COM17"}),[],[])
                serial.assert_not_called()
            self.manager.stop_camera_test()
            self.assertEqual(submit.call_args.args,("camera_test",False))
            self.assertTrue(self.manager.camera_test_requested)
            with self.assertRaises(ValueError):
                self.manager.configure(validate_config({"port":"COM17"}),[],[])
            self.manager.route_events([{"kind":"camera_test","camera_test":False,"commands":[]}])
            self.assertFalse(self.manager.camera_test_requested)
            actuate.assert_not_called()

    def test_existing_or_closing_serial_port_prevents_test(self):
        with patch.object(self.manager,"submit") as submit:
            self.manager.workers["serial"]=Mock()
            with self.assertRaises(ValueError):
                self.manager.start_camera_test()
            self.manager.workers["serial"]=None
            self.manager.desired["serial"]=("COM17","9600")
            with self.assertRaises(ValueError):
                self.manager.start_camera_test()
            submit.assert_not_called()

class RoiRegressionTests(unittest.TestCase):
    def test_close_fragments_form_one_bbox(self):
        from vaa.vision.detector import ColorDetector
        cfg = validate_config({"x": 0, "y": 0, "width": 100, "height": 100, "area": 100})
        background = np.zeros((240, 320, 3), np.uint8)
        candidate = background.copy()
        candidate[80:130, 60:90] = (0, 0, 255)
        candidate[80:130, 94:124] = (0, 0, 255)
        result = ColorDetector(cfg, background).detect(candidate)
        self.assertEqual(result.label, "Đỏ")
        self.assertEqual(result.bbox, (60, 80, 64, 50))
        self.assertEqual(result.score, 1.0)

    def test_live_ignores_a_small_neutral_shadow_but_keeps_a_second_colored_object(self):
        from vaa.vision.detector import ColorDetector
        cfg = validate_config({"x": 0, "y": 0, "width": 100, "height": 100, "area": 100})
        background = np.full((240, 320, 3), 55, np.uint8)
        candidate = background.copy()
        candidate[80:130, 60:110] = (0, 0, 255)
        candidate[80:100, 200:220] = (15, 15, 15)
        detector = ColorDetector(cfg, background)
        result = detector.detect(candidate, report_multiple=True)
        self.assertEqual((result.label, result.bbox), ("Đỏ", (60, 80, 50, 50)))
        candidate[80:100, 200:220] = (255, 0, 0)
        result = detector.detect(candidate, report_multiple=True)
        self.assertEqual(result.reason, "multiple_objects")

    def test_live_ambiguity_is_occupied(self):
        from vaa.vision.detector import ColorDetector
        cfg = validate_config({"x": 0, "y": 0, "width": 100, "height": 100, "area": 100})
        background = np.zeros((240, 320, 3), np.uint8)
        candidate = background.copy()
        candidate[80:130, 60:90] = (0, 0, 255)
        candidate[80:130, 200:230] = (255, 0, 0)
        detector = ColorDetector(cfg, background)
        result = detector.detect(candidate, report_multiple=True)
        self.assertEqual(result.reason, "multiple_objects")
        self.assertIsNotNone(result.label)
        with self.assertRaisesRegex(ValueError, "nhiều vật"):
            detector.detect(candidate)

    def test_live_ignores_uncoloured_or_adjacent_fragment_while_entering_roi(self):
        from vaa.vision.detector import ColorDetector
        cfg = validate_config({"x": 0, "y": 0, "width": 100, "height": 100, "area": 100})
        background = np.full((240, 320, 3), 55, np.uint8)
        candidate = background.copy()
        # Uncoloured main body entering ROI + small adjacent shadow fragment 1px away
        candidate[40:140, 60:140] = (180, 180, 180)
        candidate[141:160, 80:130] = (15, 15, 15)
        detector = ColorDetector(cfg, background)
        result = detector.detect(candidate, report_multiple=True)
        self.assertNotEqual(result.reason, "multiple_objects")
        self.assertEqual(result.label, "Không rõ")

    def test_colored_circle_on_silver_body_and_shadow_matches_color(self):
        import cv2
        from vaa.vision.detector import ColorDetector
        cfg = validate_config({"x": 0, "y": 0, "width": 100, "height": 100, "area": 400})
        background = np.full((240, 320, 3), (40, 120, 40), np.uint8)
        candidate = background.copy()
        # Large dark shadow + silver cylindrical body (~75% of foreground)
        cv2.rectangle(candidate, (60, 40), (180, 180), (180, 180, 180), -1)
        cv2.rectangle(candidate, (50, 150), (190, 195), (20, 20, 20), -1)
        # Colored circular top face (~25% of foreground)
        cv2.circle(candidate, (120, 95), 28, (0, 0, 255), -1)
        result = ColorDetector(cfg, background).detect(candidate, report_multiple=True)
        self.assertEqual(result.label, "Đỏ")
        self.assertGreaterEqual(result.score, 0.9)

    def test_lab_classifier_recovers_dim_or_slightly_shifted_circle_but_rejects_purple(self):
        import cv2
        from vaa.vision.detector import ColorDetector
        cfg = validate_config({"x": 0, "y": 0, "width": 100, "height": 100, "area": 400})
        background = np.full((240, 320, 3), (40, 120, 40), np.uint8)
        detector = ColorDetector(cfg, background)
        # Dim yellow circle (V=65 < HSV V_min=80 so pure HSV misses, CIELAB recovers)
        dim_yellow = background.copy()
        bgr_dim_yellow = tuple(int(x) for x in cv2.cvtColor(np.uint8([[[28, 200, 65]]]), cv2.COLOR_HSV2BGR)[0, 0])
        cv2.circle(dim_yellow, (120, 100), 30, bgr_dim_yellow, -1)
        res_y = detector.detect(dim_yellow, report_multiple=True)
        self.assertEqual(res_y.label, "Vàng")
        self.assertEqual(res_y.reason, "matched_lab")
        # Vivid purple circle must still be rejected as Không rõ
        purple = background.copy()
        cv2.circle(purple, (120, 100), 30, (255, 0, 255), -1)
        res_p = detector.detect(purple, report_multiple=True)
        self.assertEqual(res_p.label, "Không rõ")

    def test_direct_color_ignores_lighting_shift_and_edge_shadow_without_recalibration(self):
        import cv2
        from vaa.vision.detector import ColorDetector
        cfg = validate_config({"x": 0, "y": 0, "width": 100, "height": 100, "area": 400})
        old_bg = np.full((240, 320, 3), (30, 100, 30), np.uint8)
        detector = ColorDetector(cfg, old_bg)
        # Lighting shifts drastically across the whole green belt + large dark shadow at bottom edge
        shifted_empty = np.full((240, 320, 3), (55, 165, 55), np.uint8)
        cv2.rectangle(shifted_empty, (60, 180), (260, 235), (10, 10, 10), -1)
        self.assertIsNone(detector.detect(shifted_empty, report_multiple=True, direct_color=True).label)
        # Now place a red circle on that shifted belt with shadow
        with_red = shifted_empty.copy()
        cv2.circle(with_red, (150, 90), 28, (0, 0, 255), -1)
        res = detector.detect(with_red, report_multiple=True, direct_color=True)
        self.assertEqual(res.label, "Đỏ")
        self.assertNotEqual(res.reason, "multiple_objects")
