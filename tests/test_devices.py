"""Kiểm tra phát hiện và lifecycle bằng mock, không mở phần cứng thật."""
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
import cv2
import numpy as np
from PySide6.QtCore import QCoreApplication
from vaa.config import validate_config
from vaa.devices.discovery import CameraDevice, SerialDevice, discover_cameras, discover_serial_ports
from vaa.devices.workers import CameraWorker, SerialWorker, DiscoveryWorker, DeviceConnections

CAMERA = CameraDevice("200:cam-a", "USB Camera", 2, cv2.CAP_V4L2, "cam-a")
PORT = SerialDevice("COM3", "USB Serial · COM3")


class DiscoveryTests(unittest.TestCase):
    def test_native_backend_metadata_without_video_capture(self):
        info = SimpleNamespace(index=2, name="USB Camera", path="cam-a", backend=cv2.CAP_V4L2)
        with patch("vaa.devices.discovery.sys.platform", "linux"), \
             patch("vaa.devices.discovery.enumerate_cameras", return_value=[info, info]) as enumerate_mock, \
             patch("vaa.devices.workers.cv2.VideoCapture") as capture:
            result = discover_cameras()
        enumerate_mock.assert_called_once_with(cv2.CAP_V4L2)
        capture.assert_not_called()
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0].identity, CAMERA.identity)

    def test_windows_backends_keep_independent_indices(self):
        def devices(backend):
            index = 4 if backend == cv2.CAP_MSMF else 1
            return [SimpleNamespace(index=index,name="USB Camera",path="usb-camera",backend=backend)]
        with patch("vaa.devices.discovery.sys.platform","win32"), \
             patch("vaa.devices.discovery.enumerate_cameras",side_effect=devices), \
             patch("vaa.devices.workers.cv2.VideoCapture") as capture:
            result = discover_cameras()
        capture.assert_not_called()
        self.assertEqual({(item.backend,item.index) for item in result},{(cv2.CAP_MSMF,4),(cv2.CAP_DSHOW,1)})
        self.assertEqual(len({item.identity for item in result}),2)

    def test_windows_msmf_failure_preserves_directshow_list(self):
        info = SimpleNamespace(index=1,name="USB Camera",path="usb-camera",backend=cv2.CAP_DSHOW)
        with patch("vaa.devices.discovery.sys.platform","win32"), \
             patch("vaa.devices.discovery.enumerate_cameras",side_effect=[OSError("MSMF unavailable"),[info]]):
            result = discover_cameras()
        self.assertEqual(len(result),1)
        self.assertEqual(result[0].backend,cv2.CAP_DSHOW)
        self.assertIn("DirectShow",result[0].name)

    def test_serial_clone_and_unknown_devices_not_hidden_or_opened(self):
        devices = [SimpleNamespace(device="COM3", description="USB-SERIAL CH340", vid=0x1a86, pid=0x7523),
                   SimpleNamespace(device="COM4", description="n/a", vid=None, pid=None)]
        with patch("vaa.devices.discovery.sys.platform", "win32"), \
             patch("vaa.devices.discovery.list_ports.comports", return_value=devices), \
             patch("vaa.devices.workers.serial.Serial") as connection:
            result = discover_serial_ports()
        connection.assert_not_called()
        self.assertEqual([item.port for item in result], ["COM3", "COM4"])
        self.assertIn("CH340", result[0].name)
        self.assertIn("1A86:7523", result[0].name)

    def test_linux_lists_usb_ports_without_uart_noise(self):
        devices = [SimpleNamespace(device="/dev/ttyS0", description="UART", vid=None, pid=None),
                   SimpleNamespace(device="/dev/ttyACM0", description="USB", vid=None, pid=None)]
        with patch("vaa.devices.discovery.sys.platform", "linux"), \
             patch("vaa.devices.discovery.list_ports.comports", return_value=devices):
            self.assertEqual([item.port for item in discover_serial_ports()], ["/dev/ttyACM0"])

    def test_partial_scan_failure_still_lists_serial(self):
        worker = DiscoveryWorker()
        found = []
        worker.found.connect(lambda cameras, ports, error: found.append((cameras, ports, error)))
        with patch("vaa.devices.workers.discover_cameras", side_effect=OSError("denied")), \
             patch("vaa.devices.workers.discover_serial_ports", return_value=[PORT]):
            worker.run()
        self.assertEqual(found[0][0], [])
        self.assertEqual(found[0][1], [PORT])
        self.assertIn("denied", found[0][2])


