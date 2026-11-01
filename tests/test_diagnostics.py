"""Log phải ghi đủ thông tin lỗi, giữ UTF-8 và giới hạn dung lượng."""
import logging
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from vaa.diagnostics import LOGGER, configure_logging, environment_report


class DiagnosticTests(unittest.TestCase):
    def setUp(self):
        self.handlers = LOGGER.handlers[:]
        self.level, self.propagate = LOGGER.level, LOGGER.propagate

    def tearDown(self):
        for handler in LOGGER.handlers[:]:
            LOGGER.removeHandler(handler)
            handler.close()
        for handler in self.handlers:
            LOGGER.addHandler(handler)
        LOGGER.setLevel(self.level)
        LOGGER.propagate = self.propagate

    def test_environment_contains_backend_and_package_versions(self):
        report = environment_report()
        self.assertIn("python",report)
        self.assertIn("platform",report)
        self.assertIn("pyserial",report["packages"])
        self.assertIsInstance(report["camera_backends"],list)

    def test_debug_traceback_utf8_and_rotation(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/"logs"/"app.log"
            with patch("sys.stderr"):
                configure_logging(True,path)
                child = logging.getLogger("vaa.devices.test")
                child.debug("camera.open.begin backend=MSMF index=2")
                try:
                    raise OSError("Không đọc được camera")
                except OSError:
                    child.exception("camera.read.failed")
            contents = path.read_text(encoding="utf-8")
            self.assertIn("backend=MSMF index=2",contents)
            self.assertIn("Traceback",contents)
            self.assertIn("Không đọc được camera",contents)
            file_handler = next(handler for handler in LOGGER.handlers if hasattr(handler,"maxBytes"))
            self.assertEqual(file_handler.maxBytes,2_000_000)
            self.assertEqual(file_handler.backupCount,2)
            for handler in LOGGER.handlers:
                handler.close()

    def test_file_permission_failure_still_logs_to_terminal(self):
        with patch("pathlib.Path.mkdir",side_effect=PermissionError("denied")),patch("sys.stderr") as stderr:
            configure_logging(False,Path("denied/app.log"))
            LOGGER.error("camera failure")
            self.assertTrue(stderr.write.called)


if __name__ == "__main__":
    unittest.main()
