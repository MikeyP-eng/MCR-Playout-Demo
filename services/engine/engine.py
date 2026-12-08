"""STAND-IN PLAYOUT ENGINE (demo only).

This is NOT Brane's in-house engine. It stands in for it so the rest of the
system (automation, GUI, EPG, as-run, ad stitching, monitoring) can be built and
shown end to end. It honours the same contract the real engine must meet:
  * pulls absolute-timed playlists from the automation (leader region) and keeps
    a local cache, so it airs for 24 h+ with both automation regions down;
  * frame-accurate switching on the schedule clock, preloading the next item;
  * live take / return with join-in-progress, scheduled live windows;
  * SCTE-35 cue-out on ad breaks (mezzanine TS via TSDuck + HLS manifests);
  * progressive graphics (logo, clock, lower third), interlace only at encode;
  * as-run events with planned vs actual time, store-and-forward when offline.
At deployment it is replaced by the in-house engine feeding MediaLive."""
import bisect
import json
import logging
import os
import socket
import threading
import time
import uuid

import httpx
import uvicorn
from fastapi import FastAPI

from services.common import config, scte35
from services.common.config import env
from .encoder import Encoder
from .graphics import Graphics, black, slate
from .secondary import EventRunner
from .sources import file_source, live_source

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
log = logging.getLogger("engine")
logging.getLogger("httpx").setLevel(logging.WARNING)

