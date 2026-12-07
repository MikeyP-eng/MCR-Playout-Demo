"""Automation service: schedule, media library, as-run, EPG, operator GUI and the
control API. Runs once per region (automation-a, automation-b)."""
import csv
import io
import json
import logging
import os
import subprocess
import threading
import time
import uuid

import httpx
from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles

from services.common import config
from services.common.config import env
from . import epg, events as sec, scheduler
from .adapters import make_adapter
from .replication import Replicator
from .store import Store

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)
log = logging.getLogger("automation")

REGION = env("REGION", "A")
DATA_DIR = env("DATA_DIR", "/data")
MEDIA_DIR = env("MEDIA_DIR", "/media")
os.makedirs(DATA_DIR, exist_ok=True)
os.makedirs(f"{MEDIA_DIR}/library", exist_ok=True)
os.makedirs(f"{MEDIA_DIR}/incoming", exist_ok=True)

store = Store(f"{DATA_DIR}/automation-{REGION}.db")
repl = Replicator(store, REGION, env("PEER_URL", "http://automation-b:8000"),
                  env("PREFERRED_LEADER", "false").lower() == "true")
adapter = make_adapter()
app = FastAPI(title=f"MCR automation (region {REGION})")
WEB = os.path.join(os.path.dirname(__file__), "web")


# ---------------------------------------------------------------- startup
def seed_library():
    """Import demo media written by the mediagen job (JSON sidecar per file)."""
    if store.list_media():
        return
    lib = f"{MEDIA_DIR}/library"
    for f in sorted(os.listdir(lib)):
        if f.endswith(".json"):
            m = json.load(open(os.path.join(lib, f)))
            store.put_media(m)
    log.info("seeded %d media items", len(store.list_media()))


def housekeeping():
    while True:
        try:
            if repl.is_leader():
                made = scheduler.ensure_days(store)
                if made:
                    log.info("auto-filled playlists for %s", made)
        except Exception as e:
            log.warning("housekeeping: %s", e)
        time.sleep(15)


def normalize_schedules():
    """One-off on start: re-lay ad breaks with frame-exact ad slots. Today and earlier keep
    each break's total (nothing on air moves; any spare time shows the break slate);
    later days get tight breaks."""
    media = {m["id"]: m for m in store.list_media()}
    today = scheduler.today()
    for day in store.list_days():
        items = store.get_day(day) or []
        if not any(i.get("break_id") for i in items):
            continue
        new = scheduler.normalize_day([dict(i) for i in items], media, keep_windows=day <= today)
        if new != items:
            store.put_day(day, new)
            log.info("re-laid ad breaks for %s", day)


@app.on_event("startup")
def _startup():
    seed_library()
    try:
        if repl.is_leader():
            normalize_schedules()
    except Exception as e:
        log.warning("schedule normalise: %s", e)
    repl.start()
    threading.Thread(target=housekeeping, daemon=True).start()


# ---------------------------------------------------------------- write forwarding
@app.middleware("http")
async def forward_writes(request: Request, call_next):
    """A follower forwards operator writes to the leader so the GUI works from either region."""
    p = request.url.path
    if (request.method in ("POST", "PUT", "DELETE") and p.startswith("/api/")
            and not p.startswith("/api/replica/") and not repl.is_leader()
            and repl.peer and repl.peer.get("role") == "leader" and repl.state()["peer_ok"]):
        body = await request.body()
        async with httpx.AsyncClient(timeout=30) as c:
            r = await c.request(request.method, f"{repl.peer_url}{p}", params=request.query_params,
                                content=body, headers={"content-type": request.headers.get("content-type", "")})
        return Response(r.content, status_code=r.status_code, media_type=r.headers.get("content-type"))
    if request.method in ("POST", "PUT", "DELETE") and p.startswith("/api/") and not p.startswith("/api/replica/") \
            and p != "/api/asrun" and not repl.is_leader():
        return JSONResponse({"error": f"region {REGION} is {repl.role}; no reachable leader"}, status_code=409)
    return await call_next(request)


# ---------------------------------------------------------------- health / replication
@app.get("/api/health")
def health():
    return {**repl.state(), "time": time.time(), "tz": config.TZ, "channel": config.CHANNEL_NAME}


@app.get("/api/replica/state")
def replica_state():
    return repl.state()


@app.get("/api/replica/snapshot")
def replica_snapshot():
    return store.snapshot()


@app.post("/api/replica/promote")
def replica_promote():
    repl.promote("manual switchover by operator")
    return repl.state()


# ---------------------------------------------------------------- media library
@app.get("/api/media")
def media_list():
    return store.list_media()


