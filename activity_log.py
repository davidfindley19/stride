"""One list of completed activities from Strava and Garmin.

Strava goes back to 2016; Garmin history starts in July 2026 and most of its
activities also sync to Strava. Strava wins for anything in both (starts
within 2 minutes, or the two overlap for at least half the shorter one);
Garmin fills in what never reached Strava, like a Burn class recorded only on
the watch. Walks and hikes are left out everywhere, as on the Train tab.

Pure functions over Strava summary dicts and garmin_activities rows.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta

M_PER_MI = 1609.344
DUP_START_S = 120

RUN = {"Run", "VirtualRun", "TrailRun"}
RIDE = {"Ride", "VirtualRide", "EBikeRide", "GravelRide", "MountainBikeRide",
        "EMountainBikeRide", "Handcycle", "Velomobile"}
BURN = {"Workout", "HighIntensityIntervalTraining", "Crossfit", "CircuitTraining"}
STRENGTH = {"WeightTraining"}
EXCLUDED = {"Walk", "Hike"}   # everyday movement, not training


def strava_sport(type_: str | None, name: str | None = None) -> str | None:
    """Strava type -> run/ride/burn/strength/other (None for walks), with the
    same name hints Garmin's categorize uses (Zwift rides, Burn classes)."""
    n = (name or "").strip().lower()
    if type_ in EXCLUDED:
        return None
    if type_ in RUN:
        return "run"
    if type_ in RIDE or "zwift" in n:
        return "ride"
    if type_ in BURN or n in ("cardio", "burn") or "burn" in n:
        return "burn"
    if type_ in STRENGTH:
        return "strength"
    return "other"


def _parse(ts: str | None) -> datetime | None:
    try:
        return datetime.fromisoformat((ts or "")[:19].replace(" ", "T"))
    except ValueError:
        return None


def from_strava(a: dict) -> dict | None:
    sport = strava_sport(a.get("type"), a.get("name"))
    start = _parse(a.get("start_date_local"))
    if sport is None or start is None:
        return None
    moving = float(a.get("moving_time") or 0)
    return {
        "start": start, "date": start.date().isoformat(), "sport": sport,
        "name": a.get("name") or "", "type": a.get("type") or "",
        "seconds": moving, "span_s": float(a.get("elapsed_time") or moving),
        "meters": float(a.get("distance") or 0),
        "elev_m": float(a.get("total_elevation_gain") or 0),
        "source": "strava", "id": a.get("id"),
    }


def from_garmin(row) -> dict | None:
    from garmin.training import categorize
    r = dict(row)
    sport = categorize(r.get("type_key"), r.get("name"))
    start = _parse(r.get("start_local")) or _parse(r.get("date"))
    if sport is None or start is None:
        return None
    dur = float(r.get("duration_s") or 0)
    return {
        "start": start, "date": (r.get("date") or start.date().isoformat())[:10], "sport": sport,
        "name": r.get("name") or "", "type": r.get("type_key") or "",
        "seconds": dur, "span_s": dur, "meters": float(r.get("distance_m") or 0), "elev_m": 0.0,
        "source": "garmin", "id": r.get("activity_id"),
    }


def is_duplicate(a: dict, b: dict) -> bool:
    """Same workout recorded twice: starts within 2 minutes, or the two
    overlap for at least half of the shorter one."""
    gap = abs((a["start"] - b["start"]).total_seconds())
    if gap <= DUP_START_S:
        return True
    sa, sb = a["span_s"], b["span_s"]
    if sa <= 0 or sb <= 0:
        return False
    end_a, end_b = a["start"] + timedelta(seconds=sa), b["start"] + timedelta(seconds=sb)
    overlap = (min(end_a, end_b) - max(a["start"], b["start"])).total_seconds()
    return overlap >= 0.5 * min(sa, sb)


def merge(strava: list[dict], garmin_rows: list) -> list[dict]:
    """Strava activities plus Garmin-only ones, oldest first. When a Garmin
    activity matches a Strava one, the Strava record stays but takes Garmin's
    sport (it knows Burn from strength better), unless Garmin says "other"."""
    acts = [x for x in (from_strava(a) for a in strava or []) if x]
    by_day: dict[str, list[dict]] = {}
    for x in acts:
        by_day.setdefault(x["date"], []).append(x)
    for row in garmin_rows or []:
        g = from_garmin(row)
        if not g:
            continue
        near = [s for d in (-1, 0, 1)
                for s in by_day.get((g["start"].date() + timedelta(days=d)).isoformat(), [])]
        twin = next((s for s in near if is_duplicate(s, g)), None)
        if twin:
            if g["sport"] != "other":
                twin["sport"] = g["sport"]
            continue
        acts.append(g)
        by_day.setdefault(g["date"], []).append(g)
    acts.sort(key=lambda x: x["start"])
    return acts


def garmin_rows(conn, start: date, end: date) -> list:
    """garmin_activities rows between two dates (inclusive)."""
    return conn.execute(
        "SELECT activity_id, start_local, date, type_key, name, duration_s, distance_m "
        "FROM garmin_activities WHERE date BETWEEN ? AND ? ORDER BY start_local",
        (str(start), str(end))).fetchall()


def miles(x: dict) -> float:
    return x["meters"] / M_PER_MI
