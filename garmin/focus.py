"""Burn focus → auto-fill for the rolling 7-day window.

Burn Boot Camp publishes each class's focus about 7 days out. David tags each
Burn day with its focus (plan["burn_focus"] = {date: key}); this module then
rebuilds the other sessions in the window around it:

  * After a Lower or HIIT Burn (or a Burn whose focus isn't known yet) the next
    day has no hard session: a structured Zwift ride moves to a ride day that
    follows an Upper/Core Burn in the same week, or drops to Zone 2.
  * Low readiness today downgrades one hard ride today or tomorrow.
  * Peloton strength covers what Burn misses: no Upper/Full Burn in the window
    adds a 20-min upper-body class; two or more Lower Burns turn any planned
    Peloton strength into upper body.
  * Runna runs are never moved (they're flagged by plan.week_status instead).

Results are written as date overrides whose sessions all carry "auto": true,
plus a "why" on each changed session. A manual day override (any session
without "auto") always wins and is never touched. The fill is a pure
recompute from the template + manual overrides + focus tags, so running it
again is idempotent and stale auto changes disappear on their own.
"""
from __future__ import annotations

import copy
from datetime import date, timedelta

WINDOW = 7

DEFAULT_FOCUS_TYPES = [
    {"key": "lower", "label": "Lower body", "kind": "legs"},
    {"key": "upper", "label": "Upper body", "kind": "upper"},
    {"key": "full", "label": "Full body", "kind": "full"},
    {"key": "hiit", "label": "HIIT / Cardio", "kind": "cardio"},
    {"key": "core", "label": "Core", "kind": "core"},
    {"key": "back_glutes", "label": "Back + Glutes", "kind": "posterior"},
]
KINDS = {"legs", "upper", "full", "cardio", "core", "posterior"}
LEGGY = {"legs", "cardio", "posterior", "unknown"}     # next day: nothing hard
FRESH = {"upper", "core"}                 # next day: best spot for intensity
HARD_WORDS = ("structured", "interval", "threshold", "vo2", "race", "ftp", "tempo")
Z2_TITLE = "Zwift endurance ride, Zone 2"
COMPARE_KEYS = ("sport", "title", "minutes", "key", "optional", "target")


# ---------- plan helpers ----------
def focus_types(plan: dict) -> list[dict]:
    types = plan.get("focus_types")
    if isinstance(types, list) and types:
        return [t for t in types if t.get("key") and t.get("kind") in KINDS]
    return copy.deepcopy(DEFAULT_FOCUS_TYPES)


def focus_info(plan: dict, d: date) -> dict | None:
    """{key, label, kind} for a date's Burn focus, or None when not tagged."""
    key = (plan.get("burn_focus") or {}).get(str(d))
    return next((t for t in focus_types(plan) if t["key"] == key), None)


def template_for(plan: dict, d: date) -> list[dict]:
    from .plan import DAYS
    if plan.get("start", "") <= str(d) <= plan.get("end", "9999"):
        return copy.deepcopy(plan.get("week", {}).get(DAYS[d.weekday()], []))
    return []


def is_auto_day(plan: dict, d: date) -> bool:
    ov = (plan.get("overrides") or {}).get(str(d))
    return bool(ov) and all(s.get("auto") for s in ov)


def is_manual_day(plan: dict, d: date) -> bool:
    return str(d) in (plan.get("overrides") or {}) and not is_auto_day(plan, d)


def _clean(s: dict) -> dict:
    return {k: v for k, v in s.items() if k not in ("auto", "why")}


def _base(plan: dict, d: date) -> list[dict]:
    """What the day would be without auto-fill: manual override, else template."""
    if is_manual_day(plan, d):
        return [_clean(s) for s in plan["overrides"][str(d)]]
    return template_for(plan, d)


def burn_kind(plan: dict, sessions: list[dict], d: date) -> str | None:
    """Focus kind for a day with Burn on it ('unknown' if not tagged), else None."""
    if not any(s.get("sport") == "burn" for s in sessions):
        return None
    info = focus_info(plan, d)
    return info["kind"] if info else "unknown"


