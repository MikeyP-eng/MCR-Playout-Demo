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


# ------------------------------------------------------------------ time_signal + segmentation_descriptor
SEG_TYPES = {  # segmentation_type_id used by the secondary-event engine
    "program_start": 0x10, "program_end": 0x11,
    "break_start": 0x22, "break_end": 0x23,
    "provider_ad_start": 0x30, "provider_ad_end": 0x31,
    "provider_po_start": 0x34, "provider_po_end": 0x35,
    "distributor_po_start": 0x36, "distributor_po_end": 0x37,
}


def _section(cmd_type: int, cmd_bytes: bytes, descriptors: bytes = b"") -> bytes:
    body = _Bits()
    body.put(0, 8); body.put(0, 1); body.put(0, 6); body.put(0, 33); body.put(0, 8); body.put(0xFFF, 12)
    body.put(len(cmd_bytes), 12)
    body.put(cmd_type, 8)
    rest = body.bytes() + cmd_bytes + len(descriptors).to_bytes(2, "big") + descriptors
    head = _Bits()
    head.put(0xFC, 8); head.put(0, 1); head.put(0, 1); head.put(3, 2)
    head.put(len(rest) + 4, 12)
    data = head.bytes() + rest
    return data + _crc32_mpeg(data).to_bytes(4, "big")


def segmentation_descriptor(event_id: int, type_id: int, duration_s: float | None = None,
                            segment_num: int = 1, segments_expected: int = 1) -> bytes:
    d = _Bits()
    d.put(0x43554549, 32)              # identifier "CUEI"
    d.put(event_id, 32)
    d.put(0, 1); d.put(0x7F, 7)        # segmentation_event_cancel_indicator, reserved
    d.put(1, 1)                        # program_segmentation_flag
    d.put(1 if duration_s else 0, 1)   # segmentation_duration_flag
    d.put(1, 1)                        # delivery_not_restricted_flag
    d.put(0x1F, 5)                     # reserved
    if duration_s:
        d.put(int(round(duration_s * 90000)), 40)
    d.put(0, 8)                        # segmentation_upid_type: not used
    d.put(0, 8)                        # segmentation_upid_length
    d.put(type_id, 8)
    d.put(segment_num, 8)
    d.put(segments_expected, 8)
    if type_id in (0x34, 0x36):
        d.put(0, 8); d.put(0, 8)       # sub_segment_num, sub_segments_expected
    payload = d.bytes()
    return bytes([0x02, len(payload)]) + payload


def time_signal(event_id: int, type_id: int, duration_s: float | None = None) -> bytes:
    """time_signal() (immediate) carrying one segmentation_descriptor."""
    cmd = _Bits()
    cmd.put(0, 1); cmd.put(0x7F, 7)    # time_specified_flag = 0 (immediate), reserved
    return _section(6, cmd.bytes(), segmentation_descriptor(event_id, type_id, duration_s))


def tsduck_xml_time_signal(event_id: int, type_id: int, duration_s: float | None) -> str:
    dur = f' segmentation_duration="{int(round(duration_s * 90000))}"' if duration_s else ""
    return ('<?xml version="1.0" encoding="UTF-8"?><tsduck><splice_information_table>'
            '<time_signal/>'
            f'<segmentation_descriptor segmentation_event_id="{event_id}" segmentation_event_cancel="false" '
            f'program_segmentation="true" segmentation_type_id="{type_id}" segment_num="1" segments_expected="1"'
            f'{dur}/>'
            '</splice_information_table></tsduck>')
