"""Runna target paces, kept after Runna forgets them, and an easy-pace check.

Runna's planned events carry the paces ("3.5mi easy run at a conversational
pace (no faster than 10:05/mi)", "5 reps of: • 0.25mi at 7:55/mi"). Once a
workout is done, Runna deletes that event and adds a summary of what was run,
so the targets are parsed and stored (runna_targets in stride.db) every time
the calendar is fetched, while the workout is still planned.

easy_check() then pairs each stored easy or long run with the Strava run done
that day (closest distance within the same tolerance merge_schedule uses) and
compares average pace with the easy limit.
"""
from __future__ import annotations

import html
import json
import re
import sqlite3
import threading
from datetime import date, datetime, timedelta

M_PER_MI = 1609.344
GRACE_S = 5          # s/mi of GPS noise before a run counts as too fast
SUMMARY_WEEKS = (4, 8)
RUN_TYPES = {"Run", "TrailRun", "VirtualRun"}

_PACE = r"(\d{1,2}):([0-5]\d)(?:\s*[-–]\s*\d{1,2}:[0-5]\d)?\s*(?:min)?\s*/\s*(mi|km)\b"
PACE_RE = re.compile(_PACE, re.I)
LIMIT_RE = re.compile(r"no\s+faster\s+than\s+" + _PACE, re.I)
HARD_WORDS = ("interval", "tempo", "threshold", "fartlek", "hill", "speed", "track", "progress",
              "pyramid", "over and under")
EASY_WORDS = ("easy", "recovery", "shakeout", "conversational")

SCHEMA = """
CREATE TABLE IF NOT EXISTS runna_targets (
    date          TEXT NOT NULL,
    title         TEXT NOT NULL,
    kind          TEXT,
    miles         REAL,
    easy_limit_s  INTEGER,
    rep_paces     TEXT,
    all_easy      INTEGER NOT NULL DEFAULT 0,
    first_seen    TEXT,
    updated_at    TEXT,
    PRIMARY KEY (date, title)
);
"""
_lock = threading.Lock()


# ── Parsing ──────────────────────────────────────────────────────────────────
def _plain(description: str) -> str:
    text = re.sub(r"<br\s*/?>|</p>|</li>", "\n", description or "", flags=re.I)
    return html.unescape(re.sub(r"<[^>]+>", " ", text))


def _sec_per_mi(m: str, s: str, unit: str) -> int:
    sec = int(m) * 60 + int(s)
    return round(sec * M_PER_MI / 1000) if unit.lower() == "km" else sec


def parse_targets(title: str, description: str) -> dict:
    """{kind: easy|long|workout|other, easy_limit_s, rep_paces_s, all_easy} from a
    planned Runna event. Paces are seconds per mile; "no faster than" paces are
    easy limits, every other pace is a rep target."""
    text = _plain(description)
    first = text.strip().split("\n")[0] if text.strip() else ""
    label = first.split("•")[0].strip().lower() if "•" in first else ""

    limits = [_sec_per_mi(*m.groups()) for m in LIMIT_RE.finditer(text)]
    limit_spans = [m.span() for m in LIMIT_RE.finditer(text)]
    reps = [_sec_per_mi(*m.groups()) for m in PACE_RE.finditer(text)
            if not any(a <= m.start() < b for a, b in limit_spans)]

    # Runna's workout type (the first line's label) wins over the title. Easy
    # words beat "race" ("Pre-race Shakeout"), as in fuel.classify_runna_event
    words = label or re.sub(r"[^\w\s.]", " ", title or "").lower()
    if re.search(r"\blong\b", words):
        kind = "long"
    elif any(w in words for w in HARD_WORDS):
        kind = "workout"
    elif any(w in words for w in EASY_WORDS):
        kind = "easy"
    elif reps or re.search(r"\brace\b|time trial", words):
        kind = "workout"
    elif limits:
        kind = "easy"
    else:
        kind = "other"
    # Easy sections normally share one limit; if they differ, take the fastest,
    # so a run is never flagged against a stricter limit than Runna set
    limit = min(limits) if limits else None
    return {"kind": kind, "easy_limit_s": limit, "rep_paces_s": reps,
            "all_easy": bool(limit) and not reps}


# ── Storage ──────────────────────────────────────────────────────────────────
def _conn(db_path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path, check_same_thread=False, timeout=30)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.executescript(SCHEMA)
    return conn


def record(db_path: str, events: list[dict], today: date, until: date | None = None) -> int:
    """Store targets for every planned (not completed, not rest) event.
    Future rows up to `until` that the calendar no longer has were moved or
    dropped in Runna, so they go; past rows stay (Runna deletes finished
    workouts, which is the point of keeping them). Returns rows written."""
    now = datetime.now().isoformat(timespec="seconds")
    rows = []
    for ev in events:
        if ev.get("completed") or ev.get("day_type") == "rest" or not ev.get("date") or not ev.get("title"):
            continue
        t = parse_targets(ev["title"], ev.get("description") or "")
        rows.append((ev["date"], ev["title"], t["kind"], ev.get("miles") or 0.0, t["easy_limit_s"],
                     json.dumps(t["rep_paces_s"]), int(t["all_easy"]), now, now))
    with _lock:
        conn = _conn(db_path)
        try:
            with conn:
                conn.executemany(
                    "INSERT INTO runna_targets (date, title, kind, miles, easy_limit_s, rep_paces, all_easy, "
                    "first_seen, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) "
                    "ON CONFLICT(date, title) DO UPDATE SET kind=excluded.kind, miles=excluded.miles, "
                    "easy_limit_s=excluded.easy_limit_s, rep_paces=excluded.rep_paces, "
                    "all_easy=excluded.all_easy, updated_at=excluded.updated_at", rows)
                if until:
                    keep = {(r[0], r[1]) for r in rows}
                    future = conn.execute("SELECT date, title FROM runna_targets WHERE date > ? AND date <= ?",
                                          (today.isoformat(), until.isoformat())).fetchall()
                    gone = [f for f in future if tuple(f) not in keep]
                    conn.executemany("DELETE FROM runna_targets WHERE date = ? AND title = ?", gone)
        finally:
            conn.close()
    return len(rows)


