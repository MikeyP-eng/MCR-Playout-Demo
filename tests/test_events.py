"""Acceptance criteria AC-001..AC-005, AC-007..AC-009 of Brane's secondary-event PRD,
against the scheduling core (no services needed):  python3 -m tests.test_events"""
import sys

from services.automation import events as E

FPS = 25
fails = 0


def check(name, cond, detail=""):
    global fails
    print(("PASS " if cond else "FAIL ") + name + (f"  ({detail})" if detail else ""))
    fails += 0 if cond else 1


def ev(i, sref, soff, eref, eoff, typ="lower_third", **kw):
    return {"id": i, "name": i, "type": typ, "start_ref": sref, "start_offset": soff,
            "stop_ref": eref, "stop_offset": eoff, **kw}


A0, AE = {"type": "asset_start"}, {"type": "asset_end"}
MK = lambda m: {"type": "marker", "marker_id": m}
hour = 3600 * FPS
tc = lambda f: E.fmt_tc(f, FPS)

# AC-001 positive offset
r = E.resolve([ev("a", A0, "+00:15:00", A0, "+00:16:00")], hour, {}, FPS)["a"]
check("AC-001 positive offset: start = 00:15:00", tc(r["start"]) == "00:15:00:00", tc(r["start"]))
# AC-002 negative offset from a marker
r = E.resolve([ev("a", MK("m1"), "-00:00:30", MK("m1"), "+00:00:10")], hour, {"m1": 20 * 60 * FPS}, FPS)["a"]
check("AC-002 negative offset: marker 00:20:00 - 30 s = 00:19:30", tc(r["start"]) == "00:19:30:00", tc(r["start"]))
# AC-003 independent start and stop
r = E.resolve([ev("a", A0, "+15:00", A0, "+16:00")], hour, {}, FPS)["a"]
check("AC-003 independent start/stop: duration 60 s", r["duration"] == 60 * FPS, f"{r['duration'] / FPS} s")
# AC-004 asset end reference
r = E.resolve([ev("a", A0, 0, AE, "-00:05:00")], hour, {}, FPS)["a"]
check("AC-004 asset end - 5 min = 00:55:00", tc(r["stop"]) == "00:55:00:00", tc(r["stop"]))
# AC-005 marker-relative graphic
r = E.resolve([ev("a", MK("m"), "-10s", MK("m"), "+30s")], hour, {"m": 10 * 60 * FPS}, FPS)["a"]
check("AC-005 marker graphic active 00:09:50 to 00:10:30",
      (tc(r["start"]), tc(r["stop"])) == ("00:09:50:00", "00:10:30:00"), f"{tc(r['start'])} to {tc(r['stop'])}")
# AC-007 asset movement: wall clock moves, media positions do not
evs = [ev("a", A0, "+00:15:00", A0, "+00:16:00", typ="scte35_break")]
o1 = E.expand({"id": "i", "start": 1000.0}, evs, hour, {}, FPS)[0]
o2 = E.expand({"id": "i", "start": 5000.0}, evs, hour, {}, FPS)[0]
check("AC-007 asset moved: same media position, wall clock follows",
      o1["media_start"] == o2["media_start"] and o2["start"] - o1["start"] == 4000, f"{o1['media_start']}, +{o2['start'] - o1['start']} s")
# AC-008 duration change updates asset-end references
e8 = [ev("a", A0, 0, AE, "-00:05:00")]
r1 = E.resolve(e8, hour, {}, FPS)["a"]
r2 = E.resolve(e8, hour // 2, {}, FPS)["a"]
check("AC-008 asset 60 -> 30 min: stop 00:55 -> 00:25", (tc(r1["stop"]), tc(r2["stop"])) == ("00:55:00:00", "00:25:00:00"))
# AC-009 frame accuracy: frames, timecode with frames, drop-frame
check("AC-009 +00:00:10:12 = 262 frames at 25 fps", E.parse_offset("+00:00:10:12", 25) == 262)
check("AC-009 -3f = -3 frames", E.parse_offset("-3f", 25) == -3)
check("AC-009 drop-frame 00:01:00;02 = 1800 frames at 29.97", E.parse_offset("00:01:00;02", 30000 / 1001) == 1800)
check("AC-009 drop-frame 00:10:00;00 = 17982 frames at 29.97", E.parse_offset("00:10:00;00", 30000 / 1001) == 17982)
# NFR-005 deterministic
check("NFR-005 identical inputs give identical results",
      E.resolve(evs, hour, {}, FPS) == E.resolve(evs, hour, {}, FPS))
# event-relative references, cycles, validation (FR-003, FR-031)
r = E.resolve([ev("a", A0, "+60s", A0, "+90s"), ev("b", {"type": "event_end", "event_id": "a"}, "+2s",
                                                    {"type": "event_end", "event_id": "a"}, "+12s")], hour, {}, FPS)
check("FR-003 event-relative: b starts 2 s after a ends", tc(r["b"]["start"]) == "00:01:32:00", tc(r["b"]["start"]))
r = E.resolve([ev("a", {"type": "event_start", "event_id": "b"}, 0, A0, "+5s"),
               ev("b", {"type": "event_start", "event_id": "a"}, 0, A0, "+5s")], hour, {}, FPS)
check("FR-031 circular reference rejected", any("circular" in x or "invalid" in x for x in r["a"]["errors"] + r["b"]["errors"]))
bad = E.resolve([ev("m", MK("nope"), 0, A0, "+5s"), ev("s", A0, "+10s", A0, "+5s"), ev("o", AE, "-5s", AE, "+5s"),
                 ev("x", A0, "+1q", A0, "+5s"), ev("r", None, 0, A0, "+5s")], hour, {}, FPS)
check("FR-031 invalid marker", any("marker" in x for x in bad["m"]["errors"]))
check("FR-031 stop before start", any("stop is not after start" in x for x in bad["s"]["errors"]))
check("FR-031 outside asset", any("outside" in x for x in bad["o"]["errors"]))
check("FR-031 invalid offset", any("offset" in x for x in bad["x"]["errors"]))
check("FR-031 missing reference", any("reference" in x for x in bad["r"]["errors"]))
r = E.resolve([ev("p", A0, "+10s", A0, "+30s", priority=80), ev("q", A0, "+20s", A0, "+40s")], hour, {}, FPS)
check("FR-024 overlap on one resource flagged, priority decides",
      any("overlaps p" in w and "the other event wins" in w for w in r["q"]["warnings"])
      and any("overlaps q" in w and "this event wins" in w for w in r["p"]["warnings"]))
# live primary: asset end = end of the scheduled slot (proposal)
o = E.expand({"id": "L", "start": 0.0}, [ev("a", AE, "-30s", AE, 0, typ="countdown")], 120 * FPS, {}, FPS)[0]
check("live: asset end = slot end (120 s), countdown 90-120 s", (o["start"], o["stop"]) == (90.0, 120.0))
# FR-012 lead time: cue transmitted before execution
o = E.expand({"id": "i", "start": 0.0}, [ev("a", A0, "+60s", A0, "+90s", typ="scte35_break", lead_time="4s")], hour, {}, FPS)[0]
check("FR-012 cue sent 4 s before the break, break at 60 s", (o["cue_time"], o["start"]) == (56.0, 60.0))

print(f"\n{'ALL PASS' if not fails else str(fails) + ' FAILED'}")
sys.exit(1 if fails else 0)
