"""XMLTV EPG from the schedule. Programmes = program and live items; breaks and fillers
are folded into the preceding programme's slot as broadcasters usually publish them."""
import datetime as dt
from xml.sax.saxutils import escape, quoteattr

from services.common import config
from . import scheduler


def _fmt(ts):
    return dt.datetime.fromtimestamp(ts, scheduler.TZINFO).strftime("%Y%m%d%H%M%S %z")


def build(store, days):
    flat = scheduler.flatten(store, days)
    progs = []
    for it in flat:
        if it["role"] in ("program", "live"):
            progs.append({"start": it["start"], "stop": it["start"] + it["slot"], "title": it["title"],
                          "live": it["role"] == "live"})
        elif progs:
            progs[-1]["stop"] = it["start"] + it["slot"]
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
