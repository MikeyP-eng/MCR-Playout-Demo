"""Minimal SCTE-35 splice_info_section encoder (splice_insert and time_signal-less).
Used for HLS manifest tags (#EXT-X-DATERANGE SCTE35-OUT) and the as-run log.
In the mezzanine transport stream the same events are injected by TSDuck."""
import base64


def _crc32_mpeg(data: bytes) -> int:
    crc = 0xFFFFFFFF
    for b in data:
        crc ^= b << 24
        for _ in range(8):
            crc = ((crc << 1) ^ 0x04C11DB7) & 0xFFFFFFFF if crc & 0x80000000 else (crc << 1) & 0xFFFFFFFF
    return crc


class _Bits:
    def __init__(self):
        self.v = 0
        self.n = 0

    def put(self, value, bits):
        self.v = (self.v << bits) | (value & ((1 << bits) - 1))
        self.n += bits

    def bytes(self):
        assert self.n % 8 == 0
        return self.v.to_bytes(self.n // 8, "big")


def splice_insert(event_id: int, out_of_network: bool, duration_s: float | None = None,
                  pts_time: int | None = None, unique_program_id: int = 1) -> bytes:
    cmd = _Bits()
    cmd.put(event_id, 32)
    cmd.put(0, 1)          # splice_event_cancel_indicator
    cmd.put(0x7F, 7)       # reserved
    cmd.put(1 if out_of_network else 0, 1)
    cmd.put(1, 1)          # program_splice_flag
    cmd.put(1 if duration_s else 0, 1)
    immediate = pts_time is None
    cmd.put(1 if immediate else 0, 1)
    cmd.put(0xF, 4)        # reserved
    if not immediate:
        cmd.put(1, 1); cmd.put(0x3F, 6); cmd.put(pts_time, 33)
    if duration_s:
        cmd.put(1, 1); cmd.put(0x3F, 6); cmd.put(int(round(duration_s * 90000)), 33)
    cmd.put(unique_program_id, 16)
    cmd.put(0, 8)          # avail_num
    cmd.put(0, 8)          # avails_expected
    cmd_bytes = cmd.bytes()

    body = _Bits()
    body.put(0, 8)          # protocol_version
    body.put(0, 1)          # encrypted_packet
    body.put(0, 6)          # encryption_algorithm
    body.put(0, 33)         # pts_adjustment
    body.put(0, 8)          # cw_index
    body.put(0xFFF, 12)     # tier
    body.put(len(cmd_bytes), 12)
    body.put(5, 8)          # splice_command_type = splice_insert
    rest = body.bytes() + cmd_bytes + (0).to_bytes(2, "big")  # descriptor_loop_length = 0
    section_length = len(rest) + 4
    head = _Bits()
    head.put(0xFC, 8)
    head.put(0, 1); head.put(0, 1); head.put(3, 2)
    head.put(section_length, 12)
    data = head.bytes() + rest
    return data + _crc32_mpeg(data).to_bytes(4, "big")


def to_hex(b: bytes) -> str:
    return "0x" + b.hex().upper()


def to_base64(b: bytes) -> str:
    return base64.b64encode(b).decode()


def tsduck_xml(event_id: int, out_of_network: bool, duration_s: float | None) -> str:
    """XML splice command understood by TSDuck's spliceinject plugin."""
    dur = f'<break_duration auto_return="true" duration="{int(round(duration_s * 90000))}"/>' if duration_s else ""
    return ('<?xml version="1.0" encoding="UTF-8"?><tsduck>'
            f'<splice_information_table><splice_insert splice_event_id="{event_id}" '
            f'splice_event_cancel="false" out_of_network="{"true" if out_of_network else "false"}" '
            f'splice_immediate="true" unique_program_id="1" avail_num="0" avails_expected="0">'
            f'{dur}</splice_insert></splice_information_table></tsduck>')
