"""Pull Garmin recovery + activity data into Stride's SQLite database.

Usage:
    python -m garmin.sync              # last 3 days (cron, every 30 min)
    python -m garmin.sync --days 120   # backfill
    python -m garmin.sync --probe      # check which fields your account returns
"""
from __future__ import annotations

import argparse
import json
import sqlite3
from datetime import date, datetime, timedelta
from pathlib import Path

from .client import GarminClient
from .env import read_env

DEFAULT_DB = Path(__file__).resolve().parent.parent / "stride.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS recovery_daily (
    date              TEXT PRIMARY KEY,
    hrv_last_night    INTEGER,
    hrv_weekly_avg    INTEGER,
    hrv_status        TEXT,
    hrv_baseline_low  INTEGER,
    hrv_baseline_high INTEGER,
    sleep_seconds     INTEGER,
    deep_seconds      INTEGER,
    light_seconds     INTEGER,
    rem_seconds       INTEGER,
    awake_seconds     INTEGER,
    sleep_score       INTEGER,
    sleep_avg_hr      REAL,
    sleep_avg_stress  REAL,
    resting_hr        INTEGER,
    bb_charged        INTEGER,
    bb_drained        INTEGER,
    bb_max            INTEGER,
    bb_min            INTEGER,
    stress_avg        INTEGER,
    respiration_avg   INTEGER,
    spo2_avg          INTEGER,
    updated_at        TEXT,
    sleep_start_local       TEXT,
    sleep_end_local         TEXT,
    sleep_need_min          INTEGER,
    next_sleep_need_min     INTEGER,
    sleep_need_baseline_min INTEGER
);
CREATE TABLE IF NOT EXISTS garmin_daily_calories (
    date     TEXT PRIMARY KEY,
    total    INTEGER,
    active   INTEGER,
    resting  INTEGER
);
CREATE TABLE IF NOT EXISTS garmin_activities (
    activity_id     INTEGER PRIMARY KEY,
    start_local     TEXT,
    date            TEXT,
    type_key        TEXT,
    name            TEXT,
    duration_s      REAL,
    distance_m      REAL,
    avg_hr          REAL,
    max_hr          REAL,
    training_load   REAL,
    aerobic_te      REAL,
    anaerobic_te    REAL,
    raw_json        TEXT
);
CREATE INDEX IF NOT EXISTS idx_garmin_activities_date ON garmin_activities(date);
"""

# Columns added after a table was first created. CREATE TABLE IF NOT EXISTS
# leaves an existing table alone, so connect() adds any of these it lacks.
ADDED_COLUMNS = [
    ("recovery_daily", "sleep_start_local", "TEXT"),        # local wall time, ISO
    ("recovery_daily", "sleep_end_local", "TEXT"),
    ("recovery_daily", "sleep_need_min", "INTEGER"),        # Garmin's need for that night
    ("recovery_daily", "next_sleep_need_min", "INTEGER"),   # ... and for the night after
    ("recovery_daily", "sleep_need_baseline_min", "INTEGER"),
]


def _add_missing_columns(conn: sqlite3.Connection) -> None:
    have: dict[str, set] = {}
    for table, col, kind in ADDED_COLUMNS:
        if table not in have:
            have[table] = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
        if col in have[table]:
            continue
        try:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {kind}")
        except sqlite3.OperationalError as exc:  # another connection added it first
            if "duplicate column" not in str(exc).lower():
                raise
        have[table].add(col)


def connect(db_path: Path | str | None = None) -> sqlite3.Connection:
    # timeout: wait for another writer (background sync, Strava store) instead of
    # failing with "database is locked"; WAL lets readers and a writer overlap.
    conn = sqlite3.connect(db_path or read_env("STRIDE_DB") or DEFAULT_DB,
                           check_same_thread=False, timeout=30)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    _add_missing_columns(conn)
    return conn


def upsert_recovery(conn: sqlite3.Connection, day: str, **fields) -> None:
    """Insert or merge one day. Fields that are None never overwrite stored data,
    so endpoints can be synced independently."""
    fields = {k: v for k, v in fields.items() if v is not None}
    if not fields:
        return
    fields["updated_at"] = datetime.now().isoformat(timespec="seconds")
    cols = ", ".join(["date", *fields])
    marks = ", ".join("?" * (len(fields) + 1))
    updates = ", ".join(f"{k}=excluded.{k}" for k in fields)
    conn.execute(
        f"INSERT INTO recovery_daily ({cols}) VALUES ({marks}) "
        f"ON CONFLICT(date) DO UPDATE SET {updates}",
        [day, *fields.values()],
    )


def upsert_calories(conn: sqlite3.Connection, rec: dict) -> None:
    """The watch's measured burn for one day (from the daily summary)."""
    cal = rec.get("calories") or {}
    if rec.get("calendarDate") and cal.get("burnedTotal"):
        conn.execute(
            "INSERT OR REPLACE INTO garmin_daily_calories (date, total, active, resting) VALUES (?,?,?,?)",
            (rec["calendarDate"], cal.get("burnedTotal"), cal.get("burnedActive"), cal.get("burnedResting")))


