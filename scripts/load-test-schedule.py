#!/usr/bin/env python3
"""Load the MCR test pack into a running demo: upload the test clips through the
normal ingest API (normalise + QC), then insert the test schedule into today's
playlist through the normal schedule API. Python 3 standard library only.

Usage:
  python3 scripts/load-test-schedule.py                 # insert after the item on air
  python3 scripts/load-test-schedule.py --at 14:30      # insert at the first item boundary at/after 14:30 today
  python3 scripts/load-test-schedule.py --repeat 3      # run the schedule 3 times back to back
  python3 scripts/load-test-schedule.py --upload-only   # ingest the clips, don't touch the schedule
Options: --base http://localhost:8080  --clips testpack/clips  --schedule testpack/test-schedule.json

Writes testpack/run-sheet-<time>.csv with each test item's planned start (channel time zone)."""
import argparse
import csv
import datetime as dt
import json
import os
import sys
import time
import urllib.error
import urllib.request
import uuid
from zoneinfo import ZoneInfo

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ap = argparse.ArgumentParser()
ap.add_argument("--base", default="http://localhost:8080")
ap.add_argument("--clips", default=os.path.join(ROOT, "testpack", "clips"))
ap.add_argument("--schedule", default=os.path.join(ROOT, "testpack", "test-schedule.json"))
ap.add_argument("--at", help="HH:MM local (channel time zone) to insert at; default right after the item on air")
ap.add_argument("--repeat", type=int, default=1)
ap.add_argument("--upload-only", action="store_true")
a = ap.parse_args()
B = a.base.rstrip("/")


def call(method, path, body=None, ctype="application/json"):
    data = None
    if body is not None:
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
    req = urllib.request.Request(B + path, data=data, method=method, headers={"content-type": ctype} if data else {})
    try:
        with urllib.request.urlopen(req, timeout=600) as r:
            return json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e:
        sys.exit(f"{method} {path} failed: {e.code} {e.read().decode()[:300]}")


def upload(path, title, kind):
    bnd = uuid.uuid4().hex
    parts = []
    for k, v in (("title", title), ("kind", kind)):
        parts.append(f"--{bnd}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n".encode())
    parts.append(f"--{bnd}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{os.path.basename(path)}\"\r\n"
                 f"Content-Type: application/octet-stream\r\n\r\n".encode() + open(path, "rb").read() + b"\r\n")
    parts.append(f"--{bnd}--\r\n".encode())
    return call("POST", "/api/media/upload", b"".join(parts), f"multipart/form-data; boundary={bnd}")


clips = {c["id"]: c for c in json.load(open(os.path.join(a.clips, "clips.json")))}
sched = json.load(open(a.schedule))
health = call("GET", "/api/health")
TZ = ZoneInfo(health.get("tz") or "UTC")
print(f"Channel: {health.get('channel')}  region {health.get('region')} role {health.get('role')}  tz {health.get('tz')}")

# ------------------------------------------------------------ 1. ingest (re-uses clips already ingested)
media = {m["title"]: m for m in call("GET", "/api/media")}
ids, waiting = {}, {}
for cid, c in clips.items():
    title = f"[TEST] {cid} {c['title']}"
    m = media.get(title)
    if m and m["status"] in ("ready", "ingesting"):
        ids[cid] = m["id"]
        if m["status"] == "ingesting":
            waiting[cid] = m["id"]
        continue
    print(f"uploading {c['file']} as {c['kind']}")
    ids[cid] = upload(os.path.join(a.clips, c["file"]), title, c["kind"])["id"]
    waiting[cid] = ids[cid]
t_end = time.time() + 900
while waiting and time.time() < t_end:
    time.sleep(3)
    st = {m["id"]: m for m in call("GET", "/api/media")}
    for cid in list(waiting):
        if st[waiting[cid]]["status"] != "ingesting":
            del waiting[cid]
st = {m["id"]: m for m in call("GET", "/api/media")}
print("\nIngest results:")
ingest_ok = True
for cid in clips:
    m = st.get(ids[cid], {})
    exp = clips[cid].get("expect", "pass")  # pass | silence | black+silence | fail
    notes = m.get("notes") or ""
    if exp == "fail":
        ok = m.get("status") == "failed"
    else:
        ok = m.get("status") == "ready" and (
            "(pass)" in notes if exp == "pass" else
            "0 silence" not in notes and ("0 black" not in notes if "black" in exp else True))
    ingest_ok &= ok
    print(f"  {'PASS' if ok else 'FAIL'} {cid} expect {exp:13} got {m.get('status'):8} {m.get('duration', 0):7.2f}s  {notes.splitlines()[0][:80] if notes else ''}")
if a.upload_only:
    sys.exit(0 if ingest_ok else 1)

# ------------------------------------------------------------ 2. schedule
day = call("GET", "/api/days")["today"]
view = call("GET", f"/api/days/{day}")
after = None
if a.at:
    hh, mm = map(int, a.at.split(":"))
    d0 = view["day_start"]
    target = d0 + hh * 3600 + mm * 60
    prev = None
    for it in view["items"]:
        if it["start"] >= target and not it["locked"]:
            break
        prev = it
    after = prev["id"] if prev else None
else:
    locked = [it for it in view["items"] if it["locked"]]
    after = locked[-1]["id"] if locked else None

inserted = []  # (item_id, step)
for rep in range(a.repeat):
    for e in sched["items"]:
        if "clip" in e:
            body = {"media_id": ids[e["clip"]]}
        elif "break" in e:
            body = {"break": {"ad_ids": [ids[x] for x in e["break"]]}}
        else:
            body = {"live": e["live"]}
        if after:
            body["after_id"] = after
        before = {it["id"] for it in view["items"]}
        view = call("POST", f"/api/days/{day}/insert", body)
        new = [it for it in view["items"] if it["id"] not in before]
        if not new:
            sys.exit(f"insert of {e} did not add anything")
        for it in new:
            inserted.append((it["id"], e["step"], rep + 1))
        after = new[-1]["id"]

# ------------------------------------------------------------ 3. run sheet
steps = {i: (s, r) for i, s, r in inserted}
os.makedirs(os.path.join(ROOT, "testpack"), exist_ok=True)
sheet = os.path.join(ROOT, "testpack", f"run-sheet-{time.strftime('%Y%m%d-%H%M')}.csv")
first = last = None
with open(sheet, "w", newline="") as f:
    w = csv.writer(f)
    w.writerow(["planned_start_local", "repeat", "title", "role", "slot_s", "break_id", "test_step", "item_id", "observed_ok", "notes"])
    for it in view["items"]:
        if it["id"] in steps:
            s, r = steps[it["id"]]
            t = dt.datetime.fromtimestamp(it["start"], TZ).strftime("%H:%M:%S")
            first = first or t
            last = dt.datetime.fromtimestamp(it["start"] + it["slot"], TZ).strftime("%H:%M:%S")
            w.writerow([t, r, it["title"], it["role"], it["slot"], it.get("break_id", ""), s, it["id"], "", ""])
print(f"\nInserted {len(inserted)} playlist items into {day}: on air {first} to {last} (channel time, {TZ.key}).")
print(f"Run sheet: {sheet}")
sys.exit(0 if ingest_ok else 1)
