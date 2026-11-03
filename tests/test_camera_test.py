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
