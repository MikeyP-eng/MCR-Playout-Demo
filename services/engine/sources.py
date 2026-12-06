"""Decoders feeding the stand-in engine: each source is one ffmpeg process that
outputs raw yuv420p video and s16le PCM on two pipes, normalised to the house
format. The engine pulls exactly one frame (and its audio) per output tick."""
import collections
import logging
import os
import subprocess
import threading
import time

log = logging.getLogger("sources")


class Source:
    def __init__(self, label, input_args, width, height, fps, live=False, vqueue=12):
        self.label = label
        self.live = live
        self.W, self.H, self.fps = width, height, fps
        self.frame_bytes = width * height * 3 // 2
        self.audio_bytes = 48000 // fps * 4
        self.vq = collections.deque()
        self.aq = collections.deque()
        self.vmax = vqueue
        self.cv = threading.Condition()
        self.eof_v = self.eof_a = False
        self.started = time.time()
        self.frames_out = 0
        self.closed = False
        vr, vw = os.pipe()
        ar, aw = os.pipe()
        vf = (f"scale={width}:{height}:force_original_aspect_ratio=decrease,"
              f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,fps={fps},format=yuv420p")
        af = "aresample=48000:async=1,aformat=sample_fmts=s16:channel_layouts=stereo"
        cmd = ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", *input_args,
               "-map", "0:v:0", "-vf", vf, "-f", "rawvideo", "-pix_fmt", "yuv420p", f"pipe:{vw}",
               "-map", "0:a:0?", "-af", af, "-f", "s16le", "-ar", "48000", "-ac", "2", f"pipe:{aw}"]
        self.proc = subprocess.Popen(cmd, pass_fds=(vw, aw), stdin=subprocess.DEVNULL,
                                     stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        os.close(vw)
        os.close(aw)
        self._vf = os.fdopen(vr, "rb", buffering=0)
        self._af = os.fdopen(ar, "rb", buffering=0)
        threading.Thread(target=self._read, args=(self._vf, self.frame_bytes, self.vq, "v"), daemon=True).start()
        threading.Thread(target=self._read, args=(self._af, self.audio_bytes, self.aq, "a"), daemon=True).start()
        threading.Thread(target=self._stderr, daemon=True).start()

    def _stderr(self):
        for line in self.proc.stderr:
            log.warning("[%s] %s", self.label, line.decode(errors="replace").rstrip())

    def _read(self, f, n, q, kind):
        buf = bytearray()
        try:
            while not self.closed:
                chunk = f.read(n - len(buf))
                if not chunk:
                    break
                buf += chunk
                if len(buf) < n:
                    continue
                with self.cv:
                    limit = self.vmax if kind == "v" else self.vmax * 4
                    while len(q) >= limit and not self.closed:
                        if self.live:  # live: drop the oldest to keep latency bounded
                            q.popleft()
                            break
                        self.cv.wait(0.5)
                    q.append(bytes(buf))
                    self.cv.notify_all()
                buf = bytearray()
        except (OSError, ValueError):
            pass
        finally:
            with self.cv:
                if kind == "v":
                    self.eof_v = True
                else:
                    self.eof_a = True
                self.cv.notify_all()

    def ready(self):
        return len(self.vq) > 0

    def get(self, wait=0.0):
        """Return (video, audio) or (None, None) when nothing is available in time."""
        deadline = time.time() + wait
        with self.cv:
            while not self.vq and not self.eof_v and time.time() < deadline:
                self.cv.wait(max(0.001, deadline - time.time()))
            v = self.vq.popleft() if self.vq else None
            a = self.aq.popleft() if self.aq else None
            if v is not None and a is None and self.eof_a is False and not self.live:
                # audio briefly behind video: wait a little for it
                self.cv.wait(0.02)
                a = self.aq.popleft() if self.aq else None
            # keep A/V locked: drop surplus audio for live sources
            if self.live:
                while len(self.aq) > len(self.vq) + 4:
                    self.aq.popleft()
            self.cv.notify_all()
        if v is not None:
            self.frames_out += 1
        return v, a

    def finished(self):
        return self.eof_v and not self.vq

    def alive(self):
        return self.proc.poll() is None or bool(self.vq)

    def close(self):
        self.closed = True
        with self.cv:
            self.cv.notify_all()
        try:
            self.proc.kill()
        except Exception:
            pass
        for f in (self._vf, self._af):
            try:
                f.close()
            except Exception:
                pass
        try:
            self.proc.wait(timeout=2)
        except Exception:
            pass


def file_source(path, offset, width, height, fps, label=None):
    args = []
    if offset > 0.04:
        args += ["-ss", f"{offset:.3f}"]
    args += ["-i", path]
    return Source(label or os.path.basename(path), args, width, height, fps)


def live_source(url, width, height, fps, label="live"):
    args = ["-fflags", "nobuffer", "-rtsp_transport", "tcp", "-timeout", "5000000", "-i", url]
    return Source(label, args, width, height, fps, live=True, vqueue=8)
