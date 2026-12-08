"""Secondary-event scheduling core (Brane's PRD "Secondary Event Scheduling &
Orchestration Engine", phase 1).

One generic, execution-independent model for every secondary event (SCTE-35
breaks, logo, lower third, countdown, full-screen graphic, ...). Each event belongs
to a primary asset and has an independent start and stop, each given as a
reference point plus a signed offset. All arithmetic is in whole frames of the
house rate, so results are deterministic and frame accurate (FR-020, NFR-005).

Reference points (FR-003): asset_start, asset_end, marker (user-defined, per
asset), event_start / event_end (another secondary event of the same asset).
New reference types plug into REF_RESOLVERS.

Times are on the primary asset's media timeline (FR-021). Wall-clock times are
derived per playlist occurrence (expand()), so moving an asset in the playlist,
changing its duration or replacing it recalculates every dependent event
(FR-016..018) without touching the events themselves.

Live primaries (proposal, open with Brane): a live item has no media duration,
so asset_end resolves to the end of its scheduled slot; markers are not
available on live (use asset_start/asset_end/event references)."""
import math
import re
import uuid

REF_TYPES = ("asset_start", "asset_end", "marker", "event_start", "event_end")

# Event types -> (execution resource, default priority). The resource is what two
# events compete for (FR-024); the adapter that executes the type lives in the engine.
EVENT_TYPES = {
    "scte35_break": ("scte35", 100),
    "logo": ("logo", 50),
    "lower_third": ("lower_third", 50),
    "countdown": ("countdown", 50),
    "fullscreen": ("fullscreen", 60),
}
LATE_POLICIES = ("execute", "skip", "cancel", "flag")
STATES = ("draft", "scheduled", "ready", "triggered", "running", "completed", "cancelled", "failed", "missed")


def new_id():
    return "ev-" + uuid.uuid4().hex[:10]


# ------------------------------------------------------------------ offsets / timecode
_TC = re.compile(r"^([+-])?(\d+(?::\d+){1,3}(?:[;.]\d+)?)$")


