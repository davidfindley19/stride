"""Tests for the cleanup pass: Strava store, HR profile, zones, plan merging, app fixes."""
import json
import os
from datetime import date, datetime, timedelta

import pytest

import strava_store
from garmin import plan, profile, training
from garmin.sync import connect, upsert_recovery


# ---------- Strava store ----------
def make_acts(n, start="2026-01-01T08:00:00Z"):
    t0 = datetime.fromisoformat(start.replace("Z", ""))
    return [{"id": i, "type": "Run" if i % 2 else "Walk", "name": f"a{i}", "distance": 5000,
             "start_date": (t0 + timedelta(days=i)).isoformat() + "Z"} for i in range(n)]


def test_store_full_then_incremental(tmp_path):
    db = str(tmp_path / "s.db")
    acts = make_acts(450)
    calls = []

    def fetch(page, per, after):
        calls.append((page, after))
        pool = [a for a in reversed(acts) if after is None or strava_store._epoch(a["start_date"]) > after]
        return pool[(page - 1) * per: page * per]

    r = strava_store.sync(db, fetch)
    assert r == {"fetched": 450, "mode": "full"} and len(calls) == 3    # 200 + 200 + 50
    assert len(strava_store.activities(db)) == 450
    assert len(strava_store.activities(db, {"Run"})) == 225
    # within refresh window: no network
    assert strava_store.sync(db, fetch)["mode"] == "fresh"
    # new activity arrives; marked stale -> incremental with overlap
    acts.append({"id": 999, "type": "Run", "start_date": "2027-06-01T08:00:00Z"})
    strava_store.mark_stale(db)
    calls.clear()
    r = strava_store.sync(db, fetch)
    assert r["mode"] == "incremental" and calls[0][1] is not None
    assert strava_store.activities(db)[0]["id"] == 999


def test_store_survives_failed_fetch(tmp_path):
    db = str(tmp_path / "s.db")
    strava_store.sync(db, lambda p, n, a: make_acts(3))
    strava_store.mark_stale(db)
    assert strava_store.sync(db, lambda p, n, a: None)["mode"] == "error"
    assert len(strava_store.activities(db)) == 3            # kept what we had


def test_store_returns_fresh_copies(tmp_path):
    db = str(tmp_path / "s.db")
    strava_store.sync(db, lambda p, n, a: make_acts(2))
    first = strava_store.activities(db)
    first[0]["_dt"] = datetime.now()                        # callers mutate activities
    assert "_dt" not in strava_store.activities(db)[0]


# ---------- HR profile ----------
def test_hr_profile_prefers_garmin_zones(tmp_path):
    conn = connect(tmp_path / "s.db")
    zones = [{"sport": "DEFAULT", "maxHeartRateUsed": 182, "restingHeartRateUsed": 47, "lactateThresholdHeartRateUsed": 162,
              "zone1Floor": 110, "zone2Floor": 123, "zone3Floor": 137, "zone4Floor": 150, "zone5Floor": 164, "trainingMethod": "HR_RESERVE"}]
    profile._save(conn, "hr_zones", zones)
    p = profile.hr_profile(conn)
    assert p["source"] == "garmin" and p["max_hr"] == 182 and p["floors"] == [110, 123, 137, 150, 164]
    assert profile.zone_of(140, p["floors"]) == 3 and profile.zone_of(90, p["floors"]) == 0


def test_hr_profile_fallbacks(tmp_path):
    conn = connect(tmp_path / "s.db")
    assert profile.hr_profile(conn)["source"] == "default"
    for i, hr in enumerate([181, 176, 170]):
        conn.execute("INSERT INTO garmin_activities (activity_id, date, max_hr) VALUES (?,?,?)", (i, "2026-11-01", hr))
    p = profile.hr_profile(conn)
    assert p["source"] == "observed" and p["max_hr"] == 176          # 2nd-highest ignores a spike
    assert p["floors"][0] == round(176 * 0.5)


def test_fitness_age(tmp_path):
    conn = connect(tmp_path / "s.db")
    assert profile.fitness_age(conn) is None
    profile._save(conn, "fitness_age", {"chronologicalAge": 41, "fitnessAge": 35.84, "achievableFitnessAge": 33.4})
    assert profile.fitness_age(conn)["fitness_age"] == 35.8


