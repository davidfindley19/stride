"""Run feed for the Runs tab.

Every run gets a type (easy / workout / long / race) and an indoor flag, plus a
small route outline for list thumbnails. On top of that: weekly mileage against
the trailing 4-week average, a weekly-run streak, recent (90-day) vs all-time
bests, and the weekly median pace of easy runs, which is the cleanest pace
trend because hard days and races don't skew it.

Pure functions over Strava summary activities (the dicts strava_store keeps),
so it's testable without Flask or the network.
"""
from __future__ import annotations

import math
import statistics
from datetime import date, datetime, timedelta

M_PER_MI = 1609.344
RECENT_DAYS = 90
WEEKS = 26

# (key, label, metres). A run counts toward a distance if it's at least 98% of
# it, since GPS often comes up a little short.
BEST_DISTANCES = [
    ("mile", "1 mile", M_PER_MI),
    ("5k", "5K", 5000.0),
    ("10k", "10K", 10000.0),
    ("half", "Half marathon", 21097.5),
    ("marathon", "Marathon", 42195.0),
]

TYPE_LABEL = {"easy": "Easy", "workout": "Workout", "long": "Long run", "race": "Race"}


# ── Helpers ──────────────────────────────────────────────────────────────────
def _day(run: dict) -> date:
    return datetime.strptime(run["start_date_local"][:10], "%Y-%m-%d").date()


def _monday(d: date) -> date:
    return d - timedelta(days=d.weekday())


def _miles(run: dict) -> float:
    return (run.get("distance") or 0) / M_PER_MI


def _pace_s(run: dict) -> float | None:
    """Seconds per mile from moving time, or None for runs with no distance."""
    d, t = run.get("distance") or 0, run.get("moving_time") or 0
    return t / (d / M_PER_MI) if d > 0 and t > 0 else None


def decode_polyline(poly: str) -> list[tuple[float, float]]:
    """Google encoded polyline -> [(lat, lng), ...]."""
    coords, i, lat, lng = [], 0, 0, 0
    while i < len(poly):
        for which in (0, 1):
            shift = result = 0
            while True:
                b = ord(poly[i]) - 63
                i += 1
                result |= (b & 0x1F) << shift
                shift += 5
                if b < 0x20:
                    break
            delta = ~(result >> 1) if result & 1 else result >> 1
            if which == 0:
                lat += delta
            else:
                lng += delta
        coords.append((lat / 1e5, lng / 1e5))
    return coords


