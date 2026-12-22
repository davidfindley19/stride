"""Goals that track themselves: weekly, monthly or yearly targets measured from
Strava + Garmin activities, plus a 7-night sleep average.

A goal is {id, metric, period, target}. Periods roll over by themselves (a
weekly goal starts again on Monday), so there's nothing to log. A yearly goal
can carry from_year, so next year's can be set in December without counting now. Pure functions
over activity_log.merge() output; app.py stores the list in goals.json.
"""
from __future__ import annotations

import math
from datetime import date, timedelta

from activity_log import miles

#: metric -> label, unit, the periods it can use, and the largest sensible target
METRICS = {
    "run_miles": {"label": "Run miles", "unit": "mi", "periods": ("week", "month", "year"), "max": 10000},
    "runs": {"label": "Runs", "unit": "runs", "periods": ("week", "month", "year"), "max": 1500},
    "burn": {"label": "Burn & strength", "unit": "sessions", "periods": ("week", "month", "year"), "max": 1500},
    "rides": {"label": "Rides", "unit": "rides", "periods": ("week", "month", "year"), "max": 1500},
    "sessions": {"label": "All training", "unit": "sessions", "periods": ("week", "month", "year"), "max": 2000},
    "hours": {"label": "Training time", "unit": "h", "periods": ("week", "month", "year"), "max": 3000},
    "sleep": {"label": "Sleep", "unit": "h", "periods": ("night",), "max": 14},
}
WHOLE = {"runs", "burn", "rides", "sessions"}   # counted, so targets are whole numbers
HISTORY_WEEKS = 8
MAX_GOALS = 8


def clean(data: dict, today: date | None = None) -> dict:
    """A valid {metric, period, target[, from_year]} from a request, or ValueError with a message."""
    metric = data.get("metric")
    if metric not in METRICS:
        raise ValueError("Pick something to track.")
    m = METRICS[metric]
    period = "night" if metric == "sleep" else data.get("period")
    if period not in m["periods"]:
        raise ValueError("Pick week, month or year.")
    raw = data.get("target")
    try:
        target = float(raw) if not isinstance(raw, bool) else math.nan
    except (TypeError, ValueError):
        target = math.nan
    if not math.isfinite(target) or target <= 0:
        raise ValueError("The target needs to be a number above 0.")
    if target > m["max"]:
        raise ValueError(f"That's past the limit of {m['max']:,} {m['unit']}.")
    if metric in WHOLE:
        if target != int(target):
            raise ValueError("Use a whole number for that one.")
        target = int(target)
    else:
        target = round(target, 1)
    out = {"metric": metric, "period": period, "target": target, "from_year": None}
    if period == "year" and data.get("from_year") is not None:
        this = (today or date.today()).year
        try:
            year = int(data["from_year"])
        except (TypeError, ValueError):
            year = 0
        if not this - 1 <= year <= this + 1:
            raise ValueError("Pick this year or next year.")
        out["from_year"] = year
    return out


def upsert(goals: list[dict], new: dict, goal_id: int | None = None) -> list[dict]:
    """Change goal_id, or add a goal. The same metric and period replaces the old target."""
    out = [dict(g) for g in goals]
    if goal_id is not None and not any(g["id"] == goal_id for g in out):
        raise KeyError(goal_id)
    def key(g):
        return g["metric"], g["period"], g.get("from_year")
    twin = next((g for g in out if key(g) == key(new) and g["id"] != goal_id), None)
    if goal_id is None and twin:
        goal_id, twin = twin["id"], None
    if goal_id is not None:
        out = [g for g in out if not twin or g["id"] != twin["id"]]
        return [{**g, **new} if g["id"] == goal_id else g for g in out]
    if len(out) >= MAX_GOALS:
        raise ValueError(f"{MAX_GOALS} goals is the most Stride tracks. Remove one first.")
    return out + [{"id": max((g["id"] for g in out), default=0) + 1, **new}]


def bounds(period: str, today: date) -> tuple[date, date]:
    """First and last day of the week (Monday first), month or year holding today."""
    if period == "week":
        start = today - timedelta(days=today.weekday())
        return start, start + timedelta(days=6)
    if period == "month":
        start = today.replace(day=1)
        return start, (start + timedelta(days=32)).replace(day=1) - timedelta(days=1)
    return date(today.year, 1, 1), date(today.year, 12, 31)


def history_start(today: date) -> date:
    """How far back progress() needs activities."""
    return min(date(today.year, 1, 1), bounds("week", today)[0] - timedelta(weeks=HISTORY_WEEKS))


