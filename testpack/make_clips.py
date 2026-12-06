#!/usr/bin/env python3
"""Generate the MCR test-pack clips with FFmpeg (no other dependencies).

Every clip carries a burned-in slate (clip ID, title, source format, purpose),
running timecode and a frame counter so an operator can identify it on the
preview player and in the HLS output. Programme clips also carry an A/V sync
"pip": a white flash with a 1 kHz beep on every whole second.

The clips are deliberately NOT all in the house format (720p25 H.264/AAC 48 kHz):
they exercise the ingest normaliser (interlaced MXF, 29.97p, SD 4:3, vertical,
VP9/Opus WebM, no audio, 5.1) and the ingest QC (black and silence detection).

Usage:  python3 testpack/make_clips.py [out_dir]     (default testpack/clips)
"""
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, "clips")
FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
MONO = "/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf"


def esc(t):
    return t.replace("\\", "\\\\").replace(":", r"\:").replace("'", "").replace(",", r"\,").replace("%", r"\%")


def overlay(cid, title, fmt, purpose, h, fps, sync=True, countdown=0):
    """drawtext chain: slate box, timecode, frame counter, optional sync flash/countdown."""
    s = h / 720
    fs = lambda n: max(10, int(n * s))
    parts = [
        f"drawbox=x=0:y=ih*0.06:w=iw:h=ih*0.30:color=black@0.55:t=fill",
        f"drawtext=fontfile={FONT}:text='{esc(cid)}  {esc(title)}':fontsize={fs(46)}:fontcolor=white:x=(w-tw)/2:y=h*0.09",
        f"drawtext=fontfile={FONT}:text='{esc(fmt)}':fontsize={fs(26)}:fontcolor=#ffd34d:x=(w-tw)/2:y=h*0.09+{fs(62)}",
        f"drawtext=fontfile={FONT}:text='{esc(purpose)}':fontsize={fs(22)}:fontcolor=white@0.9:x=(w-tw)/2:y=h*0.09+{fs(104)}",
        f"drawtext=fontfile={MONO}:text='%{{pts\\:hms}}':fontsize={fs(40)}:fontcolor=yellow:box=1:boxcolor=black@0.7:boxborderw={fs(10)}:x=w*0.05:y=h*0.84",
        f"drawtext=fontfile={MONO}:text='F %{{frame_num}}':fontsize={fs(40)}:fontcolor=#7fffd4:box=1:boxcolor=black@0.7:boxborderw={fs(10)}:x=w*0.95-tw:y=h*0.84",
    ]
    if sync:
        # white square for the first 2 frames of every second, in step with the beep
        parts.append(f"drawbox=x=iw/2-{fs(60)}:y=ih*0.62:w={fs(120)}:h={fs(120)}:color=white:t=fill:"
                     f"enable='lt(mod(t\\,1)\\,{2.0 / fps:.4f})'")
    if countdown:
        parts.append(f"drawtext=fontfile={FONT}:text='%{{eif\\:{countdown}-floor(t)\\:d}}':fontsize={fs(220)}:"
                     f"fontcolor=white:box=1:boxcolor=#c0392b@0.85:boxborderw={fs(30)}:x=(w-tw)/2:y=h*0.45")
    return ",".join(parts)


def beep_audio(seconds, hz=1000, rate=48000, level_db=-20):
    """Tone burst of 2 frames' length (80 ms) on every whole second, silence between."""
    amp = 10 ** (level_db / 20)
    return (f"aevalsrc='if(lt(mod(t\\,1)\\,0.08)\\,{amp:.4f}*sin(2*PI*{hz}*t)\\,0)|"
            f"if(lt(mod(t\\,1)\\,0.08)\\,{amp:.4f}*sin(2*PI*{hz}*t)\\,0)':s={rate}:d={seconds}")


def run(cmd):
    print("  ", " ".join(cmd[:6]), "...", cmd[-1], flush=True)
    subprocess.run(["ffmpeg", "-nostdin", "-y", "-loglevel", "error"] + cmd, check=True)


CLIPS = []


def clip(**kw):
    CLIPS.append(kw)
    return kw


def build(c):
    p = os.path.join(OUT, c["file"])
    if os.path.exists(p):
        return
    print(f"{c['id']} {c['title']} -> {c['file']}", flush=True)
    c["make"](p)


# ------------------------------------------------------------------ the clips
def t01(p):  # bars and tone, MPEG-2 1080i25 in MXF OP1a, PCM audio
    vf = overlay("T01", "Bars and tone", "MXF OP1a, MPEG-2 1920x1080i25 TFF, PCM 16-bit 48k -20 dBFS", "Line-up: interlaced MXF ingest", 1080, 25, sync=False)
    run(["-f", "lavfi", "-i", "smptehdbars=s=1920x1080:r=25", "-f", "lavfi", "-i", "sine=frequency=1000:sample_rate=48000",
         "-t", "20", "-vf", vf + ",format=yuv422p,setfield=tff", "-af", "volume=-17dB,pan=stereo|c0=c0|c1=c0",
         "-c:v", "mpeg2video", "-b:v", "1500k", "-maxrate", "1500k", "-bufsize", "1M", "-flags", "+ilme+ildct", "-top", "1", "-g", "12",
         "-c:a", "pcm_s16le", "-f", "mxf", p])