def test_profile_sync_tolerates_errors(tmp_path):
    class C:
        def get(self, path, params=None):
            if "heartRateZones" in path:
                raise RuntimeError("boom")
            return [{"fitnessAge": 30, "chronologicalAge": 40}]
    conn = connect(tmp_path / "s.db")
    out = profile.sync_profile(C(), conn)
    assert out["hr_zones"].startswith("error") and out["fitness_age"] == "ok"
    assert not profile.needs_refresh(conn, "fitness_age")


# ---------- Zones + activity matching ----------
def add_act(conn, aid, d, t, name, zones, start="08:30:00", load=30):
    raw = {"activityId": aid, "activityTrainingLoad": load, "aerobicTrainingEffect": 2.6, "trainingEffectLabel": "TEMPO",
           **{f"hrTimeInZone_{i+1}": z * 60 for i, z in enumerate(zones)}}
    conn.execute("INSERT INTO garmin_activities (activity_id, start_local, date, type_key, name, training_load, raw_json) VALUES (?,?,?,?,?,?,?)",
                 (aid, f"{d} {start}", str(d), t, name, load, json.dumps(raw)))


def test_zone_distribution(tmp_path):
    conn = connect(tmp_path / "s.db")
    today = date(2026, 11, 12)
    add_act(conn, 1, today, "running", "Run", [0, 10, 20, 0, 0])
    add_act(conn, 2, today, "indoor_cardio", "Cardio", [20, 20, 0, 0, 0], start="06:00:00")
    add_act(conn, 3, today, "walking", "Walk", [60, 0, 0, 0, 0], start="12:00:00")      # excluded
    z = training.zone_distribution(conn, 1, today)
    assert [x["minutes"] for x in z["zones"]] == [20, 30, 20, 0, 0]
    assert z["easy_pct"] == 71 and z["by_sport"]["run"] == [0, 10, 20, 0, 0]


def test_match_activity(tmp_path):
    conn = connect(tmp_path / "s.db")
    add_act(conn, 7, date(2026, 11, 11), "running", "Run", [1, 11, 8, 0, 0], start="19:15:00")
    m = training.match_activity(conn, "2026-11-11T19:16:30Z")
    assert m["activity_id"] == 7 and m["te_label"] == "Tempo" and m["zone_minutes"][1] == 11
    assert training.match_activity(conn, "2026-11-11T21:00:00Z") is None


# ---------- Plan with Runna runs ----------
def test_extra_planned_replaces_template_run(tmp_path):
    conn = connect(tmp_path / "s.db")
    thu = date(2026, 11, 12)
    sun = str(thu + timedelta(days=3))
    ws = plan.week_status(conn, thu, extra={sun: [{"sport": "run", "title": "Runna: 6 mi long run", "minutes": 60, "source": "runna", "key": True}]})
    s = next(d for d in ws["days"] if d["date"] == sun)["sessions"]
    assert [x["title"] for x in s] == ["Runna: 6 mi long run"]


# ---------- App-level ----------
@pytest.fixture
def app_client(tmp_path, monkeypatch):
    monkeypatch.setenv("STRIDE_DB", str(tmp_path / "s.db"))
    monkeypatch.setenv("FLASK_SECRET_KEY", "test")
    import importlib, app as stride
    importlib.reload(stride)
    monkeypatch.setattr(stride, "_TOKENS_PATH", str(tmp_path / "tokens.json"))
    connect(tmp_path / "s.db").close()
    return stride, stride.app.test_client()


def test_tokens_stay_server_side(app_client):
    stride, c = app_client
    with stride.app.test_request_context():
        stride._set_token("access_token", "secret-token")
        assert stride._get_token("access_token") == "secret-token"
    r = c.get("/")
    assert "secret-token" not in (r.headers.get("Set-Cookie") or "")
    assert oct(os.stat(stride._TOKENS_PATH).st_mode)[-3:] == "600"


def test_google_login_works_after_restart(app_client, monkeypatch):
    stride, c = app_client
    with stride.app.test_request_context():
        stride._set_token("access_token", "x")       # stored token, fresh browser session
    monkeypatch.setattr(stride, "GOOGLE_CLIENT_ID", lambda: "cid")
    r = c.get("/google/login")
    assert r.status_code == 302 and "accounts.google.com" in r.headers["Location"]


def test_debug_endpoints_removed_and_cache_clear_is_post(app_client):
    stride, c = app_client
    assert c.get("/api/debug/config").status_code == 404
    assert c.get("/api/cache/clear").status_code == 405
    assert c.post("/api/cache/clear").get_json()["ok"] is True


