"""Race predictions (5K to marathon) from the last 12 weeks of running.

Evidence, outdoor runs only (treadmill distance is a guess):
  * whole Strava runs: distance over moving time (elapsed time for races,
    which Strava tags with workout_type 1, unless it's 5%+ longer)
  * Garmin's fastest splits inside each run: 1 km, 1 mile, 5 km (and 10 km,
    half, marathon when the watch has them)

Each piece is scaled to a race distance with Riegel, T2 = T1 * (D2/D1)^k, and
kept conservative:
  * k = 1.06, but 1.08 when scaling a sub-3 km effort up: a fast kilometre
    says little about lasting longer
  * older evidence counts a little less: +0.25% per week of age
  * the prediction comes from the best effort of 3 km or more. A faster short
    split only pulls it a third of the way toward its own projection, and not
    at all when the basis is a race or a recent hard run.

Garmin's VO2 max is a cross-check (as a Daniels VDOT). Watch estimates
usually run fast, so a prediction quicker than VO2 max suggests loses a
confidence level. Pure functions, so it's testable without Flask.
"""
from __future__ import annotations

import json
import math
from datetime import date, datetime, timedelta

from garmin.training import RUN as GARMIN_RUN_TYPES

M_PER_MI = 1609.344
WINDOW_DAYS = 84
TARGETS = [("5k", "5K", 5000.0), ("10k", "10K", 10000.0),
           ("half", "Half marathon", 21097.5), ("marathon", "Marathon", 42195.0)]
# Race card distances (race.json) we can predict; ultras are out of Riegel's range
RACE_METERS = {"5K": 5000.0, "10K": 10000.0, "Half Marathon": 21097.5, "Marathon": 42195.0}

RIEGEL_K = 1.06
SHORT_K = 1.08
SHORT_M = 3000.0
AGE_PENALTY = 0.0025          # per week
SHORT_PULL = 1 / 3
HARD_RECENT_DAYS = 42
CURRENT_FITNESS_DAYS = 42     # a race further out than this is "current fitness"
MIN_RUN_M = 1500.0
FASTEST_S_PER_KM = 170        # quicker than 2:50/km: a GPS glitch, not this athlete
VO2_FASTER = 0.03             # prediction this much quicker than VO2 max suggests: suspicious

GARMIN_SPLITS = {"fastestSplit_1000": 1000.0, "fastestSplit_1609": M_PER_MI, "fastestSplit_5000": 5000.0,
                 "fastestSplit_10000": 10000.0, "fastestSplit_21098": 21097.5, "fastestSplit_42195": 42195.0}
SPLIT_LABEL = {1000.0: "1 km", M_PER_MI: "mile", 5000.0: "5 km", 10000.0: "10 km",
               21097.5: "half marathon", 42195.0: "marathon"}
GARMIN_INDOOR = {"treadmill_running", "indoor_running", "virtual_run"}
STRAVA_RUN_TYPES = {"Run", "TrailRun", "VirtualRun"}


# ── Models ───────────────────────────────────────────────────────────────────
def riegel(time_s: float, from_m: float, to_m: float, k: float = RIEGEL_K) -> float:
    return time_s * (to_m / from_m) ** k


def vdot(meters: float, time_s: float) -> float:
    """Daniels & Gilbert: VO2 cost of the pace over the share of VO2 max
    sustainable for that long."""
    t = time_s / 60
    v = meters / t
    cost = -4.60 + 0.182258 * v + 0.000104 * v * v
    share = 0.8 + 0.1894393 * math.exp(-0.012778 * t) + 0.2989558 * math.exp(-0.1932605 * t)
    return cost / share


def time_for_vdot(value: float, meters: float) -> float:
    """Race time (s) that a VDOT predicts for a distance (bisection; vdot falls as time grows)."""
    lo, hi = meters / 8.0, meters / 0.8
    for _ in range(60):
        mid = (lo + hi) / 2
        if vdot(meters, mid) > value:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


