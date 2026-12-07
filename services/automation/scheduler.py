"""Daily playlists: template fill, editing, and the flat playlist the player pulls.

Times are aligned to the 2-second GOP so that every item (and every ad break)
starts on a segment boundary. That keeps SCTE-35 splice points, HLS segments
and the ad stitcher frame-aligned."""
import datetime as dt
import math
import time
import uuid
from zoneinfo import ZoneInfo

from services.common import config

TZINFO = ZoneInfo(config.TZ)
G = config.GOP_SECONDS
DAY = 86400


F = config.FPS
GF = G * F  # frames per GOP


def frames_of(duration):
    """Whole frames in a clip. Up to ~half a frame over a boundary is container noise
    (AAC priming, mp4 edit lists), not picture, so it rounds down."""
    return max(1, int(math.floor(float(duration) * F + 0.4)))


def exact_len(duration):
    """Clip length in seconds, snapped to its frame count."""
    return frames_of(duration) / F


def slot_for(duration):
    """GOP-aligned slot (programs, fillers, live): the clip's frame count rounded up to whole GOPs."""
    return max(G, int(math.ceil(frames_of(duration) / GF)) * G)


def day_start(day: str) -> float:
    d = dt.date.fromisoformat(day)
    return dt.datetime(d.year, d.month, d.day, tzinfo=TZINFO).timestamp()


def day_length(day: str) -> float:
    d = dt.date.fromisoformat(day)
    return day_start((d + dt.timedelta(days=1)).isoformat()) - day_start(day)


def today(offset_days=0, now=None) -> str:
    n = dt.datetime.fromtimestamp(now or time.time(), TZINFO).date()
    return (n + dt.timedelta(days=offset_days)).isoformat()


def new_id():
    return uuid.uuid4().hex[:12]


def make_item(media, role=None, break_id=None, break_duration=None):
    role = role or media["kind"]
    # ads inside a break play for exactly their own length; everything else keeps the GOP grid
    slot = exact_len(media["duration"]) if break_id else slot_for(media["duration"])
    it = {"id": new_id(), "kind": "clip", "media_id": media["id"], "title": media["title"],
          "role": role, "slot": slot, "duration": exact_len(media["duration"])}
    if break_id:
        it["break_id"] = break_id
    if break_duration:
        it["break_duration"] = break_duration
    return it


def make_slate(break_id, seconds):
    return {"id": new_id(), "kind": "slate", "title": "Break slate", "role": "break_slate",
            "slot": round(seconds, 6), "duration": round(seconds, 6), "break_id": break_id}


def close_break(items, window=None):
    """Lay out one break: ads back to back at their exact frame length, then the break
    slate for whatever is left of the GOP-aligned break window. The break window starts
    and ends on the 2 s grid, so the SCTE-35 splice points, HLS segments and the ad
    stitcher stay aligned; the first item carries the cue-out and the window length."""
    ads = [i for i in items if i.get("role") != "break_slate"]
    if not ads:
        return []
    bid = ads[0]["break_id"]
    for a in ads:
        a.pop("break_duration", None)
    total_frames = sum(int(round(a["slot"] * F)) for a in ads)
    window = window or max(G, int(math.ceil(total_frames / GF)) * G)
    out = list(ads)
    rest = window * F - total_frames
    if rest > 0:
        out.append(make_slate(bid, rest / F))
    out[0]["break_duration"] = window
    return out


def make_break(ads):
    """A break is consecutive ad items (plus a break slate tail if the ads do not fill
    the GOP-aligned window); the first carries the SCTE-35 cue-out and total duration."""
    bid = new_id()
    return close_break([make_item(a, "ad", break_id=bid) for a in ads])


def normalize_day(items, media_by_id, keep_windows):
    """Re-lay ad breaks from the clips' frame counts (fix for ads that ran ~2 s long).
    keep_windows=True keeps each break's current total, so nothing already scheduled moves."""
    out, k = [], 0
    while k < len(items):
        it = items[k]
        bid = it.get("break_id")
        if not bid:
            out.append(it)
            k += 1
            continue
        grp = []
        while k < len(items) and items[k].get("break_id") == bid:
            grp.append(items[k])
            k += 1
        old = sum(i["slot"] for i in grp)
        for a in grp:
            m = media_by_id.get(a.get("media_id"))
            if a.get("role") != "break_slate":
                a["slot"] = exact_len(m["duration"] if m else a.get("duration") or a["slot"])
                a["duration"] = a["slot"]
        new = close_break(grp)
        if keep_windows and new and abs(sum(i["slot"] for i in new) - old) > 1e-6 and old > 0:
            new = close_break(grp, window=old)
        out += new
    return out


