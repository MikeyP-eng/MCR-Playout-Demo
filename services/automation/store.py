"""Persistence for the automation service.

Local demo: SQLite file per region. AWS: the same Store interface backed by
DynamoDB global tables (or Aurora); nothing above this layer changes."""
import json
import sqlite3
import threading
import time
import uuid

SCHEMA = """
CREATE TABLE IF NOT EXISTS media (
  id TEXT PRIMARY KEY, title TEXT, kind TEXT, filename TEXT, duration REAL,
  status TEXT, created REAL, notes TEXT);
CREATE TABLE IF NOT EXISTS days (
  day TEXT PRIMARY KEY, items TEXT, updated REAL);
CREATE TABLE IF NOT EXISTS asrun (
  id TEXT PRIMARY KEY, ts REAL, event TEXT, item_id TEXT, title TEXT, media_id TEXT,
  kind TEXT, planned_start REAL, duration REAL, detail TEXT, region TEXT);
CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v TEXT);
CREATE TABLE IF NOT EXISTS sec_events (id TEXT PRIMARY KEY, asset_id TEXT, data TEXT, updated REAL);
CREATE TABLE IF NOT EXISTS markers (asset_id TEXT PRIMARY KEY, data TEXT);
CREATE TABLE IF NOT EXISTS audit (id TEXT PRIMARY KEY, ts REAL, action TEXT, target TEXT, actor TEXT, data TEXT);
CREATE TABLE IF NOT EXISTS day_undo (n INTEGER PRIMARY KEY AUTOINCREMENT, day TEXT, items TEXT, ts REAL);
"""