def is_hard(s: dict) -> bool:
    title = (s.get("title") or "").lower()
    return s.get("sport") == "ride" and any(w in title for w in HARD_WORDS)


def _label(plan: dict, d: date) -> str:
    info = focus_info(plan, d)
    return f"{info['label']} Burn" if info else "Burn (focus not posted yet)"


# ---------- the fill ----------
def compute(plan: dict, today: date, readiness_call: str | None = None) -> dict[str, list[dict]]:
    """{date_str: sessions} for every non-manual day in the window that differs
    from its template. Sessions are marked auto; changed ones carry a why."""
    days = [today + timedelta(days=i) for i in range(WINDOW)]
    work = {d: _base(plan, d) for d in days}
    editable = {d for d in days if not is_manual_day(plan, d)}
    yesterday = today - timedelta(days=1)
    from .plan import sessions_for
    prev_sessions = {yesterday: sessions_for(plan, yesterday)}

    def kind(d: date) -> str | None:
        return burn_kind(plan, work[d] if d in work else prev_sessions.get(d, []), d)

    def leggy_before(d: date) -> bool:
        return kind(d - timedelta(days=1)) in LEGGY

    def downgrade(d: date, i: int, why: str) -> None:
        s = work[d][i]
        work[d][i] = {**s, "title": Z2_TITLE, "why": why}

    # 0. A move recorded on an earlier day this week stays put once that day
    #    leaves the window (otherwise the target would revert to its template
    #    and the week's key ride would vanish).
    ov = plan.get("overrides") or {}
    for back in range(1, WINDOW):
        p = today - timedelta(days=back)
        if p.isocalendar()[:2] != today.isocalendar()[:2]:
            break
        for s in ov.get(str(p), []):
            t = date.fromisoformat(s["moved_to"]) if s.get("auto") and s.get("moved_to") else None
            if t not in editable:
                continue
            hard = next((x for x in template_for(plan, p) if is_hard(x)), None)
            j = next((k for k, x in enumerate(work[t]) if x["sport"] == "ride" and not is_hard(x)), None)
            if hard and j is not None:
                work[t][j] = {**hard, "why": f"Moved here from {p:%a}: fresh legs after "
                                             f"{_label(plan, t - timedelta(days=1))}"}

    # 1. Intensity never lands the day after a leg-heavy Burn.
    for d in days:
        if d not in editable:
            continue
        for i, s in enumerate(work[d]):
            if not (is_hard(s) and not s.get("why") and leggy_before(d)):
                continue
            why_here = f"Yesterday's {_label(plan, d - timedelta(days=1))} is heavy on the legs"
            target = _swap_target(d, work, editable, kind, leggy_before)
            if target:
                j = next(k for k, x in enumerate(work[target]) if x["sport"] == "ride")
                moved, easy = work[d][i], work[target][j]
                work[target][j] = {**moved, "why": f"Moved here from {d:%a}: fresh legs after "
                                   f"{_label(plan, target - timedelta(days=1))}"}
                work[d][i] = {**easy, "why": f"{why_here}; intensity moved to {target:%a}",
                              "moved_to": str(target)}
            else:
                downgrade(d, i, f"{why_here}, so this ride stays easy")

    # 2. Low readiness: soften the next hard ride (today or tomorrow).
    if readiness_call in ("reduce", "rest"):
        for d in days[:2]:
            i = next((k for k, s in enumerate(work[d]) if is_hard(s)), None)
            if d in editable and i is not None:
                downgrade(d, i, "Recovery is low today (HRV / Body Battery), so intensity is off")
                break

    # 3. Peloton strength covers what Burn misses.
    kinds = [kind(d) for d in days if kind(d)]
    known = [k for k in kinds if k != "unknown"]
    leg_days = sum(k in ("legs", "posterior") for k in known)
    if leg_days >= 2:
        for d in days:
            if d not in editable:
                continue
            for i, s in enumerate(work[d]):
                if s["sport"] == "strength" and s.get("target") != "upper":
                    work[d][i] = {**s, "title": "Peloton upper body strength", "target": "upper",
                                  "why": f"{leg_days} lower-body Burns this week already, so no extra leg work"}
    has_upper = any(k in ("upper", "full", "posterior") for k in known)
    has_strength = any(s["sport"] == "strength" for d in days for s in work[d])
    if len(known) >= 2 and not has_upper and not has_strength:
        slot = _strength_slot(days, work, editable, kind)
        if slot:
            work[slot].append({"sport": "strength", "title": "Peloton upper body strength",
                               "minutes": 20, "target": "upper",
                               "why": "No Upper or Full-body Burn in the next 7 days"})

    out = {}
    for d in sorted(editable):
        if _same(work[d], template_for(plan, d)) and not is_manual_day(plan, d):
            continue
        out[str(d)] = [{**s, "auto": True} for s in work[d]]
    return out


