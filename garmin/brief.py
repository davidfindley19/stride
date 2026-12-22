"""Daily AI brief: what to do today and what to focus on.

Generated once per day with Claude (the model is set in claude.py), cached in
SQLite, and regenerated only when the underlying data changes.
Falls back to the rules-based readiness call when the API isn't available.
"""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import threading
from datetime import date, datetime, timedelta

from . import claude, plan, readiness, training
from .env import read_env

# Two open tabs would each pay for the same text: the second waits and reads the first's
_brief_lock, _week_lock = threading.Lock(), threading.Lock()

SCHEMA = """
CREATE TABLE IF NOT EXISTS daily_brief (
    date        TEXT PRIMARY KEY,
    input_hash  TEXT,
    source      TEXT,
    text        TEXT,
    created_at  TEXT
);
CREATE TABLE IF NOT EXISTS weekly_digest (
    date        TEXT PRIMARY KEY,
    input_hash  TEXT,
    source      TEXT,
    text        TEXT,
    created_at  TEXT
);
"""

#: Set by app.py: day -> race, goals and food for the prompts ({} without it)
EXTRA_CONTEXT = None


def _extra(day: date) -> dict:
    try:
        return (EXTRA_CONTEXT(day) if EXTRA_CONTEXT else None) or {}
    except Exception:  # noqa: BLE001 - the brief works without it
        return {}


#: The plan's own text can be older than the race and the Runna schedule
GROUND_RULES = ("If a race is listed below, that is the goal race, whatever the context above says. "
                "Runna plans the running: on a day with a Runna run, that run replaces the plan's.")

CALL_LABEL = {"go": "Go", "reduce": "Go easy", "rest": "Rest", "unknown": "No data"}


def _recent_recovery(conn, day: date, days: int = 7) -> list[dict]:
    rows = conn.execute(
        "SELECT date, hrv_last_night, hrv_status, sleep_seconds, sleep_score, "
        "resting_hr, bb_max FROM recovery_daily WHERE date BETWEEN ? AND ? ORDER BY date",
        (str(day - timedelta(days=days - 1)), str(day))).fetchall()
    return [dict(r) for r in rows]


def _recent_activities(conn, day: date, days: int = 7) -> list[dict]:
    rows = conn.execute(
        "SELECT date, type_key, name, ROUND(duration_s/60) AS minutes, "
        "ROUND(distance_m/1609.344, 1) AS miles, avg_hr, training_load "
        "FROM garmin_activities WHERE date BETWEEN ? AND ? ORDER BY start_local",
        (str(day - timedelta(days=days - 1)), str(day))).fetchall()
    return [dict(r) for r in rows]


def build_inputs(conn, day: date, planned: str | None = None) -> dict:
    r = readiness.compute(conn, day)
    return {
        "date": str(day),
        "weekday": day.strftime("%A"),
        "season": plan.season_context(),
        "planned_today": planned,
        "winter_plan_today": plan.today_summary(conn, day),
        "readiness": r.as_dict(),
        "recovery_7d": _recent_recovery(conn, day),
        "activities_7d": _recent_activities(conn, day),
        "extra": _extra(day),
    }


def _prompt(inputs: dict) -> str:
    return f"""You are a pragmatic endurance coach writing a short morning brief for one athlete.

Context: {inputs['season']}
{GROUND_RULES}
Today: {inputs['weekday']} {inputs['date']}
Training plan today: {inputs['winter_plan_today']}
Runna calendar / Strava today: {inputs['planned_today'] or 'nothing'}

Rules-based readiness (score 0-100, call go/reduce/rest):
{json.dumps(inputs['readiness'], indent=1)}

Recovery, last 7 days (HRV ms, sleep seconds, resting HR bpm, Body Battery peak):
{json.dumps(inputs['recovery_7d'], indent=1)}

Activities, last 7 days:
{json.dumps(inputs['activities_7d'], indent=1)}

Race, goals and food logged through yesterday (may be empty; days with little logged are left out):
{json.dumps(inputs.get('extra') or {}, indent=1)}

Write the brief:
- Line 1: the recommendation for today in under 12 words (e.g. "Zwift endurance ride, 60 min, keep it Z2").
- Then 2-3 sentences: why, citing the specific numbers that drove it, and one thing to focus on this week (e.g. strength frequency, sleep, easy-day discipline).
- Bring up the race, a goal or yesterday's food only when it changes today's advice (e.g. low carbs before a hard session, a weekly goal one run away). Never suggest extra training just to hit a goal when readiness is "rest" or "reduce".
- If there's a last_night_warning, recommend an easier day than planned and say why in plain words. Don't diagnose anything.
- Recommend from the training plan. If today's planned session is already done, say what (if anything) is left, or that the day's work is done.
- If readiness is "rest" or "reduce", don't override it with a harder session; suggest the easier version of the plan instead.
- Use only numbers given above. Give sleep as hours and minutes.
- Plain text, no headers, no bullet points, no bold, no emojis."""


