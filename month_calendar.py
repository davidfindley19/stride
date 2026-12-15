"""Month calendar for the Train tab: what was done each day and what's planned.

Weeks run Monday to Sunday and are padded with the neighbouring months' days,
so every row is one plan week. Completed sessions come from the merged Strava
+ Garmin list (activity_log). Planned sessions come from plan.week_status
(winter plan, date overrides, Runna runs, Burn focus), with done/missed
worked out again against the merged list, so a class that only reached
Strava still counts as done.

Pure functions; app.py does the I/O.
"""
from __future__ import annotations

import re
from datetime import date, timedelta

from activity_log import miles
from garmin.plan import SWAPS
from garmin.training import LABELS

MONTHS = ["January", "February", "March", "April", "May", "June", "July",
          "August", "September", "October", "November", "December"]


def parse_month(s: str | None, today: date) -> date:
    """'2026-12' -> date(2026, 12, 1); empty -> this month. ValueError otherwise."""
    if not s:
        return today.replace(day=1)
    m = re.fullmatch(r"(\d{4})-(\d{1,2})", s.strip())
    if not m or not 2000 <= int(m[1]) <= 2100:
        raise ValueError(s)
    return date(int(m[1]), int(m[2]), 1)     # ValueError for month 13


def shift(first: date, n: int) -> date:
    """First of the month n months from `first`."""
    k = first.year * 12 + first.month - 1 + n
    return date(k // 12, k % 12 + 1, 1)


def grid_bounds(first: date) -> tuple[date, date]:
    """Monday on or before the 1st, Sunday on or after the last day."""
    last = shift(first, 1) - timedelta(days=1)
    return first - timedelta(days=first.weekday()), last + timedelta(days=6 - last.weekday())


def mondays(first: date) -> list[date]:
    start, end = grid_bounds(first)
    return [start + timedelta(days=7 * i) for i in range(((end - start).days + 1) // 7)]


def describe(a: dict) -> dict:
    """A merged activity as JSON (the shape week_status uses for "actual")."""
    run_or_ride = a["sport"] in ("run", "ride") and a["meters"] > 0
    return {"sport": a["sport"], "label": LABELS.get(a["sport"], "Other"), "name": a["name"],
            "minutes": round(a["seconds"] / 60), "time": a["start"].strftime("%H:%M"),
            "miles": round(miles(a), 2) if run_or_ride else None,
            "source": a["source"], "id": a["id"]}


def match_day(planned: list[dict], acts: list[dict], day: date, today: date) -> tuple[list[dict], set[int]]:
    """Planned sessions with a status, matched like plan.week_status: same sport
    is done, the paired sport (run/ride, Burn/strength) is a swap. Returns the
    sessions and the ids (id()) of the activities they used."""
    used: set[int] = set()
    out = []
    for s in planned:
        s = {k: v for k, v in s.items() if k not in ("status", "actual")}
        free = [a for a in acts if id(a) not in used]
        match = next((a for a in free if a["sport"] == s.get("sport")), None)
        swap = None if match else next((a for a in free if SWAPS.get(s.get("sport")) == a["sport"]), None)
        hit = match or swap
        if hit:
            used.add(id(hit))
            status = "done" if match else "swapped"
        elif day < today:
            status = "skipped" if s.get("optional") else "missed"
        elif day == today:
            status = "today"
        else:
            status = "upcoming"
        row = {**s, "status": status, "actual": describe(hit) if hit else None}
        if hit and hit["sport"] == "run" and hit["meters"] > 0:
            row["miles"] = round(miles(hit), 2)
        out.append(row)
    return out, used


def build(first: date, today: date, acts: list[dict], weeks: list[dict] | None = None) -> dict:
    """The month grid. acts: merged activities covering the grid; weeks:
    week_status outputs for the grid's Mondays (missing weeks just show no plan)."""
    start, end = grid_bounds(first)
    plan_days = {d["date"]: d for w in (weeks or []) for d in (w or {}).get("days", [])}
    by_day: dict[str, list[dict]] = {}
    for a in acts:
        by_day.setdefault(a["date"], []).append(a)

    days, sessions_done, secs, run_mi, active, total, completed = [], 0, 0.0, 0.0, 0, 0, 0
    d = start
    while d <= end:
        ds = str(d)
        acts_d = by_day.get(ds, [])
        pd = plan_days.get(ds) or {}
        sessions, used = match_day(pd.get("sessions") or [], acts_d, d, today)
        in_month = d.month == first.month
        if in_month:
            sessions_done += len(acts_d)
            secs += sum(a["seconds"] for a in acts_d)
            run_mi += sum(miles(a) for a in acts_d if a["sport"] == "run")
            active += bool(acts_d)
            for s in sessions:
                if not s.get("optional") and (d < today or s["status"] in ("done", "swapped")):
                    total += 1
                    completed += s["status"] in ("done", "swapped")
        days.append({
            "date": ds, "day": d.day, "dow": d.strftime("%a"), "in_month": in_month,
            "is_today": d == today, "is_past": d < today,
            "done": [{**describe(a), "planned": id(a) in used} for a in acts_d],
            "sessions": sessions,
            # what plan-ui.js's day editor reads
            "changed": bool(pd.get("changed")), "auto": bool(pd.get("auto")),
            "has_burn": bool(pd.get("has_burn")), "focus": pd.get("focus"),
            "focus_label": pd.get("focus_label"),
        })
        d += timedelta(days=1)

    return {
        "month": first.strftime("%Y-%m"),
        "label": f"{MONTHS[first.month - 1]} {first.year}",
        "prev": shift(first, -1).strftime("%Y-%m"),
        "next": shift(first, 1).strftime("%Y-%m"),
        "today": str(today),
        "is_current": first == today.replace(day=1),
        "days": days,
        "summary": {"sessions": sessions_done, "hours": round(secs / 3600, 1),
                    "run_miles": round(run_mi, 1), "active_days": active,
                    "planned": total, "completed": completed},
    }
