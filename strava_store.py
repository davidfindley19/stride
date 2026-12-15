"""Local store of Strava activities in stride.db.

Strava's list endpoint returns at most 200 activities per page, and the app
used to stop after 4 pages of 50, so "all-time" numbers only covered the most
recent ~200 activities (a few months once daily walks are included).

This keeps every activity in SQLite: one full backfill on first use, then an
incremental fetch of anything newer (with a 7-day overlap to pick up edits)
at most every REFRESH_SECONDS. Callers get fresh dicts each time, so code
that mutates activities can't corrupt the store.
"""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from datetime import datetime, timezone
from typing import Callable

PER_PAGE = 200
MAX_PAGES = 50                # 10,000 activities
REFRESH_SECONDS = 600
OVERLAP_SECONDS = 7 * 86400

SCHEMA = """
CREATE TABLE IF NOT EXISTS strava_activities (
    id          INTEGER PRIMARY KEY,
    start_date  TEXT,
    type        TEXT,
    json        TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_strava_start ON strava_activities(start_date);
CREATE TABLE IF NOT EXISTS strava_meta (key TEXT PRIMARY KEY, value TEXT);
"""

_lock = threading.Lock()

# fetch_page(page, per_page, after_epoch_or_None) -> list[dict] | None (None = request failed)
FetchPage = Callable[[int, int, "int | None"], "list | None"]


def _conn(db_path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path, check_same_thread=False, timeout=30)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.executescript(SCHEMA)
    return conn


def _meta(conn, key, default=None):
    row = conn.execute("SELECT value FROM strava_meta WHERE key=?", (key,)).fetchone()
    return row[0] if row else default


def _set_meta(conn, key, value):
    conn.execute("INSERT OR REPLACE INTO strava_meta (key, value) VALUES (?, ?)", (key, str(value)))


def _epoch(iso: str) -> int:
    return int(datetime.fromisoformat(iso.replace("Z", "+00:00")).replace(tzinfo=timezone.utc).timestamp())


def sync(db_path: str, fetch_page: FetchPage, force: bool = False) -> dict:
    """Bring the local store up to date. Returns {"fetched": n, "mode": ...}."""
    with _lock:
        conn = _conn(db_path)
        try:
            last = float(_meta(conn, "last_sync", 0) or 0)
            if not force and time.time() - last < REFRESH_SECONDS:
                return {"fetched": 0, "mode": "fresh"}
            newest = conn.execute("SELECT MAX(start_date) FROM strava_activities").fetchone()[0]
            # A first backfill that failed partway has rows but must start over,
            # or the older pages would never be fetched
            full_done = _meta(conn, "full_done")
            # (databases from before full_done existed: a completed sync set last_sync)
            backfilled = full_done == "1" or (full_done is None and _meta(conn, "last_sync") is not None)
            after = (_epoch(newest) - OVERLAP_SECONDS) if newest and backfilled and not force else None
            fetched, seen, complete = 0, set(), False
            for page in range(1, MAX_PAGES + 1):
                data = fetch_page(page, PER_PAGE, after)
                if data is None:            # request failed: keep what we have, retry later
                    if after is None:       # a full sync that didn't finish must run again in full
                        _set_meta(conn, "full_done", 0)
                        conn.commit()
                    return {"fetched": fetched, "mode": "error"}
                for a in data:
                    if "id" not in a:
                        continue
                    seen.add(a["id"])
                    conn.execute(
                        "INSERT OR REPLACE INTO strava_activities (id, start_date, type, json) VALUES (?,?,?,?)",
                        (a["id"], a.get("start_date") or a.get("start_date_local") or "", a.get("type"), json.dumps(a)))
                conn.commit()   # page by page: don't hold the write lock across HTTP calls
                fetched += len(data)
                if len(data) < PER_PAGE:
                    complete = True
                    break
            if complete:
                # Activities deleted on Strava: anything stored in the window we
                # just fetched in full that didn't come back
                gone = [i for i, sd in conn.execute("SELECT id, start_date FROM strava_activities")
                        if i not in seen and (after is None or (sd and _epoch(sd) > after))]
                conn.executemany("DELETE FROM strava_activities WHERE id=?", [(i,) for i in gone])
                if after is None:
                    _set_meta(conn, "full_done", 1)
            _set_meta(conn, "last_sync", time.time())
            conn.commit()
            return {"fetched": fetched, "mode": "incremental" if after else "full"}
        finally:
            conn.close()


def activities(db_path: str, types: set | None = None) -> list[dict]:
    """All stored activities, newest first, as fresh dicts."""
    conn = _conn(db_path)
    try:
        rows = conn.execute("SELECT type, json FROM strava_activities ORDER BY start_date DESC").fetchall()
    finally:
        conn.close()
    return [json.loads(j) for t, j in rows if types is None or t in types]


def clear(db_path: str) -> None:
    with _lock:
        conn = _conn(db_path)
        conn.execute("DELETE FROM strava_activities")
        conn.execute("DELETE FROM strava_meta")
        conn.commit()
        conn.close()


def mark_stale(db_path: str) -> None:
    """Make the next sync() run immediately (incremental)."""
    with _lock:
        conn = _conn(db_path)
        _set_meta(conn, "last_sync", 0)
        conn.commit()
        conn.close()