def route_path(poly: str | None, size: int = 100, points: int = 60) -> str | None:
    """A route outline as an SVG path in a size x size box (aspect kept, centred)."""
    if not poly:
        return None
    try:
        pts = decode_polyline(poly)
    except (IndexError, ValueError):
        return None
    if len(pts) < 2:
        return None
    step = max(1, len(pts) // points)
    last = pts[-1]
    pts = pts[::step]
    if pts[-1] != last:
        pts.append(last)
    k = math.cos(math.radians(sum(p[0] for p in pts) / len(pts)))
    xs = [p[1] * k for p in pts]
    ys = [-p[0] for p in pts]
    w, h = max(xs) - min(xs), max(ys) - min(ys)
    span = max(w, h)
    if span <= 0:
        return None
    pad = size * 0.08
    scale = (size - 2 * pad) / span
    ox = pad + (size - 2 * pad - w * scale) / 2
    oy = pad + (size - 2 * pad - h * scale) / 2
    out = []
    for n, (x, y) in enumerate(zip(xs, ys)):
        px = ox + (x - min(xs)) * scale
        py = oy + (y - min(ys)) * scale
        out.append(f"{'M' if n == 0 else 'L'}{px:.1f} {py:.1f}")
    return " ".join(out)


def long_run_threshold(runs: list[dict]) -> float:
    """Miles above which an untagged run counts as long: 1.75x the median of the
    last 60 runs, but never under 5 mi."""
    recent = [_miles(r) for r in runs[-60:] if _miles(r) > 0]
    if not recent:
        return 8.0
    return max(5.0, round(statistics.median(recent) * 1.75, 1))


def classify(run: dict, lthr: float | None, long_mi: float) -> str:
    """Strava's own tag wins (race / long run / workout); otherwise long by
    distance, workout by average HR at or above 90% of threshold HR, else easy."""
    wt = run.get("workout_type")
    if wt == 1:
        return "race"
    if wt == 2:
        return "long"
    if wt == 3:
        return "workout"
    if _miles(run) >= long_mi:
        return "long"
    hr = run.get("average_heartrate")
    if lthr and hr and hr >= 0.9 * lthr:
        return "workout"
    return "easy"


# ── Feed ─────────────────────────────────────────────────────────────────────
def build_feed(runs: list[dict], lthr: float | None = None, today: date | None = None) -> dict:
    today = today or date.today()
    runs = sorted((r for r in runs if r.get("start_date_local")), key=lambda r: r["start_date_local"])
    long_mi = long_run_threshold(runs)

    items = []
    for r in runs:
        d = _day(r)
        pace = _pace_s(r)
        items.append({
            "id": r["id"],
            "name": r.get("name") or "Run",
            "date": d.isoformat(),
            "time": r["start_date_local"][11:16] or None,
            "miles": round(_miles(r), 2),
            "moving_s": r.get("moving_time") or 0,
            "pace_s": round(pace) if pace else None,
            "hr": round(r["average_heartrate"]) if r.get("average_heartrate") else None,
            "max_hr": round(r["max_heartrate"]) if r.get("max_heartrate") else None,
            "elev_ft": round((r.get("total_elevation_gain") or 0) * 3.28084),
            "type": classify(r, lthr, long_mi),
            "indoor": bool(r.get("trainer")) or r.get("sport_type") == "VirtualRun",
            "route": route_path((r.get("map") or {}).get("summary_polyline")),
            "kudos": r.get("kudos_count") or 0,
        })

    return {
        "runs": list(reversed(items)),          # newest first
        "weeks": _weeks(items, today),
        "totals": _totals(items, today),
        "streak": _week_streak(items, today),
        "bests": _bests(runs, today),
        "easy_pace": _easy_pace(items, today),
        "long_mi": long_mi,
        "type_labels": TYPE_LABEL,
    }


def _weeks(items: list[dict], today: date) -> list[dict]:
    """Last WEEKS Monday-start weeks (current week last), each with the average
    of the 4 weeks before it so a bar can be read against a baseline."""
    this_mon = _monday(today)
    starts = [this_mon - timedelta(weeks=n) for n in range(WEEKS + 3, -1, -1)]
    by_week = {s: {"miles": 0.0, "runs": 0, "long": 0.0} for s in starts}
    for it in items:
        s = _monday(date.fromisoformat(it["date"]))
        if s in by_week:
            w = by_week[s]
            w["miles"] += it["miles"]
            w["runs"] += 1
            w["long"] = max(w["long"], it["miles"])
    out = []
    for n, s in enumerate(starts):
        prev = [by_week[starts[j]]["miles"] for j in range(max(0, n - 4), n)]
        out.append({
            "week_start": s.isoformat(),
            "miles": round(by_week[s]["miles"], 1),
            "runs": by_week[s]["runs"],
            "longest": round(by_week[s]["long"], 1),
            "avg4": round(sum(prev) / len(prev), 1) if len(prev) == 4 else None,
            "current": s == this_mon,
        })
    return out[-WEEKS:]


def _totals(items: list[dict], today: date) -> dict:
    def agg(lo: date, hi: date = today) -> dict:
        sel = [i for i in items if lo <= date.fromisoformat(i["date"]) <= hi]
        return {"miles": round(sum(i["miles"] for i in sel), 1), "runs": len(sel),
                "moving_s": sum(i["moving_s"] for i in sel)}
    mon = _monday(today)
    # Last week up to the same weekday, for a like-for-like "vs last week"
    return {
        "week": agg(mon),
        "last_week_to_date": agg(mon - timedelta(weeks=1), today - timedelta(weeks=1)),
        "month": agg(today.replace(day=1)),
        "year": agg(today.replace(month=1, day=1)),
        "all": agg(date.min),
    }


def _week_streak(items: list[dict], today: date) -> dict:
    """Consecutive weeks with at least one run. The current week only breaks
    the streak once it's over, so a Monday with no run yet still counts."""
    weeks = {_monday(date.fromisoformat(i["date"])) for i in items}
    mon = _monday(today)
    check = mon if mon in weeks else mon - timedelta(weeks=1)
    current = 0
    while check in weeks:
        current += 1
        check -= timedelta(weeks=1)
    best = run = 0
    prev = None
    for w in sorted(weeks):
        run = run + 1 if prev and (w - prev).days == 7 else 1
        best = max(best, run)
        prev = w
    return {"weeks": current, "best": best}


def _bests(runs: list[dict], today: date) -> list[dict]:
    """Best average pace over runs at least each distance long, all-time and in
    the last 90 days. Strava's list API has no split best-efforts, so the time
    is that pace held over the distance: an estimate, not a recorded split."""
    cutoff = today - timedelta(days=RECENT_DAYS)

    def best(sel: list[dict], metres: float) -> dict | None:
        cands = [(r, _pace_s(r)) for r in sel if (r.get("distance") or 0) >= metres * 0.98 and _pace_s(r)]
        if not cands:
            return None
        r, pace = min(cands, key=lambda c: c[1])
        return {"id": r["id"], "name": r.get("name") or "Run", "date": _day(r).isoformat(),
                "pace_s": round(pace), "time_s": round(pace * metres / M_PER_MI)}

    recent_runs = [r for r in runs if _day(r) >= cutoff]
    out = []
    for key, label, metres in BEST_DISTANCES:
        at, rc = best(runs, metres), best(recent_runs, metres)
        if at:
            out.append({"key": key, "label": label, "all_time": at, "recent": rc})

    def longest(sel):
        if not sel:
            return None
        r = max(sel, key=lambda r: r.get("distance") or 0)
        return {"id": r["id"], "name": r.get("name") or "Run", "date": _day(r).isoformat(),
                "miles": round(_miles(r), 2)}
    if runs:
        out.append({"key": "longest", "label": "Longest run", "all_time": longest(runs),
                    "recent": longest(recent_runs)})
    return out


def _easy_pace(items: list[dict], today: date) -> list[dict]:
    """Weekly median pace of easy outdoor runs (treadmill pace isn't comparable)."""
    this_mon = _monday(today)
    starts = [this_mon - timedelta(weeks=n) for n in range(WEEKS - 1, -1, -1)]
    buckets: dict[date, list[int]] = {s: [] for s in starts}
    for it in items:
        if it["type"] != "easy" or it["indoor"] or not it["pace_s"]:
            continue
        s = _monday(date.fromisoformat(it["date"]))
        if s in buckets:
            buckets[s].append(it["pace_s"])
    return [{"week_start": s.isoformat(),
             "pace_s": round(statistics.median(v)) if v else None,
             "runs": len(v)} for s, v in buckets.items()]
