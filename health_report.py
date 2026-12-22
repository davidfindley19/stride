"""The health picture over time, from Garmin's nightly numbers and training:

  report()    last 4 weeks vs the 4 before, with a verdict only when the change
              is bigger than the usual night-to-night noise
  signals()   last night against your own normal: two or more of HRV, resting HR
              and breathing rate off together is worth a lighter day
  patterns()  what tends to go with better or worse recovery in your own history

Pure functions over recovery_daily rows (dicts, oldest first) and
activity_log.merge() output. Differences here are associations in one person's
data, not proof of cause, and none of it is medical advice.
"""
from __future__ import annotations

import math
from datetime import date, timedelta
from statistics import mean, median, pstdev, variance

from activity_log import miles

WINDOW = 28
MIN_NIGHTS = 14        # per window, before a change is worth a verdict
CLEAR = 2.0            # difference / standard error needed to call it a change
PATTERN_CLEAR, PATTERN_MIN = 2.5, 12

#: key, label, unit, decimals, scale, which way is better
METRICS = [
    ("hrv_last_night", "HRV", "ms", 0, 1, "up"),
    ("resting_hr", "Resting HR", "bpm", 1, 1, "down"),
    ("sleep_seconds", "Sleep", "h", 1, 1 / 3600, "up"),
    ("sleep_score", "Sleep score", "", 0, 1, "up"),
    ("sleep_avg_stress", "Overnight stress", "", 0, 1, "down"),
    ("bb_max", "Body Battery peak", "", 0, 1, "up"),
    ("stress_avg", "Daytime stress", "", 0, 1, "down"),
    ("respiration_avg", "Breathing rate", "brpm", 1, 1, None),
]


def _vals(rows, key, lo, hi):
    lo, hi = lo.isoformat(), hi.isoformat()
    return [float(r[key]) for r in rows if r.get(key) is not None and lo <= r["date"] <= hi]


def _t(a, b) -> float:
    """Welch's t: how many standard errors apart two groups' means are."""
    if len(a) < 2 or len(b) < 2:
        return 0.0
    se = math.sqrt(variance(a) / len(a) + variance(b) / len(b))
    diff = mean(a) - mean(b)
    return diff / se if se else (math.copysign(99.0, diff) if diff else 0.0)


def report(rows: list[dict], acts: list[dict], today: date) -> dict:
    now_lo, prev_hi = today - timedelta(days=WINDOW - 1), today - timedelta(days=WINDOW)
    prev_lo = prev_hi - timedelta(days=WINDOW - 1)
    out = []
    for key, label, unit, dp, scale, better in METRICS:
        a, b = _vals(rows, key, now_lo, today), _vals(rows, key, prev_lo, prev_hi)
        if not a:
            continue
        enough = len(a) >= MIN_NIGHTS and len(b) >= MIN_NIGHTS
        clear = enough and abs(_t(a, b)) >= CLEAR
        change = round((mean(a) - mean(b)) * scale, max(dp, 1)) if enough else None
        verdict = None if not enough else "steady" if not clear or not change else "changed" if better is None \
            else "better" if (change > 0) == (better == "up") else "worse"
        spark = []
        for i in range(11, -1, -1):
            hi = today - timedelta(days=7 * i)
            w = _vals(rows, key, hi - timedelta(days=6), hi)
            spark.append(round(mean(w) * scale, 2) if len(w) >= 3 else None)
        out.append({"key": key, "label": label, "unit": unit, "now": round(mean(a) * scale, dp),
                    "change": change, "verdict": verdict, "spark": spark})

    # Training is whole weeks of effort, so it's shown without a better/worse call
    def per_week(fn, lo, hi):
        lo, hi = lo.isoformat(), hi.isoformat()
        return sum(fn(a) for a in acts if lo <= a["date"] <= hi) / (WINDOW / 7)
    for key, label, unit, fn in (("train_hours", "Training a week", "h", lambda a: a["seconds"] / 3600),
                                 ("run_miles", "Running a week", "mi", lambda a: miles(a) if a["sport"] == "run" else 0.0)):
        n, p = per_week(fn, now_lo, today), per_week(fn, prev_lo, prev_hi)
        spark = [round(per_week(fn, today - timedelta(days=7 * i + 6), today - timedelta(days=7 * i)) * WINDOW / 7, 2) for i in range(11, -1, -1)]
        out.append({"key": key, "label": label, "unit": unit, "now": round(n, 1), "change": round(n - p, 1),
                    "verdict": "changed" if round(n - p, 1) else "steady", "spark": spark})
    return {"days": WINDOW, "metrics": out}


def _hard_load(loads: dict[str, float]) -> float | None:
    """The training load that marks one of your harder days (top 30%)."""
    xs = sorted(v for v in loads.values() if v)
    return xs[int(len(xs) * 0.7)] if len(xs) >= 20 else None


