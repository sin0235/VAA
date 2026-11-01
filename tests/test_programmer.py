import tempfile
import json
import unittest
from unittest.mock import patch
from vaa.devices.programmer import ArduinoProgrammer, FQBN

class ProgrammerTests(unittest.TestCase):
    def test_windows_native_asset(self):
        with patch("vaa.devices.programmer.platform.system",return_value="Windows"), patch("vaa.devices.programmer.platform.machine",return_value="AMD64"):
            self.assertTrue(ArduinoProgrammer.asset_name().endswith("Windows_64bit.zip"))

    def test_selected_port_compile_then_upload(self):
        for selected_port in ("COM3", "COM17", "COM42"):
            with self.subTest(port=selected_port), tempfile.TemporaryDirectory() as directory:
                programmer = ArduinoProgrammer(directory,lambda text:None,lambda:False)
                calls = []
                def run(cli,args,timeout=300):
                    calls.append((args,timeout))
                    if args[:2]==["core","list"]:
                        return '{"platforms":[{"id":"arduino:avr","installed_version":"1.8.8"}]}'
                    if args[:2]==["board","list"]:
                        return json.dumps({"detected_ports":[
                            {"port":{"address":"COM9"},"matching_boards":[{"fqbn":"arduino:avr:uno"}]},
                            {"port":{"address":selected_port},"matching_boards":[{"fqbn":"arduino:avr:uno"}]}]})
                    return ""
                with patch.object(programmer,"ensure_cli",return_value="arduino-cli.exe"),patch.object(programmer,"run",side_effect=run):
                    programmer.upload(selected_port)
                self.assertEqual(calls[-1][0][:5],["upload","--port",selected_port,"--fqbn",FQBN])
                self.assertIsNone(calls[-1][1])
                self.assertEqual(calls[-2][0][0],"compile")

    def test_other_board_never_uploaded(self):
        with tempfile.TemporaryDirectory() as directory:
            programmer = ArduinoProgrammer(directory,lambda text:None,lambda:False)
            def run(cli,args,timeout=300):
                if args[:2]==["core","list"]:
                    return '{"platforms":[{"id":"arduino:avr","installed_version":"1.8.8"}]}'
                if args[:2]==["board","list"]:
                    return '{"detected_ports":[{"port":{"address":"COM9"},"matching_boards":[{"fqbn":"other:board"}]}]}'
                if args[0]=="upload":
                    self.fail("Không được nạp board khác")
                return ""
            with patch.object(programmer,"ensure_cli",return_value="arduino-cli.exe"),patch.object(programmer,"run",side_effect=run):
                with self.assertRaises(OSError):
                    programmer.upload("COM9")
