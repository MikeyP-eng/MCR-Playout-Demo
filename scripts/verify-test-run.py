#!/usr/bin/env python3
"""Check a finished test run against its run sheet, using the as-run log and the
monitor. Python 3 standard library only.

Usage:  python3 scripts/verify-test-run.py testpack/run-sheet-YYYYMMDD-HHMM.csv [--base http://localhost:8080]

Per test item: it started (as-run 'start'), on time (|deviation| <= 1 frame),
played its full length ('end' frames >= duration*fps - 1 frame) and, for the first
item of each ad break, emitted a SCTE-35 cue-out with the right break duration.
For the whole window: no 'gap' events, the corrupt clip T14 never aired, and the
monitor shows both mezzanine paths up with no new continuity errors."""
import argparse
import csv
import json
import sys
import urllib.request

ap = argparse.ArgumentParser()
ap.add_argument("sheet")
ap.add_argument("--base", default="http://localhost:8080")
a = ap.parse_args()
B = a.base.rstrip("/")
get = lambda p: json.load(urllib.request.urlopen(B + p, timeout=20))

rows = list(csv.DictReader(open(a.sheet)))
ids = {r["item_id"] for r in rows}
media = {m["id"]: m for m in get("/api/media")}
day = get("/api/days")["today"]
plan = {it["id"]: it for it in get(f"/api/days/{day}")["items"] if it["id"] in ids}
asrun = get(f"/api/asrun?day={day}")
fps = 25
frame = 1 / fps
by = {}
for e in asrun:
    by.setdefault((e.get("item_id"), e["event"]), []).append(e)

results = []


def check(name, ok, info=""):
    results.append(ok)
    print(f"{'PASS' if ok else 'FAIL'}  {name:58} {info}")


if not plan:
    sys.exit("None of the run sheet's items are in today's playlist (was the run on another day?)")
t0 = min(p["start"] for p in plan.values())
t1 = max(p["start"] + p["slot"] for p in plan.values())
for r in rows:
    it = plan.get(r["item_id"])
    label = f"{r['planned_start_local']} {r['title'][:38]}"
    if not it:
        check(label, False, "item no longer in the playlist")
        continue
    st = by.get((it["id"], "start"), [])
    en = by.get((it["id"], "end"), [])
    if not st:
        check(label, False, "never started (not aired yet?)")
        continue
    dev = st[0]["detail"].get("deviation", 0)
    info = f"dev {dev*1000:+.0f} ms"
    ok = abs(dev) <= frame + 1e-6
    if en and it.get("kind") == "clip":
        frames = en[0]["detail"].get("frames", 0)
        need = round(min(it["duration"], it["slot"]) * fps) - 1
        info += f", {frames} frames (need >= {need})"
        ok &= frames >= need
    elif not en:
        info += ", still on air"
    if it.get("break_duration"):
        cue = by.get((it["id"], "scte35_out"), [])
        if cue:
            info += f", SCTE-35 out {cue[0]['detail'].get('duration')} s id {cue[0]['detail'].get('splice_event_id')}"
            ok &= abs(float(cue[0]["detail"].get("duration", 0)) - it["break_duration"]) < 0.01
        else:
            info += ", NO SCTE-35 cue-out"
            ok = False
    check(label, ok, info)

gaps = [e for e in asrun if e["event"] == "gap" and t0 <= e["ts"] < t1]
check("no gaps (dead air / filler) during the run", not gaps, f"{len(gaps)} gap event(s)")
bad = [e for e in asrun if (media.get(e.get("media_id") or "") or {}).get("status") == "failed"]
check("corrupt clip T14 never aired", not bad)
try:
    s = get("/monitor/status")
    check("both mezzanine SRT paths up now", bool(s.get("dual_path_ok")))
    cc = {k: v.get("cc_errors") for k, v in s.get("mezzanine", {}).items()}
    check("mezzanine continuity errors (cumulative)", all(not v for v in cc.values()), json.dumps(cc))
    check("no active alarms", not s.get("alarms"), "; ".join(s.get("alarms") or []))
except Exception as e:
    check("monitor reachable", False, str(e))
print(f"\n{sum(results)} passed, {len(results) - sum(results)} failed")
sys.exit(0 if all(results) else 1)
