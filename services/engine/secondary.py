"""Secondary-event orchestration and execution adapters (PRD phase 2).

The automation calculates every event occurrence (events.py) and ships them with
the playlist: wall-clock start/stop, the cue transmission time (lead time) and the
action. This runner owns the lifecycle

    scheduled -> ready -> triggered -> running -> completed
                                      \\-> cancelled / failed / missed

drives the execution adapters (SCTE-35, graphics), applies the late-event policy
and priority rules, and logs every transition to the as-run log (FR-008, FR-027).
It runs inside the frame loop, so timing is frame accurate against the channel
clock (one check per output frame)."""
import bisect
import logging

from services.common import scte35

log = logging.getLogger("secondary")
READY_AHEAD = 3.0          # seconds before cue time an occurrence becomes "ready" (preloaded)
TERMINAL = ("completed", "cancelled", "failed", "missed")


class EventRunner:
    def __init__(self, engine, fps):
        self.engine = engine
        self.fps = fps
        self.occs = {}          # occ_id -> occurrence (latest calculation)
        self.state = {}         # occ_id -> {"state", "history": [(state, ts, reason)], ...}
        self.active = {}        # resource -> occ_id currently running on it
        self.loaded_at = None
        self.alarms = []
        self.pending = []       # sorted (cue_time - READY_AHEAD, occ_id) of "scheduled" occurrences
        self.live = set()       # occ_ids in ready / triggered / running

    # ---------------- playlist updates (recalculation happens in the automation)
    def load(self, occs, now):
        new = {o["occ_id"]: o for o in occs}
        for oid, st in list(self.state.items()):
            if oid not in new and st["state"] == "scheduled":
                # edited away before it was prepared (often hours or days ahead): nothing was cued
                # or loaded, so it is simply dropped; logging it would flood the as-run log
                self.state.pop(oid, None)
                self.occs.pop(oid, None)
                self.live.discard(oid)
            elif oid not in new and st["state"] not in TERMINAL:
                # edited away, disabled or deleted once ready, cued or on air: cancel (FR-025);
                # a running event is ended cleanly
                self._finish(self.occs[oid], "cancelled", now, "removed from schedule")
        for oid, o in new.items():
            if oid not in self.state:
                if o["stop"] <= now:
                    continue            # its window is already history (earlier airings, or before on-air)
                self.state[oid] = {"state": "scheduled", "history": [("scheduled", now, "")]}
            self.occs[oid] = o
        # forget old terminal occurrences
        for oid in [k for k, v in self.state.items() if v["state"] in TERMINAL and v["history"][-1][1] < now - 3600]:
            self.state.pop(oid, None)
            self.occs.pop(oid, None)
        self.loaded_at = now
        self.pending = sorted((self.occs[k]["cue_time"] - READY_AHEAD, k) for k, v in self.state.items()
                              if v["state"] == "scheduled" and k in self.occs)

    # ---------------- per-frame tick
    def tick(self, t):
        # promote due occurrences (cheap: only the head of a sorted list is looked at per frame)
        n = bisect.bisect_right(self.pending, (t, "\uffff"))
        if n:
            for _, oid in self.pending[:n]:
                if self.state.get(oid, {}).get("state") == "scheduled":
                    self.live.add(oid)
            del self.pending[:n]
        for oid in list(self.live):
            st = self.state.get(oid)
            if not st or st["state"] in TERMINAL:
                self.live.discard(oid)
                continue
            s = st["state"]
            if s in TERMINAL:
                continue
            o = self.occs.get(oid)
            if o is None:
                continue
            if s == "running":
                if t >= o["stop"]:
                    self._finish(o, "completed", t)
                continue
            if s == "scheduled" and t >= o["cue_time"] - READY_AHEAD:
                self._set(o, "ready", t)
                s = "ready"
            if s == "ready" and t >= o["cue_time"]:
                late = t - o["start"] > 1.5 / self.fps
                if late:
                    pol = o.get("late_policy", "execute")
                    if t >= o["stop"]:
                        self._set(o, "missed", t, "whole event window already passed")
                        self._alarm(o, "missed", t)
                        continue
                    if pol == "skip":
                        self._set(o, "missed", t, f"late {t - o['start']:.1f} s: skipped (policy)")
                        continue
                    if pol == "cancel":
                        self._set(o, "cancelled", t, f"late {t - o['start']:.1f} s: cancelled (policy)")
                        continue
                    if pol == "flag":
                        self._set(o, "missed", t, f"late {t - o['start']:.1f} s: flagged for the operator")
                        self._alarm(o, "late, operator decision needed", t)
                        continue
                self._trigger(o, t, late)
                s = st["state"]
            if s == "triggered" and t >= o["start"]:
                self._start(o, t)

    # ---------------- adapters
    def _trigger(self, o, t, late):
        try:
            if o["type"] == "scte35_break":
                # cue transmission (FR-012): HLS cue/stitcher get the break now, with its future start
                self.engine.scte_cue(o, t)
            self._set(o, "triggered", t, "late, executing now" if late else "")
        except Exception as e:
            self._fail(o, t, e)

    def _start(self, o, t):
        res = o["resource"]
        holder = self.active.get(res)
        if holder and holder != o["occ_id"]:
            h = self.occs.get(holder)
            if h and h["priority"] > o["priority"]:
                self._set(o, "missed", t, f"{res} busy with higher-priority {h['name']}")
                return
            if h:
                self._finish(h, "cancelled", t, f"pre-empted by {o['name']} (priority)")
        try:
            g = self.engine.graphics
            if o["type"] == "scte35_break":
                self.engine.scte_out(o, t)
            elif o["type"] == "logo":
                on = o["params"].get("mode", "on") != "off"
                self.state[o["occ_id"]]["restore_logo"] = g.state["logo"]
                g.set({"logo": on})
            else:
                g.overlay_on(o["occ_id"], o["type"], o["params"], o["start"], o["stop"])
            self.active[res] = o["occ_id"]
            self._set(o, "running", t)
        except Exception as e:
            self._fail(o, t, e)

    def _finish(self, o, state, t, reason=""):
        oid = o["occ_id"]
        st = self.state.get(oid, {})
        was_running = st.get("state") == "running"
        try:
            if was_running:
                if o["type"] == "scte35_break":
                    self.engine.scte_in(o, t, early=state != "completed")
                elif o["type"] == "logo":
                    self.engine.graphics.set({"logo": st.get("restore_logo", True)})
                else:
                    self.engine.graphics.overlay_off(oid)
        except Exception as e:
            reason = f"{reason}; end action failed: {e}"
        if self.active.get(o["resource"]) == oid:
            self.active.pop(o["resource"], None)
        self._set(o, state, t, reason)

    def _fail(self, o, t, e):
        log.warning("secondary event %s failed: %s", o["occ_id"], e)
        self._set(o, "failed", t, str(e))
        self._alarm(o, f"failed: {e}", t)

    def _alarm(self, o, what, t):
        self.alarms = (self.alarms + [{"ts": t, "event": o["name"], "occ_id": o["occ_id"], "what": what}])[-20:]

    def _set(self, o, state, t, reason=""):
        st = self.state.setdefault(o["occ_id"], {"state": None, "history": []})
        st["state"] = state
        st["history"].append((state, t, reason))
        self.engine.asrun.log("event_" + state, {
            "id": o["occ_id"], "title": o["name"], "role": o["type"], "media_id": o.get("asset_id"),
            "start": o["start"], "slot": round(o["stop"] - o["start"], 3)}, ts=t,
            event_id=o["event_id"], item_id=o["item_id"], planned_stop=o["stop"], cue_time=o["cue_time"],
            media_start=o["media_start"], media_stop=o["media_stop"], reason=reason)

    # ---------------- status for the GUI / monitoring (FR-026, NFR-004)
    def status(self, now):
        rows = []
        for oid, st in self.state.items():
            o = self.occs.get(oid)
            if not o or (st["state"] in TERMINAL and st["history"][-1][1] < now - 900) or o["cue_time"] > now + 3600:
                continue
            rows.append({"occ_id": oid, "name": o["name"], "type": o["type"], "state": st["state"],
                         "start": o["start"], "stop": o["stop"], "cue_time": o["cue_time"],
                         "media_start": o["media_start"], "reason": st["history"][-1][2]})
        rows.sort(key=lambda r: r["start"])
        recent = [a for a in self.alarms if a["ts"] > now - 900]
        return {"events": rows[:40], "alarms": recent,
                "counts": {s: sum(1 for v in self.state.values() if v["state"] == s) for s in
                           ("scheduled", "ready", "triggered", "running", "completed", "cancelled", "failed", "missed")}}
