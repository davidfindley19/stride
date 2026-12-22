"""Goals (goals.py, /api/goals) and the race's goal time."""
import json
from datetime import date, datetime, timedelta

import pytest

import goals

TODAY = date(2026, 12, 22)   # a Tuesday


def act(day, sport="run", mi=3.0, seconds=1800):
    return {"date": day, "sport": sport, "meters": mi * 1609.344, "seconds": seconds}


@pytest.fixture
def authed(app_client, monkeypatch, tmp_path):
    stride, c = app_client
    monkeypatch.setattr(stride, "DATA_DIR", str(tmp_path))
    with stride.app.test_request_context():
        stride._set_token("access_token", "t")
    stride._cache.clear()
    monkeypatch.setattr(stride, "strava_activities", lambda *a, **k: [])
    return stride, c


def test_bounds():
    assert goals.bounds("week", TODAY) == (date(2026, 12, 21), date(2026, 12, 27))
    assert goals.bounds("month", TODAY) == (date(2026, 12, 1), date(2026, 12, 31))
    assert goals.bounds("month", date(2028, 2, 10)) == (date(2028, 2, 1), date(2028, 2, 29))
    assert goals.bounds("year", TODAY) == (date(2026, 1, 1), date(2026, 12, 31))


def test_week_goal_counts_only_this_week_and_builds_a_streak():
    acts = [act("2026-12-20", mi=9), act("2026-12-21", mi=4), act("2026-12-22", mi=2.5), act("2026-12-22", "burn"),
            act("2026-12-14", mi=6), act("2026-12-09", mi=11), act("2026-11-30", mi=2)]
    p = goals.progress({"id": 1, "metric": "run_miles", "period": "week", "target": 10}, acts, [], TODAY)
    assert (p["value"], p["left"], p["days_left"], p["done"]) == (6.5, 3.5, 6, False)
    assert [w["hit"] for w in p["history"]][-3:] == [False, True, True] and len(p["history"]) == 8
    assert p["streak"] == 2
    done = goals.progress({"id": 1, "metric": "run_miles", "period": "week", "target": 6.5}, acts, [], TODAY)
    assert done["done"] and done["pct"] == 1.0 and done["streak"] == 3   # 15.0 and 11.0 before it


def test_year_pace_ignores_today():
    p = goals.progress({"id": 1, "metric": "run_miles", "period": "year", "target": 365}, [act("2026-06-01", mi=300)], [], TODAY)
    assert p["pace_diff"] == -55.0 and p["days_left"] == 10
    first = goals.progress({"id": 1, "metric": "run_miles", "period": "year", "target": 365}, [], [], date(2027, 1, 1))
    assert first["pace_diff"] == 0 and first["value"] == 0


def test_next_years_goal_waits_then_counts():
    g = {"id": 1, **goals.clean({"metric": "run_miles", "period": "year", "target": 500, "from_year": 2027}, TODAY)}
    acts = [act("2026-06-01", mi=300), act("2027-01-02", mi=5)]
    p = goals.progress(g, acts, [], TODAY)
    assert p["upcoming"] and p["starts_in"] == 10 and p["pct"] == 0 and "pace_diff" not in p
    p = goals.progress(g, acts, [], date(2027, 1, 2))
    assert p["value"] == 5.0 and "upcoming" not in p
    this = goals.clean({"metric": "run_miles", "period": "year", "target": 300}, TODAY)
    assert len(goals.upsert([g], this)) == 2           # 2026 and 2027 can sit side by side
    assert goals.year_so_far(acts, TODAY)["run_miles"] == 300.0
    for bad in (2029, "x", 2020):
        with pytest.raises(ValueError):
            goals.clean({"metric": "runs", "period": "year", "target": 5, "from_year": bad}, TODAY)
    assert goals.clean({"metric": "runs", "period": "week", "target": 5, "from_year": 2027}, TODAY)["from_year"] is None


def test_sport_counts():
    acts = [act("2026-12-21", s) for s in ("run", "burn", "strength", "ride", "other")]
    n = {k: goals.measure(k, acts, *goals.bounds("week", TODAY)) for k in ("runs", "burn", "rides", "sessions", "hours")}
    assert n == {"runs": 1, "burn": 2, "rides": 1, "sessions": 5, "hours": 2.5}


def test_sleep_needs_three_nights():
    g = {"id": 1, "metric": "sleep", "period": "night", "target": 7}
    assert goals.progress(g, [], [("2026-12-22", 25200), ("2026-12-21", None)], TODAY)["value"] is None
    nights = [("2026-12-22", 25200), ("2026-12-21", 25200), ("2026-12-20", 25200), ("2026-12-01", 3600)]
    p = goals.progress(g, [], nights, TODAY)
    assert p["value"] == 7.0 and p["done"]
    close = goals.progress(g, [], [("2026-12-22", 25100), ("2026-12-21", 25100), ("2026-12-20", 25100)], TODAY)
    assert close["done"] and close["pct"] == 1.0   # shows 7.0 of 7, so it reads 100%, not 99%


