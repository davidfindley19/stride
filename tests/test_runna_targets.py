"""Runna target paces: parsing real descriptions, storage across Runna's
delete-on-complete, and the easy-pace check against Strava runs."""
from datetime import date, datetime, timedelta

import pytest

import runna_targets as rt

M = rt.M_PER_MI
TODAY = date(2026, 12, 15)

EASY = ("Easy Run • 3.5mi • 35m - 40m\n"
        "3.5mi easy run at a conversational pace (no faster than 10:05/mi). "
        "This is a limit, not a target - run at whatever pace feels truly easy!\n"
        "📲 View in the Runna app: https://club.runna.com/x/workout?dayId=1")
INTERVALS = ("Intervals • 3.2mi • 35m - 40m\n"
             "1mi warm up at a conversational pace (no faster than 10:05/mi), 90s walking rest / "
             "5 reps of: • 0.25mi at 7:55/mi, 90s walking rest / "
             "1mi cool down at a conversational pace (no faster than 10:05/mi)")
LONG = ("Long Run • 7mi • 1h10m - 1h20m\n"
        "7mi long run at a conversational pace (no faster than 10:20/mi). This is a limit, not a target!")
LONG_FAST_FINISH = ("Long Run • 8mi • 1h20m - 1h30m\n"
                    "6mi at a conversational pace (no faster than 10:20/mi), then 2mi at 8:45/mi")
SUMMARY = ("📊 Summary:\nDistance: 2.35mi\nTime: 30:31\nAvg Pace: 12:59 /mi\n\n"
           "📲 View in the Runna app: https://club.runna.com/x/activities?activityId=strava-1")


# ── Parsing ──────────────────────────────────────────────────────────────────
def test_parse_easy_run():
    assert rt.parse_targets("🏃 3.5mi Easy Run • 3.5mi", EASY) == {
        "kind": "easy", "easy_limit_s": 605, "rep_paces_s": [], "all_easy": True}


def test_parse_intervals():
    t = rt.parse_targets("🏃 5 x 0.25mi", INTERVALS)
    assert t["kind"] == "workout" and t["easy_limit_s"] == 605
    assert t["rep_paces_s"] == [475] and t["all_easy"] is False


def test_parse_long_runs():
    assert rt.parse_targets("🏃 7mi Long Run • 7mi", LONG)["easy_limit_s"] == 620
    assert rt.parse_targets("🏃 7mi Long Run • 7mi", LONG)["all_easy"] is True
    t = rt.parse_targets("🏃 8mi Long Run", LONG_FAST_FINISH)
    assert t["kind"] == "long" and t["rep_paces_s"] == [525] and t["all_easy"] is False


def test_parse_km_html_and_title_fallback():
    html = "Recovery Run &bull; 5km<br>5km at a conversational pace (no faster than 6:15 /km)."
    t = rt.parse_targets("Recovery Run", html)
    assert t["kind"] == "easy" and t["easy_limit_s"] == round(375 * M / 1000)
    # No description label: the title names the workout; easy words beat "race"
    assert rt.parse_targets("Pre-race Shakeout", "2mi (no faster than 10:30/mi)")["kind"] == "easy"
    assert rt.parse_targets("Tempo Tuesday", "")["kind"] == "workout"
    assert rt.parse_targets("Something", "")["easy_limit_s"] is None


def test_completed_summary_has_no_targets():
    t = rt.parse_targets("🏃 30 min run", SUMMARY)
    assert t["easy_limit_s"] is None and t["all_easy"] is False


# ── Storage ──────────────────────────────────────────────────────────────────
def ev(day, title, desc, miles, completed=False, day_type="easy"):
    return {"date": day, "title": title, "description": desc, "miles": miles,
            "completed": completed, "day_type": day_type}


