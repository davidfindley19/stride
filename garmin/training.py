"""Sport categories, training load, and weekly volume from Garmin activities."""
from __future__ import annotations

import sqlite3
from datetime import date, datetime, timedelta

# Fixed order: it is also the chart's color-slot order.
CATEGORIES = ["run", "ride", "burn", "strength", "other"]
LABELS = {"run": "Run", "ride": "Ride", "burn": "Burn", "strength": "Strength", "other": "Other"}

RUN = {"running", "treadmill_running", "trail_running", "track_running", "virtual_run",
       "indoor_running", "ultra_run", "street_running"}
RIDE = {"cycling", "virtual_ride", "indoor_cycling", "road_biking", "mountain_biking",
        "gravel_cycling", "cyclocross", "e_bike_fitness", "bmx", "recumbent_cycling"}
BURN = {"indoor_cardio", "hiit", "bootcamp", "boot_camp"}
STRENGTH = {"strength_training"}
EXCLUDED = {"walking", "hiking", "casual_walking", "speed_walking"}  # everyday movement, not training


def categorize(type_key: str | None, name: str | None = None) -> str | None:
    """Map a Garmin activity to a training category. Walking returns None."""
    t = (type_key or "").lower()
    n = (name or "").strip().lower()
    if t in EXCLUDED:
        return None
    if t in RUN:
        return "run"
    if t in RIDE or "zwift" in n:
        return "ride"
    # Burn Boot Camp logs as "Cardio" (indoor_cardio, occasionally strength_training)
    if t in BURN or n in ("cardio", "burn") or "burn" in n:
        return "burn"
    if t in STRENGTH:
        return "strength"
    return "other"


def _week_start(d: date) -> date:
    return d - timedelta(days=d.weekday())


def daily_load(conn: sqlite3.Connection, start: date, end: date) -> dict[str, float]:
    rows = conn.execute(
        "SELECT date, SUM(COALESCE(training_load,0)) FROM garmin_activities "
        "WHERE date BETWEEN ? AND ? GROUP BY date", (str(start), str(end))).fetchall()
    return {r[0]: float(r[1] or 0) for r in rows}


def load_series(conn: sqlite3.Connection, days: int = 84, today: date | None = None) -> dict:
    """Acute (7-day total) vs chronic (28-day total / 4), both in load per week,
    so they share one axis. Ratio > 1.3 = ramping fast, < 0.8 = detraining."""
    today = today or date.today()
    start = today - timedelta(days=days - 1)
    loads = daily_load(conn, start - timedelta(days=27), today)
    first = conn.execute("SELECT MIN(date) FROM garmin_activities").fetchone()[0]

    out = []
    for i in range(days):
        d = start + timedelta(days=i)
        acute = sum(loads.get(str(d - timedelta(days=k)), 0) for k in range(7))
        chronic28 = sum(loads.get(str(d - timedelta(days=k)), 0) for k in range(28))
        enough = bool(first) and first <= str(d - timedelta(days=21))
        chronic = chronic28 / 4
        out.append({
            "date": str(d),
            "load": round(loads.get(str(d), 0), 1),
            "acute": round(acute, 1),
            "chronic": round(chronic, 1) if enough else None,
            "ratio": round(acute / chronic, 2) if enough and chronic > 0 else None,
        })
    latest = out[-1] if out else {}
    ratio = latest.get("ratio")
    if ratio is None:
        status = "building"
    elif ratio > 1.3:
        status = "ramping"
    elif ratio < 0.8:
        status = "easing"
    else:
        status = "steady"
    return {"days": out, "acute": latest.get("acute"), "chronic": latest.get("chronic"),
            "ratio": ratio, "status": status}


def weekly_volume(conn: sqlite3.Connection, weeks: int = 12, today: date | None = None) -> dict:
    """Minutes per category per Monday-start week."""
    today = today or date.today()
    first_week = _week_start(today) - timedelta(weeks=weeks - 1)
    rows = conn.execute(
        "SELECT date, type_key, name, duration_s FROM garmin_activities WHERE date >= ?",
        (str(first_week),)).fetchall()
    buckets = {}
    for w in range(weeks):
        ws = first_week + timedelta(weeks=w)
        buckets[str(ws)] = {c: 0.0 for c in CATEGORIES}
    for d, t, name, dur in rows:
        cat = categorize(t, name)
        if cat is None:
            continue
        ws = str(_week_start(date.fromisoformat(d)))
        if ws in buckets:
            buckets[ws][cat] += (dur or 0) / 60
    out = [{"week_start": ws, **{c: round(v) for c, v in vals.items()},
            "total": round(sum(vals.values()))} for ws, vals in buckets.items()]
    return {"categories": CATEGORIES, "labels": LABELS, "weeks": out}


