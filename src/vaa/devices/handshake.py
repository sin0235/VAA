"""Giao thức firmware Uno có phiên, ID và phản hồi khớp lệnh."""
import re

from vaa.config import SORT_MODES

FIRMWARE_VERSION = "4.3.1"
ACTIONS = ("START", "STOP", "RED", "BLUE", "YELLOW", "TEST_R", "TEST_B", "TEST_Y")


class FirmwareHandshake:
    def __init__(self, nonce, now):
        if not re.fullmatch(r"[0-9a-f]{16}", nonce):
            raise ValueError("Nonce firmware không hợp lệ.")
        self.nonce = nonce
        self.deadline = now + 5
        self.next_send = now
        self.verified = False
        self.buffer = bytearray()
        self.discarding = False

    def request(self, now):
        if self.verified or now >= self.deadline or now < self.next_send:
            return None
        self.next_send = now + .5
        return f"VAA_HELLO {self.nonce}\n".encode("ascii")

    def feed(self, data):
        expected = f"VAA_READY {FIRMWARE_VERSION} {self.nonce} DIRECT_5_S2".encode("ascii")
        for byte in data:
            if byte == 10:
                if not self.discarding and bytes(self.buffer).rstrip(b"\r") == expected:
                    self.verified = True
                self.buffer.clear()
                self.discarding = False
            elif not self.discarding:
                if len(self.buffer) >= 64:
                    self.buffer.clear()
                    self.discarding = True
                else:
                    self.buffer.append(byte)
        return self.verified

    def timed_out(self, now):
        return not self.verified and now >= self.deadline


class LineDecoder:
    def __init__(self):
        self.buffer = bytearray()
        self.discarding = False

    def feed(self, data):
        lines = []
        for byte in data:
            if byte == 10:
                if not self.discarding:
                    lines.append(bytes(self.buffer).rstrip(b"\r"))
                self.buffer.clear()
                self.discarding = False
            elif not self.discarding:
                if len(self.buffer) >= 96:
                    self.buffer.clear()
                    self.discarding = True
                else:
                    self.buffer.append(byte)
        return lines


def config_packet(nonce, push_delay_ms, push_duration_ms):
    if (not re.fullmatch(r"[0-9a-f]{16}", nonce) or type(push_delay_ms) is not int
            or not 0 <= push_delay_ms <= 3000 or type(push_duration_ms) is not int
            or not 50 <= push_duration_ms <= 2000):
        raise ValueError("Tham số độ trễ/thời gian đẩy không hợp lệ.")
    return f"VAA_CFG {nonce} {push_delay_ms} {push_duration_ms}\n".encode("ascii")


def mode_packet(nonce, mode):
    if not re.fullmatch(r"[0-9a-f]{16}", nonce) or mode not in SORT_MODES:
        raise ValueError("Chế độ hoặc nonce Arduino không hợp lệ.")
    return f"VAA_MODE {nonce} {mode.upper()}\n".encode("ascii")


def command_packet(nonce, command_id, action):
    if not re.fullmatch(r"[0-9a-f]{16}",nonce) or type(command_id) is not int or not 1 <= command_id <= 2147483647 or action not in ACTIONS:
        raise ValueError("Lệnh firmware không hợp lệ.")
    return f"VAA_CMD {nonce} {command_id} {action}\n".encode("ascii")


def parse_reply(line, nonce):
    fields = line.split()
    if len(fields)!=4 or fields[0] not in (b"VAA_ACK",b"VAA_ERR") or fields[1]!=nonce.encode("ascii") or not fields[2].isdigit():
        return None
    command_id = int(fields[2])
    if not 1 <= command_id <= 2147483647:
        return None
    try:
        value = fields[3].decode("ascii")
    except UnicodeDecodeError:
        return None
    return fields[0].decode("ascii"), command_id, value


def parse_station_event(line, nonce):
    fields = line.split()
    if len(fields) != 4 or fields[1] != nonce.encode("ascii") or not fields[2].isdigit():
        return None
    kind, points = {
        b"VAA_ARRIVED": ("arrived", (b"D7", b"D8")),
        b"VAA_PULSED": ("pulsed", (b"D2", b"D3", b"D4")),
        b"VAA_PASSED": ("passed", (b"D8",)),
    }.get(fields[0], (None, ()))
    if fields[3] not in points:
        return None
    command_id = int(fields[2])
    if not 1 <= command_id <= 2147483647:
        return None
    return {"kind": kind, "command_id": command_id, "point": fields[3].decode("ascii"), "session": nonce}


def parse_sensor(line, nonce):
    fields = line.split()
    if (len(fields) != 5 or fields[0] not in (b"VAA_SENSOR", b"VAA_SNAPSHOT")
            or fields[1] != nonce.encode("ascii") or not fields[2].isdigit()
            or fields[3] not in (b"1", b"2") or fields[4] not in (b"0", b"1")):
        return None
    sequence = int(fields[2])
    if not 1 <= sequence <= 4294967295:
        return None
    return {"kind":"snapshot" if fields[0] == b"VAA_SNAPSHOT" else "sensor",
            "session":nonce, "sequence":sequence, "sensor":int(fields[3]), "active":fields[4] == b"1"}
