"""Race predictions: evidence gathering, conservative Riegel projection, confidence, VO2 max cross-check."""
import json
from datetime import date, datetime, timedelta

import pytest

import predict

TODAY = date(2026, 12, 15)
M = predict.M_PER_MI


def ago(days):
    return (TODAY - timedelta(days=days)).isoformat()


def srun(days, meters, seconds, wt=None, hr=None, trainer=False, id=1, elapsed=None):
    return {"id": id, "name": "Run", "type": "Run", "start_date_local": ago(days) + "T07:00:00Z",
            "distance": meters, "moving_time": seconds, "elapsed_time": elapsed or seconds,
            "workout_type": wt, "average_heartrate": hr, "trainer": trainer}


def grow(days, type_key="running", hr=None, id=10, **raw):
    return {"activity_id": id, "date": ago(days), "type_key": type_key, "name": "Run", "avg_hr": hr,
            "raw_json": json.dumps(raw)}


def by_key(out):
    return {p["key"]: p for p in out["predictions"]}


def test_models_match_published_numbers():
    assert predict.riegel(1200, 5000, 10000) == pytest.approx(1200 * 2 ** 1.06)
    # Daniels' tables: VDOT 50 runs 19:57 for 5K and 3:10:49 for the marathon
    assert predict.time_for_vdot(50, 5000) == pytest.approx(1197, abs=3)
    assert predict.time_for_vdot(50, 42195) == pytest.approx(11449, abs=20)
    assert predict.vdot(5000, 1197) == pytest.approx(50, abs=0.1)


def test_recent_race_stands_on_its_own():
    """A 5K race 3 weeks ago drives everything; a faster-looking 1 km split doesn't pull it."""
    runs = [srun(21, 5000, 1430, wt=1, elapsed=1440)]
    rows = [grow(10, fastestSplit_1000=240)]
    out = predict.build(runs, rows, today=TODAY)
    p = by_key(out)
    assert p["5k"]["time_s"] == round(1440 * (1 + 0.0025 * 3))       # elapsed time, 3 weeks of age
    assert p["5k"]["confidence"] == "high" and p["10k"]["confidence"] == "high"
    assert p["half"]["confidence"] == "medium" and p["marathon"]["confidence"] == "low"
    assert out["source"] == "Based on a 5K race 3 weeks ago (24:00)"
    assert "nudged" not in p["5k"]["source"]
    assert p["5k"]["pace_s"] == round(p["5k"]["time_s"] / (5000 / M))
    assert out["window_weeks"] == 12 and out["vo2max"] is None
    # A watch left running well past the finish: moving time instead
    late = by_key(predict.build([srun(21, 5000, 1430, wt=1, elapsed=1700)], [], today=TODAY))
    assert late["5k"]["time_s"] == round(1430 * (1 + 0.0025 * 3))


def test_short_split_only_pulls_a_third_of_the_way():
    easy = srun(7, 5 * M, 3000, hr=130)                      # 5 mi at 10:00/mi, easy HR
    rows = [grow(10, hr=160, fastestSplit_1000=270)]       # a hard 1 km rep
    out = predict.build([easy], rows, today=TODAY, hard_hr=150)
    p = by_key(out)["5k"]
    ev_long = predict.strava_evidence([easy], TODAY, 150)[0]
    ev_short = predict.garmin_evidence(rows, TODAY, 150)[0][0]
    L, S = predict.project(ev_long, 5000, TODAY), predict.project(ev_short, 5000, TODAY)
    assert S < L
    assert p["time_s"] == round(L - (L - S) / 3)
    assert p["source"] == ("Based on a 5.0 mi run 7 days ago (50:00), nudged by a faster 1 km split. "
                           "That was an easy effort, so you'd likely race faster")
    assert p["confidence"] == "low"                        # an easy run only sets a floor


def test_short_efforts_scale_with_a_steeper_exponent():
    rows = [grow(14, fastestSplit_1609=420)]
    p = by_key(predict.build([], rows, today=TODAY))
    expected = 420 * (5000 / M) ** 1.08 * (1 + 0.0025 * 2)
    assert p["5k"]["time_s"] == round(expected)
    assert expected > predict.riegel(420, M, 5000)           # more conservative than plain Riegel
    assert p["5k"]["confidence"] == "medium" and p["half"]["confidence"] == "low"
    assert p["5k"]["source"] == "Based on your fastest mile inside a run 2 weeks ago (7:00)"


def test_treadmill_glitches_and_old_runs_are_ignored():
    runs = [srun(3, 5000, 1000, trainer=True),             # treadmill
            srun(100, 5000, 1300, wt=1),                  # outside the 12-week window
            srun(2, 1000, 300)]                           # too short to count as a run
    rows = [grow(5, fastestSplit_1000=120),                # 2:00/km: GPS glitch
            grow(5, type_key="treadmill_running", id=11, fastestSplit_5000=1100),
            grow(5, type_key="cycling", id=12, fastestSplit_5000=500)]
    out = predict.build(runs, rows, today=TODAY)
    assert out["predictions"] == [] and out["evidence"] == [] and out["source"] is None