class WorkerTests(unittest.TestCase):
    def test_camera_uses_selected_backend_latest_frame_and_release(self):
        worker = CameraWorker(CAMERA, validate_config({"resolution":"640 × 480"}), ":memory:")
        capture = Mock()
        first, second = np.zeros((4, 8, 3), np.uint8), np.ones((4, 8, 3), np.uint8)
        capture.isOpened.return_value = True
        capture.read.side_effect = [(True, first), (True, second)]
        status = []
        worker.status.connect(lambda state, text: status.append((state, text)))
        with patch("vaa.devices.workers.cv2.VideoCapture", return_value=capture) as opened, \
             patch.object(worker, "isInterruptionRequested", side_effect=[False, False, True]), \
             patch.object(worker, "msleep"):
            worker.run()
        opened.assert_called_once_with(CAMERA.index, CAMERA.backend)
        capture.release.assert_called_once()
        self.assertIs(worker.take_frame().image, second)
        self.assertIsNone(worker.take_frame())
        self.assertEqual(status[0][0], "open")
        self.assertIn("8 × 4", status[0][1])

    def test_camera_disconnect_reports_failure_releases_resource(self):
        worker = CameraWorker(CAMERA, validate_config({"resolution":"640 × 480"}), ":memory:")
        capture = Mock()
        capture.isOpened.return_value = True
        capture.read.return_value = (False, None)
        status = []
        worker.status.connect(lambda state, text: status.append(state))
        with patch("vaa.devices.workers.cv2.VideoCapture", return_value=capture), \
             patch.object(worker, "isInterruptionRequested", return_value=False):
            worker.run()
        self.assertEqual(status, ["error"])
        capture.release.assert_called_once()

    def test_serial_busy_reports_error(self):
        worker = SerialWorker("COM9", "9600")
        status = []
        worker.status.connect(lambda state, text: status.append((state,text)))
        with patch("vaa.devices.workers.serial.Serial", side_effect=OSError("busy")):
            worker.run()
        self.assertEqual(status[0][0], "error")
        self.assertIn("busy", status[0][1])

    def test_serial_requires_firmware_before_commands(self):
        worker = SerialWorker("COM9", "9600")
        with self.assertRaises(ValueError):
            worker.submit("START")
        worker.ready = True
        worker.submit("RED", 12)
        self.assertEqual(worker.commands.get_nowait(), ("RED",12))
        worker.submit("STOP")
        self.assertTrue(worker.stop_requested.is_set())

    def test_serial_rejects_wrong_baud(self):
        worker = SerialWorker("COM9", "115200")
        states = []
        worker.status.connect(lambda state,text: states.append(state))
        with patch("vaa.devices.workers.serial.Serial") as connection:
            worker.run()
        connection.assert_not_called()
        self.assertEqual(states,["error"])


class ConnectionsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def setUp(self):
        self.manager = DeviceConnections()
        self.manager.timer.stop()

    def tearDown(self):
        self.manager.timer.stop()

    def test_missing_selection_cannot_open_from_json_index(self):
        with patch("vaa.devices.workers.CameraWorker") as camera, patch("vaa.devices.workers.SerialWorker") as serial:
            with self.assertRaises(ValueError):
                self.manager.configure(validate_config({"camera_identity": CAMERA.identity}), [], [])
            with self.assertRaises(ValueError):
                self.manager.configure(validate_config({"port": "COM3"}), [], [])
            camera.assert_not_called()
            serial.assert_not_called()

    def test_same_device_not_reopened_and_no_implicit_retry(self):
        fake = Mock()
        fake.take_events.return_value = []
        fake.isRunning.return_value = True
        fake.isInterruptionRequested.return_value = False
        values = validate_config({"camera_identity": CAMERA.identity})
        with patch("vaa.devices.workers.CameraWorker", return_value=fake) as constructor:
            self.manager.configure(values, [CAMERA], [])
            self.manager.configure(values, [CAMERA], [])
            self.assertEqual(constructor.call_count, 1)
            fake.isRunning.return_value = False
            self.manager.reconcile()
            self.manager.reconcile()
            self.assertEqual(constructor.call_count, 1)
            self.manager.configure(values, [CAMERA], [])
            self.assertEqual(constructor.call_count, 2)

    def test_return_to_device_while_closing_restarts_after_exit(self):
        previous, following = Mock(), Mock()
        previous.take_events.return_value = []
        following.take_events.return_value = []
        previous.isRunning.return_value = True
        previous.isInterruptionRequested.return_value = False
        values = validate_config({"camera_identity": CAMERA.identity})
        with patch("vaa.devices.workers.CameraWorker", side_effect=[previous, following]) as constructor:
            self.manager.configure(values, [CAMERA], [])
            self.manager.disconnect()
            previous.isInterruptionRequested.return_value = True
            self.manager.configure(values, [CAMERA], [])
            previous.isRunning.return_value = False
            self.manager.reconcile()
            self.assertEqual(constructor.call_count, 2)
            self.assertIs(self.manager.workers["camera"], following)

    def test_switch_waits_for_old_worker_and_drops_old_frames(self):
        previous, following = Mock(), Mock()
        previous.take_events.return_value = []
        following.take_events.return_value = []
        previous.isRunning.return_value = True
        following.isRunning.return_value = True
        other = CameraDevice("200:cam-b", "Other", 4, cv2.CAP_V4L2, "cam-b")
        with patch("vaa.devices.workers.CameraWorker", side_effect=[previous, following]) as constructor:
            self.manager.configure(validate_config({"camera_identity": CAMERA.identity}), [CAMERA, other], [])
            self.manager.configure(validate_config({"camera_identity": other.identity}), [CAMERA, other], [])
            previous.requestInterruption.assert_called()
            self.assertEqual(constructor.call_count, 1)
            self.assertIsNone(self.manager.take_frame())
            previous.isRunning.return_value = False
            self.manager.reconcile()
            self.assertEqual(constructor.call_count, 2)
            self.assertIs(self.manager.workers["camera"], following)


class RoutingTests(unittest.TestCase):
    def setUp(self):
        self.app = QCoreApplication.instance() or QCoreApplication([])
        self.manager=DeviceConnections(database=":memory:")
        self.manager.timer.stop()

    def test_fault_in_same_batch_prevents_earlier_color_dispatch(self):
        self.manager.system_requested=True
        events=[{"kind":"detection","cycle":{"state":"RUNNING"},"commands":[{"action":"RED","token":"old"}]},
                {"kind":"command_error","cycle":{"state":"FAULT"},"commands":[{"action":"STOP","token":"stop"}]}]
        with patch.object(self.manager,"actuate") as actuate:
            self.manager.route_events(events)
        actuate.assert_called_once_with("STOP","stop")

    def test_stop_drops_late_start_command(self):
        self.manager.system_requested=False
        with patch.object(self.manager,"actuate") as actuate:
            self.manager.route_events([{"kind":"starting","commands":[{"action":"START","token":"old"}]}])
        actuate.assert_not_called()


if __name__ == "__main__":
    unittest.main()