def _fallback_text(inputs: dict) -> str:
    r = inputs["readiness"]
    label = CALL_LABEL.get(r["call"], "No data")
    if r["score"] is None:
        return f"{label}. " + " ".join(r["reasons"])
    return f"{label} (readiness {r['score']}). " + " ".join(r["reasons"]) + "."


def _call_claude(prompt: str, api_key: str) -> str:
    return _plain(claude.text(prompt, "brief", api_key))


def _plain(text: str) -> str:
    """The cards, iPad display and Siri show this as it is, so drop any Markdown marks."""
    text = re.sub(r"(\*\*|__)(?=\S)(.+?)(?<=\S)\1", r"\2", text)
    return re.sub(r"^#+\s+", "", text, flags=re.M)


def _hash(inputs: dict) -> str:
    """Changes with the data or the model, so either one gets a fresh text."""
    model = claude.settings("brief")[0]
    return hashlib.sha256((json.dumps(inputs, sort_keys=True, default=str) + model).encode()).hexdigest()[:16]


def _why(exc: Exception) -> str:
    return str(exc) if isinstance(exc, claude.ClaudeError) else f"Claude is unavailable ({type(exc).__name__})."


def get_brief(conn: sqlite3.Connection, day: date | None = None,
              planned: str | None = None, force: bool = False) -> dict:
    with _brief_lock:
        return _get_brief(conn, day, planned, force)


def _get_brief(conn, day, planned, force) -> dict:
    conn.executescript(SCHEMA)
    day = day or date.today()
    inputs = build_inputs(conn, day, planned)
    h = _hash(inputs)

    cached = conn.execute("SELECT * FROM daily_brief WHERE date=?", (str(day),)).fetchone()
    if cached and not force and cached["input_hash"] == h and cached["source"] == "ai":
        return {"date": str(day), "text": cached["text"], "source": "ai",
                "cached": True, "readiness": inputs["readiness"]}

    source, text, note = "rules", _fallback_text(inputs), None
    api_key = read_env("ANTHROPIC_API_KEY")
    if api_key and inputs["readiness"]["score"] is not None:
        try:
            text, source = _call_claude(_prompt(inputs), api_key), "ai"
        except Exception as exc:  # keep the rules-based brief, and say why
            note = _why(exc)

    conn.execute(
        "INSERT OR REPLACE INTO daily_brief (date, input_hash, source, text, created_at) "
        "VALUES (?,?,?,?,?)",
        (str(day), h, source, text, datetime.now().isoformat(timespec="seconds")))
    conn.commit()
    return {"date": str(day), "text": text, "source": source, "cached": False, "note": note,
            "readiness": inputs["readiness"]}