def probe_duration(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path],
                         capture_output=True, text=True)
    return float(out.stdout.strip() or 0)


def probe_frames(path):
    """Video frame count (counted from packets, so it does not trust container duration)."""
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-count_packets",
                          "-show_entries", "stream=nb_read_packets", "-of", "csv=p=0", path],
                         capture_output=True, text=True)
    try:
        return int(out.stdout.strip().split(",")[0])
    except ValueError:
        return 0


def has_audio(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "a", "-show_entries", "stream=index",
                          "-of", "csv=p=0", path], capture_output=True, text=True)
    return bool(out.stdout.strip())


def qc(path):
    """Automatic QC on ingest: black frames (>= 1 s) and silence (>= 2 s)."""
    err = subprocess.run(["ffmpeg", "-nostdin", "-i", path, "-vf", "blackdetect=d=1:pix_th=0.10",
                          "-af", "silencedetect=n=-50dB:d=2", "-f", "null", "-"],
                         capture_output=True, text=True).stderr
    black = err.count("black_start:")
    silence = err.count("silence_start:")
    return f"QC: {black} black segment(s) >= 1 s, {silence} silence(s) >= 2 s" + ("" if black or silence else " (pass)")


def ingest(mid, src):
    """Normalise to the house format so the player never has to cope with odd files."""
    dst = f"{MEDIA_DIR}/library/{mid}.mp4"
    W, H, F = config.WIDTH, config.HEIGHT, config.FPS
    vf = f"scale={W}:{H}:force_original_aspect_ratio=decrease,pad={W}:{H}:(ow-iw)/2:(oh-ih)/2,fps={F},format=yuv420p"
    # Frame-exact conform: the library copy has exactly N frames at the house rate and
    # audio trimmed/padded to the same length, so the on-air slot equals the source length
    # (before this, AAC priming made clips 10-20 ms long and ad slots rounded up 2 s).
    n = scheduler.frames_of(probe_duration(src))
    exact = f"{n / F:.6f}"
    cmd = ["ffmpeg", "-nostdin", "-y", "-loglevel", "error", "-i", src]
    if has_audio(src):
        amap = ["-map", "0:v:0", "-map", "0:a:0"]
    else:
        cmd += ["-f", "lavfi", "-i", f"anullsrc=r={config.AUDIO_RATE}:cl=stereo"]
        amap = ["-map", "0:v:0", "-map", "1:a:0"]
    cmd += amap + ["-frames:v", str(n), "-af", f"apad,atrim=end={exact}", "-t", exact, "-vf", vf, "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-g", str(F * 2),
                   "-c:a", "aac", "-b:a", "192k", "-ar", str(config.AUDIO_RATE), "-ac", "2",
                   "-movflags", "+faststart", dst]
    m = store.get_media(mid)
    try:
        subprocess.run(cmd, check=True, capture_output=True)
        got = probe_frames(dst) or n
        m.update(status="ready", filename=f"library/{mid}.mp4", duration=got / F,
                 notes=qc(dst) + ("" if got == n else f"; conform gave {got} frames, expected {n}"))
    except subprocess.CalledProcessError as e:
        m.update(status="failed", notes=(e.stderr or b"").decode()[-300:])
    store.put_media(m)
    try:
        os.remove(src)
    except OSError:
        pass


@app.post("/api/media/upload")
async def media_upload(file: UploadFile = File(...), title: str = Form(""), kind: str = Form("program")):
    if kind not in ("program", "ad", "filler", "slate"):
        raise HTTPException(400, "kind must be program, ad, filler or slate")
    mid = uuid.uuid4().hex[:12]
    src = f"{MEDIA_DIR}/incoming/{mid}_{os.path.basename(file.filename or 'upload')}"
    with open(src, "wb") as f:
        while chunk := await file.read(1 << 20):
            f.write(chunk)
    store.put_media({"id": mid, "title": title or file.filename, "kind": kind, "filename": None,
                     "duration": 0, "status": "ingesting"})
    threading.Thread(target=ingest, args=(mid, src), daemon=True).start()
    return {"id": mid, "status": "ingesting"}


@app.delete("/api/media/{mid}")
def media_delete(mid: str):
    store.delete_media(mid)
    return {"ok": True}


# ---------------------------------------------------------------- schedule
def day_view(day):
    items = store.get_day(day) or []
    t = scheduler.day_start(day)
    lock = scheduler.locked_until()
    out = []
    for it in items:
        e = dict(it, start=t, locked=t < lock)
        out.append(e)
        t = round(t + it["slot"], 6)
    return {"day": day, "items": out, "day_start": scheduler.day_start(day),
            "day_length": scheduler.day_length(day), "total": t - scheduler.day_start(day)}


