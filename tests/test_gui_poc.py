"""GUI POC end-to-end checks against a running demo (Library details, rescue, Take Next,
Hold, readiness, copy day, drag-and-drop reorder). Run inside the automation container,
which has the media volume and ffmpeg:

    docker compose exec automation-a python3 -m tests.test_gui_poc

It edits today's and the next days' playlists (adds and moves a few items), so run it on a
demo channel, not one you are showing."""
import os
import subprocess
import sys
import tempfile
import time

import httpx

from services.automation import library

BASE = os.environ.get("BASE", "http://nginx")
MEDIA_DIR = os.environ.get("MEDIA_DIR", "/media")
c = httpx.Client(base_url=BASE, timeout=30)
fails = 0


def check(name, cond, detail=""):
    global fails
    print(("PASS " if cond else "FAIL ") + name + (f"  ({detail})" if detail else ""), flush=True)
    fails += 0 if cond else 1


def get(p, **kw):
    r = c.get(p, **kw)
    r.raise_for_status()
    return r.json()


def post(p, body=None):
    r = c.post(p, json=body or {})
    if r.status_code >= 400:
        return {"_status": r.status_code, "_text": r.text}
    return r.json()


def status():
    return get("/api/control/status")


def wait_for(fn, timeout, step=0.5):
    end = time.time() + timeout
    while time.time() < end:
        v = fn()
        if v:
            return v
        time.sleep(step)
    return None


def asrun(event):
    return [a for a in get("/api/asrun") if a["event"] == event]


# ---------------------------------------------------------------- SCC parsing (offline)
good = "Scenarist_SCC V1.0\n\n00:00:01:00\t9420 9420 94ae 94ae 9452 9452 97a2 97a2 c1c2\n\n00:00:03;10\t942c 942c\n"
r = library.parse_scc(good)
check("SCC: valid file parses", r["ok"] and r["captions"] == 2 and r["first_tc"] == "00:00:01:00", r)
r = library.parse_scc("WEBVTT\n\n00:01.000 --> 00:02.000\nhello\n")
check("SCC: wrong header is rejected", not r["ok"] and "first line" in r["errors"][0], r["errors"][:1])
r = library.parse_scc("Scenarist_SCC V1.0\n\n00:00:05:00\t9420\n\n00:00:02:00\t942c\n")
check("SCC: timecode going backwards is flagged", not r["ok"] and "backwards" in " ".join(r["errors"]))

# ---------------------------------------------------------------- library details
media = get("/api/media")
prog = next(m for m in media if m["kind"] == "program")
check("Library: video details probed", (prog["meta"].get("video") or {}).get("codec") == "h264", prog["meta"].get("video"))
check("Library: poster frame", c.get(f"/api/media/{prog['id']}/poster").status_code == 200)
check("Library: proxy file supports range requests (Coming Up player)",
      c.get(f"/api/media/{prog['id']}/proxy", headers={"range": "bytes=0-99"}).status_code == 206)
check("Library: default rescue content flagged", any(m["meta"].get("rescue") for m in media))

with tempfile.TemporaryDirectory() as d:
    src = f"{d}/two-audio.mkv"
    subprocess.run(["ffmpeg", "-nostdin", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc2=s=640x360:r=25",
                    "-f", "lavfi", "-i", "sine=frequency=500", "-f", "lavfi", "-i", "sine=frequency=700",
                    "-map", "0:v", "-map", "1:a", "-map", "2:a", "-t", "6", "-c:v", "libx264", "-c:a", "aac",
                    "-metadata:s:a:0", "language=eng", "-metadata:s:a:1", "language=spa",
                    "-metadata:s:a:1", "title=Spanish", src], check=True)
    with open(src, "rb") as f:
        up = c.post("/api/media/upload", files={"file": ("two-audio.mkv", f)}, data={"title": "POC test clip", "kind": "program"}).json()
mid = up["id"]
m = wait_for(lambda: (lambda x: x if x["status"] != "ingesting" else None)(get(f"/api/media/{mid}")), 60)
tracks = m["meta"].get("audio_tracks", [])
check("Ingest keeps every audio track", len(tracks) == 2, [(t["language"], t["label"]) for t in tracks])
check("Ingest keeps track languages and titles", [t["language"] for t in tracks] == ["eng", "spa"] and tracks[1]["label"] == "Spanish")
check("Ingest still frame-exact (6 s = 150 frames)", abs(m["duration"] - 6.0) < 1e-6, m["duration"])
check("Source video type recorded", (m["meta"].get("source") or {}).get("video", {}).get("width") == 640)

r = c.put(f"/api/media/{mid}", json={"audio_tracks": [{"index": 0, "label": "English stereo"}], "title": "POC test clip (edited)"}).json()
check("Edit audio track label and title", r["meta"]["audio_tracks"][0]["label"] == "English stereo" and r["title"].endswith("(edited)"))