def _sleep_score(rec: dict) -> int | None:
    scores = rec.get("sleepScores") or {}
    overall = scores.get("overall") or scores.get("overallScore")
    if isinstance(overall, dict):
        return overall.get("value")
    return overall if isinstance(overall, (int, float)) else None


# ---------- per-endpoint mappers (pure, unit-tested) ----------
def map_hrv(rec: dict) -> dict:
    base = rec.get("baseline") or {}
    return dict(
        hrv_last_night=rec.get("lastNightAvg"),
        hrv_weekly_avg=rec.get("weeklyAvg"),
        hrv_status=rec.get("status"),
        hrv_baseline_low=base.get("balancedLow"),
        hrv_baseline_high=base.get("balancedUpper"),
    )


def _local_time(ms) -> str | None:
    """Garmin's *TimestampLocal fields are epoch ms of the local wall-clock time,
    so reading them as UTC gives local time (ISO, no zone)."""
    if isinstance(ms, bool) or not isinstance(ms, (int, float)) or ms <= 0:
        return None
    return (datetime(1970, 1, 1) + timedelta(milliseconds=ms)).isoformat(timespec="seconds")


def _need_min(rec: dict, key: str, field: str) -> int | None:
    """sleepNeed / nextSleepNeed: {"baseline": 480, "actual": 465, ...} in minutes."""
    need = rec.get(key)
    v = need.get(field) if isinstance(need, dict) else None
    return int(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0 else None


def map_sleep(rec: dict) -> dict:
    return dict(
        sleep_seconds=rec.get("sleepTimeSeconds"),
        deep_seconds=rec.get("deepSleepSeconds"),
        light_seconds=rec.get("lightSleepSeconds"),
        rem_seconds=rec.get("remSleepSeconds"),
        awake_seconds=rec.get("awakeSleepSeconds"),
        sleep_score=_sleep_score(rec),
        sleep_avg_hr=rec.get("avgHeartRate"),
        sleep_avg_stress=rec.get("avgSleepStress"),
        sleep_start_local=_local_time(rec.get("sleepStartTimestampLocal")),
        sleep_end_local=_local_time(rec.get("sleepEndTimestampLocal")),
        sleep_need_min=_need_min(rec, "sleepNeed", "actual"),
        next_sleep_need_min=_need_min(rec, "nextSleepNeed", "actual"),
        sleep_need_baseline_min=(_need_min(rec, "nextSleepNeed", "baseline")
                                 or _need_min(rec, "sleepNeed", "baseline")),
    )


def map_daily(rec: dict) -> dict:
    hr = rec.get("heartRate") or {}
    bb = rec.get("bodyBattery") or {}
    st = rec.get("stress") or {}
    rs = rec.get("respiration") or {}
    ox = rec.get("pulseOx") or {}
    return dict(
        resting_hr=hr.get("restingValue"),
        bb_charged=bb.get("chargedValue"),
        bb_drained=bb.get("drainedValue"),
        bb_max=bb.get("maxValue"),
        bb_min=bb.get("minValue"),
        stress_avg=st.get("avgLevel") if (st.get("avgLevel") or 0) >= 0 else None,
        respiration_avg=rs.get("avgValue"),
        spo2_avg=ox.get("avgValue"),
    )


def map_activity(rec: dict) -> dict:
    start = rec.get("startTimeLocal") or ""
    return dict(
        activity_id=rec.get("activityId"),
        start_local=start,
        date=start[:10] or None,
        type_key=(rec.get("activityType") or {}).get("typeKey"),
        name=rec.get("activityName"),
        duration_s=rec.get("duration"),
        distance_m=rec.get("distance"),
        avg_hr=rec.get("averageHR"),
        max_hr=rec.get("maxHR"),
        training_load=rec.get("activityTrainingLoad"),
        aerobic_te=rec.get("aerobicTrainingEffect"),
        anaerobic_te=rec.get("anaerobicTrainingEffect"),
        raw_json=json.dumps(rec),
    )


def sync(client: GarminClient, conn: sqlite3.Connection,
         start: date, end: date) -> dict:
    counts = {}
    for name, fetch, mapper, key in (
        ("hrv", client.hrv, map_hrv, "calendarDate"),
        ("sleep", client.sleep, map_sleep, "calendarDate"),
        ("dailies", client.daily_summaries, map_daily, "calendarDate"),
    ):
        a = start
        if name == "dailies" and conn.execute(
                "SELECT COUNT(*) FROM garmin_daily_calories").fetchone()[0] < 14:
            a = min(start, end - timedelta(days=29))   # one-time calorie backfill (one request)
        try:
            rows = fetch(a, end)
        except Exception as exc:  # one failing service shouldn't stop the rest
            counts[name] = f"error: {exc}"
            continue
        for rec in rows:
            if rec.get(key):
                upsert_recovery(conn, rec[key], **mapper(rec))
                if name == "dailies":
                    upsert_calories(conn, rec)
        counts[name] = len(rows)
        conn.commit()   # per service: don't hold the write lock across the next fetch

    try:
        acts = client.activities(start, end)
        seen = set()
        for rec in acts:
            row = map_activity(rec)
            if row["activity_id"] is None:
                continue
            seen.add(row["activity_id"])
            cols = ", ".join(row)
            conn.execute(
                f"INSERT OR REPLACE INTO garmin_activities ({cols}) "
                f"VALUES ({', '.join('?' * len(row))})", list(row.values()))
        # Activities deleted in Garmin Connect (e.g. a duplicate ride) go too
        gone = [r[0] for r in conn.execute(
            "SELECT activity_id FROM garmin_activities WHERE date BETWEEN ? AND ?",
            (str(start), str(end))) if r[0] not in seen]
        conn.executemany("DELETE FROM garmin_activities WHERE activity_id=?", [(i,) for i in gone])
        counts["activities"] = len(acts)
        conn.commit()
    except Exception as exc:
        counts["activities"] = f"error: {exc}"

    # HR zones + Fitness Age change rarely: refresh once a day
    try:
        from .profile import needs_refresh, sync_profile
        if needs_refresh(conn):
            counts["profile"] = sync_profile(client, conn)
    except Exception as exc:  # noqa: BLE001
        counts["profile"] = f"error: {exc}"

    conn.commit()
    return counts


def probe(conn: sqlite3.Connection) -> None:
    """Show which recovery fields actually came back, without printing secrets."""
    row = conn.execute(
        "SELECT * FROM recovery_daily ORDER BY date DESC LIMIT 1").fetchone()
    if not row:
        print("No recovery rows yet.")
        return
    print(f"Latest day: {row['date']}")
    for k in row.keys():
        if k in ("date", "updated_at"):
            continue
        print(f"  {'OK ' if row[k] is not None else '-- '} {k}: {row[k]}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=3)
    ap.add_argument("--probe", action="store_true")
    args = ap.parse_args()

    end = date.today()
    start = end - timedelta(days=(14 if args.probe else args.days) - 1)
    conn = connect()
    counts = sync(GarminClient(), conn, start, end)
    print(f"Synced {start} to {end}: {counts}")
    if args.probe:
        probe(conn)


if __name__ == "__main__":
    main()
