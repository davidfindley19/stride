"""Year in review, month calendar and the Siri endpoint, on synthetic data."""
from datetime import date, datetime, timedelta

import pytest

import activity_log
import month_calendar as mc
import siri
import year_review
from garmin import plan
from garmin.sync import connect

M = activity_log.M_PER_MI


def strava(day, typ="Run", miles=0.0, minutes=30, time="07:00", name=None, id=None, elev=0):
    return {"id": id or abs(hash((day, typ, time))) % 10**8, "type": typ, "name": name or typ,
            "start_date_local": f"{day}T{time}:00Z", "distance": miles * M,
            "moving_time": minutes * 60, "elapsed_time": minutes * 60, "total_elevation_gain": elev}


def garmin(day, type_key, minutes=45, time="06:00", name="", miles=0.0, id=None):
    return {"activity_id": id or abs(hash((day, type_key, time))) % 10**8, "start_local": f"{day} {time}:00",
            "date": day, "type_key": type_key, "name": name, "duration_s": minutes * 60,
            "distance_m": miles * M}


# ── merging Strava and Garmin ────────────────────────────────────────────────
def test_garmin_twin_of_strava_counted_once():
    acts = activity_log.merge(
        [strava("2026-11-09", "Workout", minutes=45, time="06:01", name="Morning Workout")],
        [garmin("2026-11-09", "indoor_cardio", 45, "06:00", "Cardio"),     # same class
         garmin("2026-11-10", "hiit", 40, "06:00", "HIIT"),                # watch only
         garmin("2026-11-10", "walking", 30, "12:00")])                    # walks never count
    assert [(a["date"], a["sport"], a["source"]) for a in acts] == [
        ("2026-11-09", "burn", "strava"), ("2026-11-10", "burn", "garmin")]


def test_overlap_dedupes_offset_starts_but_not_back_to_back():
    s = [strava("2026-11-13", "WeightTraining", minutes=30, time="12:00")]
    late_start = garmin("2026-11-13", "strength_training", 32, "11:57")    # 3 min early, same class
    after = garmin("2026-11-13", "running", 20, "12:31", miles=2)          # the run after it
    acts = activity_log.merge(s, [late_start, after])
    assert [a["sport"] for a in acts] == ["strength", "run"]


def test_strava_sport_names():
    assert activity_log.strava_sport("Workout", "Burn Boot Camp") == "burn"
    assert activity_log.strava_sport("WeightTraining", "Peloton strength") == "strength"
    assert activity_log.strava_sport("VirtualRide", "Zwift - Watopia") == "ride"
    assert activity_log.strava_sport("Walk", "Lunch walk") is None
    assert activity_log.strava_sport("Pickleball") == "other"


# ── year in review ───────────────────────────────────────────────────────────
def _year_acts():
    s = [
        strava("2026-01-05", miles=3.1, minutes=27, elev=10),               # 8:42/mi 5K
        strava("2026-01-06", miles=6.2, minutes=60),
        strava("2026-01-07", miles=10, minutes=100, name="Long one"),
        strava("2026-03-02", miles=1.0, minutes=6),                         # fast but under 5K
        strava("2026-03-03", "Run", miles=10, minutes=25),                  # a mislabelled ride
        strava("2026-05-10", "VirtualRide", miles=20, minutes=60, name="Zwift - Watopia"),
        strava("2026-05-11", "WeightTraining", minutes=30),
        strava("2026-05-12", "Walk", miles=2, minutes=40),
        strava("2025-01-10", miles=5, minutes=50),
        strava("2025-12-20", miles=4, minutes=40),
        strava("2016-06-01", miles=3, minutes=30),
    ]
    g = [garmin("2026-08-01", "hiit", 40), garmin("2026-08-02", "pickleball", 60)]
    return activity_log.merge(s, g)


def test_year_review_totals():
    y = year_review.build(_year_acts(), 2026, date(2026, 12, 15))
    assert y["runs"]["count"] == 5 and y["runs"]["miles"] == 30.3
    assert y["runs"]["longest"]["miles"] == 10.0 and y["runs"]["longest"]["name"] == "Long one"
    assert y["runs"]["fastest"]["pace_s"] == round(27 * 60 / 3.1)            # 5K-plus, not the mile
    assert y["rides"] == {"count": 1, "miles": 20.0, "hours": 1.0, "zwift": 1}
    assert y["strength"]["count"] == 2 and y["strength"]["burn"] == 1      # Garmin-only HIIT counts
    assert y["other"]["count"] == 1                                         # pickleball; walk left out
    assert y["total"]["active_days"] == 9
    assert y["longest_streak"] == {"days": 3, "start": "2026-01-05", "end": "2026-01-07"}
    assert y["best_week"]["start"] == "2026-01-05" and y["best_week"]["runs"] == 3
    assert y["best_month"]["month"] == 1 and y["months"][0]["miles"] == 19.3
    assert y["prev"]["runs"] == 2 and y["prev"]["miles"] == 9.0
    assert y["prev"]["to_date"] == {"runs": 1, "miles": 5.0}               # Dec 20 2025 is after Dec 15
    assert y["years"][0] == 2026 and y["years"][-1] == 2016
    assert y["through"] == "2026-12-15" and y["is_current"]