r = c.post(f"/api/media/{mid}/sidefile", files={"file": ("captions.scc", good.encode())}).json()
f = next(x for x in r["meta"]["side_files"] if x["name"] == "captions.scc")
check("SCC sidecar attached and validated", f["kind"] == "captions_scc" and f["captions"] == 2 and not f["errors"] and r["flags"]["captions"])
r = c.post(f"/api/media/{mid}/sidefile", files={"file": ("bad.scc", b"hello")}).json()
f = next(x for x in r["meta"]["side_files"] if x["name"] == "bad.scc")
check("Broken SCC sidecar flagged", bool(f["errors"]) and r["flags"]["caption_errors"])
r = c.post(f"/api/media/{mid}/sidefile", files={"file": ("notes.pdf", b"%PDF-1.4 test")}).json()
check("Other side file attached", any(x["name"] == "notes.pdf" and x["kind"] == "document" for x in r["meta"]["side_files"]))
check("Side file download", c.get(f"/api/media/{mid}/sidefile/captions.scc").content == good.encode())
r = c.delete(f"/api/media/{mid}/sidefile/bad.scc").json()
check("Side file removed", not any(x["name"] == "bad.scc" for x in r["meta"]["side_files"]))
r = c.post(f"/api/media/{mid}/sidefile", files={"file": ("../../etc/x.scc", good.encode())}).json()
check("Side file names are sanitised", any(x["name"] == "x.scc" for x in r["meta"]["side_files"]))

# ---------------------------------------------------------------- copy day / reorder (tomorrow and later)
days = get("/api/days")
d1 = days["days"][days["days"].index(days["today"]) + 1]
d3 = time.strftime("%Y-%m-%d", time.localtime(time.mktime(time.strptime(d1, "%Y-%m-%d")) + 2 * 86400 + 7200))
src_items = get(f"/api/days/{d1}")["items"]
r = post(f"/api/days/{d1}/copy", {"to": [d3]})
dst_items = get(f"/api/days/{d3}")["items"]
check("Copy day: same running order", [i["title"] for i in src_items] == [i["title"] for i in dst_items], r)
check("Copy day: new item ids", not ({i["id"] for i in src_items} & {i["id"] for i in dst_items}))
bs, bd = {i["break_id"] for i in src_items if i.get("break_id")}, {i["break_id"] for i in dst_items if i.get("break_id")}
check("Copy day: ad breaks get new break ids", bd and not (bs & bd) and len(bs) == len(bd))
check("Copy day: past days refused", post(f"/api/days/{d1}/copy", {"to": ["2020-01-01"]}).get("_status") == 409)

items = dst_items
blk0 = [i for i in items if i.get("break_id") == items[1].get("break_id")] if items[1].get("break_id") else [items[1]]
target = next(i for i in items[len(blk0) + 1:] if not i.get("break_id"))
r = post(f"/api/days/{d3}/reorder", {"id": items[1]["id"], "after_id": target["id"]})
new = [i["id"] for i in get(f"/api/days/{d3}")["items"]]
k = new.index(target["id"])
check("Drag and drop: block moved after the drop target", new[k + 1:k + 1 + len(blk0)] == [b["id"] for b in blk0], f"{len(blk0)} item(s)")
r = post(f"/api/days/{d3}/reorder", {"id": items[1]["id"], "after_id": None})
check("Drag and drop: move to first editable position", get(f"/api/days/{d3}")["items"][0]["id"] == items[1]["id"])
cur = get(f"/api/days/{d3}")["items"]
x = next(n for n, i in enumerate(cur) if not i.get("break_id") and n > 0)
post(f"/api/days/{d3}/insert", {"after_id": cur[x]["id"], "media_id": mid})
check("Drag and drop: library item inserted at drop point", get(f"/api/days/{d3}")["items"][x + 1].get("media_id") == mid)

# ---------------------------------------------------------------- manual rescue
r = post("/api/control/rescue", {"on": True})
s = wait_for(lambda: (lambda x: x if x["rescue"]["active"] else None)(status()), 5)
check("Rescue now: rescue content on air", s and s["mode"] == "rescue" and s["rescue"]["clip"], s and s["rescue"])
time.sleep(2)
post("/api/control/rescue", {"on": False})
s = wait_for(lambda: (lambda x: x if not x["rescue"]["active"] else None)(status()), 5)
check("End rescue: back to the schedule", s and s["mode"] == "schedule")
check("As-run logs rescue start and end", wait_for(lambda: asrun("rescue_start") and asrun("rescue_end"), 8))