W, H = config.WIDTH, config.HEIGHT
R = config.FPS * (2 if config.SCAN == "interlaced" else 1)    # render rate
GOP_FRAMES = R * config.GOP_SECONDS
SILENCE = bytes(48000 // R * 4)
MEDIA_DIR = env("MEDIA_DIR", "/media")
CACHE_DIR = env("CACHE_DIR", "/cache")
HLS_DIR = env("HLS_DIR", "/hls/live")
AUTOMATION_URLS = [u for u in env("AUTOMATION_URLS", "http://automation-a:8000,http://automation-b:8000").split(",") if u]
STITCHER_URL = env("STITCHER_URL", "http://stitcher:8300")
SCTE_TARGETS = [t for t in env("SCTE_TARGETS", "mezz-a:5001,mezz-b:5001").split(",") if t]
LIVE_URL = env("LIVE_URL_TEMPLATE", "rtsp://mediamtx:8554/{path}")
os.makedirs(CACHE_DIR, exist_ok=True)


# ------------------------------------------------------------------ playlist cache
class PlaylistCache:
    """Pulls the playlist from the leader region; falls back to the local cache file."""

    def __init__(self):
        self.lock = threading.Lock()
        self.items, self.starts = [], []
        self.events, self.events_version = [], 0
        self.rescue = []
        self.source = "none"
        self.epoch = 0
        self.last_ok = 0.0
        self.regions = {}
        path = f"{CACHE_DIR}/playlist.json"
        if os.path.exists(path):
            try:
                self._load(json.load(open(path)), "cache")
                log.info("loaded cached playlist (%d items)", len(self.items))
            except Exception as e:
                log.warning("cache unreadable: %s", e)

    def _load(self, pl, source):
        items = sorted(pl["items"], key=lambda i: i["start"])
        with self.lock:
            self.items = items
            self.starts = [i["start"] for i in items]
            self.source = source
            self.epoch = pl.get("epoch", 0)
            self.events = pl.get("events", [])
            self.rescue = pl.get("rescue", [])
            self.events_version += 1

    def retime(self, item_id, slot):
        """Take Next: give one item a new slot and move the rest of its day (items and their
        secondary events) by the same amount, straight away. The full playlist is fetched
        afterwards; this keeps Take Next exact even when that fetch is slow."""
        with self.lock:
            k = next((n for n, i in enumerate(self.items) if i["id"] == item_id), None)
            if k is None:
                return False
            it = self.items[k]
            delta = round(slot - it["slot"], 6)
            if not delta:
                return True
            it["slot"] = slot
            moved = set()
            for i in self.items[k + 1:]:
                if i.get("day") != it.get("day"):
                    break
                i["start"] = round(i["start"] + delta, 6)
                moved.add(i["id"])
            for e in self.events:
                if e.get("item_id") in moved:
                    e["start"] = round(e["start"] + delta, 6)
                    e["stop"] = round(e["stop"] + delta, 6)
            self.starts = [i["start"] for i in self.items]
            self.events_version += 1
            return True

    def fetch_once(self):
        best = None
        for url in AUTOMATION_URLS:
            try:
                h = httpx.get(f"{url}/api/health", timeout=2).json()
                self.regions[h["region"]] = {"role": h["role"], "epoch": h["epoch"], "ok": True, "url": url,
                                             "isolated": bool(h.get("isolated"))}
                if h["role"] == "leader" and (best is None or h["epoch"] > best[1]["epoch"]):
                    best = (url, h)
            except Exception:
                for k, v in self.regions.items():
                    if v.get("url") == url:
                        v["ok"] = False
        if not best:
            if self.source not in ("cache",) and time.time() - self.last_ok > 15:
                log.warning("no automation leader reachable: airing from local cache")
                self.source = "cache"
            return None
        url, h = best
        try:
            pl = httpx.get(f"{url}/api/playlist", timeout=10).json()
        except Exception:
            # the playlist we air is no longer the one the leader has: say so instead of
            # still naming the region it last came from
            if self.source != "cache" and (self.source != f"region {h['region']}" or time.time() - self.last_ok > 15):
                log.warning("playlist fetch from region %s failed: airing from local cache", h["region"])
                self.source = "cache"
            raise
        tmp = f"{CACHE_DIR}/playlist.json.tmp"
        json.dump(pl, open(tmp, "w"))
        os.replace(tmp, f"{CACHE_DIR}/playlist.json")
        self._load(pl, f"region {h['region']}")
        self.last_ok = time.time()
        return url

    def loop(self):
        while True:
            try:
                self.fetch_once()
            except Exception as e:
                log.warning("playlist fetch failed: %s", e)
            time.sleep(5)

    def at(self, t):
        with self.lock:
            i = bisect.bisect_right(self.starts, t) - 1
            if i >= 0 and t < self.items[i]["start"] + self.items[i]["slot"]:
                return self.items[i]
            return None

    def next_after(self, t):
        with self.lock:
            i = bisect.bisect_right(self.starts, t)
            return self.items[i] if i < len(self.items) else None

    def cached_until(self):
        with self.lock:
            return self.items[-1]["start"] + self.items[-1]["slot"] if self.items else 0

    def fillers(self):
        with self.lock:
            for i in self.items:
                if i.get("role") == "filler" and i.get("filename"):
                    return [i]
            return []

    def ads(self):
        with self.lock:
            seen, out = set(), []
            for i in self.items:
                if i.get("role") == "ad" and i.get("filename") and i["media_id"] not in seen:
                    seen.add(i["media_id"])
                    out.append(i)
            return out


# ------------------------------------------------------------------ as-run (store and forward)
class AsRun:
    def __init__(self, playlist):
        self.q = []
        self.lock = threading.Lock()
        self.playlist = playlist
        self.spool = f"{CACHE_DIR}/asrun-spool.jsonl"
        self.recent = []
        if os.path.exists(self.spool):
            self.q = [json.loads(l) for l in open(self.spool) if l.strip()]

    def log(self, event, item=None, ts=None, **detail):
        e = {"id": uuid.uuid4().hex, "ts": ts or time.time(), "event": event, "detail": detail}
        if item:
            e.update(item_id=item.get("id"), title=item.get("title"), media_id=item.get("media_id"),
                     kind=item.get("role"), planned_start=item.get("start"), duration=item.get("slot"))
        with self.lock:
            self.q.append(e)
            self.recent = (self.recent + [e])[-30:]
            with open(self.spool, "a") as f:
                f.write(json.dumps(e) + "\n")

    def loop(self):
        while True:
            time.sleep(2)
            with self.lock:
                batch = list(self.q)
            if not batch:
                continue
            for url in AUTOMATION_URLS:
                try:
                    r = httpx.post(f"{url}/api/asrun", json=batch, timeout=5)
                    if r.status_code == 200:
                        with self.lock:
                            self.q = self.q[len(batch):]
                            with open(self.spool, "w") as f:
                                for e in self.q:
                                    f.write(json.dumps(e) + "\n")
                        break
                except Exception:
                    continue


# ------------------------------------------------------------------ the engine
class Engine:
    def __init__(self):
        self.playlist = PlaylistCache()
        self.asrun = AsRun(self.playlist)
        self.graphics = Graphics(W, H, config.CHANNEL_NAME, env("STANDIN_BUG", "true") == "true")
        self.black = black(W, H)
        self.slates = {}
        self.cur_key = None
        self.cur_item = None
        self.cur_src = None
        self.preload = {}
        self.last_frame = self.black
        self.override = None          # {"kind": "live"|"break", ...}
        self.pending_break = None
        self.lock = threading.Lock()
        self.frame_no = 0
        self.t0 = 0.0
        self.late = 0
        self.max_lag = 0.0
        self.scte_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.event_id = int(time.time()) & 0x3FFFFFFF
        self.started = time.time()
        self.encoder = None
        self.bslate_file = f"{CACHE_DIR}/break-slate.json"
        self.bslate = {"title": env("BREAK_SLATE_TITLE", "We'll be right back"),
                       "subtitle": env("BREAK_SLATE_SUBTITLE", config.CHANNEL_NAME), "filename": None}
        try:
            self.bslate.update(json.load(open(self.bslate_file)))
        except (OSError, ValueError):
            pass
        self.bslate_src = None
        self.rescue_src, self.rescue_file, self.rescue_idx = None, None, 0
        self.rescue_reason, self.rescue_since, self.rescue_title = None, None, None
        self.src_frame_t = 0.0
        self.sec = EventRunner(self, R)
        self.sec_seen = -1

    # ---------------- helpers
    def slate(self, title, sub=""):
        k = (title, sub)
        if k not in self.slates:
            self.slates[k] = slate(W, H, title, sub)
        return self.slates[k]

    # ---------------- break slate (unfilled break time on the program/mezzanine path)
    def set_break_slate(self, cmd):
        with self.lock:
            for k in ("title", "subtitle", "filename", "media_title"):
                if k in cmd:
                    self.bslate[k] = cmd[k]
            if not self.bslate.get("filename"):
                self.bslate.pop("media_title", None)
            self._close(self.bslate_src)
            self.bslate_src = None
            tmp = self.bslate_file + ".tmp"
            with open(tmp, "w") as f:
                json.dump(self.bslate, f)
            os.replace(tmp, self.bslate_file)
            return dict(self.bslate)

    def break_slate_frame(self):
        """Next frame of the configured break slate: a looping house clip, else the text slate."""
        fn = self.bslate.get("filename")
        if fn and os.path.exists(os.path.join(MEDIA_DIR, fn)):
            s = self.bslate_src
            if s is None or s.finished():
                self._close(s)
                s = self.bslate_src = file_source(os.path.join(MEDIA_DIR, fn), 0, W, H, R, label="break slate")
            v, a = s.get(wait=0.3 if s.frames_out == 0 else 0.03)
            if v is not None:
                return v, a
            if s.frames_out:
                return self.last_frame, None
        return self.slate(self.bslate.get("title") or "We'll be right back", self.bslate.get("subtitle") or ""), None

    # ---------------- rescue content (playlist hole, playout fault, or operator "Rescue now")
    def _rescue_clips(self):
        return [c for c in self.playlist.rescue if c.get("filename") and os.path.exists(os.path.join(MEDIA_DIR, c["filename"]))]

    def _rescue_open(self):
        clips = self._rescue_clips()
        if not clips:
            return None
        c = clips[self.rescue_idx % len(clips)]
        self.rescue_idx += 1
        self._close(self.rescue_src)
        self.rescue_file, self.rescue_title = c["filename"], c["title"]
        self.rescue_src = file_source(os.path.join(MEDIA_DIR, c["filename"]), 0, W, H, R, label="rescue: " + c["title"])
        return self.rescue_src

    def _rescue_warm(self):
        """Keep the rescue decoder open and primed so a fault switches on the next frame."""
        clips = self._rescue_clips()
        files = {c["filename"] for c in clips}
        if self.rescue_src is not None and (self.rescue_file not in files or self.rescue_src.finished()):
            self._close(self.rescue_src)
            self.rescue_src = None
        if self.rescue_src is None and clips:
            self._rescue_open()

    def rescue_frame(self, t, reason):
        if self.rescue_reason is None:
            self.rescue_since = t
            self.asrun.log("rescue_start", self.cur_item, ts=t, reason=reason, clip=self.rescue_title)
            log.warning("rescue on air: %s", reason)
        self.rescue_reason = reason
        s = self.rescue_src
        if s is None or s.finished():
            s = self._rescue_open()
        if s is not None:
            v, a = s.get(wait=0.3 if s.frames_out == 0 else 0.03)
            if v is not None:
                return v, a
            if s.frames_out:
                return self.last_frame, None
        return self.slate("Please stand by", config.CHANNEL_NAME), None

    def _rescue_end(self, t):
        if self.rescue_reason is not None:
            self.asrun.log("rescue_end", self.cur_item, ts=t, reason=self.rescue_reason,
                           seconds=round(t - self.rescue_since, 3), clip=self.rescue_title)
            self.rescue_reason = self.rescue_since = None

    def _in_break(self, key):
        return key[0] == "break" or (self.cur_item or {}).get("role") in ("ad", "break_slate")

    # ---------------- SCTE-35 adapter for secondary events (signal-only breaks)
    def _scte_send(self, xml):
        for target in SCTE_TARGETS:
            host, port = target.rsplit(":", 1)
            try:
                self.scte_sock.sendto(xml.encode(), (host, int(port)))
            except OSError as e:
                log.warning("SCTE-35 to %s failed: %s", target, e)

    def _sec_ids(self, o):
        st = self.sec.state.setdefault(o["occ_id"], {"state": None, "history": []})
        if "splice_id" not in st:
            self.event_id = (self.event_id + 1) & 0xFFFFFFFF
            st["splice_id"] = self.event_id
        return st["splice_id"]

    def _sec_section(self, o, out, duration):
        eid = self._sec_ids(o)
        p = o["params"]
        if p.get("command") == "time_signal":
            seg = p.get("segmentation", "provider_po")
            tid = scte35.SEG_TYPES.get(f"{seg}_{'start' if out else 'end'}", 0x34 if out else 0x35)
            return eid, scte35.time_signal(eid, tid, duration if out else None), \
                scte35.tsduck_xml_time_signal(eid, tid, duration if out else None)
        return eid, scte35.splice_insert(eid, out, duration if out else None), \
            scte35.tsduck_xml(eid, out, duration if out else None)

    def scte_cue(self, o, t):
        """Cue transmission (ahead of the splice by the lead time): the stitcher and the
        HLS manifests learn the break and its planned start now."""
        duration = round(o["stop"] - o["start"], 3)
        eid, sec, _ = self._sec_section(o, True, duration)
        body = {"id": eid, "start": o["start"], "duration": duration, "scte35": scte35.to_base64(sec)}
        threading.Thread(target=lambda: httpx.post(f"{STITCHER_URL}/breaks", json=body, timeout=3), daemon=True).start()
        self.asrun.log("scte35_cue_sent", {"id": o["occ_id"], "title": o["name"], "role": "scte35_break",
                                            "start": o["start"], "slot": duration}, ts=t, splice_event_id=eid,
                       lead_time=o.get("lead_time", 0), splice_time=o["start"], scte35=scte35.to_base64(sec),
                       command=o["params"].get("command", "splice_insert"))

    def scte_out(self, o, t):
        duration = round(o["stop"] - o["start"], 3)
        eid, sec, xml = self._sec_section(o, True, duration)
        self._scte_send(xml)
        self.asrun.log("scte35_out", {"id": o["occ_id"], "title": o["name"], "role": "scte35_break",
                                       "start": o["start"], "slot": duration}, ts=t, splice_event_id=eid,
                       duration=duration, reason="secondary_event", scte35=scte35.to_base64(sec),
                       command=o["params"].get("command", "splice_insert"))

    def scte_in(self, o, t, early=False):
        eid, sec, xml = self._sec_section(o, False, None)
        self._scte_send(xml)
        self.asrun.log("scte35_in", {"id": o["occ_id"], "title": o["name"], "role": "scte35_break",
                                      "start": o["start"], "slot": round(o["stop"] - o["start"], 3)}, ts=t,
                       splice_event_id=eid, early=early, scte35=scte35.to_base64(sec))

    def _open(self, item, t):
        offset = max(0.0, t - item["start"])
        if item["kind"] == "live":
            return live_source(LIVE_URL.format(path=item.get("live_path", "live1")), W, H, R, label=f"live:{item.get('live_path')}")
        if not item.get("filename"):
            return None
        path = os.path.join(MEDIA_DIR, item["filename"])
        if not os.path.exists(path):
            return None
        return file_source(path, offset, W, H, R, label=item["title"])

    def _close(self, src):
        if src:
            threading.Thread(target=src.close, daemon=True).start()

    def cue_out(self, duration, t, item=None, reason="scheduled"):
        self.event_id = (self.event_id + 1) & 0xFFFFFFFF
        eid = self.event_id
        xml = scte35.tsduck_xml(eid, True, duration).encode()
        for target in SCTE_TARGETS:
            host, port = target.rsplit(":", 1)
            try:
                self.scte_sock.sendto(xml, (host, int(port)))
            except OSError as e:
                log.warning("SCTE-35 to %s failed: %s", target, e)
        sec = scte35.splice_insert(eid, True, duration)

        def notify():
            try:
                httpx.post(f"{STITCHER_URL}/breaks", json={"id": eid, "start": t, "duration": duration,
                                                           "scte35": scte35.to_base64(sec)}, timeout=3)
            except Exception as e:
                log.warning("stitcher notify failed: %s", e)
        threading.Thread(target=notify, daemon=True).start()
        self.asrun.log("scte35_out", item, ts=t, splice_event_id=eid, duration=duration, reason=reason,
                       scte35=scte35.to_base64(sec))

    # ---------------- operator commands
    def take_live(self, path):
        with self.lock:
            self.override = {"kind": "live", "path": path, "since": time.time()}
        return {"ok": True, "mode": "live", "path": path}

    def return_to_schedule(self):
        with self.lock:
            self.override = None
        return {"ok": True, "mode": "schedule"}

    def hold(self, on):
        """Hold the on-air playlist item: the next item waits for Take Next (or release)."""
        with self.lock:
            ov = self.override
            if on:
                if ov and ov["kind"] == "hold":
                    return {"ok": True, "mode": "hold", "item": ov["item"], "since": ov["since"]}
                if ov or not self.cur_key or self.cur_key[0] != "item":
                    return {"ok": False, "error": "hold works on a playlist item in schedule mode"}
                self.override = {"kind": "hold", "key": self.cur_key, "item": self.cur_item,
                                 "since": time.time(), "until": None}
                self.asrun.log("hold", self.cur_item)
                return {"ok": True, "mode": "hold", "item": self.cur_item, "since": self.override["since"]}
            if ov and ov["kind"] == "hold":
                self.override = None
                self.asrun.log("hold_release", ov["item"], held_s=round(time.time() - ov["since"], 3))
            return {"ok": True, "mode": "schedule"}

    def take_next(self, at, item_id=None, slot=None):
        """Automation moved the next item to `at` (a GOP boundary). With the on-air item's
        new slot, the local playlist is re-timed at once and the full playlist is fetched in
        the background (a dense playlist can take seconds to fetch, more than the lead time);
        without it, the playlist is fetched first. If holding, release the hold exactly there."""
        def fetch():
            try:
                self.playlist.fetch_once()
            except Exception as e:
                log.warning("take next: playlist fetch failed: %s", e)
        if item_id and slot and self.playlist.retime(item_id, float(slot)):
            threading.Thread(target=fetch, daemon=True).start()
        else:
            fetch()
        with self.lock:
            ov = self.override
            if ov and ov["kind"] == "hold":
                ov["until"] = at
            self.asrun.log("take_next", self.cur_item, at=at, in_s=round(at - time.time(), 3))
        return {"ok": True, "at": at, "in_s": round(at - time.time(), 3)}

    def rescue(self, on):
        with self.lock:
            if on:
                self.override = {"kind": "rescue", "since": time.time()}
                return {"ok": True, "mode": "rescue", "clips": [c["title"] for c in self._rescue_clips()]}
            if self.override and self.override["kind"] == "rescue":
                self.override = None
            return {"ok": True, "mode": "schedule"}

    def break_now(self, seconds):
        seconds = max(config.GOP_SECONDS, int(seconds) // config.GOP_SECONDS * config.GOP_SECONDS)
        with self.lock:
            # start on the next GOP boundary so HLS segments and splice points line up
            start_frame = ((self.frame_no // GOP_FRAMES) + 1) * GOP_FRAMES
            self.pending_break = {"start_frame": start_frame, "seconds": seconds}
            ads = self.playlist.ads()
            if ads and "__break0" not in self.preload:
                self.preload["__break0"] = file_source(os.path.join(MEDIA_DIR, ads[0]["filename"]), 0, W, H, R,
                                                       label=ads[0]["title"])
        return {"ok": True, "starts_in": (start_frame - self.frame_no) / R, "seconds": seconds}

    # ---------------- target selection
    def _target(self, t):
        ov = self.override
        if self.pending_break and self.frame_no >= self.pending_break["start_frame"]:
            pb = self.pending_break
            self.pending_break = None
            ads = self.playlist.ads()
            self.override = ov = {"kind": "break", "until": t + pb["seconds"], "start": t, "seconds": pb["seconds"],
                                  "ads": ads, "idx": 0, "id": uuid.uuid4().hex[:8], "seg_start": t}
            self.cue_out(pb["seconds"], t, {"id": ov["id"], "title": "Operator break", "role": "break",
                                            "start": t, "slot": pb["seconds"]}, reason="operator")
        if ov and ov["kind"] == "break":
            if t >= ov["until"]:
                self.override = ov = None
            else:
                return ("break", ov["id"], ov["idx"]), None
        if ov and ov["kind"] == "rescue":
            return ("rescue",), None
        if ov and ov["kind"] == "hold":
            if ov.get("until") and t >= ov["until"] - 0.5 / R:
                self.override = ov = None
                self.asrun.log("hold_release", self.cur_item, ts=t, take_next=True)
            else:
                return ov["key"], ov["item"]
        if ov and ov["kind"] == "live":
            return ("live", ov["path"]), None
        item = self.playlist.at(t)
        if item is None:
            return ("gap",), None
        return ("item", item["id"]), item

    def _switch(self, key, item, t):
        prev_item, prev_src = self.cur_item, self.cur_src
        if prev_item:
            self.asrun.log("end", prev_item, ts=t, frames=prev_src.frames_out if prev_src else 0)
        src = None
        if key[0] == "item":
            src = self.preload.pop(item["id"], None) or self._open(item, t)
            deviation = t - item["start"]
            self.asrun.log("start", item, ts=t, deviation=round(deviation, 3),
                           source=self.playlist.source, joined_in_progress=deviation > 1 / R + 0.001)
            if item.get("break_duration") and abs(deviation) < 1:
                self.cue_out(item["break_duration"], t, item)
        elif key[0] == "live":
            src = live_source(LIVE_URL.format(path=key[1]), W, H, R, label=f"live:{key[1]}")
            item = {"id": f"live-{key[1]}", "title": f"Live take: {key[1]}", "role": "live", "start": t, "slot": None}
            self.asrun.log("start", item, ts=t, operator=True)
        elif key[0] == "break":
            ov = self.override
            ads = ov["ads"]
            if ov.get("slate") or not ads:
                item = {"id": f"{ov['id']}-slate", "title": "Break slate", "role": "break_slate", "start": t,
                        "slot": round(ov["until"] - t, 3)}
                ov["ad_end"] = ov["until"]
            elif ads:
                ad = ads[(ov["idx"]) % len(ads)]
                src = (self.preload.pop("__break0", None) if ov["idx"] == 0 else None) or \
                    file_source(os.path.join(MEDIA_DIR, ad["filename"]), 0, W, H, R, label=ad["title"])
                item = {**ad, "id": f"{ov['id']}-{ov['idx']}", "start": t, "slot": ad["slot"]}
                ov["ad_end"] = t + ad["slot"]
            self.asrun.log("start", item, ts=t, operator_break=True)
        elif key[0] == "rescue":
            item = {"id": "rescue-manual", "title": "Rescue (operator)", "role": "rescue", "start": t, "slot": None}
            self.asrun.log("start", item, ts=t, operator=True)
        elif self._rescue_clips():
            # playlist hole: rescue content covers it
            item = {"id": "rescue-gap", "title": "Rescue: playlist hole", "role": "rescue", "start": t, "slot": None}
            self.asrun.log("gap", item, ts=t, rescue=True)
        else:
            item = None
            filler = self.playlist.fillers()
            if filler:
                f = filler[0]
                src = file_source(os.path.join(MEDIA_DIR, f["filename"]), 0, W, H, R, label="gap filler")
                item = {**f, "id": "gap-filler", "title": f"Gap filler: {f['title']}", "role": "filler",
                        "start": t, "slot": None}
            self.asrun.log("gap", item, ts=t, filler=bool(item))
        self._close(prev_src)
        self.cur_key, self.cur_item, self.cur_src = key, item, src
        self.src_frame_t = t

    def _preload(self, t):
        nxt = self.playlist.next_after(t)
        self._rescue_warm()
        holding = (self.override or {}).get("kind") == "hold"
        if nxt and nxt["start"] - t < 2.5 and nxt["id"] not in self.preload and (not self.override or holding):
            src = self._open(nxt, nxt["start"])
            if src:
                self.preload[nxt["id"]] = src
        for k in list(self.preload):
            if k == "__break0":
                continue
            it = self.playlist.at(t + 3)
            if (not it or it["id"] != k) and (not nxt or nxt["id"] != k) and not holding:
                self._close(self.preload.pop(k))

    # ---------------- frame pump
    def _frame(self, t):
        if self.playlist.events_version != self.sec_seen:
            self.sec_seen = self.playlist.events_version
            self.sec.load(self.playlist.events, t)
        self.sec.tick(t)
        key, item = self._target(t)
        # break override: advance to the next ad when the current one's slot ends
        if key[0] == "break" and self.cur_key and self.cur_key[0] == "break" and self.cur_key[1] == key[1]:
            ov = self.override
            if t >= ov.get("ad_end", 0):
                ov["idx"] += 1
                ads = ov["ads"]
                # not enough break left for the next whole ad: slate the rest instead of cutting an ad
                if ads and t + ads[ov["idx"] % len(ads)]["slot"] > ov["until"] + 0.5 / R:
                    ov["slate"] = True
                key = ("break", ov["id"], ov["idx"])
        if key != self.cur_key:
            self._switch(key, item, t)
        self._preload(t)
        src = self.cur_src
        v = a = None
        live = key[0] == "live" or (self.cur_item or {}).get("role") == "live"
        rescue = "operator: rescue now" if key[0] == "rescue" else \
            "playlist hole" if key[0] == "gap" and (self.cur_item or {}).get("role") == "rescue" else None
        if src is not None and rescue is None:
            # first frame of a file: allow the decoder time to start (the loop catches up after)
            wait = 0.0 if src.live else (0.3 if src.frames_out == 0 else 0.03)
            if self.rescue_reason or t - self.src_frame_t > 0.5:
                wait = 0.0  # source already failing: do not let it hold up the frame loop
            v, a = src.get(wait=wait)
            if v is None and src.live and not src.alive() and time.time() - src.started > 5:
                # live feed down: retry the connection every 5 s, slate meanwhile
                self._close(src)
                self.cur_src = src = live_source(src_url(key, self.cur_item), W, H, R, label="live-retry")
            if v is not None:
                self.src_frame_t = t
        if v is None and rescue is None and not self._in_break(key) and self._rescue_clips():
            # playout faults: rescue content instead of a slate or a frozen frame
            title = (self.cur_item or {}).get("title", "")
            if key[0] == "item" and src is None and (item or {}).get("kind") != "live":
                rescue = f"media unavailable: {title}"
            elif src is not None and not src.live and not src.finished() and t - self.src_frame_t > 1.0:
                rescue = f"decoder stalled: {title}"
            elif src is not None and src.live and t - self.src_frame_t > 3.0:
                rescue = f"live source lost: {title}"
        if rescue:
            v, a = self.rescue_frame(t, rescue)
        else:
            self._rescue_end(t)
        if v is None and self._in_break(key) and (src is None or src.finished()):
            # unfilled break time (slate tail, missing ad, ad shorter than its slot): break slate
            v, a = self.break_slate_frame()
        if v is None:
            if src is None:
                v = self.slate("Off schedule" if key[0] == "gap" else "Media unavailable",
                               config.CHANNEL_NAME)
            elif src.live:
                v = self.last_frame if time.time() - src.started < 3 and src.frames_out else \
                    self.slate("Live source unavailable", "Waiting for the SRT feed")
            elif src.finished() and key[0] == "gap" and self.cur_item:
                self._close(src)
                self.cur_src = file_source(os.path.join(MEDIA_DIR, self.cur_item["filename"]), 0, W, H, R, label="gap filler")
                v = self.last_frame
            elif src.finished() and (self.override or {}).get("kind") == "hold":
                v = self.last_frame  # held past the end of the clip: freeze on its last frame
            elif src.finished():
                v = self.black  # clip shorter than its slot: pad with black
            else:
                v = self.last_frame  # decoder briefly late: repeat the last frame
        self.last_frame = v
        frame = bytearray(v)
        self.graphics.apply(frame, t, live)
        return bytes(frame), a or SILENCE

    def run(self):
        threading.Thread(target=self.playlist.loop, daemon=True).start()
        threading.Thread(target=self.asrun.loop, daemon=True).start()
        # let the first playlist arrive (or use cache), then start on an even second
        for _ in range(120):
            if self.playlist.items:
                break
            time.sleep(0.5)
        self.encoder = Encoder(R, HLS_DIR)
        now = time.time()
        self.t0 = (int(now) // config.GOP_SECONDS + 1) * config.GOP_SECONDS
        self.encoder.write_epoch(self.t0, R)
        time.sleep(max(0.0, self.t0 - time.time()))
        self.asrun.log("engine_start", None, ts=self.t0, scan=config.SCAN, fps=config.FPS, standin=True)
        log.info("on air at %.3f (%dx%d, %d fps render, scan=%s)", self.t0, W, H, R, config.SCAN)
        while True:
            t = self.t0 + self.frame_no / R
            with self.lock:
                v, a = self._frame(t)
            try:
                self.encoder.write(v, a)
            except BrokenPipeError:
                log.error("encoder died; exiting so the container restarts")
                os._exit(1)
            self.frame_no += 1
            nxt = self.t0 + self.frame_no / R
            lag = time.time() - nxt
            if lag > 0.1:
                self.late += 1
                self.max_lag = max(self.max_lag, lag)
            else:
                time.sleep(max(0.0, -lag))

    def status(self):
        now = time.time()
        it = self.cur_item or {}
        nxt = self.playlist.next_after(now)
        return {
            "engine": "stand-in (ffmpeg); not the in-house engine",
            "standin": True,
            "time": now,
            "mode": (self.override or {}).get("kind", "schedule"),
            "hold": {k: (self.override or {}).get(k) for k in ("since", "until")} if (self.override or {}).get("kind") == "hold" else None,
            "rescue": {"active": self.rescue_reason is not None, "reason": self.rescue_reason, "since": self.rescue_since,
                       "clip": self.rescue_title, "clips": [c["title"] for c in self.playlist.rescue]},
            "on_air": {k: it.get(k) for k in ("id", "title", "role", "start", "slot", "media_id")} if it else None,
            "next": {k: nxt.get(k) for k in ("id", "title", "role", "start", "slot", "media_id", "kind", "live_path")} if nxt else None,
            "playlist_source": self.playlist.source,
            "playlist_epoch": self.playlist.epoch,
            "regions": self.playlist.regions,
            "cached_until": self.playlist.cached_until(),
            "frame_no": self.frame_no,
            "behind_s": round(now - (self.t0 + self.frame_no / R), 3) if self.t0 else None,
            "late_frames": self.late,
            "max_lag_s": round(self.max_lag, 3),
            "render_fps": R, "scan": config.SCAN, "resolution": f"{W}x{H}",
            "encoder_alive": self.encoder.alive() if self.encoder else False,
            "graphics": self.graphics.state,
            "pending_break": self.pending_break,
            "break_slate": self.bslate,
            "secondary": self.sec.status(now),
            "recent_asrun": self.asrun.recent[-10:],
            "asrun_spooled": len(self.asrun.q),
            "uptime": now - self.started,
        }


def src_url(key, item):
    path = key[1] if key[0] == "live" else (item or {}).get("live_path", "live1")
    return LIVE_URL.format(path=path)


engine = Engine()
api = FastAPI(title="Stand-in playout engine")


@api.get("/status")
def status():
    return engine.status()


@api.post("/take_live")
def take_live(body: dict):
    return engine.take_live(body.get("path", "live1"))


@api.post("/return")
def ret():
    return engine.return_to_schedule()


@api.post("/graphics")
def graphics(body: dict):
    return engine.graphics.set(body)


@api.get("/break_slate")
def break_slate_get():
    return engine.bslate


@api.post("/break_slate")
def break_slate_set(body: dict):
    return engine.set_break_slate(body)


@api.post("/hold")
def hold(body: dict):
    return engine.hold(bool(body.get("on", True)))


@api.post("/take_next")
def take_next(body: dict):
    return engine.take_next(float(body["at"]), body.get("item_id"), body.get("slot"))


@api.post("/rescue")
def rescue(body: dict):
    return engine.rescue(bool(body.get("on", True)))


@api.post("/break")
def brk(body: dict):
    return engine.break_now(int(body.get("seconds", 30)))


def main():
    threading.Thread(target=lambda: uvicorn.run(api, host="0.0.0.0", port=8100, log_level="warning"),
                     daemon=True).start()
    engine.run()


if __name__ == "__main__":
    main()