@app.get("/api/days")
def days():
    return {"today": scheduler.today(), "days": store.list_days()}


@app.get("/api/days/{day}")
def day_get(day: str):
    return day_view(day)


def _locked_count(day, items):
    t, n, lock = scheduler.day_start(day), 0, scheduler.locked_until()
    for it in items:
        if t + it["slot"] > lock:  # the on-air item is locked too
            if t < lock:
                n += 1
            break
        n += 1
        t = round(t + it["slot"], 6)
    return n


def _edit(day, fn):
    items = store.get_day(day) or []
    nlock = _locked_count(day, items)
    head, tail = items[:nlock], items[nlock:]
    tail = fn(tail)
    store.put_day(day, head + tail)
    return day_view(day)


def _media_or_404(mid):
    m = store.get_media(mid)
    if not m or m["status"] != "ready":
        raise HTTPException(404, "media not ready")
    return m


@app.post("/api/days/{day}/insert")
def day_insert(day: str, body: dict):
    """body: {after_id?, media_id? | live:{title,path,seconds}? | break:{ad_ids:[...]}}"""
    if body.get("media_id"):
        new = [scheduler.make_item(_media_or_404(body["media_id"]))]
    elif body.get("live"):
        lv = body["live"]
        new = [scheduler.make_live(lv.get("title", "Live"), lv.get("path", "live1"), int(lv.get("seconds", 120)))]
    elif body.get("break"):
        new = scheduler.make_break([_media_or_404(a) for a in body["break"]["ad_ids"]])
    else:
        raise HTTPException(400, "nothing to insert")

    def fn(tail):
        idx = 0
        if body.get("after_id"):
            ids = [i["id"] for i in tail]
            if body["after_id"] in ids:
                idx = ids.index(body["after_id"]) + 1
        # never split an ad break: move the insertion point to the end of the break
        while 0 < idx < len(tail) and tail[idx].get("break_id") and \
                tail[idx].get("break_id") == tail[idx - 1].get("break_id"):
            idx += 1
        return tail[:idx] + new + tail[idx:]
    return _edit(day, fn)


@app.post("/api/days/{day}/delete")
def day_delete(day: str, body: dict):
    def fn(tail):
        target = next((i for i in tail if i["id"] == body["id"]), None)
        if not target:
            raise HTTPException(409, "item is on air, locked or unknown")
        bid = target.get("break_id")
        if bid and target.get("break_duration"):  # deleting the cue-out deletes the whole break
            return [i for i in tail if i.get("break_id") != bid]
        out = [i for i in tail if i["id"] != body["id"]]
        if bid:  # re-lay the break: exact ad lengths, slate tail to the GOP grid, cue-out duration
            k = next((n for n, i in enumerate(out) if i.get("break_id") == bid), None)
            if k is not None:
                j = k
                while j < len(out) and out[j].get("break_id") == bid:
                    j += 1
                out = out[:k] + scheduler.close_break(out[k:j]) + out[j:]
        return out
    return _edit(day, fn)


@app.post("/api/days/{day}/move")
def day_move(day: str, body: dict):
    """Move an item (or its whole ad break) one position up or down; breaks stay intact."""
    def fn(tail):
        blocks = []
        for it in tail:
            if blocks and it.get("break_id") and blocks[-1][-1].get("break_id") == it.get("break_id"):
                blocks[-1].append(it)
            else:
                blocks.append([it])
        i = next((k for k, b in enumerate(blocks) if any(x["id"] == body["id"] for x in b)), None)
        if i is None:
            raise HTTPException(409, "item is on air, locked or unknown")
        j = i + (1 if body.get("dir") == "down" else -1)
        if 0 <= j < len(blocks):
            blocks[i], blocks[j] = blocks[j], blocks[i]
        return [x for b in blocks for x in b]
    return _edit(day, fn)


@app.post("/api/days/{day}/regenerate")
def day_regenerate(day: str):
    media = [m for m in store.list_media() if m["status"] == "ready"]

    def fn(tail):
        items = store.get_day(day) or []
        used = sum(i["slot"] for i in items[:len(items) - len(tail)])
        fresh, total = [], used
        for it in scheduler.fill_template(media, day):
            if total >= scheduler.day_length(day):
                break
            fresh.append(it)
            total += it["slot"]
        return fresh
    return _edit(day, fn)


