"""Bedtime target for the Today tab (evenings): when to be in bed tonight to
wake at your usual time with the sleep Garmin says you need.

target = usual wake time (median of recent nights, same weekday if there's
enough history, else weekday/weekend) - sleep need (Garmin's need for tonight,
else its baseline, else 8 h) - 15 min to fall asleep. Adds 30 min before a
key, hard or long session tomorrow, or after a short or poor night.
"""
from __future__ import annotations

import sqlite3
import statistics
from datetime import date, datetime, time, timedelta

SHOW_FROM_HOUR = 15          # mid-afternoon on; the card is hidden before
FALL_ASLEEP_MIN = 15
EXTRA_MIN = 30
DEFAULT_NEED_MIN = 480
MIN_NIGHTS = 3
LOOKBACK_DAYS = 42
DAY_NAMES = ["Mondays", "Tuesdays", "Wednesdays", "Thursdays", "Fridays", "Saturdays", "Sundays"]


def recent_nights(conn: sqlite3.Connection, today: date, days: int = LOOKBACK_DAYS) -> list[dict]:
    """recovery_daily rows (date = the morning the night ended) for the last `days`."""
    rows = conn.execute(
        "SELECT date, sleep_start_local, sleep_end_local, sleep_seconds, sleep_score, "
        "sleep_need_min, next_sleep_need_min, sleep_need_baseline_min FROM recovery_daily "
        "WHERE date > ? AND date <= ? ORDER BY date",
        (str(today - timedelta(days=days)), str(today))).fetchall()
    return [dict(r) for r in rows]


def _dt(iso) -> datetime | None:
    try:
        return datetime.fromisoformat(iso) if iso else None
    except (TypeError, ValueError):
        return None


def hm(minutes: float) -> str:
    """8h 05m"""
    m = int(round(minutes))
    return f"{m // 60}h {m % 60:02d}m"


def clock(minutes: int) -> str:
    """Minutes after midnight -> '9:45' (12-hour, no am/pm: bedtimes read as evening)."""
    m = int(minutes) % 1440
    return f"{(m // 60) % 12 or 12}:{m % 60:02d}"


def usual_wake(nights: list[dict], tomorrow: date) -> tuple[int, str, int] | None:
    """(minutes after midnight, basis, nights used): median wake time of nights
    ending on tomorrow's weekday if there are 3+, else weekdays or weekends,
    else all. Ignores wake times outside 3 am-1 pm (naps, all-nighters)."""
    wakes = []
    for n in nights:
        end = _dt(n.get("sleep_end_local"))
        if end and 3 * 60 <= end.hour * 60 + end.minute < 13 * 60:
            wakes.append((end.date(), end.hour * 60 + end.minute))
    if len(wakes) < MIN_NIGHTS:
        return None
    same = [m for d, m in wakes if d.weekday() == tomorrow.weekday()]
    if len(same) >= MIN_NIGHTS:
        return round(statistics.median(same)), DAY_NAMES[tomorrow.weekday()], len(same)
    weekend = tomorrow.weekday() >= 5
    group = [m for d, m in wakes if (d.weekday() >= 5) == weekend]
    if len(group) >= MIN_NIGHTS:
        return round(statistics.median(group)), "weekends" if weekend else "weekdays", len(group)
    return round(statistics.median([m for _, m in wakes])), "recent nights", len(wakes)


def usual_asleep(nights: list[dict]) -> int | None:
    """Median time you fall asleep (minutes after midnight), evenings 6 pm-4 am."""
    mins = []
    for n in nights:
        start = _dt(n.get("sleep_start_local"))
        if not start:
            continue
        m = start.hour * 60 + start.minute
        if m >= 18 * 60:
            mins.append(m)
        elif m < 4 * 60:
            mins.append(m + 1440)
    return round(statistics.median(mins)) % 1440 if len(mins) >= MIN_NIGHTS else None


def _valid_need(v) -> bool:
    return isinstance(v, (int, float)) and 240 <= v <= 720


