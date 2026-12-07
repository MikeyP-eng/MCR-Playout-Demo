"""Output encoder for the stand-in engine (one ffmpeg process).

Outputs:
  * Mezzanine MPEG-TS (H.264 + AAC) over UDP to two independent senders,
    mezz-a and mezz-b, which add SCTE-35 and deliver over SRT (dual path).
    On AWS this is the engine -> MediaConnect -> MediaLive contribution.
  * HLS ladder (720p + 360p, 2 s segments) for the origin and the ad stitcher.
    On AWS this is MediaLive -> MediaPackage.
Interlaced channels: frames are rendered progressive at 2x rate and interlaced
here (top field first), never in the graphics."""
import json
import os
import queue
import subprocess
import threading
import logging

from services.common import config
from services.common.config import env

log = logging.getLogger("encoder")


def build_cmd(render_fps, afd, hls_dir):
    W, H, F = config.WIDTH, config.HEIGHT, config.FPS
    G = F * config.GOP_SECONDS
    preset = env("X264_PRESET", "veryfast")
    mezz_bitrate = env("MEZZ_BITRATE", "5M")
    mezz_targets = [t for t in env("MEZZ_TARGETS", "udp://mezz-a:5000,udp://mezz-b:5000").split(",") if t]
    interlaced = config.SCAN == "interlaced"
    if interlaced:
        main_chain = "tinterlace=mode=interleave_top,setfield=tff"
        low_chain = f"fps={F},scale=640:360"
        ilflags = ["-flags", "+ildct+ilme", "-top", "1", "-x264-params", "tff=1"]
    else:
        main_chain = "null"
        low_chain = "scale=640:360"
        ilflags = []
    fc = (f"[0:v]{main_chain},split=2[vm][vh];[vh]{low_chain}[vl];"
          f"[1:a]asplit=2[a1][a2]")
    hls_opts = ("hls_time=2:hls_list_size=30:hls_flags=delete_segments+program_date_time+independent_segments+temp_file")
    # CBR mezzanine with null-packet stuffing: broadcast practice, and TSDuck's
    # spliceinject replaces null packets with the SCTE-35 sections.
    muxrate = env("MEZZ_MUXRATE", "7000000")
    tee = [f"[f=mpegts:onfail=ignore:mpegts_service_id=1:muxrate={muxrate}:max_delay=1500000]{t}?pkt_size=1316"
           for t in mezz_targets]
    # low-latency program preview for the operator GUI: plain TS to the preview relay, which
    # republishes to MediaMTX for WebRTC (WHEP). On AWS: MediaLive output -> confidence monitor.
    preview = env("PREVIEW_TARGET", "udp://program-preview:5002")
    if preview:
        tee.append(f"[f=mpegts:onfail=ignore:mpegts_service_id=1]{preview}?pkt_size=1316")
    tee.append(f"[f=hls:onfail=ignore:{hls_opts}:hls_segment_filename={hls_dir}/720p/seg_%d.ts]{hls_dir}/720p/index.m3u8")
    x264_common = ["-preset", preset, "-g", str(G), "-keyint_min", str(G), "-sc_threshold", "0", "-bf", "0"]
    return [
        "ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "warning",
        "-f", "rawvideo", "-pix_fmt", "yuv420p", "-s", f"{W}x{H}", "-r", str(render_fps),
        "-thread_queue_size", "64", "-i", "pipe:0",
        "-f", "s16le", "-ar", "48000", "-ac", "2", "-thread_queue_size", "1024", "-i", f"pipe:{afd}",
        "-filter_complex", fc,
        # main: 720 rendition shared by mezzanine and HLS top rung
        "-map", "[vm]", "-map", "[a1]", "-c:v", "libx264", *x264_common, *ilflags,
        "-b:v", mezz_bitrate, "-maxrate", mezz_bitrate, "-bufsize", env("MEZZ_BUFSIZE", "2500k"),
        "-c:a", "aac", "-b:a", "128k", "-ar", "48000", "-f", "tee", "-use_fifo", "1", "|".join(tee),
        # low rung
        "-map", "[vl]", "-map", "[a2]", "-c:v", "libx264", *x264_common, "-b:v", "800k", "-maxrate", "800k",
        "-bufsize", "1600k", "-c:a", "aac", "-b:a", "96k", "-ar", "48000",
        "-f", "hls", "-hls_time", "2", "-hls_list_size", "30",
        "-hls_flags", "delete_segments+program_date_time+independent_segments+temp_file",
        "-hls_segment_filename", f"{hls_dir}/360p/seg_%d.ts", f"{hls_dir}/360p/index.m3u8",
    ]


class Encoder:
    def __init__(self, render_fps, hls_dir):
        self.hls_dir = hls_dir
        for v in ("720p", "360p"):
            os.makedirs(f"{hls_dir}/{v}", exist_ok=True)
            for f in os.listdir(f"{hls_dir}/{v}"):
                os.remove(f"{hls_dir}/{v}/{f}")
        with open(f"{hls_dir}/master.m3u8", "w") as f:
            f.write("#EXTM3U\n#EXT-X-VERSION:3\n#EXT-X-INDEPENDENT-SEGMENTS\n"
                    f'#EXT-X-STREAM-INF:BANDWIDTH=5300000,AVERAGE-BANDWIDTH=5200000,RESOLUTION={config.WIDTH}x{config.HEIGHT},CODECS="avc1.64001f,mp4a.40.2"\n720p/index.m3u8\n'
                    '#EXT-X-STREAM-INF:BANDWIDTH=950000,AVERAGE-BANDWIDTH=900000,RESOLUTION=640x360,CODECS="avc1.64001e,mp4a.40.2"\n360p/index.m3u8\n')
        ar, aw = os.pipe()
        cmd = build_cmd(render_fps, ar, hls_dir)
        log.info("encoder: %s", " ".join(cmd))
        self.proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, pass_fds=(ar,), stderr=subprocess.PIPE)
        os.close(ar)
        self.audio = os.fdopen(aw, "wb", buffering=0)
        self.video = self.proc.stdin
        # Separate writer threads: ffmpeg opens/probes its inputs one after the other,
        # so writing both pipes from one thread can deadlock.
        self.vq = queue.Queue(maxsize=25)
        self.aq = queue.Queue(maxsize=200)
        self.broken = False
        threading.Thread(target=self._writer, args=(self.vq, self.video), daemon=True).start()
        threading.Thread(target=self._writer, args=(self.aq, self.audio), daemon=True).start()
        threading.Thread(target=self._stderr, daemon=True).start()

    def _writer(self, q, f):
        try:
            while True:
                f.write(q.get())
        except (BrokenPipeError, OSError, ValueError):
            self.broken = True

    def _stderr(self):
        for line in self.proc.stderr:
            log.warning("[encoder] %s", line.decode(errors="replace").rstrip())

    def write(self, video: bytes, audio: bytes):
        if self.broken:
            raise BrokenPipeError("encoder gone")
        self.vq.put(video)
        self.aq.put(audio)

    def write_epoch(self, t0, render_fps):
        """Lets the stitcher map HLS media sequence numbers to wall-clock time."""
        tmp = f"{self.hls_dir}/epoch.json.tmp"
        with open(tmp, "w") as f:
            json.dump({"t0": t0, "segment_seconds": config.GOP_SECONDS, "render_fps": render_fps}, f)
        os.replace(tmp, f"{self.hls_dir}/epoch.json")

    def alive(self):
        return self.proc.poll() is None and not self.broken
