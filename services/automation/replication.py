"""Dual-region automation (simulated with two containers, region A and region B).

One region is leader and takes writes; the other follows and keeps a full copy.
If the leader is unreachable for FAILOVER_SECONDS the follower promotes itself
with a higher epoch. The player always follows the highest-epoch leader, and
airs from its local cache if neither region answers.

On AWS: two regions running this same service, with the store on DynamoDB global
tables and the leader lease in DynamoDB (conditional writes) instead of HTTP probes."""
import logging
import threading
import time

import httpx

from services.common.config import env

log = logging.getLogger("replication")
FAILOVER_SECONDS = env("FAILOVER_SECONDS", 10, int)


class Replicator:
    def __init__(self, store, region, peer_url, preferred_leader):
        self.store = store
        self.region = region
        self.peer_url = peer_url
        self.preferred = preferred_leader
        self.role = "starting"
        self.epoch = store.get_meta("epoch", 1)
        self.peer = None
        self.last_peer_ok = 0.0
        self.started = time.time()
        self.events = []
        # Started without reaching the peer: this region may hold stale data, so it serves the
        # playlist it has (the channel keeps airing) but takes no edits until it reaches its
        # peer or an operator confirms it should lead. Otherwise edits made here are lost when
        # a peer with newer data returns.
        self.isolated = False

    def note(self, msg):
        log.info(msg)
        self.events.append({"ts": time.time(), "msg": msg})
        self.events = self.events[-50:]

    def state(self):
        return {"region": self.region, "role": self.role, "epoch": self.epoch,
                "data_version": self.store.get_meta("data_version", 0),
                # only a summary of the peer: its own state embeds ours, so nesting would grow forever
                "peer": {k: (self.peer or {}).get(k) for k in ("region", "role", "epoch", "data_version")},
                "peer_ok": time.time() - self.last_peer_ok < 5,
                "isolated": self.isolated,
                "events": self.events[-10:]}

    def is_leader(self):
        return self.role == "leader"

    def _set(self, role, epoch=None):
        if epoch is not None and epoch != self.epoch:
            self.epoch = epoch
            self.store.set_meta("epoch", epoch)
        if role != self.role:
            self.note(f"region {self.region}: {self.role} -> {role} (epoch {self.epoch})")
            self.role = role

    def promote(self, reason):
        peer_epoch = (self.peer or {}).get("epoch", 0)
        self._set("leader", max(self.epoch, peer_epoch) + 1)
        self.isolated = False
        self.note(f"region {self.region} promoted: {reason}")

    def start(self):
        threading.Thread(target=self._loop, daemon=True).start()

    def _probe(self):
        try:
            r = httpx.get(f"{self.peer_url}/api/replica/state", timeout=1.5)
            r.raise_for_status()
            self.peer = r.json()
            self.last_peer_ok = time.time()
            return self.peer
        except Exception:
            return None

    def _pull(self):
        r = httpx.get(f"{self.peer_url}/api/replica/snapshot", timeout=10)
        r.raise_for_status()
        self.store.restore(r.json())

    def _loop(self):
        while True:
            try:
                self._tick()
            except Exception as e:  # keep the loop alive
                log.warning("replication tick failed: %s", e)
            time.sleep(2)

    def _tick(self):
        peer = self._probe()
        now = time.time()
        if peer:
            if self.isolated:
                self.isolated = False
                self.note(f"region {self.region} reached region {peer.get('region')}; edits allowed again")
            if self.role == "starting":
                # The region holding the highest epoch has the newest data and leads.
                mine = (self.epoch, self.preferred)
                if peer["role"] == "leader" and peer["epoch"] >= self.epoch:
                    self._set("follower")
                elif peer["role"] == "leader" or mine > (peer["epoch"], not self.preferred):
                    self._set("leader")
                    self.note(f"region {self.region} leads on start (epoch {self.epoch} vs peer {peer['epoch']})")
                else:
                    self._set("follower")
                    return
            if self.role == "leader" and peer["role"] == "leader":
                if (peer["epoch"], peer["region"] == "A") > (self.epoch, self.region == "A"):
                    self._set("follower", peer["epoch"])
                    self.note(f"region {self.region} stepped down: region {peer['region']} leads with epoch {peer['epoch']}")
            if self.role == "follower":
                if peer["role"] == "leader":
                    if peer["data_version"] != self.store.get_meta("data_version", 0) or peer["epoch"] != self.epoch:
                        self._pull()
                        self._set("follower", peer["epoch"])
                elif peer["role"] in ("follower", "starting") and \
                        (self.epoch, self.preferred) > (peer["epoch"], not self.preferred):
                    self.promote("no leader in either region")
        else:
            down_for = now - (self.last_peer_ok or self.started)
            if self.role == "starting" and down_for > 3:
                if self.preferred:
                    self._set("leader")
                    self.isolated = True
                    self.note(f"region {self.region} leads without reaching its peer: edits paused until the "
                              "peer is reached or an operator presses Make leader")
                else:
                    self._set("follower")
            elif self.role == "follower" and down_for > FAILOVER_SECONDS:
                self.promote(f"peer unreachable for {int(down_for)} s")
