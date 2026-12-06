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


def slot_for(duration):
    return max(G, int(math.ceil(float(duration) / G)) * G)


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
    it = {"id": new_id(), "kind": "clip", "media_id": media["id"], "title": media["title"],
          "role": role or media["kind"], "slot": slot_for(media["duration"]), "duration": media["duration"]}
    if break_id:
        it["break_id"] = break_id
    if break_duration:
        it["break_duration"] = break_duration
    return it


def make_break(ads):
    """A break is consecutive ad items; the first carries the SCTE-35 cue-out and total duration."""
    bid = new_id()
    items = [make_item(a, "ad", break_id=bid) for a in ads]
    items[0]["break_duration"] = sum(i["slot"] for i in items)
    return items


def make_live(title, path, seconds):
    return {"id": new_id(), "kind": "live", "title": title, "role": "live", "live_path": path,
            "slot": slot_for(seconds), "duration": float(seconds)}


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
            block += make_break([ads[n % len(ads)], ads[(n + 1) % len(ads)]])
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
            t += it["slot"]
    return out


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
