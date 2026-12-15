"""Flask Blueprint for Garmin recovery data, readiness, and the daily brief.

Register in app.py:
    from garmin.routes import garmin_bp, start_background_sync
    app.register_blueprint(garmin_bp)
    start_background_sync()

Endpoints:
    GET  /api/recovery/today     readiness + today's recovery row
    GET  /api/recovery/history   ?days=30  daily recovery rows for charts
    GET  /api/brief/today        ?planned=...&force=1  AI brief (cached daily)
    POST /api/garmin/sync        ?days=N  manual sync
    GET  /api/garmin/status      last sync result
    GET  /api/training/load      ?days=84  acute vs chronic load
    GET  /api/training/volume    ?weeks=12 minutes per sport per week
    GET  /api/plan/week          winter plan vs done, this week
    GET  /api/plan               the winter plan template
    POST /api/plan               save an edited template (JSON body)
    POST /api/plan/day           {date, sessions} override one date; sessions null resets it
    POST /api/plan/focus         {date, focus} tag a Burn day's focus (null clears), refills the week
    GET  /api/plan/dropped       key sessions a day edit pushed out of the week, with suggested days
    POST /api/plan/dropped       {action: "add", date, session} | {action: "skip", week, title}
    POST /api/plan/refresh       re-pull Runna, rebuild auto-fill
    GET  /api/brief/week         ?force=1  weekly AI digest (cached daily)
    GET  /api/profile            HR zones + Fitness Age
"""
from __future__ import annotations

import threading
import time
from datetime import date, datetime, timedelta

from flask import Blueprint, jsonify, request

from . import brief, focus, plan, readiness, training
from .client import GarminAuthError, GarminClient
from .env import read_env
from .sync import connect, sync

garmin_bp = Blueprint("garmin", __name__)

SYNC_INTERVAL = 30 * 60
_lock = threading.Lock()
_status: dict = {"last_sync": None, "result": None, "error": None}


def _conn():
    return connect()


def run_sync(days: int = 3) -> dict:
    global _sleep_backfilled
    if not read_env("GARMIN_PERSONAL_API_KEY"):
        _status.update(error="GARMIN_PERSONAL_API_KEY not set in .env")
        return _status
    if not _lock.acquire(blocking=False):
        return _status  # a sync is already running
    try:
        end = date.today()
        conn = _conn()
        result = sync(GarminClient(), conn, end - timedelta(days=days - 1), end)
        conn.close()
        _status.update(last_sync=datetime.now().isoformat(timespec="seconds"),
                       result=result, error=None)
        if days >= SLEEP_BACKFILL_DAYS and isinstance(result.get("sleep"), int):
            _sleep_backfilled = True   # sleep service answered: don't reach back again
    except GarminAuthError as exc:
        _status.update(error=str(exc))
    except Exception as exc:
        _status.update(error=f"{type(exc).__name__}: {exc}")
    finally:
        _lock.release()
    return _status


# Sleep start/end times and sleep need were stored later than the rest of
# recovery_daily; the bedtime target needs a few weeks of them, so the first
# background sync after an upgrade reaches back this far once.
SLEEP_BACKFILL_DAYS = 42
_sleep_backfilled = False


def _sleep_times_missing(conn) -> bool:
    """Recent nights with sleep but no stored sleep times (synced before they were kept)."""
    n = conn.execute(
        "SELECT COUNT(*) FROM recovery_daily WHERE date >= ? AND sleep_seconds IS NOT NULL "
        "AND sleep_end_local IS NULL",
        (str(date.today() - timedelta(days=SLEEP_BACKFILL_DAYS - 1)),)).fetchone()[0]
    return n >= 5


def _sync_days() -> int:
    """Days to sync: 120 on first start, else back to the newest stored day
    (plus a little overlap), so gaps from the Mac being off get filled."""
    conn = _conn()
    newest = conn.execute("SELECT MAX(date) FROM recovery_daily").fetchone()[0]
    backfill = not _sleep_backfilled and newest and _sleep_times_missing(conn)
    conn.close()
    if not newest:
        return 120
    days = max(3, min(120, (date.today() - date.fromisoformat(newest)).days + 3))
    return max(days, SLEEP_BACKFILL_DAYS) if backfill else days


def start_background_sync() -> None:
    """Backfill 120 days on first start, then sync every 30 min from the newest
    stored day (normally the last 3 days)."""
    def loop():
        while True:
            run_sync(_sync_days())
            time.sleep(SYNC_INTERVAL)
    threading.Thread(target=loop, name="garmin-sync", daemon=True).start()


@garmin_bp.route("/api/recovery/today")
def recovery_today():
    conn = _conn()
    r = readiness.compute(conn)
    row = conn.execute("SELECT * FROM recovery_daily WHERE date=?",
                       (str(date.today()),)).fetchone()
    conn.close()
    return jsonify({"readiness": r.as_dict(), "today": dict(row) if row else None,
                    "sync": _status})