def test_year_review_empty_year():
    y = year_review.build([], 2019, date(2026, 12, 15), years=[2026, 2019])
    assert y["runs"]["count"] == 0 and y["runs"]["longest"] is None and y["best_week"] is None
    assert y["longest_streak"]["days"] == 0 and y["through"] == "2019-12-31"


def test_year_review_route(app_client, monkeypatch):
    stride, c = app_client
    assert c.get("/api/review/year").status_code == 401
    with stride.app.test_request_context():
        stride._set_token("access_token", "t")
    raw = [strava("2026-02-01", miles=4, minutes=40), strava("2016-03-01", miles=2, minutes=20)]
    monkeypatch.setattr(stride, "strava_activities", lambda types=None: raw)
    year = datetime.now().year
    r = c.get(f"/api/review/year?year={year}")
    assert r.status_code == 200 and r.get_json()["year"] == year
    assert r.get_json()["years"][-1] == 2016
    assert c.get("/api/review/year?year=abc").status_code == 400
    assert c.get(f"/api/review/year?year={year + 1}").status_code == 400


# ── month calendar ───────────────────────────────────────────────────────────
def test_month_grid_is_monday_first():
    first = mc.parse_month("2026-12", date(2026, 12, 15))
    start, end = mc.grid_bounds(first)
    assert start == date(2026, 11, 30) and end == date(2027, 1, 3)
    assert len(mc.mondays(first)) == 5
    assert mc.shift(first, 1) == date(2027, 1, 1) and mc.shift(first, -12) == date(2025, 12, 1)
    with pytest.raises(ValueError):
        mc.parse_month("2026-13", date(2026, 12, 15))
    with pytest.raises(ValueError):
        mc.parse_month("nope", date(2026, 12, 15))


def test_match_day_counts_strava_only_and_swaps():
    acts = activity_log.merge([strava("2026-12-11", "WeightTraining", minutes=25),
                               strava("2026-12-11", "Run", miles=3, minutes=30, time="17:00")], [])
    planned = [{"sport": "strength", "title": "Peloton strength", "minutes": 25, "status": "missed"},
               {"sport": "ride", "title": "Zwift", "minutes": 50, "key": True},
               {"sport": "burn", "title": "Burn", "minutes": 45}]
    out, used = mc.match_day(planned, acts, date(2026, 12, 11), date(2026, 12, 15))
    assert [s["status"] for s in out] == ["done", "swapped", "missed"]
    assert out[1]["actual"]["sport"] == "run" and len(used) == 2
    future, _ = mc.match_day(planned, [], date(2026, 12, 16), date(2026, 12, 15))
    assert {s["status"] for s in future} == {"upcoming"}


def test_month_build_with_week_status(tmp_path):
    conn = connect(tmp_path / "s.db")
    today = date(2026, 12, 15)
    first = mc.parse_month("2026-12", today)
    weeks = [plan.week_status(conn, today, extra={}, start=m) for m in mc.mondays(first)]
    acts = activity_log.merge([strava("2026-12-14", "Workout", minutes=45, time="06:00", name="Burn Boot Camp"),
                               strava("2026-12-13", miles=5, minutes=50)],
                              [garmin("2026-12-14", "indoor_cardio", 45, "06:00", "Cardio")])
    m = mc.build(first, today, acts, weeks)
    days = {d["date"]: d for d in m["days"]}
    assert len(m["days"]) == 35 and not days["2026-11-30"]["in_month"]
    mon = days["2026-12-14"]                       # Burn planned Mondays in the default plan
    assert mon["sessions"][0]["status"] == "done" and len(mon["done"]) == 1 and mon["done"][0]["planned"]
    assert days["2026-12-15"]["is_today"] and days["2026-12-15"]["sessions"][0]["status"] == "today"
    assert days["2026-12-16"]["sessions"][0]["status"] == "upcoming"
    assert days["2026-12-13"]["sessions"][0]["status"] == "done"      # Sunday long run
    assert days["2026-12-12"]["sessions"][0]["status"] == "missed"    # Saturday ride
    assert m["summary"]["sessions"] == 2 and m["summary"]["run_miles"] == 5.0
    assert m["summary"]["completed"] == 2 and m["summary"]["planned"] > 2
    assert m["prev"] == "2026-11" and m["next"] == "2027-01" and m["label"] == "December 2026"


def test_month_route(app_client, monkeypatch):
    stride, c = app_client
    assert c.get("/api/calendar/month").status_code == 401
    with stride.app.test_request_context():
        stride._set_token("access_token", "t")
    monkeypatch.setattr(stride, "strava_activities", lambda types=None: [strava("2026-07-04", miles=3, minutes=30)])
    j = c.get("/api/calendar/month?month=2026-07").get_json()
    assert j["month"] == "2026-07" and len(j["days"]) % 7 == 0
    assert next(d for d in j["days"] if d["date"] == "2026-07-04")["done"][0]["sport"] == "run"
    assert c.get("/api/calendar/month?month=2026-7x").status_code == 400