def test_errors_hide_tracebacks(app_client, monkeypatch):
    stride, c = app_client
    with stride.app.test_request_context():
        stride._set_token("access_token", "x")
    monkeypatch.setattr(stride, "build_plan_days", lambda **k: (_ for _ in ()).throw(ValueError("bad thing")))
    r = c.get("/api/fuel/plan")
    assert r.status_code == 500 and r.get_json() == {"error": "bad thing"}


def test_pr_is_distance_estimate(app_client):
    stride, _ = app_client
    runs = [{"id": 1, "name": "r", "distance": 8046.7, "moving_time": 3066, "average_speed": 8046.7 / 3066,
             "start_date_local": "2026-08-30T08:00:00Z", "total_elevation_gain": 0}]
    pr = stride.compute_stats(runs)["prs"]["5k"]
    assert pr["estimated"] and pr["time"] == "31m 45s" and pr["pace"] == "10:13"


def test_plan_day_types(app_client):
    stride, _ = app_client
    t = stride._plan_day_type
    assert t({"sport": "burn", "minutes": 45}) == "moderate"
    assert t({"sport": "ride", "title": "Zwift structured workout", "minutes": 50, "key": True}) == "hard"
    assert t({"sport": "ride", "title": "Zwift endurance ride", "minutes": 75}) == "moderate"
    assert t({"sport": "ride", "title": "Long ride", "minutes": 120}) == "long"
    assert t({"sport": "run", "minutes": 80}) == "long"
    assert t({"sport": "strength", "minutes": 25}) == "easy"


def test_build_plan_days_merges_plan_strava_runna(app_client, monkeypatch, tmp_path):
    stride, _ = app_client
    from garmin import plan as gplan
    today = datetime.now()
    tomorrow = (today + timedelta(days=1)).strftime("%Y-%m-%d")
    dows = gplan.DAYS
    week = {d: [{"sport": "burn", "title": "Burn Boot Camp", "minutes": 45}] for d in dows}
    gplan.save_plan({"start": "2000-01-01", "end": "2999-01-01", "week": week})
    # Burn already done today on Strava; Runna has a long run tomorrow
    monkeypatch.setattr(stride, "fetch_all_runs", lambda: [{"id": 1, "type": "Workout", "name": "Cardio", "distance": 0,
        "moving_time": 2600, "average_heartrate": 120, "start_date_local": today.strftime("%Y-%m-%dT08:30:00Z")}])
    monkeypatch.setattr(stride, "fetch_runna_events", lambda now, **k: ([{"date": tomorrow, "title": "Long Run 10 mi",
        "day_type": "long", "miles": 10.0}], "ok"))
    stride._cache.clear()
    with stride.app.test_request_context():
        days, _, status = stride.build_plan_days(with_peloton=False)
    t = next(d for d in days if d["is_today"])
    assert [e["source"] for e in t["entries"]] == ["strava"]          # plan Burn dropped: done
    tm = next(d for d in days if d["date"] == tomorrow)
    # Runna owns the running; the Burn session still counts (long run + Burn stays capped at long)
    assert [e["source"] for e in tm["entries"]] == ["runna", "plan"]
    assert tm["day_type"] == "long" and tm["fuel_sessions"] == ["Long Run 10 mi", "Burn Boot Camp"]
    later = days[-1]
    assert later["source"] == "plan" and later["day_type"] == "moderate"


def test_double_days_fuel_for_both_sessions(app_client):
    stride, _ = app_client
    f = stride.day_fuel_type
    run = {"status": "planned", "title": "Easy run", "day_type": "easy"}
    zwift = {"status": "planned", "title": "Zwift structured workout", "day_type": "hard"}
    burn = {"status": "completed", "title": "Burn", "day_type": "moderate"}
    walk = {"status": "unplanned", "title": "Walk", "day_type": "rest"}
    assert f([zwift], False, False) == ("hard", ["Zwift structured workout"])
    assert f([run, zwift], False, False)[0] == "hard"          # two shorter sessions stop at hard
    assert f([burn, run], False, True)[0] == "hard"
    assert f([burn, walk], False, True) == ("moderate", ["Burn"])   # short walks don't count
    assert f([{**zwift, "day_type": "long"}, run], False, False)[0] == "long"   # capped
    assert f([run], True, False) == (None, [])                  # missed plan on a past day
