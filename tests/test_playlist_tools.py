"""Playlist build tools (operator build-test findings 1 to 15) against a running demo:
ad pod picker, live window settings, multi-select delete, copy/paste, repeat until,
fill to time, hard starts, undo, pod editor, per-airing events and skips, live programme
events, EPG titles and grouping, day warnings. Run inside the automation container:

    docker compose exec automation-a python3 -m tests.test_playlist_tools

It rebuilds a day 5 days ahead, so nothing on air is touched."""
import os
import sys

import httpx

from services.automation import scheduler

BASE = os.environ.get("BASE", "http://nginx")
c = httpx.Client(base_url=BASE, timeout=60)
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


D = scheduler.today(5)
P = f"/api/days/{D}"
media = [m for m in get("/api/media") if m["status"] == "ready"]
ads = [m for m in media if m["kind"] == "ad"]
progs = [m for m in media if m["kind"] == "program"]
fillers = [m for m in media if m["kind"] == "filler"]

# start from an empty day
v = get(P)
if v["items"]:
    v = post(P + "/delete_many", {"ids": [i["id"] for i in v["items"]]})
check("Delete selected: many rows at once", v["items"] == [], len(v["items"]))
check("Day warnings: an empty day has no midnight warning", not v["warnings"], v["warnings"])
check("Day view gives the channel time zone", v.get("tz"), v.get("tz"))

# 1. ad pod picker
pod = [ads[-1]["id"], ads[0]["id"], ads[-1]["id"]]
v = post(P + "/insert", {"break": {"ad_ids": pod}})
brk = [i for i in v["items"] if i.get("break_id")]
check("Insert ad break uses the chosen ads, in order", [i["media_id"] for i in brk if i["role"] == "ad"] == pod,
      [i["title"] for i in brk])
check("Insert answers with the new rows' ids", v.get("inserted") == [i["id"] for i in brk], v.get("inserted"))
r = post(P + "/insert", {"break": {"ad_ids": []}})
check("An empty pod is refused", r.get("_status") == 400, r)

# 15/7 inserted ids drive the GUI's select-and-scroll; 2. live window settings
v = post(P + "/insert", {"after_id": brk[-1]["id"], "live": {"title": "Evening News", "path": "live2", "seconds": "00:30:00"}})
live = next(i for i in v["items"] if i["id"] == v["inserted"][0])
check("Insert live: title, input and length", (live["title"], live["live_path"], live["slot"]) == ("Evening News", "live2", 1800.0), live)
r = post(P + "/insert", {"live": {"seconds": "25:00:00"}})
check("Insert live: a length over 24 h is refused", r.get("_status") == 400, r)

# 1. pod editor on an existing break
v = post(P + "/break", {"id": brk[1]["id"], "ad_ids": [ads[0]["id"]]})
brk2 = [i for i in v["items"] if i.get("break_id") == brk[0]["break_id"]]
check("Pod editor: replaces the ads and keeps the break (cue) id", [i["media_id"] for i in brk2 if i["role"] == "ad"] == [ads[0]["id"]], brk2)
check("Pod editor: SCTE-35 duration is re-laid", brk2[0]["break_duration"] == sum(i["slot"] for i in brk2), brk2[0])

# 3. copy and paste, repeat until
v = post(P + "/paste", {"ids": [live["id"]], "after_id": live["id"], "times": 2})
pasted = [i for i in v["items"] if i["id"] in v["inserted"]]
check("Paste: two copies with new ids", len(pasted) == 2 and all(p["title"] == "Evening News" for p in pasted), len(pasted))
v = post(P + "/delete_many", {"ids": [p["id"] for p in pasted]})
first = v["items"][0]
v = post(P + "/paste", {"ids": [first["id"]], "after_id": live["id"]})
copy = [i for i in v["items"] if i["id"] in v["inserted"]]
check("Paste: a copied ad break gets a new break id (unique SCTE-35 cue)",
      copy and copy[0]["break_id"] != first["break_id"] and len(copy) == len(brk2), [i["title"] for i in copy])