def t02(p):  # 10 s countdown leader with a beep each second
    vf = overlay("T02", "Countdown leader", "MP4, H.264 1280x720p25, AAC 48k", "Start-time accuracy: as-run deviation", 720, 25, countdown=10)
    run(["-f", "lavfi", "-i", "color=c=#1b2a49:s=1280x720:r=25", "-f", "lavfi", "-i", beep_audio(10),
         "-t", "10", "-vf", vf + ",format=yuv420p", "-c:v", "libx264", "-preset", "veryfast", "-crf", "24", "-g", "50",
         "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart", p])


def t03(p):  # programme A, 1080p29.97 QuickTime
    vf = overlay("T03", "Test Programme A", "MOV, H.264 1920x1080p29.97, AAC 48k", "Frame-rate conversion 29.97 to 25, A/V sync pip", 1080, 29.97)
    run(["-f", "lavfi", "-i", "gradients=s=1920x1080:r=30000/1001:speed=0.02:n=3", "-f", "lavfi", "-i", beep_audio(120),
         "-t", "120", "-vf", vf + ",format=yuv420p", "-c:v", "libx264", "-preset", "veryfast", "-crf", "28", "-g", "60",
         "-c:a", "aac", "-b:a", "128k", p])


def t04(p):  # programme B, SD 4:3 PAL interlaced MPEG-2 PS
    vf = overlay("T04", "Test Programme B (SD 4:3)", "MPEG-PS, MPEG-2 720x576i25 4:3, MP2", "SD upscale + pillarbox", 576, 25)
    run(["-f", "lavfi", "-i", "smptebars=s=720x576:r=25", "-f", "lavfi", "-i", beep_audio(60, hz=800),
         "-t", "60", "-vf", vf + ",format=yuv420p,setsar=16/15,setfield=tff", "-aspect", "4:3",
         "-c:v", "mpeg2video", "-b:v", "800k", "-maxrate", "800k", "-bufsize", "500k", "-flags", "+ilme+ildct", "-top", "1", "-g", "12",
         "-c:a", "mp2", "-b:a", "192k", "-ar", "48000", "-f", "dvd", p])


def t05(p):  # programme C, vertical 9:16 VP9/Opus WebM
    vf = overlay("T05", "Test Programme C", "WebM, VP9 1080x1920 (9:16) 30p, Opus", "Vertical source: scale + side pads", 1920, 30)
    run(["-f", "lavfi", "-i", "gradients=s=1080x1920:r=30:speed=0.03", "-f", "lavfi", "-i", beep_audio(45, hz=660),
         "-t", "45", "-vf", vf + ",format=yuv420p", "-c:v", "libvpx-vp9", "-b:v", "1M", "-deadline", "realtime", "-cpu-used", "8",
         "-c:a", "libopus", "-b:a", "96k", p])


def t06(p):  # programme D, no audio track
    vf = overlay("T06", "Test Programme D (no audio)", "MP4, H.264 1280x720p25, NO audio track", "Ingest adds silent stereo; QC must flag silence", 720, 25, sync=False)
    run(["-f", "lavfi", "-i", "testsrc=s=1280x720:r=25", "-t", "30", "-vf", vf + ",format=yuv420p",
         "-c:v", "libx264", "-preset", "veryfast", "-crf", "26", "-g", "50", "-an", "-movflags", "+faststart", p])


def t07(p):  # programme E, 5.1 audio, distinct tone per channel
    vf = overlay("T07", "Test Programme E (5.1)", "MP4, H.264 1920x1080p25, AAC 5.1 (L R C LFE Ls Rs)", "Downmix 5.1 to stereo", 1080, 25)
    tones = [400, 500, 600, 60, 700, 800]
    expr = "|".join(f"0.1*sin(2*PI*{f}*t)" for f in tones)
    run(["-f", "lavfi", "-i", "rgbtestsrc=s=1920x1080:r=25", "-f", "lavfi", "-i", f"aevalsrc='{expr}':s=48000:d=30:c=5.1",
         "-t", "30", "-vf", vf + ",format=yuv420p", "-c:v", "libx264", "-preset", "veryfast", "-crf", "28", "-g", "50",
         "-c:a", "aac", "-b:a", "256k", "-movflags", "+faststart", p])


def t08(p):  # QC trap: 3 s black at 15 s, 5 s silence at 25 s
    vf = overlay("T08", "QC trap clip", "MP4, H.264 1280x720p25, AAC", "QC must flag 1 black (15-18 s) + 1 silence (25-30 s)", 720, 25)
    vf += ",drawbox=x=0:y=0:w=iw:h=ih:color=black:t=fill:enable='between(t,15,18)'"
    run(["-f", "lavfi", "-i", "testsrc=s=1280x720:r=25", "-f", "lavfi", "-i", "sine=frequency=500:sample_rate=48000",
         "-t", "40", "-vf", vf + ",format=yuv420p", "-af", "volume=-14dB:enable='not(between(t,25,30))',volume=0:enable='between(t,25,30)'",
         "-c:v", "libx264", "-preset", "veryfast", "-crf", "26", "-g", "50", "-c:a", "aac", "-b:a", "128k", "-ac", "2",
         "-movflags", "+faststart", p])


