"""Today in a few sentences, for Siri and iOS Shortcuts (/api/today.txt|json).

payload() takes whatever pieces app.py managed to load (any may be None) and
to_text() turns it into short lines that read well aloud: "45 min", "7 hr
12 min" and "calories" rather than "45m" or "kcal", which Siri mangles.
"""
from __future__ import annotations

import re
from datetime import date, datetime

CALL_LABEL = {"go": "Go", "reduce": "Go easy", "rest": "Rest"}
LABELS = {"run": "Run", "ride": "Ride", "burn": "Burn", "strength": "Strength", "other": "Other"}


def clean_title(t: str | None) -> str:
    """Drop Runna's leading emoji and its repeated "• 3.5mi" suffix."""
    s = re.sub(r"^[^\w(]+", "", str(t or "")).strip()
    m = re.match(r"^(.*?)\s*[•·]\s*([\d.]+\s*mi)$", s, re.I)
    if m:
        s = m[1] if m[2].replace(" ", "").lower() in m[1].replace(" ", "").lower() else f"{m[1]}, {m[2]}"
    return s.replace(" • ", ", ").replace(" · ", ", ")


def spoken_duration(seconds: float | None) -> str | None:
    if not seconds:
        return None
    m = int(round(seconds / 60))
    return f"{m // 60} hr {m % 60} min" if m >= 60 else f"{m} min"


def _session(s: dict) -> dict:
    actual = s.get("actual") or {}
    return {"title": clean_title(s.get("title")), "sport": s.get("sport"),
            "minutes": s.get("minutes"), "status": s.get("status"),
            "done": s.get("status") in ("done", "swapped"),
            "optional": bool(s.get("optional")), "key": bool(s.get("key")),
            "swapped_for": LABELS.get(actual.get("sport")) if s.get("status") == "swapped" else None}


def payload(today: date, readiness: dict | None = None, recovery: dict | None = None,
            days: list[dict] | None = None, fuel: dict | None = None, now: datetime | None = None) -> dict:
    """readiness: Readiness.as_dict(); recovery: today's recovery_daily row;
    days: week_status days starting today (today, tomorrow, ...); fuel: today's
    macros from build_plan_days."""
    out = {"date": str(today), "date_label": f"{today:%A}, {today:%B} {today.day}",
           "readiness": None, "sleep": None, "today": None, "tomorrow": None, "fuel": None,
           "generated_at": (now or datetime.now()).isoformat(timespec="seconds")}
    if readiness:
        call = readiness.get("call")
        out["readiness"] = {"score": readiness.get("score"), "call": call,
                            "label": CALL_LABEL.get(call)}
    if recovery and (recovery.get("sleep_seconds") or recovery.get("sleep_score") is not None):
        out["sleep"] = {"seconds": recovery.get("sleep_seconds"), "score": recovery.get("sleep_score"),
                        "text": spoken_duration(recovery.get("sleep_seconds"))}
    by_date = {d.get("date"): d for d in days or []}
    t = by_date.get(str(today))
    if t is not None:
        sessions = [_session(s) for s in t.get("sessions") or []]
        out["today"] = {"rest_day": not sessions, "sessions": sessions,
                        "extras": [{"label": x.get("label"), "minutes": x.get("minutes"), "time": x.get("time")}
                                   for x in t.get("extras") or []]}
    nxt = next((d for d in days or [] if d.get("date", "") > str(today)), None)
    if nxt is not None:
        planned = [s for s in nxt.get("sessions") or [] if not s.get("optional")]
        pick = next((s for s in planned if s.get("key")), planned[0] if planned else None)
        if pick:
            out["tomorrow"] = _session(pick)
    if fuel and fuel.get("calories"):
        out["fuel"] = {k: fuel.get(k) for k in ("calories", "carbs_g", "protein_g", "day_type")}
    return out


def _spoken(text: str) -> str:
    """Runna titles say "3.5mi"; Siri reads that as letters."""
    text = re.sub(r"(\d)\s?mi\b", r"\1 miles", text)
    return re.sub(r"(\d)\s?km\b", r"\1 kilometres", text)


def to_text(p: dict) -> str:
    lines = [f"{p['date_label']}."]
    r = p.get("readiness")
    if r and r.get("score") is not None:
        lines.append(f"Readiness {r['score']}, {(r.get('label') or r.get('call') or '').lower()}.")
    elif r is not None:
        lines.append("Readiness: no Garmin data yet.")
    sl = p.get("sleep")
    if sl:
        bits = [b for b in (sl.get("text"), f"score {sl['score']}" if sl.get("score") is not None else None) if b]
        lines.append(f"Sleep {', '.join(bits)}.")
    t = p.get("today")
    if t is not None:
        if t["rest_day"] and not t["extras"]:
            lines.append("Today: rest day.")
        else:
            parts = []
            for s in t["sessions"]:
                bits = [s["title"]] + ([f"{s['minutes']} min"] if s.get("minutes") else [])
                if s["status"] == "swapped":
                    bits.append(f"swapped for {(s.get('swapped_for') or 'another session').lower()}")
                elif s["done"]:
                    bits.append("done")
                elif s["optional"]:
                    bits.append("optional")
                parts.append(", ".join(bits) + ".")
            if parts:
                lines.append("Today: " + " ".join(parts))
            elif t["rest_day"]:
                lines.append("Today: rest day.")
            if t["extras"]:
                lines.append("Also done: " + "; ".join(
                    f"{x['label']}" + (f", {x['minutes']} min" if x.get("minutes") else "") for x in t["extras"]) + ".")
    tm = p.get("tomorrow")
    if tm:
        lines.append(f"Tomorrow: {tm['title']}" + (f", {tm['minutes']} min" if tm.get("minutes") else "") + ".")
    f = p.get("fuel")
    if f:
        bits = [f"{round(f['calories']):,} calories"]
        if f.get("carbs_g") is not None:
            bits.append(f"{round(f['carbs_g'])} g carbs")
        if f.get("protein_g") is not None:
            bits.append(f"{round(f['protein_g'])} g protein")
        lines.append("Fuel: " + ", ".join(bits) + ".")
    if len(lines) == 1:
        lines.append("Nothing to report yet.")
    return _spoken("\n".join(lines)) + "\n"