v = post(P + "/delete_many", {"ids": [copy[0]["id"]]})
check("Delete selected: ticking the cue-out row deletes the whole break", not any(i["id"] in {x["id"] for x in copy} for i in v["items"]))

v = post(P + "/insert", {"after_id": live["id"], "media_id": progs[0]["id"]})
pid = v["inserted"][0]
v = post(P + "/repeat", {"ids": [pid], "until": "06:00:00", "fill": True})
check("Repeat until: copies the block as often as fits", v.get("repeated", 0) >= 1, v.get("repeated"))
last = v["items"][-1]
check("Repeat until + fill: the next row starts exactly at 06:00:00",
      abs(last["start"] + last["slot"] - v["day_start"] - 6 * 3600) < 0.001, scheduler.fmt_clock(last["start"] + last["slot"] - v["day_start"]))

# 4. fill to time, hard starts
v = post(P + "/fill", {"after_id": last["id"], "until": "09:00:00"})
last = v["items"][-1]
check("Fill to time: next row starts exactly at 09:00:00", abs(last["start"] + last["slot"] - v["day_start"] - 9 * 3600) < 0.001)
check("Fill to time: only grid-aligned slots", all(abs(i["slot"] / 2 - round(i["slot"] / 2)) < 1e-6 for i in v["items"] if not i.get("break_id")))
v = post(P + "/insert", {"after_id": last["id"], "media_id": progs[1 % len(progs)]["id"]})
hid = v["inserted"][0]
v = post(P + "/update_item", {"id": hid, "hard_start": "09:30:00", "epg_title": "Morning Film"})
w = [x for x in v["warnings"] if x["id"] == hid]
check("Hard start: early start is flagged", w and w[0]["level"] == "warn" and "early by 00:30:00" in w[0]["text"], w)
v = post(P + "/fix_hard_starts")
row = next(i for i in v["items"] if i["id"] == hid)
check("Fix hard starts: fills so the row starts exactly on time", abs(row["hard_start_delta"]) < 0.001 and hid in v["fixed"], row.get("hard_start_delta"))
v = post(P + "/update_item", {"id": hid, "hard_start": "09:00:00"})
v = post(P + "/fix_hard_starts")
check("Fix hard starts: a late row is reported, not moved", [x["id"] for x in v["late"]] == [hid], v["late"])
v = post(P + "/update_item", {"id": hid, "hard_start": None})

# 8. undo
n = len(v["items"])
v = post(P + "/delete", {"id": hid})
check("Delete removes the row", len(v["items"]) == n - 1)
v = post(P + "/undo")
check("Undo puts the deleted row back", any(i["id"] == hid for i in v["items"]) and len(v["items"]) == n, len(v["items"]))

# 9. midnight warnings
check("Day warnings: a short day is flagged", any(x["level"] == "warn" and "before midnight" in x["text"] for x in v["warnings"]), v["warnings"])
last = v["items"][-1]
v = post(P + "/fill", {"after_id": last["id"], "until": "24:00:00"})
check("Fill to 24:00:00 closes the day exactly", abs(v["end_delta"]) < 0.001 and not any("midnight" in x["text"] for x in v["warnings"]), v["end_delta"])
v = post(P + "/insert", {"after_id": v["items"][-1]["id"], "media_id": progs[0]["id"]})
check("Day warnings: running past midnight is a failure", any(x["level"] == "fail" and "past midnight" in x["text"] for x in v["warnings"]))
v = post(P + "/undo")
check("Undo after the overrun puts the day back to midnight", abs(v["end_delta"]) < 0.001, v["end_delta"])
tmpl = post(P + "/regenerate")
check("Refill from template ends exactly at midnight", abs(tmpl["end_delta"]) < 0.001, tmpl["end_delta"])
v = post(P + "/undo")
check("Undo after refill restores the built day", any(i["id"] == hid for i in v["items"]))

