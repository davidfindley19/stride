"""Athlete profile from Garmin: heart-rate zones and Fitness Age.

Everything in Stride used a hardcoded 190 bpm max HR. This pulls the zones
configured on the watch (max HR, resting HR, lactate threshold, zone floors)
so intensity, zones and fuel day types match what Garmin uses.

Fallback chain for max HR: Garmin zones -> highest HR seen in recent
activities (if plausible) -> 190.
"""
from __future__ import annotations

import json
import sqlite3
from datetime import date, datetime

DEFAULT_MAX_HR = 190

SCHEMA = """
CREATE TABLE IF NOT EXISTS garmin_profile (
    key        TEXT PRIMARY KEY,
    json       TEXT NOT NULL,
    updated_at TEXT
);
"""


def _save(conn: sqlite3.Connection, key: str, value) -> None:
    conn.executescript(SCHEMA)
    conn.execute("INSERT OR REPLACE INTO garmin_profile (key, json, updated_at) VALUES (?,?,?)",
                 (key, json.dumps(value), datetime.now().isoformat(timespec="seconds")))


def _load(conn: sqlite3.Connection, key: str):
    conn.executescript(SCHEMA)
    row = conn.execute("SELECT json, updated_at FROM garmin_profile WHERE key=?", (key,)).fetchone()
    return (json.loads(row[0]), row[1]) if row else (None, None)


def needs_refresh(conn: sqlite3.Connection, key: str = "hr_zones") -> bool:
    _, updated = _load(conn, key)
    return not updated or updated[:10] != str(date.today())


def sync_profile(client, conn: sqlite3.Connection) -> dict:
    """Fetch HR zones and Fitness Age. Each is optional; failures are reported, not raised."""
    out = {}
    try:
        zones = client.get("/biometric-service/heartRateZones/v2") or []
        _save(conn, "hr_zones", zones)
        out["hr_zones"] = len(zones)
    except Exception as exc:  # noqa: BLE001
        out["hr_zones"] = f"error: {exc}"
    try:
        fa = client.get(f"/fitnessage-service/fitnessage/v2/{date.today()}") or {}
        if isinstance(fa, list):
            fa = fa[0] if fa else {}
        _save(conn, "fitness_age", fa)
        out["fitness_age"] = "ok" if fa else "empty"
    except Exception as exc:  # noqa: BLE001
        out["fitness_age"] = f"error: {exc}"
    conn.commit()
    return out


def _pick_zone_set(zones: list, sport: str = "RUNNING") -> dict | None:
    """Garmin returns one zone set per sport (DEFAULT, RUNNING, CYCLING...)."""
    if not zones:
        return None
    by_sport = {(z.get("sport") or "DEFAULT").upper(): z for z in zones if z.get("maxHeartRateUsed")}
    return by_sport.get(sport.upper()) or by_sport.get("DEFAULT") or next(iter(by_sport.values()), None)


def observed_max_hr(conn: sqlite3.Connection) -> int | None:
    try:
        vals = [r[0] for r in conn.execute(
            "SELECT max_hr FROM garmin_activities WHERE max_hr IS NOT NULL ORDER BY max_hr DESC LIMIT 5")]
    except sqlite3.Error:
        return None
    # Use the 2nd-highest reading to ignore a single strap spike.
    if len(vals) >= 2 and 150 <= vals[1] <= 215:
        return int(vals[1])
    return None


def hr_profile(conn: sqlite3.Connection, sport: str = "RUNNING") -> dict:
    """Max/resting/threshold HR and zone floors (bpm), with where they came from."""
    zones, updated = _load(conn, "hr_zones")
    z = _pick_zone_set(zones or [], sport)
    if z:
        floors = [z.get(f"zone{i}Floor") for i in range(1, 6)]
        max_hr = int(z["maxHeartRateUsed"])
        if all(floors):
            return {"max_hr": max_hr, "resting_hr": z.get("restingHeartRateUsed"),
                    "lthr": z.get("lactateThresholdHeartRateUsed"), "floors": floors,
                    "method": z.get("trainingMethod"), "source": "garmin", "updated": updated}
    else:
        max_hr = observed_max_hr(conn)
    source = "observed" if max_hr else "default"
    max_hr = max_hr or DEFAULT_MAX_HR
    # Percent-of-max zones (Garmin's default method): 50/60/70/80/90%
    floors = [round(max_hr * p) for p in (0.50, 0.60, 0.70, 0.80, 0.90)]
    return {"max_hr": max_hr, "resting_hr": None, "lthr": None, "floors": floors,
            "method": "PERCENT_MAX_HR", "source": source, "updated": updated}


def zone_of(hr: float, floors: list) -> int:
    """1-5 for a heart rate given zone floors; 0 if below zone 1."""
    z = 0
    for i, f in enumerate(floors):
        if hr >= f:
            z = i + 1
    return z


def fitness_age(conn: sqlite3.Connection) -> dict | None:
    fa, updated = _load(conn, "fitness_age")
    if not fa or fa.get("fitnessAge") is None:
        return None
    return {"fitness_age": round(fa["fitnessAge"], 1),
            "chronological_age": fa.get("chronologicalAge"),
            "achievable": round(fa["achievableFitnessAge"], 1) if fa.get("achievableFitnessAge") else None,
            "previous": round(fa["previousFitnessAge"], 1) if fa.get("previousFitnessAge") else None,
            "updated": updated}
