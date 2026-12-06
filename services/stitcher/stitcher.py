"""Local ad stitcher (stand-in for AWS Elemental MediaTailor, plus the manifest
cue conditioning MediaPackage does).

  /cue/master.m3u8   origin HLS with SCTE-35 signalling in the manifest
                     (#EXT-X-DATERANGE SCTE35-OUT, #EXT-X-CUE-OUT / CUE-OUT-CONT / CUE-IN)
  /ssai/master.m3u8  the same channel with the ad break segments replaced by
                     targeted ads (server-side ad insertion) and discontinuities

The engine reports each splice (start, duration, SCTE-35 section) to /breaks.
Breaks start on the 2 s GOP grid, so replacement is segment-exact."""
import datetime as dt
import json
import logging
import os
import re
import subprocess
import threading
import time

from fastapi import FastAPI, HTTPException
from fastapi.responses import Response

from services.common import config
from services.common.config import env

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)
log = logging.getLogger("stitcher")

HLS_DIR = env("HLS_DIR", "/hls/live")
ADS_SRC = env("ADS_SRC", "/media/ssai")
ADS_OUT = env("ADS_OUT", "/ads")
DATA = env("DATA_DIR", "/data")
SEG = config.GOP_SECONDS
VARIANTS = {"720p": {"size": f"{config.WIDTH}x{config.HEIGHT}", "b": "3000k", "ab": "128k"},
            "360p": {"size": "640x360", "b": "800k", "ab": "96k"}}
os.makedirs(DATA, exist_ok=True)
os.makedirs(ADS_OUT, exist_ok=True)

app = FastAPI(title="Local ad stitcher")
lock = threading.Lock()
breaks = []
creatives = {}   # name -> {variant: [segment durations]}


def _load_breaks():
    global breaks
    p = f"{DATA}/breaks.json"
    if os.path.exists(p):
        breaks = json.load(open(p))


def _save_breaks():
    tmp = f"{DATA}/breaks.json.tmp"
    json.dump(breaks[-300:], open(tmp, "w"))
    os.replace(tmp, f"{DATA}/breaks.json")


def prepare_creatives():
    """Transcode each targeted ad into the channel's ladder as 2 s HLS segments."""
    for f in sorted(os.listdir(ADS_SRC)) if os.path.isdir(ADS_SRC) else []:
        if not f.endswith(".mp4"):
            continue
        name = f[:-4]
        creatives[name] = {}
        for v, p in VARIANTS.items():
            out = f"{ADS_OUT}/{name}/{v}"
            pl = f"{out}/index.m3u8"
            if not os.path.exists(pl):
                os.makedirs(out, exist_ok=True)
                w, h = p["size"].split("x")
                G = config.FPS * SEG
                subprocess.run(["ffmpeg", "-nostdin", "-y", "-loglevel", "error", "-i", f"{ADS_SRC}/{f}",
                                "-vf", f"scale={w}:{h},fps={config.FPS},format=yuv420p",
                                "-c:v", "libx264", "-preset", "veryfast", "-b:v", p["b"], "-g", str(G),
                                "-keyint_min", str(G), "-sc_threshold", "0", "-bf", "0",
                                "-c:a", "aac", "-b:a", p["ab"], "-ar", "48000", "-ac", "2",
                                "-f", "hls", "-hls_time", str(SEG), "-hls_playlist_type", "vod",
                                "-hls_segment_filename", f"{out}/seg_%d.ts", pl], check=True)
            durs = [float(x) for x in re.findall(r"#EXTINF:([\d.]+)", open(pl).read())]
            creatives[name][v] = durs
        log.info("creative %s ready: %s", name, {v: len(d) for v, d in creatives[name].items()})


def epoch():
    try:
        return json.load(open(f"{HLS_DIR}/epoch.json"))["t0"]
    except Exception:
        return None


def parse_origin(variant):
    p = f"{HLS_DIR}/{variant}/index.m3u8"
    if not os.path.exists(p):
        raise HTTPException(404, "origin not ready")
    text = open(p).read()
    seq = int(re.search(r"#EXT-X-MEDIA-SEQUENCE:(\d+)", text).group(1))
    target = int(re.search(r"#EXT-X-TARGETDURATION:(\d+)", text).group(1))
    segs, dur = [], None
    for line in text.splitlines():
        if line.startswith("#EXTINF:"):
            dur = float(line[8:].split(",")[0])
        elif line and not line.startswith("#"):
            segs.append({"seq": seq + len(segs), "dur": dur, "uri": line})
    return target, segs