def _df_frames(h, m, s, f, fps):
    """SMPTE drop-frame timecode (29.97 / 59.94) to a frame count."""
    nominal = int(round(fps))
    drop = 2 if nominal == 30 else 4
    total_min = 60 * h + m
    return (nominal * 3600 * h + nominal * 60 * m + nominal * s + f) - drop * (total_min - total_min // 10)


def parse_offset(value, fps):
    """Signed offset to whole frames (FR-004). Accepts:
    - a number (seconds), e.g. 30, -12.5
    - "+00:30" (MM:SS), "-01:00:00" (HH:MM:SS), "+00:00:10:12" (HH:MM:SS:FF),
      "00:00:10;12" (drop-frame, 29.97/59.94 only)
    - "250f" / "-3f" (frames), "15s", "2m", "1h" (units)."""
    if value is None or value == "":
        return 0
    if isinstance(value, (int, float)):
        return int(round(float(value) * fps))
    v = str(value).strip().replace(" ", "")
    m = re.match(r"^([+-]?\d+(?:\.\d+)?)([fsmh])$", v, re.I)
    if m:
        n, unit = float(m.group(1)), m.group(2).lower()
        if unit == "f":
            if n != int(n):
                raise ValueError(f"frames must be whole: {value}")
            return int(n)
        return int(round(n * {"s": 1, "m": 60, "h": 3600}[unit] * fps))
    m = _TC.match(v)
    if m:
        sign = -1 if m.group(1) == "-" else 1
        body = m.group(2)
        df = ";" in body
        parts = [int(p) for p in re.split(r"[:;.]", body)]
        if len(parts) == 2:
            h, mi, s, f = 0, parts[0], parts[1], 0
        elif len(parts) == 3:
            h, mi, s, f = parts[0], parts[1], parts[2], 0
        else:
            h, mi, s, f = parts
        if mi > 59 or s > 59 or f >= math.ceil(fps):
            raise ValueError(f"invalid timecode: {value}")
        if df:
            if int(round(fps)) not in (30, 60) or abs(fps - round(fps)) < 1e-6:
                raise ValueError("drop-frame (;) is only valid at 29.97 or 59.94")
            return sign * _df_frames(h, mi, s, f, fps)
        nominal = int(round(fps))
        return sign * (((h * 60 + mi) * 60 + s) * nominal + f)
    try:
        return int(round(float(v) * fps))
    except ValueError:
        raise ValueError(f"cannot read offset: {value}") from None


def fmt_tc(frames, fps, signed=False):
    """Frames to HH:MM:SS:FF (non-drop, nominal rate)."""
    nominal = int(round(fps))
    sign = "-" if frames < 0 else ("+" if signed else "")
    n = abs(int(frames))
    f, s = n % nominal, n // nominal
    return f"{sign}{s // 3600:02d}:{s // 60 % 60:02d}:{s % 60:02d}:{f:02d}"


# ------------------------------------------------------------------ resolution / validation
def resolve(events, asset_frames, markers, fps):
    """Calculate start/stop (frames on the asset's media timeline) for every event of
    one primary asset (FR-005). Returns {event_id: {"start", "stop", "duration",
    "errors": [...], "warnings": [...]}}. Disabled events are calculated too
    (so the operator sees the preview) but flagged."""
    by_id = {e["id"]: e for e in events}
    out, visiting = {}, set()

    def point(ev, which):
        """Frames of the event's start or stop."""
        ref = ev.get(f"{which}_ref") or {}
        rtype = ref.get("type")
        try:
            off = parse_offset(ev.get(f"{which}_offset"), fps)
        except ValueError as e:
            raise _Invalid(f"{which} offset: {e}")
        if rtype not in REF_TYPES:
            raise _Invalid(f"{which} reference missing or unknown ({rtype!r})")
        if rtype == "asset_start":
            base = 0
        elif rtype == "asset_end":
            if asset_frames is None:
                raise _Invalid(f"{which}: asset end is unknown")
            base = asset_frames
        elif rtype == "marker":
            mk = markers.get(ref.get("marker_id"))
            if mk is None:
                raise _Invalid(f"{which}: its marker was deleted from this asset; pick another reference")
            base = mk
        else:
            other = ref.get("event_id")
            if other == ev["id"]:
                raise _Invalid(f"{which}: an event cannot reference itself")
            if other not in by_id:
                raise _Invalid(f"{which}: the event it is timed from was deleted; pick another reference")
            r = calc(by_id[other])
            if r["start"] is None:
                raise _Invalid(f"{which}: the event it is timed from ({by_id[other].get('name') or 'unnamed'}) is invalid")
            base = r["start"] if rtype == "event_start" else r["stop"]
        return base + off

    def calc(ev):
        if ev["id"] in out:
            return out[ev["id"]]
        if ev["id"] in visiting:
            raise _Invalid("circular event reference")
        visiting.add(ev["id"])
        res = {"start": None, "stop": None, "duration": None, "errors": [], "warnings": []}
        try:
            s, e = point(ev, "start"), point(ev, "stop")
            res.update(start=s, stop=e, duration=e - s)
            if e <= s:
                res["errors"].append("stop is not after start")
            if asset_frames is not None and (s < 0 or e > asset_frames):
                msg = "event extends outside the primary asset"
                (res["warnings"] if ev.get("allow_outside") else res["errors"]).append(msg)
            elif asset_frames is None and s < 0:
                res["errors"].append("event starts before the primary asset")
        except _Invalid as x:
            res["errors"].append(str(x))
        if ev.get("type") not in EVENT_TYPES:
            res["errors"].append(f"unknown event type {ev.get('type')!r}")
        if ev.get("late_policy", "execute") not in LATE_POLICIES:
            res["errors"].append(f"unknown late policy {ev.get('late_policy')!r}")
        visiting.discard(ev["id"])
        out[ev["id"]] = res
        return res

    for ev in events:
        calc(ev)
    # resource conflicts (FR-024 / FR-031): same resource, overlapping, both enabled
    ok = [e for e in events if e.get("enabled", True) and out[e["id"]]["start"] is not None and not out[e["id"]]["errors"]]
    for i, a in enumerate(ok):
        for b in ok[i + 1:]:
            if resource(a) == resource(b):
                ra, rb = out[a["id"]], out[b["id"]]
                if ra["start"] < rb["stop"] and rb["start"] < ra["stop"]:
                    win = a if priority(a) >= priority(b) else b
                    for x, y in ((a, b), (b, a)):
                        out[x["id"]]["warnings"].append(
                            f"overlaps {y.get('name') or y['id']} on {resource(a)}; "
                            + ("this event wins (priority)" if win is x else "the other event wins (priority)"))
    return out


class _Invalid(Exception):
    pass


def resource(ev):
    p = ev.get("params") or {}
    return p.get("layer") or EVENT_TYPES.get(ev.get("type"), ("?", 0))[0]


def priority(ev):
    return int(ev.get("priority", EVENT_TYPES.get(ev.get("type"), ("?", 0))[1]))


def state_of(ev, res):
    """Planning state shown before execution: draft (disabled or invalid) or scheduled."""
    return "draft" if (not ev.get("enabled", True) or res["errors"]) else "scheduled"


def expand(item, events, asset_frames, markers, fps):
    """Wall-clock occurrences of an asset's events for one playlist item (start = item
    start). Each occurrence carries both the cue transmission time and the execution
    time (FR-012)."""
    res = resolve(events, asset_frames, markers, fps)
    out = []
    for ev in events:
        r = res[ev["id"]]
        if not ev.get("enabled", True) or r["errors"] or r["start"] is None:
            continue
        start = item["start"] + r["start"] / fps
        stop = item["start"] + r["stop"] / fps
        lead = parse_offset(ev.get("lead_time"), fps) / fps if ev.get("lead_time") else 0.0
        out.append({
            "occ_id": f"{ev['id']}@{item['id']}", "event_id": ev["id"], "name": ev.get("name") or ev["id"],
            "type": ev["type"], "params": ev.get("params") or {}, "priority": priority(ev), "resource": resource(ev),
            "late_policy": ev.get("late_policy", "execute"), "item_id": item["id"],
            "asset_id": ev.get("asset_id"), "start": round(start, 6), "stop": round(stop, 6),
            "cue_time": round(start - lead, 6), "lead_time": lead,
            "media_start": fmt_tc(r["start"], fps), "media_stop": fmt_tc(r["stop"], fps),
        })
    return out


def asset_key(item):
    """The primary-asset id events attach to: a media id, or live:<path> for live windows."""
    if item.get("media_id"):
        return item["media_id"]
    if item.get("kind") == "live":
        return f"live:{item.get('live_path', 'live1')}"
    return None


def live_title_key(title):
    return f"livetitle:{title}"


def item_key(item_id):
    return f"item:{item_id}"


def event_keys(item):
    """Every event group that applies to one airing, most general first: the asset (every
    airing of the clip, or every live window on that path), the live programme (every live
    window with this title), and the airing itself (this playlist item only)."""
    keys = []
    k = asset_key(item)
    if k:
        keys.append(k)
    if item.get("kind") == "live" and item.get("title"):
        keys.append(live_title_key(item["title"]))
    if item.get("id"):
        keys.append(item_key(item["id"]))
    return keys