# ---------------- Weekly digest ----------------
def build_week_inputs(conn: sqlite3.Connection, day: date) -> dict:
    ws = plan.week_status(conn, day)
    load = training.load_series(conn, 28, day)
    vol = training.weekly_volume(conn, 4, day)
    rec = [dict(r) for r in conn.execute(
        "SELECT date, hrv_last_night, hrv_status, sleep_seconds, sleep_score, resting_hr, bb_max "
        "FROM recovery_daily WHERE date BETWEEN ? AND ? ORDER BY date",
        (str(day - timedelta(days=27)), str(day))).fetchall()]

    def avg(rows, key):
        vals = [r[key] for r in rows if r.get(key) is not None]
        return round(sum(vals) / len(vals), 1) if vals else None

    # By date, not row count: missing days mustn't pull older data into "last 7"
    cut = str(day - timedelta(days=6))
    last7, prior = [r for r in rec if r["date"] >= cut], [r for r in rec if r["date"] < cut]
    trend = {k: {"last_7d": avg(last7, k), "prior_21d": avg(prior, k)}
             for k in ("hrv_last_night", "sleep_seconds", "sleep_score", "resting_hr", "bb_max")}
    return {
        "date": str(day),
        "season": plan.season_context(),
        "week": {
            "completed": ws["completed"], "total": ws["total"],
            "key_done": ws["key_done"], "key_total": ws["key_total"],
            "days": [{"dow": d["dow"], "date": d["date"],
                      "sessions": [(x["title"], x["status"]) for x in d["sessions"]],
                      "extras": [(a["label"], a["minutes"]) for a in d["extras"]]}
                     for d in ws["days"]],
        },
        "load": {"acute_7d": load["acute"], "chronic_weekly": load["chronic"],
                 "ratio": load["ratio"], "status": load["status"]},
        "minutes_by_week": vol["weeks"],
        "recovery_trend": trend,
        "extra": _extra(day),
    }


def _week_prompt(inputs: dict) -> str:
    return f"""You are a pragmatic endurance coach writing a short weekly check-in for one athlete.

Context: {inputs['season']}
{GROUND_RULES}
Today: {inputs['date']}

This week vs. plan (status per session: done, swapped, missed, skipped, today, upcoming):
{json.dumps(inputs['week'], indent=1)}

Training load (Garmin load units per week): {json.dumps(inputs['load'])}
Minutes by sport, last 4 weeks (Monday start): {json.dumps(inputs['minutes_by_week'])}
Recovery averages, last 7 days vs prior 21 days: {json.dumps(inputs['recovery_trend'])}
Race, goals and food logged (may be empty): {json.dumps(inputs.get('extra') or {})}

Write 3-4 sentences, plain text, no headers, bullets or emojis:
1. How the week is going against the plan, with the counts.
2. What the recovery trend says (cite the numbers that moved).
3. One specific focus for the next 7 days, tied to the data."""


def _week_fallback(inputs: dict) -> str:
    w, l = inputs["week"], inputs["load"]
    load_txt = {"ramping": "Load is ramping fast; keep the next few days easy.",
                "easing": "Load is below your usual; there's room to add a session.",
                "steady": "Load is steady.", "building": "Load baseline is still building."}[l["status"]]
    return f"{w['completed']} of {w['total']} planned sessions done so far ({w['key_done']} of {w['key_total']} key). {load_txt}"


def get_weekly(conn: sqlite3.Connection, day: date | None = None, force: bool = False) -> dict:
    with _week_lock:
        return _get_weekly(conn, day, force)


def _get_weekly(conn, day, force) -> dict:
    conn.executescript(SCHEMA)
    day = day or date.today()
    inputs = build_week_inputs(conn, day)
    h = _hash(inputs)
    cached = conn.execute("SELECT * FROM weekly_digest WHERE date=?", (str(day),)).fetchone()
    if cached and not force and cached["input_hash"] == h and cached["source"] == "ai":
        return {"date": str(day), "text": cached["text"], "source": "ai", "cached": True}

    source, text, note = "rules", _week_fallback(inputs), None
    api_key = read_env("ANTHROPIC_API_KEY")
    if api_key:
        try:
            text, source = _call_claude(_week_prompt(inputs), api_key), "ai"
        except Exception as exc:  # noqa: BLE001 - keep the rules-based one
            note = _why(exc)
    conn.execute(
        "INSERT OR REPLACE INTO weekly_digest (date, input_hash, source, text, created_at) "
        "VALUES (?,?,?,?,?)", (str(day), h, source, text, datetime.now().isoformat(timespec="seconds")))
    conn.commit()
    return {"date": str(day), "text": text, "source": source, "cached": False, "note": note}
