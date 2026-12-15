"""Winter training block: a weekly template plus plan-vs-done for the current week.

The template lives in winter_plan.json next to app.py so it can be edited
without touching code. Sessions marked "optional" never count as missed.
"overrides" maps a date ("YYYY-MM-DD") to that day's sessions, replacing the
weekly template for that one date (an empty list makes it a rest day).
"""
from __future__ import annotations

import json
import logging
import os
import sqlite3
import threading
from datetime import date, timedelta

from .env import ROOT
from .training import LABELS, categorize

PLAN_FILE = ROOT / "winter_plan.json"
DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
# A same-day session of the paired sport counts as a swap, not a miss.
SWAPS = {"run": "ride", "ride": "run", "burn": "strength", "strength": "burn"}

DEFAULT_PLAN = {
    "name": "Winter block",
    "start": "2026-11-09",
    "end": "2027-03-07",
    "goal": "Hold aerobic base and strength through winter; goal race not set yet",
    "context": (
        "Winter block (Nov to early Mar). Burn Boot Camp continues 3x/week "
        "(Mon/Tue/Thu mornings) as the strength and conditioning base. Indoor cycling on "
        "Zwift Wed and Sat adds aerobic volume. One Peloton strength class on Fri. "
        "Running stays at maintenance: an optional easy run Tue and a longer easy run Sun."
    ),
    "week": {
        "Mon": [{"sport": "burn", "title": "Burn Boot Camp", "minutes": 45}],
        "Tue": [{"sport": "burn", "title": "Burn Boot Camp", "minutes": 45},
                {"sport": "run", "title": "Easy run", "minutes": 30, "optional": True}],
        "Wed": [{"sport": "ride", "title": "Zwift structured workout", "minutes": 50, "key": True}],
        "Thu": [{"sport": "burn", "title": "Burn Boot Camp", "minutes": 45}],
        "Fri": [{"sport": "strength", "title": "Peloton strength", "minutes": 25}],
        "Sat": [{"sport": "ride", "title": "Zwift endurance ride, Zone 2", "minutes": 75, "key": True}],
        "Sun": [{"sport": "run", "title": "Long easy run", "minutes": 50, "key": True}],
    },
}


# app.py points this at a function(monday) -> {date_str: [session]} with Runna's
# planned runs, so every week_status caller (Train, briefs, digest) sees them.
EXTRA_PLANNED = None


def _extra_planned(monday: date) -> dict:
    if not EXTRA_PLANNED:
        return {}
    try:
        return EXTRA_PLANNED(monday) or {}
    except Exception:  # noqa: BLE001
        logging.getLogger("stride").warning("extra planned sessions unavailable", exc_info=True)
        return {}


# Held around every load→modify→save, so concurrent requests (Today loads the
# week and the fuel plan at once; both run the auto-fill) don't race.
PLAN_LOCK = threading.RLock()


class PlanFileError(ValueError):
    """winter_plan.json exists but can't be parsed; it is never overwritten."""


def load_plan() -> dict:
    try:
        return json.loads(PLAN_FILE.read_text())
    except FileNotFoundError:
        save_plan(DEFAULT_PLAN)
        return json.loads(json.dumps(DEFAULT_PLAN))
    except json.JSONDecodeError:
        # Show the default meanwhile, but save_plan refuses to replace the file,
        # so a typo in a hand edit doesn't wipe the real plan
        logging.getLogger("stride").error("winter_plan.json has a syntax error; using the default plan")
        return json.loads(json.dumps(DEFAULT_PLAN))


def save_plan(plan: dict) -> None:
    with PLAN_LOCK:
        try:
            json.loads(PLAN_FILE.read_text())
        except FileNotFoundError:
            pass
        except json.JSONDecodeError as e:
            raise PlanFileError(f"winter_plan.json has a syntax error ({e}); fix it before editing the plan") from e
        # Temp file + rename: a request reading the plan never sees half a file
        tmp = PLAN_FILE.with_name(f"{PLAN_FILE.name}.{os.getpid()}.{threading.get_ident()}.tmp")
        tmp.write_text(json.dumps(plan, indent=2))
        os.replace(tmp, PLAN_FILE)


def sessions_for(plan: dict, d: date) -> list[dict]:
    """Planned sessions for one date: a date override wins, else the weekly template
    (inside the block only)."""
    ov = plan.get("overrides") or {}
    if str(d) in ov:
        return list(ov[str(d)])
    if plan.get("start", "") <= str(d) <= plan.get("end", "9999"):
        return list(plan.get("week", {}).get(DAYS[d.weekday()], []))
    return []


def is_overridden(plan: dict, d: date) -> bool:
    return str(d) in (plan.get("overrides") or {})


def set_day(d: date, sessions: list[dict] | None, today: date | None = None) -> dict:
    """Override one date's sessions (None resets it to the template). Overrides
    older than 30 days are pruned."""
    today = today or date.today()
    with PLAN_LOCK:
        pl = load_plan()
        ov = {k: v for k, v in (pl.get("overrides") or {}).items()
              if k >= str(today - timedelta(days=30))}
        if sessions is None:
            ov.pop(str(d), None)
        else:
            ov[str(d)] = sessions
        pl["overrides"] = dict(sorted(ov.items()))
        save_plan(pl)
    return pl


def season_context(plan: dict | None = None) -> str:
    plan = plan or load_plan()
    goal = plan.get("goal")
    return plan.get("context", "") + (f" Goal: {goal}." if goal else "")