@app.get("/api/playlist")
def playlist(days: int = 3):
    """Flat, absolute-timed playlist (yesterday to today+days-1) for the player's local cache."""
    ds = [scheduler.today(k) for k in range(-1, days)]
    flat = scheduler.flatten(store, ds)
    return {"generated": time.time(), "region": REGION, "epoch": repl.epoch, "role": repl.role,
            "data_version": store.get_meta("data_version", 0), "items": flat,
            "events": scheduler.event_occurrences(store, flat)}


# ---------------------------------------------------------------- secondary events (PRD phase 1/2)
def _asset_info(asset_id):
    """(title, frames, is_live) of a primary asset: a library clip or live:<path>."""
    if asset_id.startswith("live:"):
        return f"Live window ({asset_id[5:]})", None, True
    m = store.get_media(asset_id)
    if not m:
        raise HTTPException(404, "unknown primary asset")
    return m["title"], scheduler.frames_of(m["duration"]) if m.get("duration") else None, False


def _markers(asset_id):
    return {m["id"]: m["frames"] for m in store.get_markers(asset_id)}


def _event_view(asset_id, evs):
    title, frames, live = _asset_info(asset_id)
    # live: preview against a nominal 1 h window; on air the scheduled slot is used
    calc_frames = frames if not live else 3600 * config.FPS
    res = sec.resolve(evs, calc_frames, _markers(asset_id), config.FPS)
    F = config.FPS
    rows = []
    for ev in evs:
        r = res[ev["id"]]
        rows.append({**ev, "state": sec.state_of(ev, r), "errors": r["errors"], "warnings": r["warnings"],
                     "calc": None if r["start"] is None else {
                         "start": sec.fmt_tc(r["start"], F), "stop": sec.fmt_tc(r["stop"], F),
                         "duration": sec.fmt_tc(r["duration"], F, signed=False) if r["duration"] >= 0 else sec.fmt_tc(r["duration"], F),
                         "start_frames": r["start"], "stop_frames": r["stop"]}})
    return {"asset_id": asset_id, "title": title, "live": live, "fps": F, "frames": frames,
            "duration_tc": sec.fmt_tc(frames, F) if frames else None,
            "markers": store.get_markers(asset_id), "events": rows,
            "types": {k: {"resource": v[0], "priority": v[1]} for k, v in sec.EVENT_TYPES.items()},
            "ref_types": sec.REF_TYPES, "late_policies": sec.LATE_POLICIES}


@app.get("/api/events")
def events_list(asset_id: str):
    return _event_view(asset_id, store.list_events(asset_id))


def _clean_event(body):
    ev = {k: body.get(k) for k in ("id", "asset_id", "name", "type", "start_ref", "start_offset", "stop_ref",
                                   "stop_offset", "params", "priority", "enabled", "late_policy", "lead_time",
                                   "allow_outside", "metadata")}
    ev["id"] = ev["id"] or sec.new_id()
    ev["enabled"] = ev["enabled"] is not False
    ev["late_policy"] = ev["late_policy"] or "execute"
    ev["params"] = ev["params"] or {}
    if ev["priority"] in (None, ""):
        ev.pop("priority")
    if not ev.get("asset_id"):
        raise HTTPException(400, "asset_id is required (primary asset)")
    return {k: v for k, v in ev.items() if v is not None}


@app.post("/api/events/calc")
def events_calc(body: dict):
    """Preview: calculated start/stop/duration and validation for an unsaved event (FR-030)."""
    ev = _clean_event(body)
    others = [e for e in store.list_events(ev["asset_id"]) if e["id"] != ev["id"]]
    v = _event_view(ev["asset_id"], others + [ev])
    return next(r for r in v["events"] if r["id"] == ev["id"])


@app.post("/api/events")
def events_save(body: dict):
    ev = _clean_event(body)
    before = store.get_event(ev["id"])
    store.put_event(ev)
    store.add_audit("event_update" if before else "event_create", ev["id"], {"before": before, "after": ev})
    return events_list(ev["asset_id"])


@app.post("/api/events/{eid}/enable")
def events_enable(eid: str, body: dict):
    ev = store.get_event(eid)
    if not ev:
        raise HTTPException(404, "unknown event")
    ev["enabled"] = bool(body.get("enabled", True))
    store.put_event(ev)
    store.add_audit("event_enable" if ev["enabled"] else "event_disable", eid, {"after": ev})
    return events_list(ev["asset_id"])


@app.delete("/api/events/{eid}")
def events_delete(eid: str):
    ev = store.get_event(eid)
    if not ev:
        raise HTTPException(404, "unknown event")
    store.delete_event(eid)
    store.add_audit("event_delete", eid, {"before": ev})
    return events_list(ev["asset_id"])


