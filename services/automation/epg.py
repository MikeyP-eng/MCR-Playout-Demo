"""XMLTV EPG from the schedule. Programmes = program and live items; breaks and fillers
are folded into the preceding programme's slot as broadcasters usually publish them.

Each airing can carry an EPG title (`epg_title`, set in the Schedule tab). Consecutive
airings with the same EPG title are published as one programme, so a show built from
several segments with breaks between them is one EPG entry. An EPG title of "-" hides
the airing from the EPG (its time is folded into the programme before it)."""
import datetime as dt
from xml.sax.saxutils import escape, quoteattr

from services.common import config
from . import scheduler

HIDE = "-"


def _fmt(ts):
    return dt.datetime.fromtimestamp(ts, scheduler.TZINFO).strftime("%Y%m%d%H%M%S %z")


def epg_title(item):
    t = item.get("epg_title")
    return item["title"] if t in (None, "") else t


def programmes(flat):
    progs = []
    for it in flat:
        title = epg_title(it)
        if it["role"] in ("program", "live") and title != HIDE:
            if progs and progs[-1]["title"] == title and progs[-1]["live"] == (it["role"] == "live"):
                progs[-1]["stop"] = it["start"] + it["slot"]  # next segment of the same show
                progs[-1]["segments"] += 1
                continue
            progs.append({"start": it["start"], "stop": it["start"] + it["slot"], "title": title,
                          "live": it["role"] == "live", "segments": 1})
        elif progs:
            progs[-1]["stop"] = it["start"] + it["slot"]
    return progs


def build(store, days):
    progs = programmes(scheduler.flatten(store, days))
    lines = ['<?xml version="1.0" encoding="UTF-8"?>',
             '<!DOCTYPE tv SYSTEM "xmltv.dtd">',
             '<tv generator-info-name="mcr-playout-demo">',
             f'  <channel id={quoteattr(config.CHANNEL_ID)}><display-name>{escape(config.CHANNEL_NAME)}</display-name></channel>']
    for p in progs:
        lines.append(f'  <programme start="{_fmt(p["start"])}" stop="{_fmt(p["stop"])}" channel={quoteattr(config.CHANNEL_ID)}>')
        lines.append(f'    <title lang="en">{escape(p["title"])}</title>')
        if p["live"]:
            lines.append('    <live/>')
        lines.append('  </programme>')
    lines.append('</tv>')
    return "\n".join(lines) + "\n"