def load(db_path: str) -> list[dict]:
    conn = _conn(db_path)
    try:
        cur = conn.execute("SELECT date, title, kind, miles, easy_limit_s, rep_paces, all_easy, first_seen "
                           "FROM runna_targets ORDER BY date")
        cols = [c[0] for c in cur.description]
        out = [dict(zip(cols, r)) for r in cur.fetchall()]
    finally:
        conn.close()
    for r in out:
        r["rep_paces"] = json.loads(r["rep_paces"] or "[]")
        r["all_easy"] = bool(r["all_easy"])
    return out


# ── Easy-pace check ──────────────────────────────────────────────────────────
def _pace_s(run: dict) -> float | None:
    if run.get("average_speed"):
        return M_PER_MI / run["average_speed"]
    d, t = run.get("distance") or 0, run.get("moving_time") or 0
    return t / (d / M_PER_MI) if d > 0 and t > 0 else None


def match_runs(targets: list[dict], runs: list[dict], tolerance: float = 0.25) -> list[tuple[dict, dict]]:
    """One-to-one (target, run) pairs on the same day, closest distance first;
    with a planned distance, the run must be within `tolerance` of it."""
    by_date: dict[str, list[dict]] = {}
    for r in runs:
        if r.get("type", "Run") in RUN_TYPES and r.get("start_date_local"):
            by_date.setdefault(r["start_date_local"][:10], []).append(r)
    pairs = []
    for ti, t in enumerate(targets):
        for r in by_date.get(t["date"], []):
            actual = (r.get("distance") or 0) / M_PER_MI
            if t.get("miles"):
                diff = abs(actual - t["miles"]) / t["miles"]
                if diff > tolerance:
                    continue
            else:
                diff = 1.0
            pairs.append((diff, ti, r))
    pairs.sort(key=lambda p: (p[0], p[1]))
    out, used_t, used_r = [], set(), set()
    for _, ti, r in pairs:
        if ti not in used_t and id(r) not in used_r:
            used_t.add(ti)
            used_r.add(id(r))
            out.append((targets[ti], r))
    return out


def _skip_reason(t: dict) -> str | None:
    if t["kind"] not in ("easy", "long"):
        return "Workout: pace targets vary"
    if t.get("rep_paces"):
        return "Has faster sections"
    if not t.get("easy_limit_s"):
        return "No easy limit given"
    return None


def easy_check(targets: list[dict], runs: list[dict], today: date | None = None,
               tolerance: float = 0.25, grace_s: int = GRACE_S, shown: int = 10) -> dict:
    today = today or date.today()
    targets = sorted(targets, key=lambda t: t["date"])
    past = [t for t in targets if t["date"] <= today.isoformat()]
    rows = []
    for t, r in match_runs(past, runs, tolerance):
        pace = _pace_s(r)
        reason = _skip_reason(t) or (None if pace else "No pace recorded")
        faster = round(t["easy_limit_s"] - pace) if not reason else None
        rows.append({
            "date": t["date"], "title": t["title"], "kind": t["kind"], "planned_miles": t.get("miles"),
            "strava_id": r.get("id"), "name": r.get("name") or "Run",
            "miles": round((r.get("distance") or 0) / M_PER_MI, 2),
            "pace_s": round(pace) if pace else None, "limit_s": t.get("easy_limit_s"),
            "faster_by_s": faster,
            "status": "skipped" if reason else "too_fast" if faster > grace_s else "ok",
            "reason": reason,
            "indoor": bool(r.get("trainer")) or r.get("type") == "VirtualRun",
        })
    rows.sort(key=lambda x: x["date"], reverse=True)

    summary = []
    for weeks in SUMMARY_WEEKS:
        lo = (today - timedelta(weeks=weeks)).isoformat()
        sel = [x for x in rows if x["status"] != "skipped" and x["date"] > lo]
        fast = [x for x in sel if x["status"] == "too_fast"]
        summary.append({
            "weeks": weeks, "runs": len(sel), "within": len(sel) - len(fast),
            "pct": round((len(sel) - len(fast)) / len(sel) * 100) if sel else None,
            "avg_faster_s": round(sum(x["faster_by_s"] for x in fast) / len(fast)) if fast else None,
        })

    # The limit that applies now: today's or the next planned one, else the latest seen
    with_limit = [t for t in targets if t.get("easy_limit_s")]
    ahead = [t for t in with_limit if t["date"] >= today.isoformat()]
    current = ahead[0] if ahead else (with_limit[-1] if with_limit else None)
    done_today = {x["date"] + x["title"] for x in rows}
    todays = [t for t in targets if t["date"] == today.isoformat()]
    return {
        "tracking_since": targets[0]["date"] if targets else None,
        "limit_s": current["easy_limit_s"] if current else None,
        "runs": rows[:shown],
        "summary": summary,
        "grace_s": grace_s,
        "today": [{"title": t["title"], "kind": t["kind"], "limit_s": t.get("easy_limit_s"),
                   "checked": not _skip_reason(t), "done": t["date"] + t["title"] in done_today}
                  for t in todays],
    }