@app.put("/api/markers/{asset_id}")
def markers_put(asset_id: str, body: dict):
    """body: {markers: [{id?, name, tc}]}; tc in any offset format, measured from asset start."""
    _asset_info(asset_id)
    out = []
    for m in body.get("markers", []):
        try:
            frames = sec.parse_offset(m.get("tc"), config.FPS)
        except ValueError as e:
            raise HTTPException(400, f"marker {m.get('name')}: {e}")
        out.append({"id": m.get("id") or "mk-" + uuid.uuid4().hex[:8], "name": m.get("name") or "marker",
                    "tc": sec.fmt_tc(frames, config.FPS), "frames": frames})
    before = store.get_markers(asset_id)
    store.put_markers(asset_id, sorted(out, key=lambda m: m["frames"]))
    store.add_audit("markers_update", asset_id, {"before": before, "after": out})
    return events_list(asset_id)


@app.get("/api/audit")
def audit(target: str | None = None):
    return store.list_audit(target)


@app.get("/api/events/upcoming")
def events_upcoming(hours: float = 6):
    """Calculated wall-clock occurrences on the schedule (what the engine will run)."""
    now = time.time()
    flat = scheduler.flatten(store, [scheduler.today(k) for k in range(-1, 2)])
    return [o for o in scheduler.event_occurrences(store, flat) if o["stop"] >= now - 60 and o["cue_time"] <= now + hours * 3600]


# ---------------------------------------------------------------- as-run
@app.post("/api/asrun")
def asrun_add(events: list[dict]):
    store.add_asrun(events, REGION)
    return {"ok": True, "n": len(events)}


def _asrun_day(day):
    s = scheduler.day_start(day)
    return store.list_asrun(s, s + scheduler.day_length(day))


@app.get("/api/asrun")
def asrun_get(day: str | None = None):
    return _asrun_day(day or scheduler.today())


@app.get("/api/asrun.csv")
def asrun_csv(day: str | None = None):
    rows = _asrun_day(day or scheduler.today())
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["time_utc", "event", "title", "kind", "planned_start_utc", "deviation_s", "duration_s", "media_id", "item_id", "detail"])
    for r in rows:
        ps = r.get("planned_start")
        w.writerow([time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(r["ts"])) + f".{int(r['ts'] % 1 * 1000):03d}Z",
                    r["event"], r["title"], r["kind"],
                    time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(ps)) if ps else "",
                    f"{r['ts'] - ps:.3f}" if ps and r["event"] in ("start", "scte35_out") else "", r["duration"], r["media_id"], r["item_id"],
                    json.dumps(r["detail"])])
    return PlainTextResponse(buf.getvalue(), media_type="text/csv",
                             headers={"content-disposition": f"attachment; filename=asrun-{day or scheduler.today()}.csv"})


# ---------------------------------------------------------------- EPG
@app.get("/epg.xml")
def epg_xml():
    ds = [scheduler.today(k) for k in range(0, 3)]
    return Response(epg.build(store, ds), media_type="application/xml")


# ---------------------------------------------------------------- operator control (via adapter)
@app.get("/api/control/status")
def control_status():
    try:
        return adapter.status()
    except Exception as e:
        raise HTTPException(502, f"engine unreachable: {e}")


@app.post("/api/control/take_live")
def control_take_live(body: dict):
    return adapter.take_live(body.get("path", "live1"))


@app.post("/api/control/return")
def control_return():
    return adapter.return_to_schedule()


@app.post("/api/control/graphics")
def control_graphics(body: dict):
    return adapter.graphics(body)


@app.post("/api/control/break")
def control_break(body: dict):
    return adapter.break_now(int(body.get("seconds", 30)))


@app.get("/api/control/break_slate")
def control_break_slate_get():
    return adapter.break_slate(None)


@app.post("/api/control/break_slate")
def control_break_slate(body: dict):
    """body: {title?, subtitle?, media_id? (a library clip of kind slate/filler/ad; null for the text slate)}"""
    cmd = {"title": body.get("title"), "subtitle": body.get("subtitle")}
    if "media_id" in body:
        if body["media_id"]:
            m = _media_or_404(body["media_id"])
            cmd["filename"], cmd["media_title"] = m["filename"], m["title"]
        else:
            cmd["filename"] = None
    return adapter.break_slate({k: v for k, v in cmd.items() if v is not None or k == "filename"})


# ---------------------------------------------------------------- GUI
@app.get("/")
def index():
    return FileResponse(os.path.join(WEB, "index.html"), headers={"cache-control": "no-cache"})


app.mount("/static", StaticFiles(directory=WEB), name="static")