# 5/6. per-airing and live programme events (clear what an earlier run left behind)
for e in get("/api/events", params={"asset_id": "livetitle:Evening News"})["events"]:
    if e["name"] == "News bug":
        c.delete(f"/api/events/{e['id']}")
ev_lp = post("/api/events", {"asset_id": "livetitle:Evening News", "name": "News bug", "type": "logo",
                             "start_ref": {"type": "asset_start"}, "start_offset": "0s", "stop_ref": {"type": "asset_end"}, "stop_offset": "0s"})
ev_it = post("/api/events", {"asset_id": f"item:{live['id']}", "name": "Election lower third", "type": "lower_third",
                             "start_ref": {"type": "asset_start"}, "start_offset": "60s", "stop_ref": {"type": "asset_start"}, "stop_offset": "70s",
                             "params": {"title": "Results"}})
ie = get(f"{P}/item_events", params={"id": live["id"]})
names = {e["name"]: e for e in ie["events"]}
check("Per-airing view lists live-programme and airing-only events", {"News bug", "Election lower third"} <= set(names), list(names))
lp = get("/api/events", params={"asset_id": "livetitle:Evening News"})
check("Live programme preview uses the next window's real length", "00:30:00" in (lp.get("calc_note") or ""), lp.get("calc_note"))
v = post(P + "/update_item", {"id": live["id"], "event_skip": [names["News bug"]["id"]]})
ie = get(f"{P}/item_events", params={"id": live["id"]})
check("Skip an event on one airing", next(e for e in ie["events"] if e["name"] == "News bug")["skipped"])
pl = get("/api/playlist", params={"days": 6})
check("Playlist: the airing-only event runs; the skipped one does not",
      any(o.get("name") == "Election lower third" for o in pl["events"]) and
      not any(o.get("name") == "News bug" and abs(o["start"] - next(i for i in pl["items"] if i["id"] == live["id"])["start"]) < 1 for o in pl["events"]))
assets = get("/api/event_assets")["assets"]
check("Event assets include live inputs and live programme titles",
      any(a["id"] == "live:live2" for a in assets) and any(a["id"] == "livetitle:Evening News" for a in assets))
for e in [x for v_ in (ev_lp, ev_it) for x in v_.get("events", [])
          if x["name"] in ("News bug", "Election lower third")]:
    c.delete(f"/api/events/{e['id']}")  # POST /api/events answers with the asset's event list

# 12. overlap message names the winner
from services.automation import events as E  # noqa: E402
res = E.resolve([{"id": "a", "name": "a", "type": "logo", "start_ref": {"type": "asset_start"}, "start_offset": "0s",
                  "stop_ref": {"type": "asset_start"}, "stop_offset": "10s", "priority": 1},
                 {"id": "b", "name": "b", "type": "logo", "start_ref": {"type": "asset_start"}, "start_offset": "5s",
                  "stop_ref": {"type": "asset_start"}, "stop_offset": "15s", "priority": 5}], 25 * 60, {}, 25)
check("Overlap warning says which event wins", any("wins" in w for w in res["a"]["warnings"] + res["b"]["warnings"]),
      res["a"]["warnings"] + res["b"]["warnings"])

# 10. EPG titles and grouping
v = get(P)
ids = [i["id"] for i in v["items"] if i["role"] == "program"][:2]
post(P + "/set_many", {"ids": ids, "epg_title": "Film Double Bill"})
xml = c.get("/epg.xml").text
check("EPG uses the EPG title", "Film Double Bill" in xml)
check("EPG drops ads, idents and fillers", all(t not in xml for t in [a["title"] for a in ads[:1]]))

# round 2 findings
v = get(P)
brk = [i for i in v["items"] if i.get("break_id")]
mid = next((i for i in brk if not i.get("break_duration")), None)
if mid:
    r = post(P + "/update_item", {"id": mid["id"], "hard_start": "20:00"})
    check("R2-1: a hard start on a spot inside an ad break is refused", r.get("_status") == 400 and "ad break" in r.get("_text", ""), r)
