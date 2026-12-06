"""Shared configuration. Everything comes from environment variables so the same
code runs in Docker Compose today and in containers on AWS later."""
import os

def env(name, default=None, cast=str):
    v = os.environ.get(name)
    if v is None or v == "":
        return default
    return cast(v)

TZ = env("TZ", "America/New_York")
CHANNEL_ID = env("CHANNEL_ID", "mcr-demo-1")
CHANNEL_NAME = env("CHANNEL_NAME", "MCR Demo Channel 1")

# Video house format for the demo (spec target is 1080; Chromebook demo runs 720p).
WIDTH = env("VIDEO_WIDTH", 1280, int)
HEIGHT = env("VIDEO_HEIGHT", 720, int)
FPS = env("VIDEO_FPS", 25, int)            # output frame rate
SCAN = env("VIDEO_SCAN", "progressive")    # progressive | interlaced (render 2x fps progressive, interlace at encode)
GOP_SECONDS = 2                            # GOP and HLS segment length; all schedule starts align to it
AUDIO_RATE = 48000
