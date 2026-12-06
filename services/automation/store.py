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
"""


class Store:
    def __init__(self, path):
        self.path = path
        self.lock = threading.RLock()
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)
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
    def list_media(self):
        with self.lock:
            return [dict(r) for r in self.db.execute("SELECT * FROM media ORDER BY kind, title")]

    def get_media(self, mid):
        with self.lock:
            r = self.db.execute("SELECT * FROM media WHERE id=?", (mid,)).fetchone()
            return dict(r) if r else None

    def put_media(self, m):
        m = {"notes": "", "created": time.time(), "status": "ready", **m}
        with self.lock:
            self.db.execute("INSERT OR REPLACE INTO media(id,title,kind,filename,duration,status,created,notes) "
                            "VALUES(:id,:title,:kind,:filename,:duration,:status,:created,:notes)", m)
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
            }

    def restore(self, snap):
        with self.lock:
            self.db.execute("DELETE FROM media")
            self.db.execute("DELETE FROM days")
            for m in snap["media"]:
                self.db.execute("INSERT INTO media(id,title,kind,filename,duration,status,created,notes) "
                                "VALUES(:id,:title,:kind,:filename,:duration,:status,:created,:notes)", m)
            for d, items in snap["days"].items():
                self.db.execute("INSERT INTO days(day,items,updated) VALUES(?,?,?)", (d, json.dumps(items), time.time()))
            for a in snap["asrun"]:
                self.db.execute("INSERT OR IGNORE INTO asrun(id,ts,event,item_id,title,media_id,kind,planned_start,duration,detail,region) "
                                "VALUES(:id,:ts,:event,:item_id,:title,:media_id,:kind,:planned_start,:duration,:detail,:region)", a)
            self.db.execute("INSERT OR REPLACE INTO meta(k,v) VALUES('data_version',?)", (json.dumps(snap["data_version"]),))
            self.db.commit()