@pytest.mark.parametrize("bad", [
    {}, {"metric": "nope", "period": "week", "target": 5}, {"metric": "runs", "period": "decade", "target": 5},
    {"metric": "runs", "period": "week", "target": 2.5}, {"metric": "run_miles", "period": "week", "target": "nan"},
    {"metric": "run_miles", "period": "week", "target": "inf"}, {"metric": "run_miles", "period": "week", "target": 0},
    {"metric": "run_miles", "period": "week", "target": -3}, {"metric": "run_miles", "period": "week", "target": True},
    {"metric": "sleep", "target": 25}, {"metric": ["runs"], "period": "week", "target": 5}])
def test_bad_goals_are_refused(authed, tmp_path, bad):
    _, c = authed
    r = c.post("/api/goals", json=bad)
    assert r.status_code == 400 and r.get_json()["error"]
    assert not (tmp_path / "goals.json").exists()


def test_goal_add_change_remove(authed):
    _, c = authed
    assert c.get("/api/goals").get_json()["goals"] == []
    assert c.post("/api/goals", json={"metric": "run_miles", "period": "week", "target": 10}).status_code == 200
    c.post("/api/goals", json={"metric": "sleep", "target": 7})
    c.post("/api/goals", json={"metric": "run_miles", "period": "week", "target": 12})   # same goal: new target
    got = c.get("/api/goals").get_json()["goals"]
    assert [(g["id"], g["metric"], g["target"]) for g in got] == [(1, "run_miles", 12), (2, "sleep", 7)]
    c.post("/api/goals", json={"id": 1, "metric": "burn", "period": "week", "target": 3})
    assert c.get("/api/goals").get_json()["goals"][0]["metric"] == "burn"
    assert c.post("/api/goals", json={"id": 99, "metric": "burn", "period": "month", "target": 3}).status_code == 404
    assert c.delete("/api/goals/1").status_code == 200
    assert [g["id"] for g in c.get("/api/goals").get_json()["goals"]] == [2]


def test_unreadable_goals_are_kept(authed, tmp_path):
    _, c = authed
    (tmp_path / "goals.json").write_text("{broken")
    assert c.post("/api/goals", json={"metric": "runs", "period": "week", "target": 3}).status_code == 500
    assert c.delete("/api/goals/1").status_code == 500
    assert (tmp_path / "goals.json").read_text() == "{broken"


def test_goals_need_sign_in(app_client):
    _, c = app_client
    assert c.get("/api/goals").status_code == 401
    assert c.post("/api/goals", json={}).status_code == 401
    assert c.delete("/api/goals/1").status_code == 401


@pytest.mark.parametrize("text,sec", [("1:59:30", 7170), ("24:30", 1470), ("", None), (None, None), ("90:00", 5400)])
def test_race_time(text, sec):
    assert goals.parse_race_time(text) == sec


@pytest.mark.parametrize("text", ["3:30", "abc", "1:75:00", "25", "1:2:3:4", "-1:00:00", "²4:30"])
def test_bad_race_time(text):
    with pytest.raises(ValueError):
        goals.parse_race_time(text)


def test_race_goal_time_survives_other_edits(authed, tmp_path):
    _, c = authed
    day = str(datetime.now().date() + timedelta(days=100))
    race = {"name": "Half", "date": day, "distance": "Half Marathon"}
    assert c.post("/api/race/plan", json={**race, "goal_time": "nope"}).status_code == 400
    assert not (tmp_path / "race.json").exists()
    c.post("/api/race/plan", json={**race, "goal_time": "2:05:00"})
    stored = json.loads((tmp_path / "race.json").read_text())
    stored["set_on"] = "2026-01-01"
    (tmp_path / "race.json").write_text(json.dumps(stored))
    c.post("/api/race/plan", json={**race, "name": "Spring half"})          # the Runs form sends no goal time
    r = c.get("/api/race/plan").get_json()["race"]
    assert (r["name"], r["goal_s"], r["set_on"]) == ("Spring half", 7500, "2026-01-01")
    c.post("/api/race/plan", json={**race, "distance": "10K"})              # new distance: the old time is meaningless
    assert c.get("/api/race/plan").get_json()["race"]["goal_s"] is None
    c.post("/api/race/plan", json={**race, "goal_time": ""})
    assert c.get("/api/race/plan").get_json()["race"]["goal_s"] is None
    assert c.delete("/api/race/plan").status_code == 200
    assert c.get("/api/race/plan").get_json() == {"race": None}