# ---------- Heart-rate zones and per-activity detail (from Garmin) ----------
import json as _json

TE_LABELS = {
    "RECOVERY": "Recovery", "AEROBIC_BASE": "Aerobic base", "TEMPO": "Tempo",
    "LACTATE_THRESHOLD": "Threshold", "VO2MAX": "VO2 max", "ANAEROBIC_CAPACITY": "Anaerobic",
    "SPRINT": "Sprint", "NO_BENEFIT": "No benefit",
}


def _zone_seconds(raw: dict) -> list[float]:
    return [float(raw.get(f"hrTimeInZone_{i}") or 0) for i in range(1, 6)]


def zone_distribution(conn: sqlite3.Connection, weeks: int = 4, today: date | None = None) -> dict:
    """Time in HR zones across all training (walking excluded), from the watch.

    easy_pct = share of zoned time in zones 1-2. Endurance coaching generally
    aims for ~80% easy; a low number means easy days are drifting too hard."""
    today = today or date.today()
    first_week = _week_start(today) - timedelta(weeks=weeks - 1)
    rows = conn.execute(
        "SELECT date, type_key, name, raw_json FROM garmin_activities WHERE date >= ?",
        (str(first_week),)).fetchall()
    total = [0.0] * 5
    by_cat = {c: [0.0] * 5 for c in CATEGORIES}
    weekly = {str(first_week + timedelta(weeks=w)): [0.0] * 5 for w in range(weeks)}
    for d, t, name, raw in rows:
        cat = categorize(t, name)
        if cat is None or not raw:
            continue
        secs = _zone_seconds(_json.loads(raw))
        ws = str(_week_start(date.fromisoformat(d)))
        for i, s in enumerate(secs):
            total[i] += s
            by_cat[cat][i] += s
            if ws in weekly:
                weekly[ws][i] += s
    zoned = sum(total)
    easy_pct = round((total[0] + total[1]) / zoned * 100) if zoned else None
    return {
        "weeks": weeks,
        "zones": [{"zone": i + 1, "minutes": round(s / 60)} for i, s in enumerate(total)],
        "total_minutes": round(zoned / 60),
        "easy_pct": easy_pct,
        "by_sport": {c: [round(s / 60) for s in v] for c, v in by_cat.items() if sum(v) > 0},
        "weekly": [{"week_start": ws, "minutes": [round(s / 60) for s in v]} for ws, v in weekly.items()],
    }


def match_activity(conn: sqlite3.Connection, start_local: str, tolerance_min: int = 20) -> dict | None:
    """Find the Garmin record for a Strava activity by local start time."""
    try:
        target = datetime.fromisoformat(start_local.replace("Z", "")[:19].replace("T", " "))
    except ValueError:
        return None
    rows = conn.execute(
        "SELECT start_local, raw_json FROM garmin_activities WHERE date = ?",
        (str(target.date()),)).fetchall()
    best, best_gap = None, None
    for sl, raw in rows:
        try:
            gap = abs((datetime.fromisoformat(sl[:19]) - target).total_seconds()) / 60
        except ValueError:
            continue
        if gap <= tolerance_min and (best_gap is None or gap < best_gap):
            best, best_gap = raw, gap
    if not best:
        return None
    g = _json.loads(best)
    secs = _zone_seconds(g)
    return {
        "activity_id": g.get("activityId"),
        "training_load": round(g["activityTrainingLoad"]) if g.get("activityTrainingLoad") else None,
        "aerobic_te": g.get("aerobicTrainingEffect"),
        "anaerobic_te": g.get("anaerobicTrainingEffect"),
        "te_label": TE_LABELS.get(g.get("trainingEffectLabel") or "", (g.get("trainingEffectLabel") or "").replace("_", " ").title() or None),
        "zone_minutes": [round(s / 60, 1) for s in secs],
        "stride_cm": round(g["avgStrideLength"]) if g.get("avgStrideLength") else None,
        "cadence": round(g["averageRunningCadenceInStepsPerMinute"]) if g.get("averageRunningCadenceInStepsPerMinute") else None,
        "body_battery_delta": g.get("differenceBodyBattery"),
    }
