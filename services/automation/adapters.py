"""Playout adapters: how the automation tells the media plane what to do.

LocalEngineAdapter drives the demo's stand-in engine over HTTP.
MediaLiveAdapter is where the same operations map onto AWS Elemental MediaLive
at deployment (input switch / schedule actions / SCTE-35 / motion graphics).
The GUI and scheduler only talk to this interface, so they move unchanged."""
import httpx

from services.common.config import env


class PlayoutAdapter:
    def status(self): ...
    def take_live(self, path): ...
    def return_to_schedule(self): ...
    def graphics(self, cmd: dict): ...
    def break_now(self, seconds: int): ...
    def break_slate(self, cmd): ...
    def take_next(self, at: float, item_id: str | None = None, slot: float | None = None): ...
    def hold(self, on: bool): ...
    def rescue(self, on: bool): ...


class LocalEngineAdapter(PlayoutAdapter):
    def __init__(self, url):
        self.url = url.rstrip("/")

    def _post(self, path, body=None):
        r = httpx.post(f"{self.url}{path}", json=body or {}, timeout=5)
        r.raise_for_status()
        return r.json()

    def status(self):
        r = httpx.get(f"{self.url}/status", timeout=3)
        r.raise_for_status()
        return r.json()

    def take_live(self, path):
        return self._post("/take_live", {"path": path})

    def return_to_schedule(self):
        return self._post("/return")

    def graphics(self, cmd):
        return self._post("/graphics", cmd)

    def break_now(self, seconds):
        return self._post("/break", {"seconds": seconds})

    def break_slate(self, cmd):
        if cmd is None:
            r = httpx.get(f"{self.url}/break_slate", timeout=3)
            r.raise_for_status()
            return r.json()
        return self._post("/break_slate", cmd)

    def take_next(self, at, item_id=None, slot=None):
        return self._post("/take_next", {"at": at, "item_id": item_id, "slot": slot})

    def hold(self, on):
        return self._post("/hold", {"on": on})

    def rescue(self, on):
        return self._post("/rescue", {"on": on})


class MediaLiveAdapter(PlayoutAdapter):
    """Deployment mapping (not used in the demo):
    take_live          -> BatchUpdateSchedule: InputSwitch action to the live MediaConnect input
    return_to_schedule -> InputSwitch back to the engine contribution input
    graphics           -> MotionGraphicsActivate / StaticImageActivate schedule actions
    break_now          -> Scte35SpliceInsert schedule action (immediate)
    break_slate        -> slate input / StaticImageActivate during unfilled break time
    take_next          -> engine: next item at the given GOP boundary (playlist push); MediaLive
                          follows the engine output, nothing to schedule there
    hold               -> engine hold (the in-house engine owns sequencing)
    rescue             -> InputSwitch to the rescue input (input failover pair with the rescue
                          loop as secondary), plus engine rescue on its own faults
    status             -> DescribeChannel + CloudWatch alerts"""

    def __init__(self, channel_id, region):
        self.channel_id, self.region = channel_id, region

    def _todo(self, *a, **k):
        raise NotImplementedError("MediaLive adapter is implemented at AWS deployment")

    status = take_live = return_to_schedule = graphics = break_now = break_slate = take_next = hold = rescue = _todo


def make_adapter():
    kind = env("PLAYOUT_ADAPTER", "local")
    if kind == "medialive":
        return MediaLiveAdapter(env("MEDIALIVE_CHANNEL_ID"), env("AWS_REGION"))
    return LocalEngineAdapter(env("ENGINE_URL", "http://engine:8100"))