def signals(rows: list[dict], loads: dict[str, float], today: date) -> dict:
    """Last night's outliers. active when two or more line up."""
    row = next((r for r in rows if r["date"] == today.isoformat()), None)
    before = [r for r in rows if (today - timedelta(days=30)).isoformat() <= r["date"] < today.isoformat()]
    if not row or len(before) < MIN_NIGHTS:
        return {"ready": False, "active": False, "signals": []}
    out = []
    hrv, low = row.get("hrv_last_night"), row.get("hrv_baseline_low")
    if hrv and low and hrv < low:
        out.append({"key": "hrv", "text": f"HRV {hrv:.0f} ms, below your {low:.0f}–{row['hrv_baseline_high']:.0f} baseline"})
    for key, floor, name, unit, dp in (("resting_hr", 3, "Resting HR", "bpm", 0), ("respiration_avg", 1, "Breathing rate", "breaths a minute", 1)):
        xs = [r[key] for r in before if r.get(key) is not None]
        v = row.get(key)
        if v is None or len(xs) < MIN_NIGHTS:
            continue
        up = v - mean(xs)
        if up >= max(floor, 1.5 * pstdev(xs)):
            out.append({"key": key, "text": f"{name} {v:.{dp}f} {unit}, {up:.{dp}f} above your usual"})
    hard = _hard_load(loads)
    after_hard = hard is not None and loads.get((today - timedelta(days=1)).isoformat(), 0) >= hard
    return {"ready": True, "active": len(out) >= 2, "signals": out, "after_hard_day": after_hard}


def _bed_hour(row) -> float | None:
    s = row.get("sleep_start_local") or ""
    try:
        h = int(s[11:13]) + int(s[14:16]) / 60
    except ValueError:
        return None
    return h if h >= 12 else h + 24   # after midnight counts as a late night, not an early one


def _clock(h: float) -> str:
    m = int(round(h * 60 / 5) * 5) % 1440
    return f"{(m // 60) % 12 or 12}:{m % 60:02d} {'am' if m < 720 else 'pm'}"


def patterns(rows: list[dict], loads: dict[str, float]) -> list[dict]:
    """Comparisons that stand clear of the noise in your own nights, strongest first."""
    by = {r["date"]: r for r in rows}
    out = []

    def add(key, a, b, scale, say, good):
        if len(a) < PATTERN_MIN or len(b) < PATTERN_MIN:
            return
        t = _t(a, b)
        if abs(t) >= PATTERN_CLEAR:
            d = (mean(a) - mean(b)) * scale
            out.append({"key": key, "text": say(d), "good": good(d), "n": [len(a), len(b)], "strength": round(abs(t), 1)})

    def col(rs, k):
        return [float(r[k]) for r in rs if r.get(k) is not None]
    more = lambda d, unit, up="higher", down="lower": f"{abs(d):.0f}{unit} {up if d > 0 else down}"

    slept = [r for r in rows if r.get("sleep_seconds")]
    long_, short = [r for r in slept if r["sleep_seconds"] >= 7 * 3600], [r for r in slept if r["sleep_seconds"] < 6.25 * 3600]
    add("sleep_bb", col(long_, "bb_max"), col(short, "bb_max"), 1,
        lambda d: f"After 7 hours or more of sleep, your Body Battery peaks {more(d, ' points')} than after a short night (under 6h 15m).", lambda d: d > 0)
    add("sleep_hrv", col(long_, "hrv_last_night"), col(short, "hrv_last_night"), 1,
        lambda d: f"On nights of 7 hours or more, your HRV is {more(d, ' ms')} than on short ones.", lambda d: d > 0)

    hard = _hard_load(loads)
    if hard is not None:
        nxt = lambda d: by.get((date.fromisoformat(d) + timedelta(days=1)).isoformat())
        after = [r for r in (nxt(d) for d, v in loads.items() if v >= hard) if r]
        rest = [r for r in (nxt(d) for d in by if not loads.get(d)) if r]
        add("hard_hrv", col(after, "hrv_last_night"), col(rest, "hrv_last_night"), 1,
            lambda d: f"The night after a hard day, your HRV is {more(d, ' ms')} than after a rest day. " + ("That's normal; plan something easy next." if d < 0 else "You absorb hard days well."), lambda d: d >= 0)
        add("hard_bb", col(after, "bb_max"), col(rest, "bb_max"), 1,
            lambda d: f"The morning after a hard day, your Body Battery peaks {more(d, ' points')} than after a rest day.", lambda d: d >= 0)

    beds = [(r, _bed_hour(r)) for r in slept]
    beds = [(r, b) for r, b in beds if b is not None]
    if len(beds) >= 2 * PATTERN_MIN:
        cut = median(b for _, b in beds)
        add("bed_sleep", col([r for r, b in beds if b <= cut], "sleep_seconds"), col([r for r, b in beds if b > cut], "sleep_seconds"), 1 / 60,
            lambda d: f"Asleep by {_clock(cut)}, you get {abs(d):.0f} minutes {'more' if d > 0 else 'less'} sleep than on later nights.", lambda d: d > 0)
    return sorted(out, key=lambda p: -p["strength"])
