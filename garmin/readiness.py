"""Rules-based readiness score for the Today screen.

This is also the fallback when the AI brief can't be generated, so it always
returns a recommendation plus the plain-language reasons behind it.

Weights: HRV 35, sleep 25, resting HR 20, Body Battery 20. Missing inputs are
dropped and the remaining weights renormalised. Training load (acute 7d vs
chronic 28d) can cap the call at "reduce" but doesn't change the score.
"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field
from datetime import date, timedelta
from statistics import mean

WEIGHTS = {"hrv": 35, "sleep": 25, "rhr": 20, "body_battery": 20}
HRV_STATUS_SCORE = {"BALANCED": 85, "UNBALANCED": 55, "LOW": 35, "POOR": 20}


@dataclass
class Readiness:
    day: str
    score: int | None
    call: str  # go | reduce | rest | unknown
    components: dict[str, int] = field(default_factory=dict)
    reasons: list[str] = field(default_factory=list)
    load_ratio: float | None = None

    def as_dict(self) -> dict:
        return self.__dict__.copy()


def _clamp(x: float, lo: float = 0, hi: float = 100) -> int:
    return int(round(max(lo, min(hi, x))))


def score_hrv(row) -> tuple[int | None, str | None]:
    last, low, high = row["hrv_last_night"], row["hrv_baseline_low"], row["hrv_baseline_high"]
    if last and low and high and high > low:
        if last >= low:
            s = 75 + 25 * min(1.0, (last - low) / (high - low))
            return _clamp(s), None
        s = 75 * last / low
        return _clamp(s, 10), f"HRV {last} ms is below your baseline ({low}-{high})"
    status = (row["hrv_status"] or "").upper()
    if status in HRV_STATUS_SCORE:
        s = HRV_STATUS_SCORE[status]
        return s, (f"HRV status is {status.lower()}" if s < 70 else None)
    return None, None


def score_sleep(row) -> tuple[int | None, str | None]:
    if row["sleep_score"] is not None:
        s = int(row["sleep_score"])
    elif row["sleep_seconds"]:
        s = _clamp(row["sleep_seconds"] / (8 * 3600) * 100)
    else:
        return None, None
    hours = (row["sleep_seconds"] or 0) / 3600
    if s < 60:
        return s, f"Sleep was short or poor ({hours:.1f} h, score {s})"
    return s, None


def score_rhr(row, history: list[int]) -> tuple[int | None, str | None]:
    rhr = row["resting_hr"]
    if not rhr or len(history) < 5:
        return None, None
    base = mean(history)
    delta = rhr - base
    s = _clamp(100 - max(0, delta) * 10, 20)
    if delta >= 3:
        return s, f"Resting HR {rhr} is {delta:.0f} bpm above your 30-day average"
    return s, None


def score_body_battery(row) -> tuple[int | None, str | None]:
    bb = row["bb_max"]
    if bb is None:
        return None, None
    return int(bb), (f"Body Battery only reached {bb}" if bb < 50 else None)


def load_ratio(conn: sqlite3.Connection, day: date) -> float | None:
    def total(days: int) -> float:
        start = day - timedelta(days=days - 1)
        r = conn.execute(
            "SELECT COALESCE(SUM(training_load),0) FROM garmin_activities "
            "WHERE date BETWEEN ? AND ?", (str(start), str(day))).fetchone()
        return r[0] or 0.0
    # Ratio is meaningless until there's enough history for a chronic baseline.
    # Earliest activity ever (as training.load_series does): a quiet week at the
    # start of the 28 days is real history, and exactly when the ratio matters
    first = conn.execute("SELECT MIN(date) FROM garmin_activities").fetchone()[0]
    if not first or first > str(day - timedelta(days=21)):
        return None
    acute, chronic = total(7) / 7, total(28) / 28
    return round(acute / chronic, 2) if chronic > 0 else None


def compute(conn: sqlite3.Connection, day: date | None = None) -> Readiness:
    day = day or date.today()
    row = conn.execute("SELECT * FROM recovery_daily WHERE date=?",
                       (str(day),)).fetchone()
    if not row:
        return Readiness(str(day), None, "unknown",
                         reasons=["No Garmin data for today yet"])

    hist = [r[0] for r in conn.execute(
        "SELECT resting_hr FROM recovery_daily WHERE date BETWEEN ? AND ? "
        "AND resting_hr IS NOT NULL",
        (str(day - timedelta(days=30)), str(day - timedelta(days=1))))]

    parts = {
        "hrv": score_hrv(row),
        "sleep": score_sleep(row),
        "rhr": score_rhr(row, hist),
        "body_battery": score_body_battery(row),
    }
    comps = {k: v[0] for k, v in parts.items() if v[0] is not None}
    reasons = [v[1] for v in parts.values() if v[1]]
    if not comps:
        return Readiness(str(day), None, "unknown",
                         reasons=["Garmin returned no recovery metrics for today"])

    wsum = sum(WEIGHTS[k] for k in comps)
    score = _clamp(sum(comps[k] * WEIGHTS[k] for k in comps) / wsum)
    call = "go" if score >= 70 else "reduce" if score >= 50 else "rest"

    ratio = load_ratio(conn, day)
    if ratio is not None and ratio > 1.3:
        reasons.append(f"Training load is ramping fast (7d/28d ratio {ratio})")
        if call == "go":
            call = "reduce"
    if call == "go" and not reasons:
        reasons.append("Recovery markers are in your normal range")

    return Readiness(str(day), score, call, comps, reasons, ratio)