# ---------------------------------------------------------------- Take Next
def on_air_plain(lo=3, hi=1e9):
    s = status()
    n = s["on_air"] or {}
    if s["mode"] == "schedule" and n.get("role") in ("program", "filler", "live") and n.get("slot") and \
            lo < n["start"] + n["slot"] - s["time"] < hi:
        return s
    return None


s = wait_for(lambda: on_air_plain(lo=6), 240)
if not s:
    check("Take Next: found a non-break item on air", False)
else:
    before = s["on_air"]
    nxt = s["next"]
    t0 = time.time()
    r = post("/api/control/take_next")
    check("Take Next accepted, at a GOP boundary 2-4 s ahead", r.get("ok") and r["at"] % 2 == 0 and 2 <= r["at"] - t0 < 4.1, r)
    time.sleep(max(0, r["at"] - time.time()) + 1.0)
    s2 = status()
    check("Take Next: next item on air at the boundary", s2["on_air"]["id"] == nxt["id"], (s2["on_air"]["title"], nxt["title"]))
    st = wait_for(lambda: [a for a in asrun("start") if a["item_id"] == nxt["id"]], 8)
    check("Take Next: as-run start is on time (planned = new time)", st and abs(st[-1]["ts"] - st[-1]["planned_start"]) < 0.05,
          st and round(st[-1]["ts"] - st[-1]["planned_start"], 3))
    check("Take Next: earlier item trimmed in the playlist", r["slot_change"] < 0, r["slot_change"])

# ---------------------------------------------------------------- Hold, then Take Next
s = wait_for(lambda: on_air_plain(lo=3, hi=25), 240)
if not s:
    check("Hold: found a short non-break item on air", False)
else:
    held = s["on_air"]
    end = held["start"] + held["slot"]
    r = post("/api/control/hold", {"on": True})
    check("Hold accepted", r.get("ok") and r.get("mode") == "hold", r)
    time.sleep(max(0, end - time.time()) + 3)
    s2 = status()
    check("Hold: held item stays on air past its scheduled end", s2["mode"] == "hold" and s2["on_air"]["id"] == held["id"], s2["on_air"]["title"])
    nxt = c.get("/api/days/" + get("/api/days")["today"]).json()["items"]
    ids = [i["id"] for i in nxt]
    want = ids[ids.index(held["id"]) + 1]
    r = post("/api/control/take_next")
    check("Hold + Take Next: held item extended", r.get("ok") and r["slot_change"] > 0, r)
    time.sleep(max(0, r["at"] - time.time()) + 1.0)
    s3 = status()
    check("Hold + Take Next: next item on air, hold released", s3["mode"] == "schedule" and s3["on_air"]["id"] == want, s3["on_air"]["title"])
    st = wait_for(lambda: [a for a in asrun("start") if a["item_id"] == want], 8)
    check("Hold + Take Next: as-run start on time", st and abs(st[-1]["ts"] - st[-1]["planned_start"]) < 0.05)

# ---------------------------------------------------------------- automatic rescue: media missing on disk
today = get("/api/days")["today"]
s = wait_for(lambda: on_air_plain(lo=8), 240)
r = post(f"/api/days/{today}/insert", {"after_id": s["on_air"]["id"], "media_id": mid})
it = next(i for i in r["items"] if i.get("media_id") == mid and i["start"] > time.time())
os.rename(f"{MEDIA_DIR}/library/{mid}.mp4", f"{MEDIA_DIR}/library/{mid}.hidden")
try:
    rd = get("/api/readiness?hours=1")
    row = next((i for i in rd["items"] if i["id"] == it["id"]), None)
    check("Readiness: missing media file is 'not ready'", row and row["status"] == "fail", row and row["checks"])
    live = [i for i in rd["items"] if i["role"] == "live"]
    check("Readiness: live window checks the MediaMTX source", not live or any("live source" in c["text"] for c in live[0]["checks"]),
          live and live[0]["checks"])
    time.sleep(max(0, it["start"] - time.time()) + 2)
    s = status()
    check("Auto rescue on missing media", s["rescue"]["active"] and "media unavailable" in (s["rescue"]["reason"] or ""), s["rescue"])
    time.sleep(max(0, it["start"] + it["slot"] - time.time()) + 1.5)
    s = status()
    check("Rescue ends when the next item starts", not s["rescue"]["active"], s["rescue"])
    ev = wait_for(lambda: [a for a in asrun("rescue_start") if "media unavailable" in a["detail"].get("reason", "")], 8)
    check("As-run records the automatic rescue and its reason", bool(ev))
finally:
    os.rename(f"{MEDIA_DIR}/library/{mid}.hidden", f"{MEDIA_DIR}/library/{mid}.mp4")

print(f"\n{'ALL PASSED' if not fails else f'{fails} FAILED'}")
sys.exit(1 if fails else 0)
