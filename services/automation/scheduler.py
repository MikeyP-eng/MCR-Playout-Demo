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


def parse_clock(value):
    """'HH:MM', 'HH:MM:SS' or seconds -> seconds from the start of the day."""
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)):
        return float(value)
    try:
        parts = [float(p) for p in str(value).strip().split(":")]
    except ValueError:
        raise ValueError(f"not a time: {value} (use HH:MM or HH:MM:SS)") from None
    if len(parts) == 2:
        parts.append(0.0)
    if len(parts) != 3 or not (0 <= parts[0] <= 24 and 0 <= parts[1] < 60 and 0 <= parts[2] < 60):
        raise ValueError(f"not a time of day: {value}")
    return parts[0] * 3600 + parts[1] * 60 + parts[2]


def fmt_clock(seconds):
    s = int(round(seconds))
    return f"{s // 3600:02d}:{s // 60 % 60:02d}:{s % 60:02d}"


def trimmed_filler(media, seconds):
    """A filler clip cut to a shorter GOP-aligned slot (closes the last few seconds exactly)."""
    it = make_item(media, "filler")
    it["slot"] = it["duration"] = float(seconds)
    it["trimmed"] = True
    return it


def fill_pool(media):
    """Clips automatic fill and the template may use: not those the operator took out of
    automatic fill in the Library (test clips, one-off items)."""
    return [m for m in media if not (m.get("meta") or {}).get("no_fill")]


def fill_items(media, seconds, programs=True, start_n=0):
    """Items that fill exactly `seconds` (a multiple of the 2 s GOP): programmes while
    more than a programme plus a filler fits, then fillers, then one filler trimmed to
    close the gap. Used by "fill to time" and to end template days exactly at midnight."""
    media = fill_pool(media)
    progs = [m for m in media if m["kind"] == "program" and m.get("duration")] if programs else []
    fillers = sorted([m for m in media if m["kind"] == "filler" and m.get("duration")], key=lambda m: -slot_for(m["duration"]))
    if not fillers:
        raise ValueError("no filler clips in the library to fill with")
    left = int(round(seconds))
    if left % G:
        raise ValueError(f"gap of {seconds} s is not on the {G} s grid")
    out, n = [], start_n
    min_fill = min(slot_for(f["duration"]) for f in fillers)
    fits = lambda s: left == s or left - s >= min_fill  # noqa: E731
    while progs:
        # next programme in rotation that still fits (a long one that doesn't is skipped,
        # rather than closing the rest of the gap with a long run of fillers)
        pick = next((progs[(n + k) % len(progs)] for k in range(len(progs))
                     if fits(slot_for(progs[(n + k) % len(progs)]["duration"]))), None)
        if pick is None:
            break
        out.append(make_item(pick, "program"))
        left -= slot_for(pick["duration"])
        n += 1
    k = 0
    while True:  # fillers in rotation, largest that fits first
        fit = [f for f in fillers if slot_for(f["duration"]) <= left]
        if not fit:
            break
        big = slot_for(fit[0]["duration"])
        same = [f for f in fit if slot_for(f["duration"]) == big]
        f = same[k % len(same)]
        out.append(make_item(f, "filler"))
        left -= big
        k += 1
    if left > 0:
        out.append(trimmed_filler(fillers[0], left))
    return out


def fill_template(media, day):
    """Default template: program, ad break, ident; a live studio slot every 4th program.
    The day ends exactly at midnight: the last block is dropped if it would run over and
    the rest is closed with fillers (a programme cannot span midnight in this demo)."""
    media = fill_pool(media)
    programs = [m for m in media if m["kind"] == "program"]
    ads = [m for m in media if m["kind"] == "ad"]
    fillers = [m for m in media if m["kind"] == "filler"]
    if not programs:
        return []
    items, total, n = [], 0, 0
    length = day_length(day)
    while True:
        p = programs[n % len(programs)]
        block = [make_item(p, "program")]
        if ads:
            block += make_break(pick_pod(ads, n))
        if n % 4 == 3:
            block.append(make_live("Live: studio feed", "live1", 120))
        if fillers:
            block.append(make_item(fillers[n % len(fillers)], "filler"))
        size = sum(b["slot"] for b in block)
        if fillers and total + size > length:
            break
        items += block
        total += size
        n += 1
        if total >= length:
            return items
    rest = round(length - total, 6)
    if rest > 0:
        items += fill_items(media, rest, start_n=n)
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
    out, mk_cache = [], {}

    def markers_of(key):
        if key not in mk_cache:
            mk_cache[key] = {m["id"]: m["frames"] for m in store.get_markers(key)}
        return mk_cache[key]

    for it in flat:
        keys = E.event_keys(it)
        if not any(k in by_asset for k in keys):
            continue
        skip = set(it.get("event_skip") or [])
        base = markers_of(keys[0]) if keys else {}
        frames = asset_frames_for(store, it)
        for key in keys:
            evs = [e for e in by_asset.get(key, []) if e["id"] not in skip]
            if evs:
                # per-programme and per-airing events can use the asset's markers too
                out += E.expand(it, evs, frames, {**base, **markers_of(key)}, F)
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