r = post(P + "/insert", {"live": {"seconds": "abc"}})
check("R2-9: a bad live length gets a readable message", r.get("_status") == 400 and "not a length" in r.get("_text", ""), r)
r = post(P + "/update_item", {"id": v["items"][0]["id"], "hard_start": "ab:cd"})
check("R2-9: a bad hard start gets a readable message", r.get("_status") == 400 and "HH:MM" in r.get("_text", ""), r)
# R2-10: fill skips long programmes that don't fit, and clips taken out of automatic fill
pick = min(progs, key=lambda m: m["duration"])
items = scheduler.fill_items(media, scheduler.slot_for(pick["duration"]) + 2 * max(scheduler.slot_for(f["duration"]) for f in fillers))
check("R2-10: fill picks a programme that fits instead of a run of fillers", any(i["role"] == "program" for i in items),
      [i["title"] for i in items])
flagged = [dict(m, meta=dict(m.get("meta") or {}, no_fill=True)) if m["id"] == pick["id"] else m for m in media]
items = scheduler.fill_items(flagged, 4 * 3600)
check("R2-10: a clip taken out of automatic fill is not used by fill", all(i.get("media_id") != pick["id"] for i in items))
r = c.put(f"/api/media/{pick['id']}", json={"auto_fill": False})
ok = r.status_code == 200 and r.json()["meta"].get("no_fill") is True
c.put(f"/api/media/{pick['id']}", json={"auto_fill": True})
check("R2-10: Library can take a clip out of automatic fill and back", ok, r.text[:200])
# R2-6: events left on a deleted airing are listed and can be opened
it = next(i for i in get(P)["items"] if i["role"] == "program")
evr = post("/api/events", {"asset_id": f"item:{it['id']}", "name": "R2 orphan check", "type": "logo",
                           "start_ref": {"type": "asset_start"}, "start_offset": "0s", "stop_ref": {"type": "asset_start"}, "stop_offset": "5s"})
post(P + "/delete_many", {"ids": [it["id"]]})
assets = get("/api/event_assets")["assets"]
check("R2-6: events on a deleted airing are listed as orphans", any(a["id"] == f"item:{it['id']}" and a.get("group") == "orphan" for a in assets))
r = c.get("/api/events", params={"asset_id": f"item:{it['id']}"})
check("R2-6: an orphaned airing's events can be opened", r.status_code == 200, r.status_code)
for e in [x for x in evr.get("events", []) if x["name"] == "R2 orphan check"]:
    c.delete(f"/api/events/{e['id']}")
# R2-12: a deleted reference reads by name, not by id
res = E.resolve([{"id": "b", "name": "b", "type": "logo", "start_ref": {"type": "event_start", "event_id": "gone"}, "start_offset": "0s",
                  "stop_ref": {"type": "asset_start"}, "stop_offset": "10s"}], 25 * 60, {}, 25)
check("R2-12: a missing reference is explained without its id", res["b"]["errors"] and "gone" not in res["b"]["errors"][0], res["b"]["errors"])
# R2-14: readiness checks every day of the next week for midnight
rd = get("/api/readiness", params={"hours": 1})
check("R2-14: readiness checks the next 7 days end at midnight", any("midnight" in x["text"] for x in rd["channel"]), rd["channel"])
check("R2-14: this test day (left short or long) is named", any(D in x["text"] for x in rd["channel"]), rd["channel"])
# R2-11: taking a live input that has no signal is refused unless forced
r = post("/api/control/take_live", {"path": "no-such-input"})
check("R2-11: Take Live on an input with no signal is refused", r.get("_status") == 409 and "offline" in r.get("_text", ""), r)

print(f"\n{'ALL PASSED' if not fails else f'{fails} FAILED'}")
sys.exit(1 if fails else 0)