@garmin_bp.route("/api/recovery/history")
def recovery_history():
    days = min(int(request.args.get("days", 30)), 365)
    conn = _conn()
    rows = conn.execute(
        "SELECT * FROM recovery_daily WHERE date >= ? ORDER BY date",
        (str(date.today() - timedelta(days=days - 1)),)).fetchall()
    conn.close()
    return jsonify([dict(r) for r in rows])


@garmin_bp.route("/api/brief/today")
def brief_today():
    conn = _conn()
    try:
        refresh_autofill(conn)
    except Exception:  # noqa: BLE001 - the brief still works on the old plan
        pass
    out = brief.get_brief(conn, planned=request.args.get("planned"),
                          force=request.args.get("force") == "1")
    conn.close()
    return jsonify(out)


@garmin_bp.route("/api/garmin/sync", methods=["POST"])
def garmin_sync():
    days = min(int(request.args.get("days", 3)), 365)
    return jsonify(run_sync(days))


@garmin_bp.route("/api/garmin/status")
def garmin_status():
    return jsonify(_status)


@garmin_bp.route("/api/training/load")
def training_load():
    days = max(14, min(int(request.args.get("days", 84)), 365))
    conn = _conn()
    out = training.load_series(conn, days)
    conn.close()
    return jsonify(out)


@garmin_bp.route("/api/training/volume")
def training_volume():
    weeks = max(1, min(int(request.args.get("weeks", 12)), 52))
    conn = _conn()
    out = training.weekly_volume(conn, weeks)
    conn.close()
    return jsonify(out)


# app.py sets this to a function(monday: date) -> {date_str: [session]} that
# supplies Runna's planned runs, so the plan shows them in place of template runs.
EXTRA_PLANNED = None
# app.py sets this to a function that drops cached Runna events.
ON_REFRESH = None


def _peloton_suggestion(day: date, next_day_sessions: list, target: str | None = None) -> dict | None:
    """A specific Peloton class for a strength session: upper body if the
    auto-fill asked for it or a key run/ride is next (protect the legs),
    otherwise Strength for Runners."""
    try:
        from peloton import _pick
    except ImportError:
        return None
    key_next = any(s.get("key") and s.get("sport") in ("run", "ride") for s in next_day_sessions)
    # "pull" classes are the upper-body ones; the "push" Density classes are
    # full body (squats, deadlifts), so they can't stand in for upper body
    if target == "upper":
        cat, reason = "pull", "Upper body: Burn isn't covering it this week"
    elif key_next:
        cat, reason = "pull", "Upper body: a key session is tomorrow, so the legs stay fresh"
    else:
        cat, reason = "runners", "Strength for Runners: room to work the legs today"
    return _pick(cat, reason, seed=day.toordinal())


def _extra(start: date) -> dict:
    if not EXTRA_PLANNED:
        return {}
    try:
        return EXTRA_PLANNED(start) or {}
    except Exception:  # noqa: BLE001 - Runna is optional
        return {}


def _readiness_call(conn) -> str | None:
    try:
        return readiness.compute(conn).call
    except Exception:  # noqa: BLE001 - no Garmin data yet
        return None


def refresh_autofill(conn=None) -> None:
    """Re-run the Burn-focus auto-fill for the next 7 days (cheap, idempotent)."""
    own = conn is None
    conn = conn or _conn()
    try:
        focus.apply(readiness_call=_readiness_call(conn))
    finally:
        if own:
            conn.close()


@garmin_bp.route("/api/plan/week")
def plan_week():
    """This Monday-Sunday week's adherence; ?rolling=1 swaps the days for
    today + the next 6 (Burn posts its classes 7 days out)."""
    conn = _conn()
    today = date.today()
    refresh_autofill(conn)
    out = plan.week_status(conn, extra=_extra(today - timedelta(days=today.weekday())))
    if request.args.get("rolling") == "1":
        out["days"] = plan.week_status(conn, extra=_extra(today), start=today)["days"]
        out["rolling"] = True
    conn.close()
    days = out["days"]
    for i, d in enumerate(days):
        nxt = days[i + 1]["sessions"] if i + 1 < len(days) else []
        for s in d["sessions"]:
            if s["sport"] == "strength" and s["status"] in ("today", "upcoming"):
                s["peloton"] = _peloton_suggestion(date.fromisoformat(d["date"]), nxt, s.get("target"))
    return jsonify(out)