def make_live(title, path, seconds):
    return {"id": new_id(), "kind": "live", "title": title, "role": "live", "live_path": path,
            "slot": slot_for(seconds), "duration": float(seconds)}


def pick_pod(ads, n, target=60):
    """Ads for the n-th template break: a combination that fills the target break length
    exactly (so no slate tail), varied by n; falls back to two ads in rotation."""
    import itertools
    rot = ads[n % len(ads):] + ads[:n % len(ads)]
    tf = target * F
    fits = [c for k in range(1, 5) for c in itertools.combinations_with_replacement(range(len(rot)), k)
            if sum(frames_of(rot[i]["duration"]) for i in c) == tf]
    if fits:
        # lead with this break's ad, then prefer the most different ads
        best = max(fits, key=lambda c: (0 in c, len(set(c)), -len(c)))
        return [rot[i] for i in best]
    return [rot[0], rot[1 % len(rot)]]


def fill_template(media, day):
    """Default template: program, ad break, ident; a live studio slot every 4th program."""
    programs = [m for m in media if m["kind"] == "program"]
    ads = [m for m in media if m["kind"] == "ad"]
    fillers = [m for m in media if m["kind"] == "filler"]
    if not programs:
        return []
    items, total, n = [], 0, 0
    length = day_length(day)
    while total < length:
        p = programs[n % len(programs)]
        block = [make_item(p, "program")]
        if ads:
            block += make_break(pick_pod(ads, n))
        if n % 4 == 3:
            block.append(make_live("Live: studio feed", "live1", 120))
        if fillers:
            block.append(make_item(fillers[n % len(fillers)], "filler"))
        for b in block:
            items.append(b)
            total += b["slot"]
        n += 1
    return items


def flatten(store, days):
    """Absolute-timed playlist across several days for the player."""
    out = []
    for day in days:
        items = store.get_day(day) or []
        t = day_start(day)
        end = t + day_length(day)
        for it in items:
            if t >= end:
                break
            e = dict(it)
            e["start"] = t
            e["day"] = day
            e["slot"] = min(it["slot"], end - t)
            if it.get("media_id"):
                m = store.get_media(it["media_id"])
                e["filename"] = m["filename"] if m else None
            out.append(e)
            t = round(t + it["slot"], 6)
    return out


def asset_frames_for(store, item):
    """Primary-asset length in frames for event calculation: the clip's frame count, or
    the scheduled slot for a live window (live has no media end; see events.py)."""
    if item.get("media_id"):
        m = store.get_media(item["media_id"])
        return frames_of(m["duration"]) if m and m.get("duration") else None
    if item.get("kind") == "live":
        return int(round(item["slot"] * F))
    return None


def event_occurrences(store, flat):
    """Wall-clock secondary-event occurrences for a flattened playlist."""
    from . import events as E
    by_asset = {}
    for ev in store.list_events():
        by_asset.setdefault(ev["asset_id"], []).append(ev)
    out = []
    for it in flat:
        key = E.asset_key(it)
        evs = by_asset.get(key)
        if not evs:
            continue
        markers = {m["id"]: m["frames"] for m in store.get_markers(key)}
        out += E.expand(it, evs, asset_frames_for(store, it), markers, F)
    return sorted(out, key=lambda o: (o["cue_time"], o["start"]))


def ensure_days(store, ahead=2):
    """Make sure today and the next `ahead` days have playlists (auto-fill from template)."""
    media = [m for m in store.list_media() if m["status"] == "ready"]
    created = []
    for k in range(0, ahead + 1):
        d = today(k)
        if store.get_day(d) is None and media:
            store.put_day(d, fill_template(media, d))
            created.append(d)
    return created


def locked_until():
    """Items starting before this time are on air or too close to change."""
    return time.time() + 30
