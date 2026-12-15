"""Year in review: one calendar year's totals across every sport.

Pure function over the merged activity list (activity_log.merge), so it's
testable without Flask, Strava or Garmin.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import date, timedelta

from activity_log import miles

FIVE_K_M = 5000 * 0.98     # GPS often comes up a little short
FASTEST_PACE_S = 240       # anything quicker than 4:00/mi over 5K is a mislabelled ride
DOW = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]


def _r1(x: float) -> float:
    return round(x, 1)


def _same_day(d: date, year: int) -> date:
    """d moved to another year (Feb 29 becomes Feb 28)."""
    try:
        return d.replace(year=year)
    except ValueError:
        return d.replace(year=year, day=28)


def _runs_total(acts: list[dict], start: date, end: date) -> dict:
    runs = [a for a in acts if a["sport"] == "run" and str(start) <= a["date"] <= str(end)]
    return {"runs": len(runs), "miles": _r1(sum(miles(a) for a in runs))}


def _longest_streak(days: set[str]) -> dict:
    best = {"days": 0, "start": None, "end": None}
    for ds in sorted(days):
        d = date.fromisoformat(ds)
        if str(d - timedelta(days=1)) in days:
            continue                       # not the start of a streak
        n = 1
        while str(d + timedelta(days=n)) in days:
            n += 1
        if n > best["days"]:
            best = {"days": n, "start": ds, "end": str(d + timedelta(days=n - 1))}
    return best


def available_years(acts: list[dict], today: date) -> list[int]:
    first = min((a["start"].year for a in acts), default=today.year)
    return list(range(today.year, min(first, today.year) - 1, -1))


def build(acts: list[dict], year: int, today: date, years: list[int] | None = None) -> dict:
    """Totals for `year` (up to today if it's the current year) plus the year
    before, in full and to the same date. years: the selector's choices
    (default: from the first activity in acts to this year)."""
    start, end = date(year, 1, 1), min(date(year, 12, 31), today)
    ys = [a for a in acts if str(start) <= a["date"] <= str(end)]
    runs = [a for a in ys if a["sport"] == "run"]
    rides = [a for a in ys if a["sport"] == "ride"]
    gym = [a for a in ys if a["sport"] in ("burn", "strength")]
    other = [a for a in ys if a["sport"] == "other"]
    hours = lambda xs: _r1(sum(a["seconds"] for a in xs) / 3600)

    longest = max(runs, key=lambda a: a["meters"], default=None)
    fivek = [(a["seconds"] / miles(a), a) for a in runs
             if a["meters"] >= FIVE_K_M and a["seconds"] > 0]
    fivek = [(p, a) for p, a in fivek if p >= FASTEST_PACE_S]
    fastest = min(fivek, key=lambda t: t[0], default=None)

    weeks, months = defaultdict(lambda: [0.0, 0]), defaultdict(lambda: [0.0, 0])
    for a in runs:
        d = date.fromisoformat(a["date"])
        wk = weeks[str(d - timedelta(days=d.weekday()))]
        wk[0] += miles(a); wk[1] += 1
        mo = months[d.month]
        mo[0] += miles(a); mo[1] += 1
    best_week = max(weeks.items(), key=lambda kv: kv[1][0], default=None)
    best_month = max(months.items(), key=lambda kv: kv[1][0], default=None)
    month_hours = defaultdict(float)
    for a in ys:
        month_hours[int(a["date"][5:7])] += a["seconds"] / 3600

    active = {a["date"] for a in ys}
    dows = Counter(date.fromisoformat(ds).weekday() for ds in active)
    fav = max(dows.items(), key=lambda kv: (kv[1], -kv[0]), default=None)

    prev_end = _same_day(end, year - 1)
    return {
        "year": year,
        "is_current": year == today.year,
        "through": str(end),
        "total": {"sessions": len(ys), "hours": hours(ys), "active_days": len(active)},
        "runs": {
            "count": len(runs), "miles": _r1(sum(miles(a) for a in runs)), "hours": hours(runs),
            "elev_ft": round(sum(a["elev_m"] for a in runs) * 3.28084),
            "longest": {"miles": round(miles(longest), 2), "date": longest["date"], "name": longest["name"],
                        "id": longest["id"] if longest["source"] == "strava" else None} if longest else None,
            "fastest": {"pace_s": round(fastest[0]), "miles": round(miles(fastest[1]), 2),
                        "date": fastest[1]["date"], "name": fastest[1]["name"],
                        "id": fastest[1]["id"] if fastest[1]["source"] == "strava" else None} if fastest else None,
        },
        "rides": {"count": len(rides), "miles": _r1(sum(miles(a) for a in rides)), "hours": hours(rides),
                  "zwift": sum(1 for a in rides if a["type"] in ("VirtualRide", "virtual_ride") or "zwift" in a["name"].lower())},
        "strength": {"count": len(gym), "hours": hours(gym),
                     "burn": sum(1 for a in gym if a["sport"] == "burn"),
                     "lifting": sum(1 for a in gym if a["sport"] == "strength")},
        "other": {"count": len(other), "hours": hours(other)},
        "longest_streak": _longest_streak(active),
        "best_week": {"start": best_week[0], "miles": _r1(best_week[1][0]), "runs": best_week[1][1]} if best_week else None,
        "best_month": {"month": best_month[0], "miles": _r1(best_month[1][0]), "runs": best_month[1][1]} if best_month else None,
        "months": [{"month": m, "miles": _r1(months[m][0]) if m in months else 0.0,
                    "hours": _r1(month_hours.get(m, 0.0))} for m in range(1, 13)],
        "fav_day": DOW[fav[0]] if fav else None,
        "prev": {"year": year - 1, **_runs_total(acts, date(year - 1, 1, 1), date(year - 1, 12, 31)),
                 "to_date": _runs_total(acts, date(year - 1, 1, 1), prev_end)},
        "years": years or available_years(acts, today),
    }
