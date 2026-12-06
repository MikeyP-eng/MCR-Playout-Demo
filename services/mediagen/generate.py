"""Generate the demo media library (one-off job). Each clip is made in the house
format with a JSON sidecar the automation imports on first start. Real channels
replace this with uploads through the GUI's media library."""
import json
import os
import subprocess
import sys

from services.common import config

LIB = os.environ.get("MEDIA_DIR", "/media") + "/library"
SSAI = os.environ.get("MEDIA_DIR", "/media") + "/ssai"
FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
W, H, F = config.WIDTH, config.HEIGHT, config.FPS
SECS = int(os.environ.get("PROGRAM_SECONDS", "120"))

CLIPS = [
    # id, title, kind, seconds, video source, tone Hz
    ("prog-morning", "Morning Show", "program", SECS, f"testsrc2=s={W}x{H}:r={F}", 440),
    ("prog-news", "World News", "program", SECS, f"smptehdbars=s={W}x{H}:r={F}", 523),
    ("prog-nature", "Nature Hour", "program", SECS, f"gradients=s={W}x{H}:r={F}:speed=0.02", 587),
    ("prog-sport", "Sports Desk", "program", SECS, f"life=s=320x180:r={F}:mold=10:ratio=0.2:death_color=#102040:life_color=#40c080,scale={W}:{H}:flags=neighbor", 659),
    ("prog-music", "Music Mix", "program", SECS, f"cellauto=s=320x180:r={F}:rule=110,scale={W}:{H}:flags=neighbor,negate", 698),
    ("ad-coffee", "House ad: Coffee 15s", "ad", 15, f"color=c=#7a4a1e:s={W}x{H}:r={F}", 880),
    ("ad-cars", "House ad: Cars 20s", "ad", 20, f"color=c=#1e3a7a:s={W}x{H}:r={F}", 932),
    ("ad-bank", "House ad: Bank 30s", "ad", 30, f"color=c=#1e7a3a:s={W}x{H}:r={F}", 988),
    ("id-station", "Station ident", "filler", 10, f"color=c=#401060:s={W}x{H}:r={F}", 330),
]
SSAI_ADS = [
    ("ssai-travel", "Targeted ad: Travel 10s", 10, f"color=c=#b03060:s={W}x{H}:r={F}", 1046),
    ("ssai-phone", "Targeted ad: Phone 20s", 20, f"color=c=#c08020:s={W}x{H}:r={F}", 1175),
]


def esc(t):
    return t.replace(":", r"\:").replace("'", "")


def make(path, title, seconds, vsrc, hz, label):
    s = H / 720
    vf = (f"drawtext=fontfile={FONT}:text='{esc(title)}':fontsize={int(64*s)}:fontcolor=white:"
          f"box=1:boxcolor=black@0.5:boxborderw={int(20*s)}:x=(w-tw)/2:y=h*0.30,"
          f"drawtext=fontfile={FONT}:text='{esc(label)}':fontsize={int(30*s)}:fontcolor=white@0.9:x=(w-tw)/2:y=h*0.30+{int(100*s)},"
          r"drawtext=fontfile=" + FONT + r":text='%{pts\:hms}':fontsize=" + str(int(44 * s)) +
          r":fontcolor=yellow:box=1:boxcolor=black@0.6:boxborderw=10:x=(w-tw)/2:y=h*0.62,format=yuv420p")
    cmd = ["ffmpeg", "-nostdin", "-y", "-loglevel", "error",
           "-f", "lavfi", "-i", f"{vsrc}",
           "-f", "lavfi", "-i", f"sine=frequency={hz}:sample_rate=48000:beep_factor=4",
           "-t", str(seconds), "-vf", vf, "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
           "-g", str(F * 2), "-c:a", "aac", "-b:a", "128k", "-ac", "2", "-ar", "48000",
           "-movflags", "+faststart", path]
    subprocess.run(cmd, check=True)


def main():
    os.makedirs(LIB, exist_ok=True)
    os.makedirs(SSAI, exist_ok=True)
    for cid, title, kind, secs, vsrc, hz in CLIPS:
        mp4, side = f"{LIB}/{cid}.mp4", f"{LIB}/{cid}.json"
        if os.path.exists(side):
            continue
        print(f"generating {title} ({secs}s)", flush=True)
        make(mp4, title, secs, vsrc, hz, {"program": "Programme", "ad": "Linear ad (house)", "filler": "Filler"}[kind])
        json.dump({"id": cid, "title": title, "kind": kind, "filename": f"library/{cid}.mp4",
                   "duration": float(secs), "status": "ready"}, open(side, "w"))
    for cid, title, secs, vsrc, hz in SSAI_ADS:
        mp4 = f"{SSAI}/{cid}.mp4"
        if os.path.exists(mp4):
            continue
        print(f"generating {title}", flush=True)
        make(mp4, title, secs, vsrc, hz, "Server-side inserted (stitcher)")
    print("media library ready", flush=True)


if __name__ == "__main__":
    sys.exit(main())