def measure(metric: str, acts: list[dict], start: date, end: date) -> float:
    lo, hi = start.isoformat(), end.isoformat()
    xs = [a for a in acts if lo <= a["date"] <= hi]
    if metric == "run_miles":
        return sum(miles(a) for a in xs if a["sport"] == "run")
    if metric == "hours":
        return sum(a["seconds"] for a in xs) / 3600
    want = {"runs": ("run",), "burn": ("burn", "strength"), "rides": ("ride",)}.get(metric)
    return sum(1 for a in xs if want is None or a["sport"] in want)


def sleep_average(nights: list[tuple[str, float | None]], today: date, days: int = 7) -> float | None:
    """Mean hours over the last `days` nights that have data (None with fewer than 3)."""
    lo = (today - timedelta(days=days - 1)).isoformat()
    hrs = [s / 3600 for d, s in nights if s and lo <= d <= today.isoformat()]
    return sum(hrs) / len(hrs) if len(hrs) >= 3 else None


def progress(goal: dict, acts: list[dict], nights: list[tuple[str, float | None]], today: date) -> dict:
    """The goal with where it stands now."""
    m, target = METRICS[goal["metric"]], goal["target"]
    out = {**goal, "label": m["label"], "unit": m["unit"], "value": None, "pct": 0.0, "done": False}
    if goal["metric"] == "sleep":
        avg = sleep_average(nights, today)
        if avg is not None:
            done = round(avg, 1) >= target
            out.update(value=round(avg, 1), pct=1.0 if done else avg / target, done=done)
        return out

    start, end = bounds(goal["period"], today)
    if goal["period"] == "year" and (goal.get("from_year") or 0) > today.year:
        first = date(goal["from_year"], 1, 1)
        out.update(upcoming=True, value=0, start=first.isoformat(), starts_in=(first - today).days)
        return out
    value = measure(goal["metric"], acts, start, today)
    shown = round(value, 1)   # judge what's on screen: 25.0 of 25 is done
    done = shown >= target
    out.update(value=shown, pct=1.0 if done else value / target, done=done,
               left=round(max(0.0, target - shown), 1), start=start.isoformat(), end=end.isoformat(),
               days_left=(end - today).days + 1)
    if goal["period"] == "week":
        weeks = []
        for i in range(HISTORY_WEEKS, 0, -1):
            s = start - timedelta(weeks=i)
            v = round(measure(goal["metric"], acts, s, s + timedelta(days=6)), 1)
            weeks.append({"start": s.isoformat(), "value": v, "hit": v >= target})
        streak = 0
        for w in reversed(weeks):
            if not w["hit"]:
                break
            streak += 1
        out.update(history=weeks, streak=streak + (1 if out["done"] else 0))
    else:
        # Even pace through yesterday, so today's session isn't already counted as late
        total = (end - start).days + 1
        out["pace_diff"] = round(value - target * (today - start).days / total, 1)
    return out


def usual(acts: list[dict], nights: list[tuple[str, float | None]], today: date) -> dict:
    """Your average week over the last 4 full weeks (and 30 nights of sleep), to pick a target from."""
    monday = bounds("week", today)[0]
    start, end = monday - timedelta(weeks=4), monday - timedelta(days=1)
    out = {k: round(measure(k, acts, start, end) / 4, 1) for k in METRICS if k != "sleep"}
    avg = sleep_average(nights, today, 30)
    out["sleep"] = round(avg, 1) if avg is not None else None
    return out


def year_so_far(acts: list[dict], today: date) -> dict:
    return {k: round(measure(k, acts, date(today.year, 1, 1), today), 1) for k in METRICS if k != "sleep"}


def parse_race_time(text) -> int | None:
    """"1:59:30" or "24:30" -> seconds; blank -> None; anything else raises."""
    text = str(text or "").strip()
    if not text:
        return None
    parts = text.split(":")
    if len(parts) not in (2, 3) or not all(p.isascii() and p.isdigit() and len(p) <= 3 for p in parts):
        raise ValueError("Goal time looks like 24:30 or 1:59:30.")
    nums = [int(p) for p in parts]
    if any(n > 59 for n in nums[1:]):
        raise ValueError("Goal time looks like 24:30 or 1:59:30.")
    total = 0
    for n in nums:
        total = total * 60 + n
    if not 600 <= total <= 48 * 3600:
        raise ValueError("Goal time should be between 10 minutes and 48 hours. Use h:mm:ss for hours.")
    return total
