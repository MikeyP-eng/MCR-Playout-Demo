#!/usr/bin/env python3
"""Unattended soak run: samples the monitor every 30 s and writes a CSV plus a
summary. Default 24 h.  Usage:  python3 scripts/soak.py [hours] [base_url]"""
import csv
import json
import sys
import time
import urllib.request

hours = float(sys.argv[1]) if len(sys.argv) > 1 else 24
base = sys.argv[2] if len(sys.argv) > 2 else "http://localhost:8080"
out = f"soak-{time.strftime('%Y%m%d-%H%M')}.csv"
end = time.time() + hours * 3600
stats = {"samples": 0, "failed_samples": 0, "alarm_samples": 0, "max_behind_s": 0.0, "late_frames": 0,
         "cc_errors": 0, "splices_seen": set(), "alarms": {}}
print(f"soak run for {hours} h, writing {out}")
with open(out, "w", newline="") as f:
    w = csv.writer(f)
    w.writerow(["time", "on_air", "mode", "playlist_source", "behind_s", "late_frames",
                "mezz_a_mbps", "mezz_b_mbps", "cc_a", "cc_b", "hls_ok", "alarms"])
    while time.time() < end:
        stats["samples"] += 1
        try:
            s = json.load(urllib.request.urlopen(f"{base}/monitor/status", timeout=10))
            e = s["engine"]
            m = s["mezzanine"]
            a, b = m.get("mezz-a", {}), m.get("mezz-b", {})
            stats["max_behind_s"] = max(stats["max_behind_s"], e.get("behind_s") or 0)
            stats["late_frames"] = e.get("late_frames", 0)
            stats["cc_errors"] = (a.get("cc_errors") or 0) + (b.get("cc_errors") or 0)
            for p in (a, b):
                for x in p.get("splices", []):
                    if x.get("event", {}).get("#name") == "event":
                        stats["splices_seen"].add(x["event"]["event-id"])
            if s["alarms"]:
                stats["alarm_samples"] += 1
                for al in s["alarms"]:
                    stats["alarms"][al] = stats["alarms"].get(al, 0) + 1
            w.writerow([time.strftime("%Y-%m-%d %H:%M:%S"), (e.get("on_air") or {}).get("title"), e.get("mode"),
                        e.get("playlist_source"), e.get("behind_s"), e.get("late_frames"),
                        round((a.get("bitrate") or 0) / 1e6, 2), round((b.get("bitrate") or 0) / 1e6, 2),
                        a.get("cc_errors"), b.get("cc_errors"),
                        all(h.get("ok") for h in s["hls"].values()), "; ".join(s["alarms"])])
        except Exception as ex:
            stats["failed_samples"] += 1
            w.writerow([time.strftime("%Y-%m-%d %H:%M:%S"), "", "", "", "", "", "", "", "", "", "", f"monitor error: {ex}"])
        f.flush()
        time.sleep(30)
stats["splices_seen"] = len(stats["splices_seen"])
print(json.dumps(stats, indent=1))
