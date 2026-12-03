"""Giao thức nhận dạng không chấp nhận phản hồi sai nonce hoặc phiên bản."""
import unittest
from vaa.devices.handshake import FirmwareHandshake, parse_sensor, parse_station_event, LineDecoder, mode_packet


class HandshakeTests(unittest.TestCase):
    def setUp(self):
        self.handshake = FirmwareHandshake("0123456789abcdef",0)
        self.reply = b"VAA_READY 4.3.1 0123456789abcdef DIRECT_5_S2\n"

    def test_request_retry_and_timeout_bounded(self):
        self.assertEqual(self.handshake.request(0),b"VAA_HELLO 0123456789abcdef\n")
        self.assertIsNone(self.handshake.request(.1))
        self.assertIsNotNone(self.handshake.request(.5))
        self.assertIsNone(self.handshake.request(5))
        self.assertTrue(self.handshake.timed_out(5))

    def test_fragmented_reply_and_crlf(self):
        self.assertFalse(self.handshake.feed(b"VAA_BOOT 1\r\n"+self.reply[:10]))
        self.assertTrue(self.handshake.feed(self.reply[10:-1]+b"\r\n"))
        self.assertIsNone(self.handshake.request(1))
        self.assertFalse(self.handshake.timed_out(10))

    def test_wrong_version_nonce_and_capability_not_verified(self):
        for reply in (self.reply.replace(b"VAA_READY 4.3.1",b"VAA_READY 2.1.0"),
                      self.reply.replace(b"0123456789abcdef",b"1123456789abcdef"),
                      self.reply.replace(b"DIRECT_5_S2",b"CONTROL_5_S2"),b"READY\n"):
            self.assertFalse(self.handshake.feed(reply))

    def test_overlong_line_discarded_without_accepting_suffix(self):
        self.assertFalse(self.handshake.feed(b"x"*100+self.reply))
        self.assertLessEqual(len(self.handshake.buffer),64)
        self.assertTrue(self.handshake.feed(self.reply))

    def test_invalid_nonce(self):
        for nonce in ("abc","x"*16,"0123456789abcde\n"):
            with self.assertRaises(ValueError):
                FirmwareHandshake(nonce,0)


class SensorProtocolTests(unittest.TestCase):
    def test_station_events_correlate_command_and_reject_wrong_points(self):
        nonce = "0123456789abcdef"
        self.assertEqual(parse_station_event(f"VAA_ARRIVED {nonce} 42 D8".encode(), nonce),
                         {"kind": "arrived", "command_id": 42, "point": "D8", "session": nonce})
        self.assertEqual(parse_station_event(f"VAA_PULSED {nonce} 42 D3".encode(), nonce)["kind"], "pulsed")
        self.assertEqual(parse_station_event(f"VAA_PASSED {nonce} 42 D8".encode(), nonce)["kind"], "passed")
        self.assertIsNone(parse_station_event(f"VAA_PASSED {nonce} 42 D7".encode(), nonce))
        self.assertEqual(mode_packet(nonce, "signals"), f"VAA_MODE {nonce} SIGNALS\n".encode())
        self.assertIsNone(parse_station_event(f"VAA_ARRIVED {nonce} 42 D2".encode(), nonce))
        self.assertIsNone(parse_station_event(f"VAA_PULSED {nonce} 0 D3".encode(), nonce))

    def test_snapshot_distinct_from_edge_and_framing_bounded(self):
        nonce="0123456789abcdef"
        event=parse_sensor(f"VAA_SNAPSHOT {nonce} 1 1 0".encode(),nonce)
        self.assertEqual(event["kind"],"snapshot")
        self.assertFalse(event["active"])
        self.assertEqual(parse_sensor(f"VAA_SENSOR {nonce} 2 1 1".encode(),nonce)["kind"],"sensor")
        for line in (f"VAA_SENSOR {nonce} 0 1 1",f"VAA_SENSOR {nonce} 3 3 1",f"VAA_SENSOR {nonce} 3 1 2",f"VAA_SENSOR {'f'*16} 3 1 1",f"VAA_SENSOR {nonce} 4294967296 1 1"):
            self.assertIsNone(parse_sensor(line.encode(),nonce))
        decoder=LineDecoder()
        self.assertEqual(decoder.feed(b"x"*200+b"VAA_SENSOR "+nonce.encode()+b" 3 1 1\n"),[])
        self.assertEqual(decoder.feed(b"OK\n"),[b"OK"])


if __name__ == "__main__":
    unittest.main()