def iso(ts):
    return dt.datetime.fromtimestamp(ts, dt.timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def break_plan(t0):
    """For each break since this engine epoch: the segment range it covers and its ad pod."""
    plans = []
    names = sorted(creatives)
    with lock:
        bs = [b for b in breaks if b["start"] >= t0 - 0.5]
    for n, b in enumerate(sorted(bs, key=lambda x: x["start"])):
        s0 = int(round((b["start"] - t0) / SEG))
        count = max(1, int(round(b["duration"] / SEG)))
        pod = []  # (creative, index, discontinuity_before)
        k = n
        while names and len(pod) < count:
            c = names[k % len(names)]
            nsegs = len(creatives[c]["720p"])
            for i in range(nsegs):
                if len(pod) >= count:
                    break
                pod.append((c, i, i == 0))
            k += 1
        plans.append({"b": b, "s0": s0, "s1": s0 + count, "pod": pod})
    return plans


def render(variant, mode):
    t0 = epoch()
    if t0 is None:
        raise HTTPException(404, "engine not started")
    target, segs = parse_origin(variant)
    plans = break_plan(t0)
    first = segs[0]["seq"] if segs else 0
    disc_seq = 0
    if mode == "ssai":
        for p in plans:
            marks = [p["s0"] + i for i, (_, _, d) in enumerate(p["pod"]) if d] + [p["s1"]]
            disc_seq += sum(1 for m in marks if m < first)
    out = ["#EXTM3U", "#EXT-X-VERSION:6", f"#EXT-X-TARGETDURATION:{max(target, SEG)}",
           f"#EXT-X-MEDIA-SEQUENCE:{first}"]
    if mode == "ssai":
        out.append(f"#EXT-X-DISCONTINUITY-SEQUENCE:{disc_seq}")
    for s in segs:
        ts = t0 + s["seq"] * SEG
        plan = next((p for p in plans if p["s0"] <= s["seq"] < p["s1"]), None)
        ended = next((p for p in plans if p["s1"] == s["seq"]), None)
        if ended and not plan:
            if mode == "ssai":
                out.append("#EXT-X-DISCONTINUITY")
            out.append("#EXT-X-CUE-IN")
        if plan:
            b = plan["b"]
            elapsed = (s["seq"] - plan["s0"]) * SEG
            if s["seq"] == plan["s0"]:
                out.append(f'#EXT-X-DATERANGE:ID="splice-{b["id"]}",START-DATE="{iso(ts)}",'
                           f'PLANNED-DURATION={b["duration"]:.3f},SCTE35-OUT=0x{_b64hex(b.get("scte35", ""))}')
                out.append(f"#EXT-X-CUE-OUT:DURATION={b['duration']:.3f}")
            else:
                out.append(f"#EXT-X-CUE-OUT-CONT:ElapsedTime={elapsed:.3f},Duration={b['duration']:.3f}")
        out.append(f"#EXT-X-PROGRAM-DATE-TIME:{iso(ts)}")
        if plan and mode == "ssai":
            c, i, disc = plan["pod"][s["seq"] - plan["s0"]]
            if disc:
                out.append("#EXT-X-DISCONTINUITY")
            d = creatives[c][variant][i]
            out.append(f"#EXTINF:{d:.3f},")
            out.append(f"/ads/{c}/{variant}/seg_{i}.ts")
        else:
            out.append(f"#EXTINF:{s['dur']:.3f},")
            out.append(f"/hls/{variant}/{s['uri']}")
    return "\n".join(out) + "\n"


def _b64hex(b64):
    import base64
    try:
        return base64.b64decode(b64).hex().upper()
    except Exception:
        return ""


M3U8 = "application/vnd.apple.mpegurl"


@app.on_event("startup")
def startup():
    _load_breaks()
    threading.Thread(target=prepare_creatives, daemon=True).start()


@app.post("/breaks")
def add_break(b: dict):
    with lock:
        breaks.append({"id": b["id"], "start": float(b["start"]), "duration": float(b["duration"]),
                       "scte35": b.get("scte35", ""), "received": time.time()})
        _save_breaks()
    log.info("break %s at %.3f for %ss", b["id"], b["start"], b["duration"])
    return {"ok": True}


@app.get("/breaks")
def list_breaks():
    with lock:
        return {"breaks": breaks[-20:], "creatives": {k: len(v.get("720p", [])) * SEG for k, v in creatives.items()}}


@app.get("/{mode}/master.m3u8")
def master(mode: str):
    if mode not in ("cue", "ssai"):
        raise HTTPException(404)
    text = open(f"{HLS_DIR}/master.m3u8").read()
    return Response(text, media_type=M3U8, headers={"cache-control": "no-cache"})


@app.get("/{mode}/{variant}/index.m3u8")
def variant_pl(mode: str, variant: str):
    if mode not in ("cue", "ssai") or variant not in VARIANTS:
        raise HTTPException(404)
    return Response(render(variant, mode), media_type=M3U8, headers={"cache-control": "no-cache"})