def test_record_keeps_finished_workouts_and_drops_moved_ones(tmp_path):
    db = str(tmp_path / "s.db")
    first = [ev("2026-12-15", "🏃 3.5mi Easy Run", EASY, 3.5),
             ev("2026-12-17", "🏃 5 x 0.25mi", INTERVALS, 3.2, day_type="hard"),
             ev("2026-12-18", "Rest day", "", 0, day_type="rest"),
             ev("2026-12-14", "🏃 30 min run", SUMMARY, 2.35, completed=True)]
    assert rt.record(db, first, TODAY, until=date(2026, 12, 29)) == 2
    rows = rt.load(db)
    assert [(r["date"], r["kind"], r["easy_limit_s"]) for r in rows] == [
        ("2026-12-15", "easy", 605), ("2026-12-17", "workout", 605)]
    assert rows[1]["rep_paces"] == [475] and rows[0]["all_easy"] is True
    seen = rows[0]["first_seen"]

    # Next day: Runna deleted the finished easy run and moved the intervals to the 19th
    later = [ev("2026-12-19", "🏃 5 x 0.25mi", INTERVALS, 3.2, day_type="hard")]
    rt.record(db, later, date(2026, 12, 16), until=date(2026, 12, 30))
    rows = rt.load(db)
    assert [r["date"] for r in rows] == ["2026-12-15", "2026-12-19"]
    assert rows[0]["first_seen"] == seen

    # A changed limit updates the stored row in place
    rt.record(db, [ev("2026-12-19", "🏃 5 x 0.25mi", INTERVALS.replace("10:05", "10:15"), 3.2)], date(2026, 12, 16))
    assert rt.load(db)[1]["easy_limit_s"] == 615


# ── Easy-pace check ──────────────────────────────────────────────────────────
def target(day, kind="easy", limit=605, miles=3.5, reps=(), title="🏃 Easy Run"):
    return {"date": day, "title": title, "kind": kind, "miles": miles, "easy_limit_s": limit,
            "rep_paces": list(reps), "all_easy": bool(limit) and not reps}


def run(day, miles, pace_s, id=1, type="Run"):
    return {"id": id, "name": "Morning Run", "type": type, "start_date_local": day + "T07:00:00Z",
            "distance": miles * M, "moving_time": round(miles * pace_s), "average_speed": M / pace_s}


def test_flags_runs_faster_than_the_limit():
    out = rt.easy_check([target("2026-12-14"), target("2026-12-10")],
                        [run("2026-12-14", 3.5, 581, id=1), run("2026-12-10", 3.6, 640, id=2)], today=TODAY)
    fast, ok = out["runs"]
    assert fast["status"] == "too_fast" and fast["faster_by_s"] == 24 and fast["strava_id"] == 1
    assert ok["status"] == "ok" and ok["faster_by_s"] == -35
    assert out["summary"][0] == {"weeks": 4, "runs": 2, "within": 1, "pct": 50, "avg_faster_s": 24}
    assert out["limit_s"] == 605 and out["tracking_since"] == "2026-12-10"


def test_grace_and_windows():
    targets = [target("2026-12-14"), target("2026-11-20"), target("2026-11-01")]
    runs = [run("2026-12-14", 3.5, 602, id=1),            # 3 s/mi fast: GPS noise
            run("2026-11-20", 3.5, 570, id=2),            # 35 s/mi fast, 3.5 weeks ago
            run("2026-11-01", 3.5, 560, id=3)]            # 45 s/mi fast, 6 weeks ago
    out = rt.easy_check(targets, runs, today=TODAY)
    assert [r["status"] for r in out["runs"]] == ["ok", "too_fast", "too_fast"]
    s4, s8 = out["summary"]
    assert (s4["runs"], s4["within"], s4["avg_faster_s"]) == (2, 1, 35)
    assert (s8["runs"], s8["within"], s8["pct"], s8["avg_faster_s"]) == (3, 1, 33, 40)


def test_matching_follows_merge_schedule():
    targets = [target("2026-12-14", miles=3.5)]
    # Distance far off the plan: not this workout. Two runs: the closer one wins.
    assert rt.easy_check(targets, [run("2026-12-14", 6.0, 560)], today=TODAY)["runs"] == []
    out = rt.easy_check(targets, [run("2026-12-14", 1.0, 500, id=1), run("2026-12-14", 3.4, 560, id=2)], today=TODAY)
    assert [r["strava_id"] for r in out["runs"]] == [2]
    # Rides on the day don't count
    assert rt.easy_check(targets, [run("2026-12-14", 3.5, 300, type="Ride")], today=TODAY)["runs"] == []