def test_vo2max_only_when_nothing_else():
    rows = [grow(5, type_key="treadmill_running", vO2MaxValue=49.0)]
    out = predict.build([], rows, today=TODAY)
    p = by_key(out)["5k"]
    assert out["vo2max"] == {"value": 49.0, "date": ago(5)}
    assert p["time_s"] == round(predict.time_for_vdot(49, 5000)) and p["confidence"] == "low"
    assert p["vo2_check"] == "only" and p["basis"] is None
    assert out["source"].startswith("From Garmin's VO2 max (49) only")


def test_faster_than_vo2max_lowers_confidence():
    runs = [srun(1, 5000, 1200, wt=1)]                     # a 20:00 5K race
    fast = by_key(predict.build(runs, [grow(1, vO2MaxValue=40.0)], today=TODAY))["5k"]
    assert fast["vo2_check"] == "faster" and fast["confidence"] == "medium"
    agree = by_key(predict.build(runs, [grow(1, vO2MaxValue=50.5)], today=TODAY))["5k"]
    assert agree["vo2_check"] == "agrees" and agree["confidence"] == "high"
    slower = by_key(predict.build(runs, [grow(1, vO2MaxValue=58.0)], today=TODAY))["5k"]
    assert slower["vo2_check"] == "slower" and slower["confidence"] == "high"


def test_latest_vo2max_wins():
    rows = [grow(30, id=1, vO2MaxValue=47.0), grow(3, id=2, vO2MaxValue=49.0), grow(10, id=3, vO2MaxValue=48.0)]
    assert predict.build([], rows, today=TODAY)["vo2max"]["value"] == 49.0


def test_evidence_is_ranked_and_labelled():
    runs = [srun(21, 5000, 1440, wt=1, id=1), srun(4, 10 * M, 6000, id=2)]
    rows = [grow(10, fastestSplit_1000=270, fastestSplit_5000=1500)]
    ev = predict.build(runs, rows, today=TODAY)["evidence"]
    assert ev[0]["label"] == "5K race" and ev[0]["id"] == 1
    assert {"Fastest 1 km", "Fastest 5 km", "10.0 mi run"} <= {e["label"] for e in ev}
    assert all(e["pace_s"] > 0 and e["miles"] > 0 for e in ev)


def test_race_prediction_far_out_is_current_fitness():
    runs = [srun(10, 10000, 3000, hr=165)]
    race = {"name": "Dam to Dam", "date": (TODAY + timedelta(weeks=20)).isoformat(), "distance": "Half Marathon"}
    r = predict.build(runs, [], today=TODAY, hard_hr=150, race=race)["race"]
    assert r["current_fitness"] is True and r["days_out"] == 140
    assert r["pace_s"] == round(r["time_s"] / (21097.5 / M))
    assert r["source"] == "Based on a hard 6.2 mi run 10 days ago (50:00)"
    near = predict.build(runs, [], today=TODAY, hard_hr=150, race={**race, "date": (TODAY + timedelta(days=20)).isoformat()})
    assert near["race"]["current_fitness"] is False
    ultra = predict.build(runs, [], today=TODAY, race={**race, "distance": "50K"})["race"]
    assert ultra["time_s"] is None and ultra["note"] == "Predictions cover 5K to marathon."
    assert predict.build([], [], today=TODAY, race=race)["race"]["note"] == "No recent outdoor runs to predict from."


def test_hard_hr_threshold():
    assert predict.hard_hr_threshold({"lthr": 170, "max_hr": 190}) == pytest.approx(153)
    assert predict.hard_hr_threshold({"lthr": None, "max_hr": 190}) == pytest.approx(155.8)
    assert predict.hard_hr_threshold(None) is None


def test_endpoint(app_client, monkeypatch, tmp_path):
    stride, c = app_client
    assert c.get("/api/race/predictions").status_code == 401
    monkeypatch.setattr(stride, "DATA_DIR", str(tmp_path))
    with stride.app.test_request_context():
        stride._set_token("access_token", "t")
    today = datetime.now().date()
    day = (today - timedelta(days=7)).isoformat()
    monkeypatch.setattr(stride, "fetch_runs_only", lambda: [
        {"id": 5, "name": "Parkrun", "type": "Run", "start_date_local": day + "T08:00:00Z",
         "distance": 5000, "moving_time": 1500, "elapsed_time": 1510, "workout_type": 1}])
    from garmin.sync import connect
    conn = connect(tmp_path / "s.db")
    conn.execute("INSERT INTO garmin_activities (activity_id, date, type_key, name, avg_hr, raw_json) VALUES (?,?,?,?,?,?)",
                 (1, day, "running", "Run", 150, json.dumps({"fastestSplit_1000": 280, "vO2MaxValue": 45.0})))
    conn.commit()
    conn.close()
    (tmp_path / "race.json").write_text(json.dumps(
        {"name": "Turkey Trot", "date": (today + timedelta(days=10)).isoformat(), "distance": "10K"}))
    stride._cache.clear()
    r = c.get("/api/race/predictions").get_json()
    assert [p["key"] for p in r["predictions"]] == ["5k", "10k", "half", "marathon"]
    assert r["predictions"][0]["confidence"] == "high" and "5K race" in r["source"]
    assert r["vo2max"]["value"] == 45.0
    assert r["race"]["name"] == "Turkey Trot" and r["race"]["time_s"] > r["predictions"][0]["time_s"]
    assert r["race"]["current_fitness"] is False
