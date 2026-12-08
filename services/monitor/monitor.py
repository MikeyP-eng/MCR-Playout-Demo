"""Monitoring and stream checks (status page backend).

* TSDuck on both mezzanine SRT paths (A and B): bitrate, continuity errors,
  SCTE-35 splice commands seen, PID map (periodic analyze).
* HLS origin freshness per rendition; ad stitcher reachability.
* Engine and both automation regions.
On AWS: CloudWatch metrics/alarms from MediaConnect, MediaLive and MediaPackage
plus independent probes, as the spec requires."""
import collections
import json
import logging
import os
import re
import subprocess
import tempfile
import threading
import time

import httpx
from fastapi import FastAPI

from services.common.config import env

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)
log = logging.getLogger("monitor")
PATHS = env("MEZZ_PATHS", "mezz-a,mezz-b").split(",")
HLS_DIR = env("HLS_DIR", "/hls/live")
ENGINE = env("ENGINE_URL", "http://engine:8100")
AUTOMATION = env("AUTOMATION_URLS", "http://automation-a:8000,http://automation-b:8000").split(",")
STITCHER = env("STITCHER_URL", "http://stitcher:8300")

app = FastAPI(title="MCR monitor")


class PathProbe:
    def __init__(self, name):
        self.name = name
        self.bitrate = None
        self.cc_errors = 0
        self.cc_times = collections.deque(maxlen=500)  # when each error was seen (alarm window)
        self.splices = collections.deque(maxlen=20)
        self.last_line = ""
        self.last_data = 0.0
        self.connected_since = None
        self.restarts = 0
        self.analysis = None
        self.log = collections.deque(maxlen=30)

    def url_args(self):
        return ["-I", "srt", "--caller", f"{self.name}:9000", "--transtype", "live", "--latency", "500"]

    def run(self):
        while True:
            cmd = ["tsp", *self.url_args(),
                   "-P", "continuity",
                   "-P", "splicemonitor", "--all-commands", "--json-line=SPLICE",
                   "-P", "bitrate_monitor", "--periodic-bitrate", "5", "--json-line=BITRATE",
                   "-P", "analyze", "--interval", "15", "--json-line=ANALYZE",
                   "-O", "drop"]
            try:
                p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
                self.connected_since = time.time()
                for raw in p.stdout:
                    self._line(raw.decode(errors="replace").strip())
                p.wait()
            except Exception as e:
                self.log.append(f"probe error: {e}")
            self.connected_since = None
            self.restarts += 1
            time.sleep(3)

    def _line(self, line):
        if not line:
            return
        self.last_data = time.time()
        self.last_line = line
        if "SPLICE" in line:
            try:
                j = json.loads(line.split("SPLICE", 1)[1].strip())
                self.splices.append({"ts": time.time(), "event": j})
            except Exception:
                self.splices.append({"ts": time.time(), "raw": line[-200:]})
            return
        if "ANALYZE" in line:
            try:
                j = json.loads(line.split("ANALYZE", 1)[1].strip())
                pids = [{"pid": p.get("id"), "description": p.get("description"),
                         "bitrate": p.get("bitrate")} for p in j.get("pids", [])]
                self.analysis = {"ts": time.time(), "bitrate": j.get("ts", {}).get("bitrate"), "pids": pids}
            except Exception as e:
                self.log.append(f"analyze parse: {e}")
            return
        if "BITRATE" in line:
            try:
                j = json.loads(line.split("BITRATE", 1)[1].strip())
                self.bitrate = j.get("bitrate") or j.get("ts-bitrate") or self.bitrate
                self.bitrate_raw = j
            except Exception:
                pass
            return
        if "continuity" in line.lower() and ("missing" in line or "discontinuity" in line.lower()):
            # the first packets after (re)connecting always look discontinuous; ignore them
            if self.connected_since and time.time() - self.connected_since > 8:
                self.cc_errors += 1
                self.cc_times.append(time.time())
        self.log.append(line[-200:])

    def state(self):
        now = time.time()
        return {"path": self.name, "receiving": now - self.last_data < 8, "bitrate": self.bitrate,
                "cc_errors": self.cc_errors,
                "cc_recent": sum(1 for t in self.cc_times if t > max(now - CC_WINDOW, ACK["cc"])), "splices": list(self.splices)[-5:], "restarts": self.restarts,
                "analysis": self.analysis, "log": list(self.log)[-5:]}


probes = {p: PathProbe(p) for p in PATHS}
CC_WINDOW = 600            # a continuity-error alarm covers the last 10 minutes
ACK = {"cc": 0.0}          # errors seen before an operator acknowledge no longer alarm


def hls_state():
    out = {}
    for v in ("720p", "360p"):
        p = f"{HLS_DIR}/{v}/index.m3u8"
        try:
            age = time.time() - os.path.getmtime(p)
            text = open(p).read()
            durs = [float(x) for x in re.findall(r"#EXTINF:([\d.]+)", text)]
            out[v] = {"playlist_age_s": round(age, 1), "segments": len(durs),
                      "last_segment_s": durs[-1] if durs else None, "ok": age < 6}
        except Exception:
            out[v] = {"ok": False}
    return out


def get(url):
    try:
        r = httpx.get(url, timeout=2)
        return r.json() if r.status_code == 200 else {"error": r.status_code}
    except Exception as e:
        return {"error": str(e)[:100]}


@app.on_event("startup")
def startup():
    for p in probes.values():
        threading.Thread(target=p.run, daemon=True).start()


@app.post("/ack")
def ack():
    """Operator acknowledge: continuity errors seen so far stop alarming (totals are kept)."""
    ACK["cc"] = time.time()
    return {"ok": True, "acked_at": ACK["cc"]}


@app.get("/status")
def status():
    eng = get(f"{ENGINE}/status")
    regions = {}
    for u in AUTOMATION:
        h = get(f"{u}/api/health")
        regions[u.split("//")[1].split(":")[0]] = h
    paths = {k: p.state() for k, p in probes.items()}
    rcv = [p for p in paths.values() if p["receiving"]]
    hls = hls_state()
    alarms = []
    if "error" in eng:
        alarms.append("Engine unreachable")
    elif eng.get("playlist_source") == "cache":
        alarms.append("No automation leader: player airing from local cache")
    if eng.get("behind_s") and eng["behind_s"] > 1:
        alarms.append(f"Engine running {eng['behind_s']} s behind real time (CPU)")
    for k, p in paths.items():
        if not p["receiving"]:
            alarms.append(f"Mezzanine path {k} not receiving")
        if p["cc_recent"]:
            alarms.append(f"Mezzanine path {k}: {p['cc_recent']} continuity errors in the last 10 min "
                          f"({p['cc_errors']} since start)")
    for v, h in hls.items():
        if not h.get("ok"):
            alarms.append(f"HLS {v} stale")
    leaders = [r for r in regions.values() if r.get("role") == "leader"]
    if not leaders:
        alarms.append("No automation region is leader")
    rs = (eng or {}).get("rescue") or {}
    if rs.get("active") and not str(rs.get("reason", "")).startswith("operator"):
        alarms.append(f"Rescue content on air: {rs.get('reason')}")
    if eng and not rs.get("clips"):
        alarms.append("No rescue content flagged in the library")
    for a in ((eng or {}).get("secondary") or {}).get("alarms", []):
        alarms.append(f"Secondary event {a['event']}: {a['what']}")
    return {"time": time.time(), "engine": eng, "regions": regions, "mezzanine": paths,
            "dual_path_ok": len(rcv) == len(paths), "hls": hls, "stitcher": get(f"{STITCHER}/breaks"),
            "alarms": alarms}