def test_workouts_and_fast_finish_long_runs_are_skipped():
    targets = [target("2026-12-14", kind="workout", reps=[475]),
               target("2026-12-13", kind="long", miles=8, reps=[525], limit=620),
               target("2026-12-12", kind="long", miles=7, limit=620)]
    runs = [run("2026-12-14", 3.5, 500, id=1), run("2026-12-13", 8, 560, id=2), run("2026-12-12", 7, 640, id=3)]
    out = rt.easy_check(targets, runs, today=TODAY)
    assert [(r["status"], r["reason"]) for r in out["runs"]] == [
        ("skipped", "Workout: pace targets vary"), ("skipped", "Has faster sections"), ("ok", None)]
    assert out["summary"][0]["runs"] == 1


def test_empty_store_and_today():
    empty = rt.easy_check([], [run("2026-12-14", 3.5, 560)], today=TODAY)
    assert empty["tracking_since"] is None and empty["runs"] == [] and empty["limit_s"] is None
    assert empty["summary"][0] == {"weeks": 4, "runs": 0, "within": 0, "pct": None, "avg_faster_s": None}
    future = rt.easy_check([target("2026-12-15", limit=610), target("2026-12-20", limit=600)], [], today=TODAY)
    assert future["limit_s"] == 610
    assert future["today"] == [{"title": "🏃 Easy Run", "kind": "easy", "limit_s": 610, "checked": True, "done": False}]


# ── Wiring in app.py ─────────────────────────────────────────────────────────
class _Resp:
    def __init__(self, payload):
        self._payload, self.status_code, self.text = payload, 200, ""

    def json(self):
        return self._payload


def test_calendar_fetch_stores_targets(app_client, monkeypatch, tmp_path):
    stride, _ = app_client
    monkeypatch.setattr(stride, "_get_token", lambda k: "tok")
    planned = {"summary": "🏃 3.5mi Easy Run • 3.5mi", "start": {"date": datetime.now().strftime("%Y-%m-%d")},
               "description": EASY}
    monkeypatch.setattr(stride, "_google_get", lambda url, **kw: _Resp(
        {"items": [{"id": "c", "summary": "Runna"}]} if url.endswith("/calendarList") else {"items": [planned]}))
    events, status = stride.fetch_runna_events(datetime.now())
    assert status == "ok" and events[0]["description"] == EASY and events[0]["miles"] == 3.5
    (row,) = rt.load(str(tmp_path / "s.db"))
    assert row["easy_limit_s"] == 605 and row["kind"] == "easy"


def test_store_failure_never_breaks_the_fetch(app_client, monkeypatch):
    stride, _ = app_client
    monkeypatch.setattr(rt, "record", lambda *a, **k: (_ for _ in ()).throw(OSError("disk full")))
    stride._record_runna_targets([{"date": "2026-12-15", "title": "x"}], None)   # logs, doesn't raise


def test_easy_check_endpoint(app_client, monkeypatch, tmp_path):
    stride, c = app_client
    assert c.get("/api/runs/easy-check").status_code == 401
    with stride.app.test_request_context():
        stride._set_token("access_token", "t")
    monkeypatch.setattr(stride, "fetch_runna_events", lambda now, **k: ([], "not_connected"))
    stride._cache.clear()
    day = (datetime.now() - timedelta(days=2)).strftime("%Y-%m-%d")
    monkeypatch.setattr(stride, "fetch_runs_only", lambda: [run(day, 3.5, 570)])
    r = c.get("/api/runs/easy-check").get_json()
    assert r["tracking_since"] is None and r["runna_status"] == "not_connected"

    rt.record(str(tmp_path / "s.db"), [ev(day, "🏃 3.5mi Easy Run", EASY, 3.5)], datetime.now().date())
    r = c.get("/api/runs/easy-check").get_json()
    (row,) = r["runs"]
    assert row["status"] == "too_fast" and row["faster_by_s"] == 35 and row["limit_s"] == 605
    assert r["summary"][0]["runs"] == 1 and r["summary"][0]["within"] == 0