@garmin_bp.route("/api/plan", methods=["GET", "POST"])
def plan_template():
    if request.method == "POST":
        body = request.get_json(silent=True)
        if not isinstance(body, dict) or not isinstance(body.get("week"), dict):
            return jsonify({"error": "expected a plan object with a 'week' map"}), 400
        # A whole week, so a half-loaded editor can't save {} and wipe the template
        if set(body["week"]) != set(plan.DAYS):
            return jsonify({"error": "the week must list all seven days"}), 400
        for dow, sessions in body["week"].items():
            if not isinstance(sessions, list):
                return jsonify({"error": f"bad day: {dow}"}), 400
            for x in sessions:
                if not isinstance(x, dict) or x.get("sport") not in training.CATEGORIES or not x.get("title"):
                    return jsonify({"error": f"bad session on {dow}"}), 400
        types = body.get("focus_types")
        if types is not None:
            if not isinstance(types, list) or any(
                    not isinstance(t, dict) or not t.get("key") or not str(t.get("label", "")).strip()
                    or t.get("kind") not in focus.KINDS for t in types):
                return jsonify({"error": "every Burn focus needs a name"}), 400
            body["focus_types"] = [{"key": str(t["key"]), "label": str(t["label"]).strip()[:30],
                                    "kind": t["kind"]} for t in types]
        body = {k: v for k, v in body.items() if k in ("week", "goal", "focus_types", "name", "context")}
        plan.save_plan({**plan.load_plan(), **body})
        refresh_autofill()
    pl = plan.load_plan()
    return jsonify({**pl, "focus_types": focus.focus_types(pl)})


def _bad_sessions(sessions) -> bool:
    return not isinstance(sessions, list) or any(
        not isinstance(x, dict) or x.get("sport") not in training.CATEGORIES or not x.get("title")
        for x in sessions)


@garmin_bp.errorhandler(plan.PlanFileError)
def _plan_file_error(exc):
    return jsonify({"error": str(exc)}), 409


@garmin_bp.route("/api/plan/day", methods=["POST"])
def plan_day_override():
    body = request.get_json(silent=True) or {}
    try:
        d = date.fromisoformat(str(body.get("date")))
    except ValueError:
        return jsonify({"error": "expected a date (YYYY-MM-DD)"}), 400
    sessions = body.get("sessions")
    if sessions is not None:
        if _bad_sessions(sessions):
            return jsonify({"error": "every session needs a sport and a title"}), 400
        sessions = [{k: v for k, v in x.items() if k in ("sport", "title", "minutes", "key", "optional")}
                    for x in sessions]
    plan.set_day(d, sessions)
    refresh_autofill()
    return jsonify({"date": str(d), "sessions": plan.sessions_for(plan.load_plan(), d),
                    "changed": sessions is not None})


@garmin_bp.route("/api/plan/focus", methods=["POST"])
def plan_focus():
    body = request.get_json(silent=True) or {}
    try:
        d = date.fromisoformat(str(body.get("date")))
    except ValueError:
        return jsonify({"error": "expected a date (YYYY-MM-DD)"}), 400
    key = body.get("focus")
    conn = _conn()
    try:
        focus.set_focus(d, key if key else None, readiness_call=_readiness_call(conn))
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    finally:
        conn.close()
    info = focus.focus_info(plan.load_plan(), d)
    return jsonify({"date": str(d), "focus": info["key"] if info else None,
                    "focus_label": info["label"] if info else None})


def _extra_window(today: date) -> dict:
    """Runna runs for both Monday-Sunday weeks the 7-day window touches."""
    out = dict(_extra(today - timedelta(days=today.weekday())))
    out.update(_extra(today + timedelta(days=7 - today.weekday())))
    return out


@garmin_bp.route("/api/plan/dropped", methods=["GET", "POST"])
def plan_dropped():
    today = date.today()
    if request.method == "POST":
        body = request.get_json(silent=True) or {}
        if body.get("action") == "add":
            try:
                d = date.fromisoformat(str(body.get("date")))
            except ValueError:
                return jsonify({"error": "expected a date (YYYY-MM-DD)"}), 400
            s = body.get("session")
            if _bad_sessions([s]):
                return jsonify({"error": "expected a session with a sport and a title"}), 400
            focus.add_session(d, {k: v for k, v in s.items() if k in ("sport", "title", "minutes", "key", "optional")})
        elif body.get("action") == "skip" and body.get("week") and body.get("title"):
            focus.dismiss(str(body["week"]), str(body["title"]))
        else:
            return jsonify({"error": "expected action add or skip"}), 400
        refresh_autofill()
    return jsonify({"dropped": focus.dropped(plan.load_plan(), today, _extra_window(today))})


@garmin_bp.route("/api/plan/refresh", methods=["POST"])
def plan_refresh():
    if ON_REFRESH:
        try:
            ON_REFRESH()
        except Exception:  # noqa: BLE001
            pass
    refresh_autofill()
    today = date.today()
    return jsonify({"ok": True, "dropped": focus.dropped(plan.load_plan(), today, _extra_window(today))})


@garmin_bp.route("/api/brief/week")
def brief_week():
    conn = _conn()
    out = brief.get_weekly(conn, force=request.args.get("force") == "1")
    conn.close()
    return jsonify(out)


@garmin_bp.route("/api/profile")
def athlete_profile():
    """HR zones (bpm, and where they came from) plus Garmin Fitness Age."""
    from .profile import fitness_age, hr_profile
    conn = _conn()
    out = {"hr": hr_profile(conn), "fitness_age": fitness_age(conn)}
    conn.close()
    return jsonify(out)
