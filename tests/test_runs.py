from datetime import date, datetime

import app
import runs

M = runs.M_PER_MI


def run(day, miles, minutes, id=None, hr=None, wt=None, trainer=False, time="07:00", poly=None):
    return {
        "id": id or hash((day, miles, minutes, time)) & 0xFFFFFF,
        "name": "Run",
        "start_date_local": f"{day}T{time}:00Z",
        "distance": miles * M,
        "moving_time": minutes * 60,
        "average_heartrate": hr,
        "workout_type": wt,
        "trainer": trainer,
        "total_elevation_gain": 10,
        "map": {"summary_polyline": poly},
    }


# ── classification ───────────────────────────────────────────────────────────
def test_strava_tags_win():
    assert runs.classify(run("2026-12-01", 3, 30, wt=1), 160, 8) == "race"
    assert runs.classify(run("2026-12-01", 3, 30, wt=2), 160, 8) == "long"
    assert runs.classify(run("2026-12-01", 3, 30, wt=3), 160, 8) == "workout"


def test_untagged_by_distance_then_hr():
    assert runs.classify(run("2026-12-01", 9, 90), 160, 8) == "long"
    assert runs.classify(run("2026-12-01", 3, 27, hr=150), 160, 8) == "workout"
    assert runs.classify(run("2026-12-01", 3, 33, hr=130), 160, 8) == "easy"
    assert runs.classify(run("2026-12-01", 3, 33, hr=150), None, 8) == "easy"  # no LTHR: no HR rule


def test_long_threshold_has_floor():
    assert runs.long_run_threshold([run("2026-12-01", 2, 20)] * 10) == 5.0
    assert runs.long_run_threshold([run("2026-12-01", 4, 40)] * 10) == 7.0


# ── weeks, totals, streak ────────────────────────────────────────────────────
def test_week_totals_include_monday_runs():
    # Tue Dec 15 2026; a Monday-evening run must count toward this week
    today = date(2026, 12, 15)
    feed = runs.build_feed([run("2026-12-14", 2.35, 31, time="18:50"),
                            run("2026-12-07", 5, 50)], today=today)
    assert feed["totals"]["week"]["miles"] == 2.4
    assert feed["totals"]["week"]["runs"] == 1
    assert feed["weeks"][-1]["current"] and feed["weeks"][-1]["miles"] == 2.4
    assert feed["totals"]["last_week_to_date"]["miles"] == 5.0


def test_weekly_avg4_is_previous_four_weeks():
    today = date(2026, 12, 15)
    rs = [run(d, m, m * 10) for d, m in
          [("2026-11-16", 4), ("2026-11-23", 8), ("2026-11-30", 4), ("2026-12-07", 8)]]
    w = runs.build_feed(rs, today=today)["weeks"]
    assert len(w) == runs.WEEKS
    assert w[-1]["avg4"] == 6.0
    assert w[-2]["miles"] == 8.0


def test_streak_counts_weeks_and_tolerates_empty_current_week():
    today = date(2026, 12, 14)  # Monday, no run yet this week
    rs = [run("2026-11-24", 3, 30), run("2026-12-01", 3, 30), run("2026-12-09", 3, 30)]
    s = runs.build_feed(rs, today=today)["streak"]
    assert s == {"weeks": 3, "best": 3}


# ── bests ────────────────────────────────────────────────────────────────────
def test_bests_recent_vs_all_time():
    today = date(2026, 12, 15)
    rs = [run("2020-03-11", 3.2, 27, id=1),      # old, fast
          run("2026-11-30", 3.2, 32, id=2),      # recent, slower
          run("2026-12-05", 6.3, 66, id=3)]
    b = {x["key"]: x for x in runs.build_feed(rs, today=today)["bests"]}
    assert b["5k"]["all_time"]["id"] == 1
    assert b["5k"]["recent"]["id"] in (2, 3)
    assert b["10k"]["all_time"]["id"] == 3
    assert "half" not in b
    assert b["longest"]["all_time"]["id"] == 3


def test_5k_allows_short_gps():
    today = date(2026, 12, 15)
    b = {x["key"]: x for x in runs.build_feed([run("2026-12-01", 3.08, 30)], today=today)["bests"]}
    assert "5k" in b  # 3.08 mi = 4957 m, within 2%


# ── easy pace, routes ────────────────────────────────────────────────────────
def test_easy_pace_ignores_hard_and_indoor():
    today = date(2026, 12, 15)
    rs = [run("2026-12-14", 3, 30), run("2026-12-14", 3, 36, time="18:00"),
          run("2026-12-15", 3, 21, wt=3), run("2026-12-15", 3, 45, trainer=True, time="19:00")]
    ep = runs.build_feed(rs, today=today)["easy_pace"]
    assert ep[-1]["runs"] == 2
    assert ep[-1]["pace_s"] == 660  # median of 600 and 720


def test_route_path_from_polyline():
    p = runs.route_path("_p~iF~ps|U_ulLnnqC_mqNvxq`@")  # Google's documented example
    assert p.startswith("M") and p.count("L") == 2
    assert runs.route_path(None) is None
    assert runs.route_path("") is None


def test_feed_is_newest_first_with_types():
    today = date(2026, 12, 15)
    f = runs.build_feed([run("2026-11-2%d" % n, 3, 30) for n in range(4)] + [run("2026-12-10", 10, 100)], today=today)
    assert f["runs"][0]["date"] == "2026-12-10"
    assert f["runs"][0]["type"] == "long"
    assert f["runs"][1]["pace_s"] == 600 and f["runs"][1]["type"] == "easy"


# ── fixes in app.py ──────────────────────────────────────────────────────────
def test_ft_handles_missing_elevation():
    assert app.ft(None) == 0
    assert app.ft(100) == 328


def test_compute_stats_week_includes_first_day(monkeypatch):
    class FakeDT(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 12, 15, 11, 42)
    monkeypatch.setattr(app, "datetime", FakeDT)
    s = app.compute_stats([run("2026-12-14", 2.35, 31, time="18:50"), run("2026-12-01", 3, 30)])
    assert s["totals"]["week"]["runs"] == 1
    assert s["totals"]["month"]["runs"] == 2