def _swap_target(d, work, editable, kind, leggy_before):
    """A ride day in the same week as d whose ride is easy and which follows a
    non-leggy day. Prefer one right after an Upper/Core Burn."""
    cands = [c for c in work if c != d and c in editable and c.isocalendar()[:2] == d.isocalendar()[:2]
             and any(s["sport"] == "ride" and not is_hard(s) and not s.get("why") for s in work[c])
             and not leggy_before(c)]
    cands.sort(key=lambda c: (kind(c - timedelta(days=1)) not in FRESH, abs((c - d).days)))
    return cands[0] if cands else None


def _strength_slot(days, work, editable, kind):
    """First day after today without Burn or a hard session, preferring easy days."""
    cands = [d for d in days[1:] if d in editable and not kind(d)
             and not any(is_hard(s) for s in work[d])]
    cands.sort(key=lambda d: (len(work[d]), d))
    return cands[0] if cands else None


def _same(a: list[dict], b: list[dict]) -> bool:
    def key(x):
        return [tuple(s.get(k) for k in COMPARE_KEYS) for s in x]
    return key(a) == key(b)


def apply(today: date | None = None, readiness_call: str | None = None) -> dict:
    """Recompute and save auto overrides for the window. Writes only on change."""
    from .plan import PLAN_LOCK
    with PLAN_LOCK:
        return _apply(today, readiness_call)


def _apply(today: date | None, readiness_call: str | None) -> dict:
    from .plan import load_plan, save_plan
    today = today or date.today()
    pl = load_plan()
    ov = dict(pl.get("overrides") or {})
    window = {str(today + timedelta(days=i)) for i in range(WINDOW)}
    fresh = compute(pl, today, readiness_call)
    new = {k: v for k, v in ov.items() if not (k in window and is_auto_day(pl, date.fromisoformat(k)))}
    new.update(fresh)
    cutoff = str(today - timedelta(days=30))
    new = dict(sorted((k, v) for k, v in new.items() if k >= cutoff))
    bf = {k: v for k, v in (pl.get("burn_focus") or {}).items() if k >= cutoff}
    if new != ov or bf != (pl.get("burn_focus") or {}):
        pl["overrides"], pl["burn_focus"] = new, bf
        try:
            save_plan(pl)
        except ValueError:   # plan file unreadable: show the result, don't overwrite it
            import logging
            logging.getLogger("stride").warning("auto-fill not saved", exc_info=True)
    return pl


def set_focus(d: date, key: str | None, today: date | None = None,
              readiness_call: str | None = None) -> dict:
    """Tag (or clear, with None) one date's Burn focus, then refill the window."""
    from .plan import PLAN_LOCK
    with PLAN_LOCK:
        return _set_focus(d, key, today, readiness_call)


def _set_focus(d: date, key: str | None, today: date | None, readiness_call: str | None) -> dict:
    from .plan import load_plan, save_plan
    pl = load_plan()
    bf = dict(pl.get("burn_focus") or {})
    if key is None:
        bf.pop(str(d), None)
    else:
        if key not in {t["key"] for t in focus_types(pl)}:
            raise ValueError(f"unknown focus: {key}")
        bf[str(d)] = key
    pl["burn_focus"] = dict(sorted(bf.items()))
    save_plan(pl)
    return apply(today, readiness_call)