def ad(cid, name, secs, color, hz):
    def f(p):
        vf = overlay(cid, f"Test ad: {name}", f"MP4, H.264 1280x720p25, AAC, {secs:g} s", "Linear ad inside an SCTE-35 break", 720, 25)
        run(["-f", "lavfi", "-i", f"color=c={color}:s=1280x720:r=25", "-f", "lavfi", "-i", beep_audio(secs, hz=hz, level_db=-18),
             "-t", f"{secs}", "-vf", vf + ",format=yuv420p", "-c:v", "libx264", "-preset", "veryfast", "-crf", "24", "-g", "50",
             "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart", p])
    return f


def t13(p):  # BRB slate
    vf = overlay("T13", "Slate: We'll be right back", "MP4, H.264 1280x720p25, AAC", "Filler / emergency slate", 720, 25, sync=False)
    run(["-f", "lavfi", "-i", "color=c=#123d2b:s=1280x720:r=25", "-f", "lavfi", "-i", "anoisesrc=a=0.02:c=pink:r=48000",
         "-t", "10", "-vf", vf + ",format=yuv420p", "-c:v", "libx264", "-preset", "veryfast", "-crf", "24", "-g", "50",
         "-c:a", "aac", "-b:a", "96k", "-ac", "2", "-movflags", "+faststart", p])


def t14(p):  # not a video at all
    open(p, "w").write("This is not a video file. Ingest must mark it FAILED and it must never reach air.\n")


def t15(p):  # 10 min long-form programme
    vf = overlay("T15", "Long-form programme (10 min)", "MP4, H.264 1280x720p25, AAC", "Long play: drift, late frames, HLS continuity", 720, 25)
    run(["-f", "lavfi", "-i", "smptehdbars=s=1280x720:r=25", "-f", "lavfi", "-i", beep_audio(600, hz=1000),
         "-t", "600", "-vf", vf + ",format=yuv420p", "-c:v", "libx264", "-preset", "veryfast", "-crf", "32", "-g", "50",
         "-c:a", "aac", "-b:a", "96k", "-movflags", "+faststart", p])


clip(id="T01", file="T01_bars_tone_1080i25.mxf", title="Bars and tone", kind="filler", seconds=20, make=t01)
clip(id="T02", file="T02_countdown_10s_720p25.mp4", title="Countdown leader", kind="filler", seconds=10, make=t02)
clip(id="T03", file="T03_programme_A_1080p2997.mov", title="Test Programme A", kind="program", seconds=120, make=t03)
clip(id="T04", file="T04_programme_B_SD_4x3_576i.mpg", title="Test Programme B (SD 4:3)", kind="program", seconds=60, make=t04)
clip(id="T05", file="T05_programme_C_vertical_9x16.webm", title="Test Programme C (vertical)", kind="program", seconds=45, make=t05)
clip(id="T06", file="T06_programme_D_no_audio.mp4", title="Test Programme D (no audio)", kind="program", seconds=30, expect="silence", make=t06)
clip(id="T07", file="T07_programme_E_5_1_audio.mp4", title="Test Programme E (5.1)", kind="program", seconds=30, make=t07)
clip(id="T08", file="T08_qc_trap_black_silence.mp4", title="QC trap clip", kind="program", seconds=40, expect="black+silence", make=t08)
clip(id="T09", file="T09_ad_15s.mp4", title="Test ad A 15s", kind="ad", seconds=15, make=ad("T09", "A 15s", 15, "#8e44ad", 1200))
clip(id="T10", file="T10_ad_30s.mp4", title="Test ad B 30s", kind="ad", seconds=30, make=ad("T10", "B 30s", 30, "#d35400", 1400))
clip(id="T11", file="T11_ad_odd_14.92s.mp4", title="Test ad C 14.92s (odd length)", kind="ad", seconds=14.92, make=ad("T11", "C 14.92s odd", 14.92, "#16a085", 1600))
clip(id="T12", file="T12_ad_20s.mp4", title="Test ad D 20s", kind="ad", seconds=20, make=ad("T12", "D 20s", 20, "#2c3e50", 1800))
clip(id="T13", file="T13_slate_be_right_back.mp4", title="Slate: We'll be right back", kind="filler", seconds=10, make=t13)
clip(id="T14", file="T14_not_a_video.mp4", title="Corrupt file (must fail ingest)", kind="program", seconds=0, expect="fail", make=t14)
clip(id="T15", file="T15_long_form_10min.mp4", title="Long-form programme (10 min)", kind="program", seconds=600, make=t15)


def main():
    os.makedirs(OUT, exist_ok=True)
    for c in CLIPS:
        build(c)
    manifest = [{k: v for k, v in c.items() if k != "make"} for c in CLIPS]
    json.dump(manifest, open(os.path.join(OUT, "clips.json"), "w"), indent=1)
    print("done:", OUT)


if __name__ == "__main__":
    main()