# ── Evidence ─────────────────────────────────────────────────────────────────
def hard_hr_threshold(profile: dict | None) -> float | None:
    """Average HR that marks a run as a hard effort: 90% of threshold HR
    (runs.py's workout line), else 82% of max."""
    profile = profile or {}
    if profile.get("lthr"):
        return 0.9 * profile["lthr"]
    if profile.get("max_hr"):
        return 0.82 * profile["max_hr"]
    return None


def _item(kind, meters, time_s, day, name, source, ident, hard, easy=False):
    """easy: heart rate shows it wasn't a hard effort, so it understates race pace."""
    return {"kind": kind, "meters": float(meters), "time_s": float(time_s), "date": day.isoformat(),
            "name": name or "Run", "source": source, "id": ident, "hard": bool(hard),
            "easy": bool(easy) and not hard}


def _plausible(meters: float, time_s: float) -> bool:
    return meters > 0 and 0 < time_s < 6 * 3600 and time_s / (meters / 1000) >= FASTEST_S_PER_KM


def strava_evidence(runs: list[dict], today: date, hard_hr: float | None = None) -> list[dict]:
    lo = today - timedelta(days=WINDOW_DAYS)
    out = []
    for r in runs:
        try:
            d = datetime.strptime((r.get("start_date_local") or "")[:10], "%Y-%m-%d").date()
        except ValueError:
            continue
        if not lo <= d <= today or r.get("type", "Run") not in STRAVA_RUN_TYPES:
            continue
        if r.get("trainer") or r.get("type") == "VirtualRun" or r.get("sport_type") == "VirtualRun":
            continue
        race = r.get("workout_type") == 1
        meters = r.get("distance") or 0
        time_s = moving = r.get("moving_time") or 0
        # A race's clock includes short stops, but not a watch left running at the start
        if race and moving and moving < (r.get("elapsed_time") or 0) <= moving * 1.05:
            time_s = r["elapsed_time"]
        if meters < MIN_RUN_M or not _plausible(meters, time_s):
            continue
        hr = r.get("average_heartrate")
        out.append(_item("race" if race else "run", meters, time_s, d, r.get("name"), "strava", r.get("id"),
                         race or bool(hard_hr and hr and hr >= hard_hr),
                         easy=not race and bool(hard_hr and hr and hr < hard_hr)))
    return out


def load_garmin_rows(conn, today: date) -> list[dict]:
    """Running activities from garmin_activities in the window."""
    since = (today - timedelta(days=WINDOW_DAYS)).isoformat()
    rows = conn.execute(
        "SELECT activity_id, date, type_key, name, avg_hr, raw_json FROM garmin_activities "
        "WHERE date >= ? AND date <= ? ORDER BY date", (since, today.isoformat())).fetchall()
    return [dict(zip(("activity_id", "date", "type_key", "name", "avg_hr", "raw_json"), tuple(r))) for r in rows]


def garmin_evidence(rows: list[dict], today: date, hard_hr: float | None = None) -> tuple[list[dict], dict | None]:
    """Fastest splits from outdoor runs, plus the latest VO2 max in the window."""
    lo = today - timedelta(days=WINDOW_DAYS)
    items, vo2 = [], None
    for row in rows:
        type_key = (row.get("type_key") or "").lower()
        if type_key not in GARMIN_RUN_TYPES:
            continue
        try:
            d = date.fromisoformat(str(row.get("date"))[:10])
            raw = row.get("raw_json") or {}
            raw = json.loads(raw) if isinstance(raw, str) else raw
        except (ValueError, TypeError):
            continue
        if not lo <= d <= today or not isinstance(raw, dict):
            continue
        v = raw.get("vO2MaxValue")
        if isinstance(v, (int, float)) and v > 0 and (vo2 is None or d.isoformat() >= vo2["date"]):
            vo2 = {"value": float(v), "date": d.isoformat()}
        if type_key in GARMIN_INDOOR:
            continue
        hr = row.get("avg_hr")
        hard = bool(hard_hr and hr and hr >= hard_hr)
        for key, meters in GARMIN_SPLITS.items():
            s = raw.get(key)
            if isinstance(s, (int, float)) and _plausible(meters, s):
                # a split's own effort isn't known from the run's average HR, so never "easy"
                items.append(_item("split", meters, s, d, row.get("name"), "garmin", row.get("activity_id"), hard))
    return items, vo2


