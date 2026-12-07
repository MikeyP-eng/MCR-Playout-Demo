"""Progressive graphics compositor for the stand-in engine.

Graphics are rendered progressive (RGBA via Pillow) and keyed onto progressive
frames. When the channel is interlaced, interlacing happens only at encode
(see encoder.py), which is the approach Brane accepted for INF-CHN-03."""
import math
import threading
import time

import numpy as np
from PIL import Image, ImageDraw, ImageFont

FONT_BOLD = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"


def font(size, bold=False):
    return ImageFont.truetype(FONT_BOLD if bold else FONT, size)


class Layer:
    """An RGBA image converted once to YUV420 planes plus alpha, positioned at (x, y)."""

    def __init__(self, img: Image.Image, x: int, y: int):
        w, h = img.size
        w -= w % 2
        h -= h % 2
        img = img.crop((0, 0, w, h))
        self.x, self.y = x - x % 2, y - y % 2
        rgba = np.asarray(img.convert("RGBA"), dtype=np.float32)
        r, g, b, a = rgba[..., 0], rgba[..., 1], rgba[..., 2], rgba[..., 3]
        Y = 16 + 0.1826 * r + 0.6142 * g + 0.0620 * b
        U = 128 - 0.1006 * r - 0.3386 * g + 0.4392 * b
        V = 128 + 0.4392 * r - 0.3989 * g - 0.0403 * b
        sub = lambda p: p.reshape(h // 2, 2, w // 2, 2).mean(axis=(1, 3))
        self.w, self.h = w, h
        self.a = a.astype(np.uint16)
        self.ia = (255 - self.a)
        self.yA = (Y * a).astype(np.uint32)
        a2 = sub(a)
        self.a2 = a2.astype(np.uint16)
        self.ia2 = 255 - self.a2
        self.uA = (sub(U) * a2).astype(np.uint32)
        self.vA = (sub(V) * a2).astype(np.uint32)

    def blend(self, Yp, Up, Vp, k=1.0):
        """Key the layer onto the frame; k (0..1) scales its opacity (fades)."""
        x, y, w, h = self.x, self.y, self.w, self.h
        H, W = Yp.shape
        if x + w > W or y + h > H or k <= 0:
            return
        x2, y2, w2, h2 = x // 2, y // 2, w // 2, h // 2
        if k >= 1:
            reg = Yp[y:y + h, x:x + w]
            reg[:] = ((reg * self.ia + self.yA) // 255).astype(np.uint8)
            for P, A in ((Up, self.uA), (Vp, self.vA)):
                reg = P[y2:y2 + h2, x2:x2 + w2]
                reg[:] = ((reg * self.ia2 + A) // 255).astype(np.uint8)
            return
        kk = int(k * 256)
        reg = Yp[y:y + h, x:x + w]
        reg[:] = ((reg.astype(np.uint32) * (65280 - self.a.astype(np.uint32) * kk) + self.yA * kk) // 65280).astype(np.uint8)
        for P, A in ((Up, self.uA), (Vp, self.vA)):
            reg = P[y2:y2 + h2, x2:x2 + w2]
            reg[:] = ((reg.astype(np.uint32) * (65280 - self.a2.astype(np.uint32) * kk) + A * kk) // 65280).astype(np.uint8)


class Graphics:
    def __init__(self, width, height, channel_name, standin_bug=True):
        self.W, self.H = width, height
        self.lock = threading.Lock()
        self.state = {"logo": True, "clock": False, "lower_third": None, "standin_bug": standin_bug}
        self.s = height / 720.0
        self._logo = self._make_logo(channel_name)
        self._standin = self._make_standin()
        self._live = self._make_tag("LIVE", (200, 20, 30, 230))
        self._lt = None
        self._clock = None
        self._clock_sec = None
        self.overlays = {}   # scheduled secondary-event graphics: key -> overlay dict

    def _px(self, v):
        return int(v * self.s)

    def _make_logo(self, name):
        txt = "MCR 1"
        f = font(self._px(30), True)
        img = Image.new("RGBA", (self._px(150), self._px(56)), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        d.rounded_rectangle((0, 0, img.width - 1, img.height - 1), radius=self._px(10), fill=(255, 255, 255, 70))
        d.text((img.width // 2, img.height // 2), txt, font=f, fill=(255, 255, 255, 230), anchor="mm")
        return Layer(img, self.W - img.width - self._px(40), self._px(30))

    def _make_standin(self):
        f = font(self._px(14))
        txt = "STAND-IN ENGINE (ffmpeg) - not the in-house engine"
        img = Image.new("RGBA", (self._px(430), self._px(24)), (0, 0, 0, 120))
        ImageDraw.Draw(img).text((self._px(8), img.height // 2), txt, font=f, fill=(255, 210, 0, 255), anchor="lm")
        return Layer(img, self._px(20), self.H - img.height - self._px(14))

    def _make_tag(self, txt, color):
        f = font(self._px(24), True)
        img = Image.new("RGBA", (self._px(90), self._px(40)), color)
        ImageDraw.Draw(img).text((img.width // 2, img.height // 2), txt, font=f, fill=(255, 255, 255, 255), anchor="mm")
        return Layer(img, self._px(40), self._px(30))

    def _make_lower_third(self, title, subtitle):
        w, h = self._px(820), self._px(110)
        img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        d.rectangle((0, 0, self._px(10), h), fill=(0, 160, 255, 255))
        d.rectangle((self._px(10), 0, w, self._px(62)), fill=(10, 20, 40, 220))
        d.rectangle((self._px(10), self._px(62), w, h), fill=(0, 110, 200, 220))
        d.text((self._px(28), self._px(31)), title, font=font(self._px(34), True), fill="white", anchor="lm")
        if subtitle:
            d.text((self._px(28), self._px(86)), subtitle, font=font(self._px(24)), fill="white", anchor="lm")
        return Layer(img, self._px(80), self.H - h - self._px(70))

    def _make_clock(self, now):
        t = time.strftime("%H:%M:%S", time.localtime(now))
        img = Image.new("RGBA", (self._px(140), self._px(40)), (0, 0, 0, 140))
        ImageDraw.Draw(img).text((img.width // 2, img.height // 2), t, font=font(self._px(24), True),
                                 fill="white", anchor="mm")
        return Layer(img, self.W - img.width - self._px(40), self._px(96))

    # ---------------- scheduled overlays (secondary events)
    def make_layer(self, kind, params, start, stop):
        """Build the layer for a graphic event; countdown re-renders each second."""
        if kind == "lower_third":
            return self._make_lower_third(params.get("title") or "Lower third", params.get("subtitle", ""))
        if kind == "fullscreen":
            img = Image.new("RGBA", (self.W, self.H), (8, 30, 70, 235))
            d = ImageDraw.Draw(img)
            d.text((self.W // 2, self.H // 2 - self._px(30)), params.get("title") or "", font=font(self._px(56), True),
                   fill="white", anchor="mm")
            if params.get("subtitle"):
                d.text((self.W // 2, self.H // 2 + self._px(40)), params["subtitle"], font=font(self._px(28)),
                       fill=(190, 210, 240), anchor="mm")
            return Layer(img, 0, 0)
        return None

    def _make_countdown(self, label, secs):
        txt = f"{label}  {secs // 60:d}:{secs % 60:02d}" if label else f"{secs // 60:d}:{secs % 60:02d}"
        f = font(self._px(26), True)
        w = int(f.getlength(txt)) + self._px(36)
        img = Image.new("RGBA", (w, self._px(46)), (180, 20, 40, 220))
        ImageDraw.Draw(img).text((w // 2, img.height // 2), txt, font=f, fill="white", anchor="mm")
        return Layer(img, (self.W - w) // 2, self._px(30))

    def overlay_on(self, key, kind, params, start, stop, z=None):
        z = int(params.get("z", z if z is not None else {"countdown": 30, "lower_third": 40, "fullscreen": 60}.get(kind, 50)))
        ov = {"kind": kind, "params": params, "start": start, "stop": stop, "z": z,
              "fade_in": float(params.get("fade_in", 0.5)), "fade_out": float(params.get("fade_out", 0.5)),
              "layer": self.make_layer(kind, params, start, stop), "sec": None}
        with self.lock:
            self.overlays[key] = ov

    def overlay_off(self, key):
        with self.lock:
            self.overlays.pop(key, None)

    def _draw_overlays(self, Yp, Up, Vp, now):
        with self.lock:
            ovs = sorted(self.overlays.values(), key=lambda o: o["z"])
        for o in ovs:
            # fade timing is independent of the event boundaries: fade-in after start, fade-out before stop
            k = 1.0
            if o["fade_in"] > 0:
                k = min(k, max(0.0, (now - o["start"]) / o["fade_in"]))
            if o["fade_out"] > 0:
                k = min(k, max(0.0, (o["stop"] - now) / o["fade_out"]))
            if o["kind"] == "countdown":
                target = o["params"].get("target_time") or o["stop"]
                secs = max(0, int(math.ceil(target - now)))
                if secs != o["sec"]:
                    o["layer"], o["sec"] = self._make_countdown(o["params"].get("label", ""), secs), secs
            if o["layer"]:
                o["layer"].blend(Yp, Up, Vp, k)

    def set(self, cmd: dict):
        with self.lock:
            for k in ("logo", "clock", "standin_bug"):
                if k in cmd:
                    self.state[k] = bool(cmd[k])
            if "lower_third" in cmd:
                lt = cmd["lower_third"]
                if lt and lt.get("title"):
                    self.state["lower_third"] = {"title": lt["title"], "subtitle": lt.get("subtitle", "")}
                    self._lt = self._make_lower_third(lt["title"], lt.get("subtitle", ""))
                else:
                    self.state["lower_third"] = None
                    self._lt = None
            return dict(self.state)

    def apply(self, frame: bytearray, now: float, live: bool):
        W, H = self.W, self.H
        arr = np.frombuffer(frame, dtype=np.uint8)
        Yp = arr[:W * H].reshape(H, W)
        Up = arr[W * H:W * H * 5 // 4].reshape(H // 2, W // 2)
        Vp = arr[W * H * 5 // 4:].reshape(H // 2, W // 2)
        with self.lock:
            st = dict(self.state)
            lt = self._lt
        if st["logo"]:
            self._logo.blend(Yp, Up, Vp)
        if st["clock"]:
            sec = int(now)
            if sec != self._clock_sec:
                self._clock, self._clock_sec = self._make_clock(now), sec
            self._clock.blend(Yp, Up, Vp)
        if lt:
            lt.blend(Yp, Up, Vp)
        if self.overlays:
            self._draw_overlays(Yp, Up, Vp, now)
        if live:
            self._live.blend(Yp, Up, Vp)
        if st["standin_bug"]:
            self._standin.blend(Yp, Up, Vp)


def slate(width, height, title, subtitle=""):
    """A full-frame slate as a yuv420p frame (bytes)."""
    img = Image.new("RGB", (width, height), (12, 18, 32))
    d = ImageDraw.Draw(img)
    s = height / 720
    d.text((width // 2, height // 2 - int(30 * s)), title, font=font(int(48 * s), True), fill="white", anchor="mm")
    if subtitle:
        d.text((width // 2, height // 2 + int(40 * s)), subtitle, font=font(int(26 * s)), fill=(180, 190, 210), anchor="mm")
    frame = bytearray(width * height * 3 // 2)
    Layer(img.convert("RGBA"), 0, 0).blend(*_planes(frame, width, height))
    return bytes(frame)


def _planes(frame, W, H):
    arr = np.frombuffer(frame, dtype=np.uint8)
    return (arr[:W * H].reshape(H, W), arr[W * H:W * H * 5 // 4].reshape(H // 2, W // 2),
            arr[W * H * 5 // 4:].reshape(H // 2, W // 2))


def black(width, height):
    return bytes([16]) * (width * height) + bytes([128]) * (width * height // 2)
