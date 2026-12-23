import json
import sqlite3
import threading
from datetime import datetime, timedelta, timezone

SCHEMA = """
CREATE TABLE IF NOT EXISTS groups (
  id           TEXT PRIMARY KEY,
  client_id    TEXT,
  url          TEXT NOT NULL,
  platform     TEXT,
  title        TEXT,
  item_count   INTEGER,
  mode         TEXT NOT NULL,
  options      TEXT NOT NULL,
  delivery     TEXT NOT NULL,
  status       TEXT NOT NULL,
  created_at   TEXT NOT NULL,
  finished_at  TEXT
);
CREATE TABLE IF NOT EXISTS jobs (
  id           TEXT PRIMARY KEY,
  group_id     TEXT REFERENCES groups(id) ON DELETE CASCADE,
  client_id    TEXT,
  position     INTEGER,
  url          TEXT NOT NULL,
  platform     TEXT,
  title        TEXT,
  thumbnail    TEXT,
  duration     INTEGER,
  mode         TEXT NOT NULL,
  options      TEXT NOT NULL,
  status       TEXT NOT NULL,
  progress     REAL DEFAULT 0,
  error        TEXT,
  file_size    INTEGER,
  log          TEXT,
  created_at   TEXT NOT NULL,
  finished_at  TEXT
);
CREATE INDEX IF NOT EXISTS idx_jobs_created ON jobs(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_jobs_group   ON jobs(group_id, position);
CREATE INDEX IF NOT EXISTS idx_jobs_client  ON jobs(client_id, created_at DESC);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""

ACTIVE = ("queued", "downloading", "processing")


def now_iso(dt: datetime | None = None) -> str:
    return (dt or datetime.now(timezone.utc)).isoformat(timespec="seconds")


def ago_iso(**kw) -> str:
    return now_iso(datetime.now(timezone.utc) - timedelta(**kw))


class DB:
    def __init__(self, path):
        self._c = sqlite3.connect(str(path), check_same_thread=False, isolation_level=None)
        self._c.row_factory = sqlite3.Row
        self._l = threading.RLock()
        self._c.execute("PRAGMA journal_mode=WAL")
        self._c.execute("PRAGMA foreign_keys=ON")
        self._c.executescript(SCHEMA)

    @staticmethod
    def _row(r):
        if r is None:
            return None
        d = dict(r)
        if isinstance(d.get("options"), str):
            try:
                d["options"] = json.loads(d["options"])
            except ValueError:
                d["options"] = {}
        return d

    def exec(self, sql, p=()):
        with self._l:
            return self._c.execute(sql, p).rowcount

    def one(self, sql, p=()):
        with self._l:
            return self._row(self._c.execute(sql, p).fetchone())

    def all(self, sql, p=()):
        with self._l:
            return [self._row(r) for r in self._c.execute(sql, p).fetchall()]

    def insert(self, table, **f):
        if "options" in f and not isinstance(f["options"], str):
            f["options"] = json.dumps(f["options"])
        cols = ",".join(f)
        qs = ",".join("?" * len(f))
        self.exec(f"INSERT INTO {table} ({cols}) VALUES ({qs})", tuple(f.values()))

    def update(self, table, id, **f):
        if not f:
            return
        if "options" in f and not isinstance(f["options"], str):
            f["options"] = json.dumps(f["options"])
        sets = ",".join(f"{k}=?" for k in f)
        self.exec(f"UPDATE {table} SET {sets} WHERE id=?", (*f.values(), id))

    def job(self, id):
        return self.one("SELECT * FROM jobs WHERE id=?", (id,))

    def group(self, id):
        return self.one("SELECT * FROM groups WHERE id=?", (id,))

    def group_jobs(self, gid):
        return self.all("SELECT * FROM jobs WHERE group_id=? ORDER BY position", (gid,))

    def group_counts(self, gid) -> dict[str, int]:
        rows = self.all("SELECT status, COUNT(*) AS n FROM jobs WHERE group_id=? GROUP BY status", (gid,))
        return {r["status"]: r["n"] for r in rows}

    def setting(self, key, default=None):
        r = self.one("SELECT value FROM settings WHERE key=?", (key,))
        return r["value"] if r else default

    def set_setting(self, key, value):
        self.exec(
            "INSERT INTO settings(key, value) VALUES(?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, str(value)),
        )