class Store:
    def __init__(self, path):
        self.path = path
        self.lock = threading.RLock()
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)
        cols = [r["name"] for r in self.db.execute("PRAGMA table_info(media)")]
        if "meta" not in cols:  # library details (video/audio/captions/side files/rescue)
            self.db.execute("ALTER TABLE media ADD COLUMN meta TEXT")
        self.db.commit()

    # ---- meta -------------------------------------------------------------
    def get_meta(self, k, default=None):
        with self.lock:
            r = self.db.execute("SELECT v FROM meta WHERE k=?", (k,)).fetchone()
            return json.loads(r["v"]) if r else default

    def set_meta(self, k, v):
        with self.lock:
            self.db.execute("INSERT OR REPLACE INTO meta(k,v) VALUES(?,?)", (k, json.dumps(v)))
            self.db.commit()

    def bump_version(self):
        self.set_meta("data_version", self.get_meta("data_version", 0) + 1)

    # ---- media ------------------------------------------------------------
    @staticmethod
    def _media_row(r):
        d = dict(r)
        d["meta"] = json.loads(d.get("meta") or "{}")
        return d

    def list_media(self):
        with self.lock:
            return [self._media_row(r) for r in self.db.execute("SELECT * FROM media ORDER BY kind, title")]

    def get_media(self, mid):
        with self.lock:
            r = self.db.execute("SELECT * FROM media WHERE id=?", (mid,)).fetchone()
            return self._media_row(r) if r else None

    def put_media(self, m):
        m = {"notes": "", "created": time.time(), "status": "ready", **m}
        m["meta"] = m.get("meta") or {}
        row = {**m, "meta": json.dumps(m["meta"])}
        with self.lock:
            self.db.execute("INSERT OR REPLACE INTO media(id,title,kind,filename,duration,status,created,notes,meta) "
                            "VALUES(:id,:title,:kind,:filename,:duration,:status,:created,:notes,:meta)", row)
            self.db.commit()
            self.bump_version()
        return m

    def delete_media(self, mid):
        with self.lock:
            self.db.execute("DELETE FROM media WHERE id=?", (mid,))
            self.db.commit()
            self.bump_version()

    # ---- schedule days ------------------------------------------------------
    def get_day(self, day):
        with self.lock:
            r = self.db.execute("SELECT items FROM days WHERE day=?", (day,)).fetchone()
            return json.loads(r["items"]) if r else None

    def put_day(self, day, items):
        with self.lock:
            self.db.execute("INSERT OR REPLACE INTO days(day,items,updated) VALUES(?,?,?)",
                            (day, json.dumps(items), time.time()))
            self.db.commit()
            self.bump_version()

    def list_days(self):
        with self.lock:
            return [r["day"] for r in self.db.execute("SELECT day FROM days ORDER BY day")]

    # ---- undo history per day (local to this region; a failover starts a fresh history)
    def push_undo(self, day, items, depth):
        with self.lock:
            self.db.execute("INSERT INTO day_undo(day,items,ts) VALUES(?,?,?)", (day, json.dumps(items), time.time()))
            self.db.execute("DELETE FROM day_undo WHERE day=? AND n NOT IN "
                            "(SELECT n FROM day_undo WHERE day=? ORDER BY n DESC LIMIT ?)", (day, day, depth))
            self.db.commit()

    def pop_undo(self, day):
        with self.lock:
            r = self.db.execute("SELECT n, items FROM day_undo WHERE day=? ORDER BY n DESC LIMIT 1", (day,)).fetchone()
            if not r:
                return None
            self.db.execute("DELETE FROM day_undo WHERE n=?", (r["n"],))
            self.db.commit()
            return json.loads(r["items"])

    def undo_depths(self):
        with self.lock:
            return {r["day"]: r["c"] for r in self.db.execute("SELECT day, COUNT(*) c FROM day_undo GROUP BY day")}

    def undo_depth(self, day):
        with self.lock:
            return self.db.execute("SELECT COUNT(*) c FROM day_undo WHERE day=?", (day,)).fetchone()["c"]

    # ---- secondary events, markers, audit ----------------------------------
    def list_events(self, asset_id=None):
        with self.lock:
            q = "SELECT data FROM sec_events" + (" WHERE asset_id=?" if asset_id else "") + " ORDER BY id"
            return [json.loads(r["data"]) for r in self.db.execute(q, (asset_id,) if asset_id else ())]

    def get_event(self, eid):
        with self.lock:
            r = self.db.execute("SELECT data FROM sec_events WHERE id=?", (eid,)).fetchone()
            return json.loads(r["data"]) if r else None

    def put_event(self, ev):
        with self.lock:
            self.db.execute("INSERT OR REPLACE INTO sec_events(id,asset_id,data,updated) VALUES(?,?,?,?)",
                            (ev["id"], ev["asset_id"], json.dumps(ev), time.time()))
            self.db.commit()
            self.bump_version()

    def delete_event(self, eid):
        with self.lock:
            self.db.execute("DELETE FROM sec_events WHERE id=?", (eid,))
            self.db.commit()
            self.bump_version()

    def get_markers(self, asset_id):
        with self.lock:
            r = self.db.execute("SELECT data FROM markers WHERE asset_id=?", (asset_id,)).fetchone()
            return json.loads(r["data"]) if r else []

    def put_markers(self, asset_id, markers):
        with self.lock:
            self.db.execute("INSERT OR REPLACE INTO markers(asset_id,data) VALUES(?,?)", (asset_id, json.dumps(markers)))
            self.db.commit()
            self.bump_version()

    def add_audit(self, action, target, data, actor="operator"):
        with self.lock:
            self.db.execute("INSERT INTO audit(id,ts,action,target,actor,data) VALUES(?,?,?,?,?,?)",
                            (uuid.uuid4().hex, time.time(), action, target, actor, json.dumps(data)))
            self.db.commit()

    def list_audit(self, target=None, limit=200):
        with self.lock:
            q = "SELECT * FROM audit" + (" WHERE target=?" if target else "") + " ORDER BY ts DESC LIMIT ?"
            rows = self.db.execute(q, ((target, limit) if target else (limit,)))
            return [dict(r, data=json.loads(r["data"] or "null")) for r in rows]

    # ---- as-run -----------------------------------------------------------
    def add_asrun(self, events, region):
        with self.lock:
            for e in events:
                self.db.execute(
                    "INSERT OR IGNORE INTO asrun(id,ts,event,item_id,title,media_id,kind,planned_start,duration,detail,region) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                    (e.get("id") or uuid.uuid4().hex, e["ts"], e["event"], e.get("item_id"), e.get("title"),
                     e.get("media_id"), e.get("kind"), e.get("planned_start"), e.get("duration"),
                     json.dumps(e.get("detail") or {}), e.get("region", region)))
            self.db.commit()
            self.bump_version()

    def list_asrun(self, start, end):
        with self.lock:
            rows = self.db.execute("SELECT * FROM asrun WHERE ts>=? AND ts<? ORDER BY ts", (start, end))
            out = []
            for r in rows:
                d = dict(r)
                d["detail"] = json.loads(d["detail"] or "{}")
                out.append(d)
            return out

    # ---- replication snapshot ----------------------------------------------
    def snapshot(self):
        with self.lock:
            return {
                "media": self.list_media(),
                "days": {d: self.get_day(d) for d in self.list_days()},
                "asrun": [dict(r) for r in self.db.execute("SELECT * FROM asrun WHERE ts > ?", (time.time() - 3 * 86400,))],
                "data_version": self.get_meta("data_version", 0),
                "sec_events": self.list_events(),
                "markers": {r["asset_id"]: json.loads(r["data"]) for r in self.db.execute("SELECT * FROM markers")},
                "audit": [dict(r) for r in self.db.execute("SELECT * FROM audit WHERE ts > ?", (time.time() - 7 * 86400,))],
                # Undo history stays in the leader (copying every version on every edit would be
                # too heavy); followers only learn how deep it is, so the GUI shows the same count.
                "undo_depths": self.undo_depths(),
            }

    def restore(self, snap):
        # A follower's own undo history (from when it led) no longer matches the leader's
        # data: applying it after a failover would undo the leader's edits. Drop it.
        self.peer_undo = snap.get("undo_depths", {})
        with self.lock:
            self.db.execute("DELETE FROM day_undo")
            self.db.execute("DELETE FROM media")
            self.db.execute("DELETE FROM days")
            for m in snap["media"]:
                self.db.execute("INSERT INTO media(id,title,kind,filename,duration,status,created,notes,meta) "
                                "VALUES(:id,:title,:kind,:filename,:duration,:status,:created,:notes,:meta)",
                                {**m, "meta": json.dumps(m.get("meta") or {})})
            for d, items in snap["days"].items():
                self.db.execute("INSERT INTO days(day,items,updated) VALUES(?,?,?)", (d, json.dumps(items), time.time()))
            for a in snap["asrun"]:
                self.db.execute("INSERT OR IGNORE INTO asrun(id,ts,event,item_id,title,media_id,kind,planned_start,duration,detail,region) "
                                "VALUES(:id,:ts,:event,:item_id,:title,:media_id,:kind,:planned_start,:duration,:detail,:region)", a)
            if "sec_events" in snap:
                self.db.execute("DELETE FROM sec_events")
                self.db.execute("DELETE FROM markers")
                for ev in snap["sec_events"]:
                    self.db.execute("INSERT INTO sec_events(id,asset_id,data,updated) VALUES(?,?,?,?)",
                                    (ev["id"], ev["asset_id"], json.dumps(ev), time.time()))
                for a, mk in snap.get("markers", {}).items():
                    self.db.execute("INSERT INTO markers(asset_id,data) VALUES(?,?)", (a, json.dumps(mk)))
                for a in snap.get("audit", []):
                    self.db.execute("INSERT OR IGNORE INTO audit(id,ts,action,target,actor,data) "
                                    "VALUES(:id,:ts,:action,:target,:actor,:data)", a)
            self.db.execute("INSERT OR REPLACE INTO meta(k,v) VALUES('data_version',?)", (json.dumps(snap["data_version"]),))
            self.db.commit()