# ── Prediction ───────────────────────────────────────────────────────────────
def _age_days(item: dict, today: date) -> int:
    return (today - date.fromisoformat(item["date"])).days


def project(item: dict, to_m: float, today: date) -> float:
    """Conservative time (s) for to_m from one piece of evidence."""
    k = SHORT_K if item["meters"] < SHORT_M and to_m > item["meters"] else RIEGEL_K
    weeks = _age_days(item, today) / 7
    return riegel(item["time_s"], item["meters"], to_m, k) * (1 + AGE_PENALTY * weeks)


def _best(pool: list[dict], to_m: float, today: date):
    scored = [(project(e, to_m, today), e) for e in pool]
    return min(scored, key=lambda p: p[0]) if scored else None


def _confidence(basis: dict, to_m: float, today: date) -> str:
    ratio, days = to_m / basis["meters"], _age_days(basis, today)
    strong = basis["kind"] == "race" or basis["hard"]
    if basis.get("easy"):
        return "low"          # an easy run only says you're at least this fast
    if basis["meters"] >= SHORT_M and ratio <= 2.5 and days <= HARD_RECENT_DAYS and strong:
        return "high"
    if ratio <= 4.5 and days <= 70:
        return "medium"
    return "low"


def _lower(level: str) -> str:
    return {"high": "medium", "medium": "low"}.get(level, "low")


def predict_distance(evidence: list[dict], to_m: float, today: date, vo2: dict | None = None) -> dict | None:
    """{time_s, confidence, basis, helper, vo2_time_s, vo2_check}; None with no evidence at all."""
    vo2_t = time_for_vdot(vo2["value"], to_m) if vo2 else None
    long_ = _best([e for e in evidence if e["meters"] >= SHORT_M], to_m, today)
    short = _best([e for e in evidence if e["meters"] < SHORT_M], to_m, today)
    helper = None
    if long_:
        t, basis = long_
        stands_alone = basis["kind"] == "race" or (basis["hard"] and _age_days(basis, today) <= HARD_RECENT_DAYS)
        if short and short[0] < t and not stands_alone:
            t, helper = t - SHORT_PULL * (t - short[0]), short[1]
    elif short:
        t, basis = short
    elif vo2_t:
        return {"time_s": round(vo2_t), "confidence": "low", "basis": None, "helper": None,
                "vo2_time_s": round(vo2_t), "vo2_check": "only"}
    else:
        return None
    level = _confidence(basis, to_m, today)
    check = None
    if vo2_t:
        check = "faster" if t < vo2_t * (1 - VO2_FASTER) else "agrees" if t <= vo2_t * 1.05 else "slower"
        if check == "faster":
            level = _lower(level)
    return {"time_s": round(t), "confidence": level, "basis": basis, "helper": helper,
            "vo2_time_s": round(vo2_t) if vo2_t else None, "vo2_check": check}


# ── Wording ──────────────────────────────────────────────────────────────────
def fmt_time(sec: float) -> str:
    sec = int(round(sec))
    h, m, s = sec // 3600, sec % 3600 // 60, sec % 60
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def _ago(days: int) -> str:
    if days <= 0:
        return "today"
    if days == 1:
        return "yesterday"
    if days < 14:
        return f"{days} days ago"
    return f"{days // 7} weeks ago"


def _dist_label(meters: float) -> str:
    for label, m in (("5K", 5000.0), ("10K", 10000.0), ("half marathon", 21097.5), ("marathon", 42195.0)):
        if abs(meters - m) / m <= 0.03:
            return label
    return f"{meters / M_PER_MI:.1f} mi"


def describe(item: dict, today: date) -> str:
    """"a 5K race 3 weeks ago (24:10)" and the like."""
    when, t = _ago(_age_days(item, today)), fmt_time(item["time_s"])
    if item["kind"] == "race":
        return f"a {_dist_label(item['meters'])} race {when} ({t})"
    if item["kind"] == "split":
        return f"your fastest {SPLIT_LABEL.get(item['meters'], _dist_label(item['meters']))} inside a run {when} ({t})"
    return f"a {'hard ' if item['hard'] else ''}{item['meters'] / M_PER_MI:.1f} mi run {when} ({t})"