# ── Siri ─────────────────────────────────────────────────────────────────────
def test_siri_text_reads_well():
    today = date(2026, 12, 15)
    days = [
        {"date": "2026-12-15", "sessions": [
            {"sport": "burn", "title": "Burn Boot Camp", "minutes": 45, "status": "done", "actual": {"sport": "burn"}},
            {"sport": "run", "title": "🏃 Easy Run • 3.5mi", "minutes": 30, "status": "today", "optional": True}],
         "extras": [{"label": "Ride", "minutes": 20, "time": "18:00"}]},
        {"date": "2026-12-16", "sessions": [
            {"sport": "run", "title": "Easy run", "minutes": 30, "optional": True, "status": "upcoming"},
            {"sport": "ride", "title": "Zwift structured workout", "minutes": 50, "key": True, "status": "upcoming"}]},
    ]
    p = siri.payload(today, {"score": 78, "call": "reduce"}, {"sleep_seconds": 7 * 3600 + 12 * 60, "sleep_score": 81},
                     days, {"calories": 2650, "carbs_g": 290.4, "protein_g": 190, "fat_g": 80, "day_type": "moderate"})
    text = siri.to_text(p)
    assert text.splitlines() == [
        "Tuesday, December 15.",
        "Readiness 78, go easy.",
        "Sleep 7 hr 12 min, score 81.",
        "Today: Burn Boot Camp, 45 min, done. Easy Run, 3.5 miles, 30 min, optional.",
        "Also done: Ride, 20 min.",
        "Tomorrow: Zwift structured workout, 50 min.",
        "Fuel: 2,650 calories, 290 g carbs, 190 g protein.",
    ]
    assert p["tomorrow"]["key"] and p["today"]["sessions"][0]["done"]


def test_siri_text_degrades():
    today = date(2026, 12, 15)
    assert siri.to_text(siri.payload(today)) == "Tuesday, December 15.\nNothing to report yet.\n"
    p = siri.payload(today, {"score": None, "call": "unknown"}, None, [{"date": "2026-12-15", "sessions": []}])
    assert siri.to_text(p).splitlines()[1:] == ["Readiness: no Garmin data yet.", "Today: rest day."]
    assert siri.clean_title("🏃 Easy 3.5mi • 3.5mi") == "Easy 3.5mi"


def test_siri_routes(app_client, monkeypatch):
    stride, c = app_client
    assert c.get("/api/today.txt").status_code == 401
    with stride.app.test_request_context():
        stride._set_token("access_token", "t")
    today = datetime.now().strftime("%Y-%m-%d")
    calls = []

    def fake_days(with_peloton=True):
        calls.append(1)
        return [{"is_today": True, "day_type": "easy",
                 "macros": {"calories": 2400, "carbs_g": 250, "protein_g": 190}}], 185, "ok"
    monkeypatch.setattr(stride, "build_plan_days", fake_days)
    conn = connect(stride.STRIDE_DB)
    conn.execute("INSERT INTO recovery_daily (date, sleep_seconds, sleep_score) VALUES (?, ?, ?)", (today, 25200, 80))
    conn.commit()
    conn.close()
    r = c.get("/api/today.txt")
    assert r.status_code == 200 and r.headers["Content-Type"] == "text/plain; charset=utf-8"
    assert "Fuel: 2,400 calories, 250 g carbs, 190 g protein." in r.get_data(as_text=True)
    assert "Sleep 7 hr 0 min, score 80." in r.get_data(as_text=True)
    j = c.get("/api/today.json").get_json()
    assert j["date"] == today and j["fuel"]["calories"] == 2400 and j["today"] is not None
    assert len(calls) == 1                            # second request reused the cached answer


def test_siri_never_500s(app_client, monkeypatch):
    stride, c = app_client
    with stride.app.test_request_context():
        stride._set_token("access_token", "t")
    def boom(*a, **k):
        raise RuntimeError("Strava down")
    monkeypatch.setattr(stride, "build_plan_days", boom)
    monkeypatch.setattr(stride, "STRIDE_DB", "/nonexistent/dir/s.db")
    r = c.get("/api/today.txt")
    assert r.status_code == 200 and r.get_data(as_text=True).startswith(datetime.now().strftime("%A"))
    assert c.get("/api/today.json").get_json()["fuel"] is None


def test_siri_counts_strava_only_session(app_client, monkeypatch):
    """week_status sees only Garmin; a class that reached only Strava is still done."""
    import strava_store
    stride, c = app_client
    with stride.app.test_request_context():
        stride._set_token("access_token", "t")
    monkeypatch.setattr(stride, "build_plan_days", lambda with_peloton=True: ([], 185, "ok"))
    now = datetime.now()
    today = now.date()
    plan.set_day(today, [{"sport": "burn", "title": "Burn Boot Camp", "minutes": 45}], today=today)
    a = strava(str(today), "Workout", minutes=45, time="05:30", name="Burn Boot Camp", id=77)
    strava_store.sync(stride.STRIDE_DB, lambda page, per, after: [a] if page == 1 else [], force=True)
    j = c.get("/api/today.json").get_json()
    assert j["today"]["sessions"][0]["done"] and j["today"]["extras"] == []
