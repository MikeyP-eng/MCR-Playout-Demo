"""Field-order test for interlaced output (INF-CHN-03 change accepted by Brane:
graphics rendered progressive, interlacing only at encode, verified by test).

1. Render 50p progressive frames; frame n carries a luma level that encodes n,
   with the channel's progressive graphics composited on top.
2. Interlace and encode exactly as the engine's encoder does for
   VIDEO_SCAN=interlaced (tinterlace interleave_top, x264 +ildct, TFF), 1080i25.
3. Verify: the stream signals top-field-first; when the fields are separated,
   their temporal order is frame 0,1,2,3... (top field first, no field swap);
   and ffmpeg's idet detector classifies the frames as TFF.
Run:  docker compose run --rm engine python3 -m tests.field_order_test"""
import json
import os
import re
import subprocess
import sys

import numpy as np

from services.engine.graphics import Graphics

W, H, R, N = 1920, 1080, 50, 100          # 1080i25 from 50p, 2 seconds
LEVELS = [16 + 25 * k for k in range(8)]   # frame n -> luma LEVELS[n % 8]
OUT = "/tmp/field_order_1080i25.ts"


def render():
    g = Graphics(W, H, "MCR 1", standin_bug=False)
    g.set({"lower_third": {"title": "Field order test", "subtitle": "progressive graphics"}})
    for n in range(N):
        f = bytearray(bytes([LEVELS[n % 8]]) * (W * H) + bytes([128]) * (W * H // 2))
        g.apply(f, 0, False)
        yield bytes(f)


def encode():
    # same interlace chain and flags as services/engine/encoder.py
    cmd = ["ffmpeg", "-nostdin", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "yuv420p",
           "-s", f"{W}x{H}", "-r", str(R), "-i", "pipe:0",
           # FIELD_TEST_CHAIN lets you run a negative control, e.g. "tinterlace=mode=interleave_bottom,setfield=tff"
           "-vf", os.environ.get("FIELD_TEST_CHAIN", "tinterlace=mode=interleave_top,setfield=tff"),
           "-c:v", "libx264", "-preset", "veryfast", "-qp", "0", "-flags", "+ildct+ilme", "-top", "1",
           "-x264-params", "tff=1", "-f", "mpegts", OUT]
    p = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    for f in render():
        p.stdin.write(f)
    p.stdin.close()
    assert p.wait() == 0, "encode failed"


def probe_field_order():
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                          "stream=field_order,width,height,r_frame_rate", "-of", "json", OUT],
                         capture_output=True, text=True).stdout
    return json.loads(out)["streams"][0]


def field_sequence():
    """Decode, split into fields in stream order, read the level in a patch with no graphics."""
    raw = subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-i", OUT, "-vf", "separatefields",
                          "-f", "rawvideo", "-pix_fmt", "gray", "pipe:1"], capture_output=True).stdout
    fh = H // 2
    fields = np.frombuffer(raw, dtype=np.uint8).reshape(-1, fh, W)
    patch = fields[:, 100:200, 200:600].mean(axis=(1, 2))
    return [int(np.argmin([abs(p - l) for l in LEVELS])) for p in patch]


def idet():
    err = subprocess.run(["ffmpeg", "-nostdin", "-i", OUT, "-vf", "idet", "-f", "null", "-"],
                         capture_output=True, text=True).stderr
    m = re.findall(r"Multi frame detection: TFF:\s*(\d+) BFF:\s*(\d+) Progressive:\s*(\d+)", err)
    tff, bff, prog = map(int, m[-1])
    return {"tff": tff, "bff": bff, "progressive": prog}


def main():
    encode()
    info = probe_field_order()
    seq = field_sequence()
    expected = [n % 8 for n in range(len(seq))]
    det = idet()
    checks = {
        "stream signals top field first (field_order=tt)": info.get("field_order") == "tt",
        "1080i25 output": info["width"] == W and info["height"] == H and info["r_frame_rate"] == "25/1",
        "fields in temporal order, top first (no field swap)": seq == expected,
        "idet detects TFF, not BFF": det["tff"] > det["bff"] and det["tff"] > det["progressive"],
    }
    print(json.dumps({"probe": info, "first_fields": seq[:12], "idet": det}, indent=1))
    for k, v in checks.items():
        print(("PASS " if v else "FAIL ") + k)
    ok = all(checks.values())
    print("FIELD ORDER TEST:", "PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