def source_line(p: dict, today: date, vo2: dict | None) -> str:
    if not p["basis"]:
        return f"From Garmin's VO2 max ({vo2['value']:g}) only: no outdoor runs in the last 12 weeks"
    line = "Based on " + describe(p["basis"], today)
    if p["helper"]:
        line += f", nudged by a faster {SPLIT_LABEL.get(p['helper']['meters'], 'short')} split"
    if p["basis"].get("easy"):
        line += ". That was an easy effort, so you'd likely race faster"
    return line


def _evidence_row(item: dict, today: date) -> dict:
    if item["kind"] == "split":
        label = f"Fastest {SPLIT_LABEL.get(item['meters'], _dist_label(item['meters']))}"
    elif item["kind"] == "race":
        label = f"{_dist_label(item['meters'])} race"
    else:
        label = f"{'Hard ' if item['hard'] else ''}{item['meters'] / M_PER_MI:.1f} mi run"
    return {**item, "label": label, "miles": round(item["meters"] / M_PER_MI, 2),
            "pace_s": round(item["time_s"] / (item["meters"] / M_PER_MI))}


# ── Everything for the endpoint ──────────────────────────────────────────────
def build(runs: list[dict], garmin_rows: list[dict], today: date | None = None,
          hard_hr: float | None = None, race: dict | None = None) -> dict:
    today = today or date.today()
    evidence = strava_evidence(runs, today, hard_hr)
    splits, vo2 = garmin_evidence(garmin_rows, today, hard_hr)
    evidence += splits

    preds, bases = [], {}
    for key, label, meters in TARGETS:
        p = predict_distance(evidence, meters, today, vo2)
        if not p:
            continue
        src = source_line(p, today, vo2)
        bases[src] = bases.get(src, 0) + 1
        preds.append({"key": key, "label": label, "meters": meters, "time_s": p["time_s"],
                      "pace_s": round(p["time_s"] / (meters / M_PER_MI)), "confidence": p["confidence"],
                      "source": src, "basis": _evidence_row(p["basis"], today) if p["basis"] else None,
                      "vo2_time_s": p["vo2_time_s"], "vo2_check": p["vo2_check"]})
    # Headline: the explanation most distances share (ties go to the shorter race)
    headline = max(bases, key=lambda s: (bases[s], -[x["source"] for x in preds].index(s))) if bases else None

    # Strongest pieces first, scored by what they say about a 10K
    ranked = sorted(evidence, key=lambda e: project(e, 10000.0, today))
    shown, seen = [], set()
    for e in ranked:
        tag = (e["date"], round(e["meters"] / 100), round(e["time_s"] / 10))
        if tag not in seen:
            seen.add(tag)
            shown.append(_evidence_row(e, today))
        if len(shown) == 8:
            break

    return {
        "predictions": preds,
        "source": headline,
        "evidence": shown,
        "vo2max": vo2,
        "window_weeks": WINDOW_DAYS // 7,
        "race": race_prediction(race, evidence, today, vo2) if race else None,
    }


def race_prediction(race: dict, evidence: list[dict], today: date, vo2: dict | None) -> dict | None:
    """The goal race's predicted finish and the even pace per mile it implies."""
    try:
        race_day = date.fromisoformat(str(race.get("date")))
    except ValueError:
        return None
    out = {"name": race.get("name"), "date": race_day.isoformat(), "distance": race.get("distance"),
           "days_out": (race_day - today).days, "time_s": None, "pace_s": None}
    meters = RACE_METERS.get(race.get("distance"))
    if not meters:
        return {**out, "note": "Predictions cover 5K to marathon."}
    p = predict_distance(evidence, meters, today, vo2)
    if not p:
        return {**out, "note": "No recent outdoor runs to predict from."}
    return {**out, "meters": meters, "time_s": p["time_s"],
            "pace_s": round(p["time_s"] / (meters / M_PER_MI)), "confidence": p["confidence"],
            "source": source_line(p, today, vo2), "current_fitness": out["days_out"] > CURRENT_FITNESS_DAYS}
