"""Media library details (GUI POC, Library page): technical metadata from ffprobe,
audio tracks, closed captions (embedded CEA-608/708 and SCC sidecars), side files,
poster frames and the rescue flag.

Everything here is metadata about a library item; it is kept in media.meta so the
same record replicates between regions and moves to DynamoDB unchanged."""
import json
import os
import re
import subprocess

SCC_HEADER = "Scenarist_SCC V1.0"
SCC_LINE = re.compile(r"^(\d\d):(\d\d):(\d\d)([:;])(\d\d)\s+((?:[0-9a-fA-F]{4}\s*)+)$")
SIDE_KINDS = ("captions_scc", "captions_other", "artwork", "document", "other")


def ffprobe(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-print_format", "json", "-show_format", "-show_streams", path],
                         capture_output=True, text=True)
    try:
        return json.loads(out.stdout or "{}")
    except ValueError:
        return {}


def _rate(r):
    try:
        n, d = r.split("/")
        return round(int(n) / int(d), 3) if int(d) else None
    except (ValueError, AttributeError):
        return None


def describe(path):
    """Video type, audio tracks and embedded captions of a file."""
    p = ffprobe(path)
    streams = p.get("streams", [])
    video, audio, cc = None, [], False
    for s in streams:
        if s.get("codec_type") == "video" and video is None:
            fo = s.get("field_order") or "progressive"
            video = {"codec": s.get("codec_name"), "profile": s.get("profile"), "width": s.get("width"),
                     "height": s.get("height"), "fps": _rate(s.get("avg_frame_rate") or s.get("r_frame_rate")),
                     "scan": "progressive" if fo in ("progressive", "unknown") else f"interlaced ({fo})",
                     "pix_fmt": s.get("pix_fmt"), "aspect": s.get("display_aspect_ratio"),
                     "bit_rate": int(s["bit_rate"]) if s.get("bit_rate", "").isdigit() else None}
            cc = bool(s.get("closed_captions"))
        elif s.get("codec_type") == "audio":
            tags = s.get("tags") or {}
            hn = tags.get("handler_name") or ""
            generic = not hn or any(g in hn.lower() for g in ("soundhandler", "sound media handler", "core media audio", "gpac", "handler"))
            audio.append({"index": len(audio), "codec": s.get("codec_name"), "channels": s.get("channels"),
                          "layout": s.get("channel_layout"), "sample_rate": s.get("sample_rate"),
                          "language": tags.get("language", "und"), "label": tags.get("title") or ("" if generic else hn)})
        elif s.get("codec_type") == "subtitle":
            cc = True
    fmt = p.get("format", {})
    name = fmt.get("format_name") or ""
    container = next((v for k, v in (("mp4", "MP4/MOV"), ("mxf", "MXF"), ("mpegts", "MPEG-TS"), ("matroska", "MKV"),
                                     ("avi", "AVI")) if k in name.split(",")), name)
    return {"container": container, "size": int(fmt["size"]) if fmt.get("size", "").isdigit() else None,
            "video": video, "audio_tracks": audio, "embedded_captions": cc}


def poster(src, dst, duration):
    """One frame from a third of the way in, for the library and Coming Up panels."""
    t = max(0.0, min(duration * 0.33, duration - 0.1)) if duration else 0
    subprocess.run(["ffmpeg", "-nostdin", "-y", "-loglevel", "error", "-ss", f"{t:.2f}", "-i", src,
                    "-frames:v", "1", "-vf", "scale=320:-2", "-q:v", "4", dst], capture_output=True)
    return os.path.exists(dst)


def tc_frames(h, m, s, f, fps=30):
    return ((int(h) * 60 + int(m)) * 60 + int(s)) * fps + int(f)


def parse_scc(text):
    """Validate an SCC (Scenarist, CEA-608) sidecar: header, timecodes in order, hex word pairs.
    Returns {ok, errors, captions, first_tc, last_tc, drop_frame}."""
    lines = [l.strip() for l in text.replace("\r", "").split("\n")]
    errors = []
    if not lines or lines[0] != SCC_HEADER:
        errors.append(f'first line must be "{SCC_HEADER}"')
    caps, first, last, prev, drop = 0, None, None, -1, None
    for n, line in enumerate(lines[1:], start=2):
        if not line:
            continue
        m = SCC_LINE.match(line)
        if not m:
            errors.append(f"line {n}: not 'HH:MM:SS:FF hex hex ...'")
            if len(errors) > 10:
                break
            continue
        h, mi, s, sep, f, _ = m.groups()
        drop = drop if drop is not None else sep == ";"
        fr = tc_frames(h, mi, s, f)
        if fr < prev:
            errors.append(f"line {n}: timecode goes backwards")
        prev = fr
        tc = f"{h}:{mi}:{s}{sep}{f}"
        first = first or tc
        last = tc
        caps += 1
    if not caps and not errors:
        errors.append("no caption lines")
    return {"ok": not errors, "errors": errors[:10], "captions": caps, "first_tc": first, "last_tc": last,
            "drop_frame": bool(drop)}


def safe_name(name):
    name = os.path.basename(name or "file")
    name = re.sub(r"[^A-Za-z0-9._-]+", "_", name).strip("._") or "file"
    return name[:120]


def side_kind(name, given=None):
    if given in SIDE_KINDS:
        return given
    ext = name.lower().rsplit(".", 1)[-1] if "." in name else ""
    return {"scc": "captions_scc", "srt": "captions_other", "vtt": "captions_other", "ttml": "captions_other",
            "dfxp": "captions_other", "xml": "document", "pdf": "document", "jpg": "artwork", "jpeg": "artwork",
            "png": "artwork"}.get(ext, "other")


def readiness(meta):
    """Library-level flags shown on the Library page and used by the Playout readiness panel."""
    caps = [f for f in meta.get("side_files", []) if f["kind"].startswith("captions")]
    return {"captions": bool(caps) or bool(meta.get("embedded_captions")),
            "caption_errors": [e for f in caps for e in f.get("errors", [])],
            "audio_tracks": len(meta.get("audio_tracks", [])), "rescue": bool(meta.get("rescue"))}