# ---------- dropped key sessions ----------
def _week_days(d: date) -> list[date]:
    mon = d - timedelta(days=d.weekday())
    return [mon + timedelta(days=i) for i in range(7)]


def _matches(a: dict, b: dict) -> bool:
    """b stands in for key session a: same sport, same intensity, about as long."""
    return (a.get("sport") == b.get("sport") and is_hard(a) == is_hard(b)
            and (b.get("title") == a.get("title") or (b.get("minutes") or 0) >= 0.8 * (a.get("minutes") or 0)))


def dropped(plan: dict, today: date, extra: dict | None = None) -> list[dict]:
    """Key template sessions that a manual day edit removed and that aren't
    anywhere else in that Monday-Sunday week, for weeks overlapping the next 7
    days. Each comes with up to 3 suggested days (best first)."""
    from .plan import sessions_for
    extra = extra or {}
    skipped = plan.get("dismissed") or {}
    out, seen_weeks = [], []
    for i in range(WINDOW):
        week = _week_days(today + timedelta(days=i))
        if week[0] in seen_weeks:
            continue
        seen_weeks.append(week[0])
        have = [s for d in week for s in sessions_for(plan, d) + extra.get(str(d), [])]
        for d in week:
            if not is_manual_day(plan, d):
                continue
            for s in template_for(plan, d):
                if not s.get("key") or s["sport"] == "burn" or any(_matches(s, h) for h in have):
                    continue
                if s["title"] in skipped.get(str(week[0]), []):
                    continue
                slots = suggest_slots(plan, s, [x for x in week if x >= today], extra)
                if slots:
                    out.append({"week": str(week[0]), "from": str(d), "session": _clean(s), "slots": slots})
    return out


def suggest_slots(plan: dict, s: dict, days: list[date], extra: dict) -> list[dict]:
    from .plan import sessions_for
    def kind(d):
        return burn_kind(plan, sessions_for(plan, d), d)
    scored = []
    for d in days:
        here = sessions_for(plan, d) + extra.get(str(d), [])
        if any(x.get("key") and not x.get("optional") for x in here):
            continue                       # one key session a day
        if any(is_hard(x) for x in here):
            continue
        prev = kind(d - timedelta(days=1))
        if is_hard(s) and prev in LEGGY:
            continue                       # same rule as auto-fill
        score, notes = 0, []
        if is_hard(s) and prev in FRESH:
            score -= 2
            notes.append(f"after {_label(plan, d - timedelta(days=1))}")
        elif prev:
            notes.append(f"after {_label(plan, d - timedelta(days=1))}")
        if kind(d):
            score += 2
            notes.append("same day as Burn")
        if not [x for x in here if not x.get("optional")]:
            score -= 1
            notes.append("open day" if not here else "only an optional session")
        scored.append((score, d, ", ".join(notes)))
    scored.sort(key=lambda t: (t[0], t[1]))
    return [{"date": str(d), "dow": d.strftime("%a"), "note": note} for _, d, note in scored[:3]]


def add_session(d: date, s: dict, today: date | None = None) -> None:
    """Add a session to one date as a manual edit (keeps what's already there)."""
    from .plan import load_plan, sessions_for, set_day
    pl = load_plan()
    keep = [_clean(x) for x in sessions_for(pl, d)]
    set_day(d, keep + [_clean(s)], today=today)


def dismiss(week: str, title: str) -> None:
    from .plan import load_plan, save_plan
    pl = load_plan()
    ds = dict(pl.get("dismissed") or {})
    ds[week] = sorted(set(ds.get(week, [])) | {title})
    cutoff = str(date.today() - timedelta(days=30))
    pl["dismissed"] = {k: v for k, v in ds.items() if k >= cutoff}
    save_plan(pl)