def sleep_need(nights: list[dict], today: date) -> tuple[int, str]:
    """(minutes, source): Garmin's need for tonight (synced this morning), else
    its latest baseline, else 8 h."""
    t = next((n for n in nights if n["date"] == str(today)), None)
    if t and _valid_need(t.get("next_sleep_need_min")):
        return int(t["next_sleep_need_min"]), "garmin"
    for n in reversed(nights):
        if _valid_need(n.get("sleep_need_baseline_min")):
            return int(n["sleep_need_baseline_min"]), "baseline"
    return DEFAULT_NEED_MIN, "default"


def rough_night(nights: list[dict], today: date) -> bool:
    """Last night was poor (score under 60) or over an hour short of its need."""
    t = next((n for n in nights if n["date"] == str(today)), None)
    if not t or not t.get("sleep_seconds"):
        return False
    need = t.get("sleep_need_min") if _valid_need(t.get("sleep_need_min")) else DEFAULT_NEED_MIN
    score = t.get("sleep_score")
    return (score is not None and score < 60) or t["sleep_seconds"] < (need - 60) * 60


def demand(sessions: list[dict]) -> str | None:
    """Why tomorrow needs extra sleep, from its planned sessions (each with the
    plan's day_type: easy/moderate/hard/long), or None."""
    best = (0, None)
    for s in sessions or []:
        if s.get("optional"):
            continue
        sport, dt, title = s.get("sport"), s.get("day_type"), (s.get("title") or "").lower()
        noun = {"run": "run", "ride": "ride"}.get(sport, "session")
        if sport == "run" and "race" in title:
            cand = (4, "Race tomorrow")
        elif dt == "long" or (sport == "run" and "long" in title):
            cand = (3, f"Long {noun} tomorrow")
        elif dt == "hard":
            cand = (2, f"{'Key' if s.get('key') else 'Hard'} {noun} tomorrow")
        elif s.get("key"):
            cand = (1, f"Key {noun} tomorrow")
        else:
            continue
        if cand[0] > best[0]:
            best = cand
    return best[1]


def target(nights: list[dict], now: datetime, tomorrow_sessions: list[dict] | None = None) -> dict:
    """The bedtime card. {show: False, why} when it's too early or there's too
    little history; else bedtime, wake, need and a one-line reason."""
    today = now.date()
    tomorrow = today + timedelta(days=1)
    wake = usual_wake(nights, tomorrow)
    if wake is None:
        return {"show": False, "why": "not enough sleep history"}
    if now.hour < SHOW_FROM_HOUR:
        return {"show": False, "why": "shown from mid-afternoon"}
    wake_min, basis, used = wake
    need, need_source = sleep_need(nights, today)
    reason = demand(tomorrow_sessions)
    if not reason and rough_night(nights, today):
        reason = "After a rough night"
    extra = EXTRA_MIN if reason else 0
    sleep_min = need + extra
    wake_at = datetime.combine(tomorrow, time(wake_min // 60, wake_min % 60))
    bed = wake_at - timedelta(minutes=sleep_min + FALL_ASLEEP_MIN)
    bed -= timedelta(minutes=bed.minute % 5, seconds=bed.second)    # round down to 5 min
    bed_min = bed.hour * 60 + bed.minute
    late = now > bed
    if late:
        left = max(0, (wake_at - now).total_seconds() / 60 - FALL_ASLEEP_MIN)
        line = f"Past {clock(bed_min)}: bed now still gets you {hm(left)} before {clock(wake_min)}"
    elif reason:
        line = f"{reason}: in bed by {clock(bed_min)} for {hm(sleep_min)}"
    else:
        line = f"In bed by {clock(bed_min)} for {hm(sleep_min)} before your usual {clock(wake_min)} wake-up"
    asleep = usual_asleep(nights)
    return {
        "show": True, "bedtime": bed.strftime("%H:%M"), "bedtime_label": clock(bed_min),
        "wake": f"{wake_min // 60:02d}:{wake_min % 60:02d}", "wake_label": clock(wake_min),
        "wake_basis": basis, "nights": used,
        "need_min": need, "need_source": need_source, "extra_min": extra, "sleep_min": sleep_min,
        "reason": reason, "late": late, "line": line,
        "usual_asleep": f"{asleep // 60:02d}:{asleep % 60:02d}" if asleep is not None else None,
    }