def _done_by_day(conn: sqlite3.Connection, start: date, end: date) -> dict[str, list[dict]]:
    rows = conn.execute(
        "SELECT date, start_local, type_key, name, duration_s, distance_m, training_load "
        "FROM garmin_activities WHERE date BETWEEN ? AND ? ORDER BY start_local",
        (str(start), str(end))).fetchall()
    out: dict[str, list[dict]] = {}
    for d, start_local, t, name, dur, dist, load in rows:
        cat = categorize(t, name)
        if cat is None:
            continue
        out.setdefault(d, []).append({
            "sport": cat, "label": LABELS[cat], "name": name, "type_key": t,
            "time": (start_local or "")[11:16], "minutes": round((dur or 0) / 60),
            "miles": round((dist or 0) / 1609.344, 2) if dist else None,
            "load": round(load or 0),
        })
    return out


def week_status(conn: sqlite3.Connection, today: date | None = None,
                extra: dict | None = None, start: date | None = None) -> dict:
    """extra: {date_str: [session, ...]} from other planners (Runna runs).
    An extra run replaces the template's run that day.
    start: first day of the 7 shown (default this week's Monday; the Train
    strip passes today for a rolling window)."""
    from . import focus as fx
    today = today or date.today()
    plan = load_plan()
    monday = start or today - timedelta(days=today.weekday())
    extra = _extra_planned(monday) if extra is None else extra
    done = _done_by_day(conn, monday, monday + timedelta(days=6))
    in_block = plan.get("start", "") <= str(today) <= plan.get("end", "9999")

    days, key_total, key_done, total, completed = [], 0, 0, 0, 0
    for i in range(7):
        d = monday + timedelta(days=i)
        dow = DAYS[d.weekday()]
        acts = list(done.get(str(d), []))
        sessions = []
        planned = sessions_for(plan, d)
        ext = extra.get(str(d), [])
        if ext:
            ext_sports = {e["sport"] for e in ext}
            planned = [p for p in planned if p["sport"] not in ext_sports] + ext
        kind_prev = fx.burn_kind(plan, sessions_for(plan, d - timedelta(days=1)), d - timedelta(days=1))
        info = fx.focus_info(plan, d)
        for s in planned:
            if s.get("sport") == "burn" and info:
                s = {**s, "focus_label": info["label"]}
            if s.get("source") == "runna" and s.get("key") and kind_prev in fx.LEGGY:
                s = {**s, "flag": f"Yesterday's {fx._label(plan, d - timedelta(days=1))} may leave "
                                  "your legs heavy; run it by feel or swap days in Runna"}
            match = next((a for a in acts if a["sport"] == s["sport"]), None)
            swap = None if match else next(
                (a for a in acts if SWAPS.get(s["sport"]) == a["sport"]), None)
            if match or swap:
                acts.remove(match or swap)
                status = "done" if match else "swapped"
                match = match or swap
            elif d < today:
                status = "skipped" if s.get("optional") else "missed"
            elif d == today:
                status = "today"
            else:
                status = "upcoming"
            sessions.append({**s, "status": status, "actual": match})
            if not s.get("optional"):
                total += 1
                completed += status in ("done", "swapped")
                if s.get("key"):
                    key_total += 1
                    key_done += status in ("done", "swapped")
        days.append({"date": str(d), "dow": dow, "is_today": d == today, "is_past": d < today,
                     "changed": fx.is_manual_day(plan, d), "auto": fx.is_auto_day(plan, d),
                     "has_burn": any(s.get("sport") == "burn" for s in planned),
                     "focus": info["key"] if info else None,
                     "focus_label": info["label"] if info else None,
                     "sessions": sessions, "extras": acts})
    return {
        "name": plan.get("name"), "start": plan.get("start"), "end": plan.get("end"),
        "goal": plan.get("goal"), "in_block": in_block, "week_start": str(monday),
        "days": days, "completed": completed, "total": total,
        "key_done": key_done, "key_total": key_total,
        "focus_types": fx.focus_types(plan),
    }


def today_summary(conn: sqlite3.Connection, today: date | None = None) -> str:
    """One line for the brief: what the plan says today and what's already done."""
    today = today or date.today()
    ws = week_status(conn, today)
    day = next(d for d in ws["days"] if d["is_today"])
    planned = [f"{s['title']}{' - ' + s['focus_label'] if s.get('focus_label') else ''} ({s['minutes']} min{', optional' if s.get('optional') else ''})"
               + {"done": " - done", "swapped": f" - swapped for {(s.get('actual') or {}).get('label', 'another session')}"}.get(s["status"], "")
               for s in day["sessions"]]
    planned += [f"Adjusted: {s['why']}" for s in day["sessions"] if s.get("why")]
    extras = [f"{a['label']} {a['minutes']} min at {a['time']}" for a in day["extras"]]
    parts = [("Plan: " + "; ".join(planned)) if planned else "Plan: rest day"]
    if extras:
        parts.append("Also done today: " + "; ".join(extras))
    upcoming = [f"{d['dow']}: " + ", ".join(s["title"] + (f" ({s['focus_label']})" if s.get("focus_label") else "")
                                         for s in d["sessions"])
                for d in ws["days"] if not d["is_past"] and not d["is_today"] and d["sessions"]]
    if upcoming:
        parts.append("Rest of week: " + " | ".join(upcoming))
    return ". ".join(parts)
