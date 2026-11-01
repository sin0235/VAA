"""Giao thức nhận dạng không chấp nhận phản hồi sai nonce hoặc phiên bản."""
import unittest
from vaa.devices.handshake import FirmwareHandshake


class HandshakeTests(unittest.TestCase):
    def setUp(self):
        self.handshake = FirmwareHandshake("0123456789abcdef",0)
        self.reply = b"VAA_READY 2.0.0 0123456789abcdef CONTROL_5\n"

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
        for reply in (self.reply.replace(b"VAA_READY 2.0.0",b"VAA_READY 3"),
                      self.reply.replace(b"0123456789abcdef",b"1123456789abcdef"),
                      self.reply.replace(b"CONTROL_5",b"ACTUATE"),b"READY\n"):
            self.assertFalse(self.handshake.feed(reply))

    def test_overlong_line_discarded_without_accepting_suffix(self):
        self.assertFalse(self.handshake.feed(b"x"*100+self.reply))
        self.assertLessEqual(len(self.handshake.buffer),64)
        self.assertTrue(self.handshake.feed(self.reply))

    def test_invalid_nonce(self):
        for nonce in ("abc","x"*16,"0123456789abcde\n"):
            with self.assertRaises(ValueError):
                FirmwareHandshake(nonce,0)


if __name__ == "__main__":
    unittest.main()
