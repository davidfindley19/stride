"""Food log, session fuel, sweat/gut lab, carb loading and race fuel (fuel_lab.py)."""
import json
from datetime import date, datetime, timedelta

import pytest

import fuel_lab as fl


# ── Pure logic ───────────────────────────────────────────────────────────
def test_short_easy_session_needs_nothing_during():
    s = fl.session_fuel(35, "easy", "run", temp_f=55, weight_kg=84)
    assert s["carbs_g_hr"] == 0 and s["gels"] == 0 and s["fluid_ml_hr"] == 0
    assert s["summary"] == "Water to thirst is enough."
    assert s["pre"] == []


def test_carbs_scale_with_duration_and_effort():
    assert fl.carbs_per_hour(60, "easy", "run") == 0
    assert fl.carbs_per_hour(50, "hard", "run") == 0
    assert fl.carbs_per_hour(60, "hard", "run") == 30
    assert fl.carbs_per_hour(45, "hard", "burn") == 0
    assert fl.carbs_per_hour(100, "easy", "run") == 30
    assert fl.carbs_per_hour(100, "long", "run") == 60
    assert fl.carbs_per_hour(180, "long", "run") == 80
    assert fl.carbs_per_hour(80, "moderate", "strength") == 20


def test_long_run_numbers():
    s = fl.session_fuel(120, "long", "run", temp_f=60, weight_kg=84)
    assert s["carbs_g_hr"] == 60
    assert s["carbs_total_g"] == 100 and s["gels"] == 4        # 100 min of fuelling after the first 20
    assert s["gel_every_min"] == 25
    assert s["fluid_ml_hr"] == 550                              # 0.8 L/h * 70%
    assert s["sodium_mg_hr"] == 500
    assert s["pre"][0]["carbs_g"] == 125                        # 1.5 g/kg
    assert s["post"]["protein_g"] == 35 and s["post"]["carbs_g"] == 100


def test_short_hard_class_stays_light():
    s = fl.session_fuel(45, "hard", "burn", weight_kg=102, indoor=True)
    assert s["carbs_g_hr"] == 0 and s["gels"] == 0
    assert len(s["pre"]) == 1 and s["pre"][0]["carbs_g"] == 50          # 0.5 g/kg with protein
    assert s["post"]["carbs_g"] == 60 and s["post"]["fluid_ml"] == 0
    tempo = fl.session_fuel(50, "hard", "run", weight_kg=84)
    assert tempo["carbs_g_hr"] == 0 and tempo["pre"][0]["carbs_g"] == 85   # a real pre-run meal


def test_gut_capacity_caps_high_carb_targets():
    untrained = fl.session_fuel(200, "long", "run", weight_kg=84)
    assert untrained["carbs_g_hr"] == 60 and untrained["gut_capped"]
    trained = fl.session_fuel(200, "long", "run", weight_kg=84, gut_capacity=75)
    assert trained["carbs_g_hr"] == 80 and not trained["gut_capped"]
    partly = fl.session_fuel(200, "long", "run", weight_kg=84, gut_capacity=55)
    assert partly["carbs_g_hr"] == 65 and partly["gut_capped"]


def test_heat_and_personal_sweat_raise_fluid():
    cool = fl.session_fuel(90, "moderate", "run", temp_f=50)
    hot = fl.session_fuel(90, "moderate", "run", temp_f=85)
    assert hot["fluid_ml_hr"] > cool["fluid_ml_hr"]
    mine = fl.session_fuel(90, "moderate", "run", temp_f=50, sweat=(1.4, "your tests"))
    assert mine["fluid_ml_hr"] == 900                          # capped at what the gut empties
    assert mine["loss_pct"] > 0 and mine["sweat_basis"] == "your tests"
    indoor = fl.session_fuel(60, "moderate", "ride", temp_f=20, indoor=True)
    assert indoor["temp_f"] == 72


def test_sweat_rate_math_and_personal_rate():
    # 2 lbs lost + 16 oz drunk over an hour ≈ 0.91 + 0.47 L
    assert fl.sweat_rate_l_hr(180, 178, 16, 60) == pytest.approx(1.38, abs=0.01)
    assert fl.sweat_rate_l_hr(180, 181, 0, 60) == 0.0
    tests = [{"sweat_l_hr": 1.0, "temp_f": 50}, {"sweat_l_hr": 1.6, "temp_f": 85}]
    assert fl.personal_sweat(tests, 55)[0] == 1.0
    assert fl.personal_sweat(tests, 88)[0] == 1.6
    rate, basis = fl.personal_sweat(tests, 68)                  # nothing within 12 °F: shifted mean
    assert 1.2 < rate < 1.5 and "adjusted" in basis
    assert fl.personal_sweat([], 60) is None


def test_gut_status_progression():
    today = date(2026, 12, 18)
    logs = [{"id": 1, "date": "2026-12-01", "minutes": 90, "carbs_g": 60, "gi": 5},
            {"id": 2, "date": "2026-12-08", "minutes": 120, "carbs_g": 100, "gi": 4}]
    g = fl.gut_status(logs, today)
    assert g["capacity_g_hr"] == 50 and g["next_g_hr"] == 60
    logs.append({"id": 3, "date": "2026-12-15", "minutes": 120, "carbs_g": 140, "gi": 2})
    g = fl.gut_status(logs, today)
    assert g["capacity_g_hr"] == 50 and g["next_g_hr"] == 60     # rough at 70 g/h: back off 10
    assert fl.gut_status([], today) == {"capacity_g_hr": None, "next_g_hr": None, "logs": []}


def test_food_totals_remaining_and_suggestions():
    target = {"cal": 2500, "protein": 200, "carbs": 300, "fat": 70}
    eaten = fl.totals([{"cal": 500, "protein": 40, "carbs": 60, "fat": 10}, {"cal": 300, "protein": 30, "carbs": 20, "fat": 12}])
    assert eaten == {"cal": 800, "protein": 70, "carbs": 80, "fat": 22}
    left = fl.remaining(target, eaten)
    assert left == {"cal": 1700, "protein": 130, "carbs": 220, "fat": 48}
    meals = [{"name": "Tiny snack", "type": "snack", "cal": 150, "protein": 5, "carbs": 20, "fat": 5},
             {"name": "Chicken rice bowl", "type": "Lunch", "cal": 650, "protein": 45, "carbs": 75, "fat": 14},
             {"name": "Steak dinner", "type": "Dinner", "cal": 900, "protein": 70, "carbs": 10, "fat": 55}]
    s = fl.suggest(meals, left, hour=12)                       # 3 meals left -> aim ~43 P / 73 C
    assert s["slot"] == "lunch" and s["meals"][0]["name"] == "Chicken rice bowl"
    assert fl.suggest(meals, {"cal": 50, "protein": 5, "carbs": 10, "fat": 0}, hour=20)["done"]


def test_clean_entry_validation():
    e = fl.clean_entry({"name": " Bagel ", "carbs": "50", "protein": 10, "fat": "2"})
    assert e["name"] == "Bagel" and e["cal"] == 258 and e["slot"] is None
    e = fl.clean_entry({"name": "Shake", "protein": 40, "carbs": 30, "fat": 5, "cal": 330, "servings": 2, "slot": "post"})
    assert e["name"] == "Shake ×2" and e["protein"] == 80 and e["cal"] == 660 and e["slot"] == "post"
    for bad in ({"name": ""}, {"name": "x"}, {"name": "x", "carbs": -1}, {"name": "x", "cal": "nan"},
                {"name": "x", "cal": 100, "servings": 50}, {"name": "x", "cal": 100, "date": "12/1"}):
        with pytest.raises(ValueError):
            fl.clean_entry(bad)


def test_catalog_flattens_every_plan_and_dedupes():
    meals = {"plans": {
        "p": {"type": "periodized", "label": "P", "days": {"easy": {"meals": [{"name": "Oats", "type": "Breakfast", "protein": 30, "carbs": 50, "fat": 8, "cal": 400}]}}},
        "c": {"type": "calendar", "label": "C", "days": [{"week": 1, "day": "Mon", "meals": [{"name": "oats", "protein": 1, "carbs": 1}]}]},
        "l": {"type": "library", "label": "L", "meals": [{"name": "Salmon", "type": "dinner", "p": 40, "c": 5, "f": 20}]}}}
    rec = {"meals": [{"name": "Choc milk", "protein": 20, "carbs": 50, "fat": 5, "cal": 330}]}
    cat = fl.catalog(meals, rec)
    assert [m["name"] for m in cat] == ["Oats", "Salmon", "Choc milk"]
    assert cat[1]["cal"] == 360 and cat[2]["type"] == "recovery"


def test_carb_load_and_race_plan():
    race = {"name": "City Marathon", "date": "2027-03-14", "distance": "Marathon"}
    loads = fl.carb_load_days(race, 84)
    assert sorted(loads) == ["2027-03-12", "2027-03-13"] and loads["2027-03-13"]["carbs_g"] == 840
    assert fl.carb_load_days({**race, "distance": "10K"}, 84) == {}
    assert fl.carb_load_days({**race, "distance": "Half Marathon"}, 84)["2027-03-13"]["g_per_kg"] == 7

    p = fl.race_plan(race, 84, date(2027, 3, 1), finish_s=4 * 3600)
    assert p["days_out"] == 13 and p["predicted"] and p["finish_min"] == 240
    assert p["during"]["carbs_g_hr"] == 60                     # no gut training logged: held at 60
    gels = p["during"]["gels"]
    assert gels[0] == {"minute": 25, "mile": 2.7} and gels[1]["minute"] == 50
    assert all(g["minute"] <= 230 for g in gels)
    assert p["breakfast"]["carbs_g"] == 170
    trained = fl.race_plan(race, 84, date(2027, 3, 1), finish_s=4 * 3600, gut_capacity=80)
    assert trained["during"]["carbs_g_hr"] == 80

    five_k = fl.race_plan({**race, "distance": "5K"}, 84, date(2027, 3, 1), finish_s=1500)
    assert five_k["during"]["carbs_g_hr"] == 0 and five_k["during"]["gels"] == [] and five_k["load_days"] == []
    assert fl.race_plan({**race, "date": "2027-01-01"}, 84, date(2027, 3, 1)) is None


def test_apply_carb_load_keeps_calories_consistent():
    day = {"macros": {"calories": 2800, "carbs_g": 312, "protein_g": 210, "fat_g": 80}, "timing": {}}
    out = fl.apply_carb_load(day, {"carbs_g": 840, "g_per_kg": 10, "days_out": 1})
    m = out["macros"]
    assert m["carbs_g"] == 840 and m["fat_g"] == 60 and m["protein_g"] == 180
    assert m["calories"] == 840 * 4 + 180 * 4 + 60 * 9
    assert out["timing"]["label"] == "Carb load" and out["carb_load"]["g_per_kg"] == 10


# ── Store + endpoints ────────────────────────────────────────────────────
@pytest.fixture
def authed(app_client, monkeypatch, tmp_path):
    stride, c = app_client
    monkeypatch.setattr(stride, "DATA_DIR", str(tmp_path))
    with stride.app.test_request_context():
        stride._set_token("access_token", "t")
    stride._cache.clear()
    return stride, c


def _seed_target(stride, day, cal=2500, p=200, c=300, f=70, kind="easy"):
    conn = stride._fuel_conn()
    conn.execute("INSERT OR REPLACE INTO fuel_targets VALUES (?,?,?,?,?,?,?)", (day, kind, "Easy", cal, p, c, f))
    conn.commit()
    conn.close()


def test_food_log_round_trip(authed):
    stride, c = authed
    today = datetime.now().strftime("%Y-%m-%d")
    _seed_target(stride, today)
    assert c.post("/api/food/log", json={"name": ""}).status_code == 400
    assert c.post("/api/food/log", json={"name": "x", "carbs": "lots"}).status_code == 400
    r = c.post("/api/food/log", json={"name": "Oats", "protein": 30, "carbs": 60, "fat": 8, "slot": "breakfast"})
    assert r.status_code == 200
    entry = r.get_json()["entry"]
    c.post("/api/food/log", json={"name": "Shake", "protein": 40, "carbs": 10, "fat": 2})
    d = c.get(f"/api/food/day?date={today}").get_json()
    assert d["eaten"]["protein"] == 70 and d["left"]["protein"] == 130 and len(d["entries"]) == 2
    assert d["progress"]["protein"] == 0.35 and "suggest" in d
    assert c.delete(f"/api/food/log/{entry['id']}").status_code == 200
    assert c.delete(f"/api/food/log/{entry['id']}").status_code == 404
    assert c.get(f"/api/food/day?date={today}").get_json()["eaten"]["protein"] == 40
    assert c.get("/api/food/day?date=nope").status_code == 400
    foods = c.get("/api/food/foods").get_json()
    assert [f["name"] for f in foods["recent"]] == ["Shake"]


def test_recent_foods_fold_servings(authed):
    stride, c = authed
    c.post("/api/food/log", json={"name": "Shake", "protein": 40, "carbs": 10, "fat": 2, "servings": 2})
    c.post("/api/food/log", json={"name": "Shake", "protein": 40, "carbs": 10, "fat": 2})
    rec = c.get("/api/food/foods").get_json()["recent"]
    assert len(rec) == 1 and rec[0]["count"] == 2 and rec[0]["protein"] == 40


def test_trend_scores_finished_days(authed):
    stride, c = authed
    today = datetime.now().date()
    y1, y2 = (today - timedelta(days=1)).isoformat(), (today - timedelta(days=2)).isoformat()
    _seed_target(stride, y1, kind="long", c=480)
    _seed_target(stride, y2, kind="easy", c=240)
    conn = stride._fuel_conn()
    import fuel_lab
    now = datetime.now()
    fuel_lab.add_food(conn, {"name": "a", "cal": 2400, "protein": 195, "carbs": 450, "fat": 60}, y1, now)
    fuel_lab.add_food(conn, {"name": "b", "cal": 1800, "protein": 150, "carbs": 230, "fat": 50}, y2, now)
    conn.close()
    t = c.get("/api/food/trend?days=7").get_json()
    s = t["summary"]
    assert s["days_logged"] == 2 and s["days_scored"] == 2 and s["on_target"] == 1   # 75% protein misses
    assert s["carbs_hard_vs_easy"] == {"hard": 450, "easy": 230}
    assert len(t["days"]) == 7


def test_sweat_and_gut_endpoints(authed):
    stride, c = authed
    assert c.post("/api/fuel/sweat", json={"minutes": 60, "pre_lbs": 180}).status_code == 400
    assert c.post("/api/fuel/sweat", json={"minutes": 60, "pre_lbs": 180, "post_lbs": 160}).status_code == 400
    r = c.post("/api/fuel/sweat", json={"minutes": 60, "pre_lbs": 180, "post_lbs": 178, "fluid_oz": 16, "temp_f": 70})
    assert r.status_code == 200 and r.get_json()["entry"]["sweat_l_hr"] == pytest.approx(1.38, abs=0.01)
    s = c.get("/api/fuel/sweat").get_json()
    assert len(s["tests"]) == 1 and s["rate_l_hr"] == pytest.approx(1.38, abs=0.01)
    assert c.post("/api/fuel/gut", json={"minutes": 90, "carbs_g": 75, "gi": 9}).status_code == 400
    assert c.post("/api/fuel/gut", json={"minutes": 90, "carbs_g": 75, "gi": 5}).status_code == 200
    g = c.get("/api/fuel/gut").get_json()
    assert g["capacity_g_hr"] == 50 and g["next_g_hr"] == 60
    gid = g["logs"][0]["id"]
    assert c.delete(f"/api/fuel/gut/{gid}").status_code == 200
    assert c.delete("/api/fuel/bogus/1").status_code == 404


def test_plan_days_get_session_fuel_and_carb_load(authed, monkeypatch, tmp_path):
    stride, c = authed
    today = datetime.now()
    tomorrow = (today + timedelta(days=1)).strftime("%Y-%m-%d")
    race_day = (today + timedelta(days=3)).strftime("%Y-%m-%d")
    (tmp_path / "race.json").write_text(json.dumps({"name": "Half", "date": race_day, "distance": "Half Marathon"}))
    monkeypatch.setattr(stride, "fetch_all_runs", lambda: [])
    monkeypatch.setattr(stride, "fetch_runna_events", lambda now, **k: ([{"date": tomorrow, "title": "Long Run 10 mi",
                                                                          "day_type": "long", "miles": 10.0}], "ok"))
    monkeypatch.setattr(stride, "_peloton_for_open_day", lambda *a: None)
    with stride.app.test_request_context():
        days, _, _ = stride.build_plan_days(with_peloton=True)
    tm = next(d for d in days if d["date"] == tomorrow)
    sf = tm["session_fuel"][0]
    assert sf["title"] == "Long Run 10 mi" and sf["minutes"] == 105 and sf["carbs_g_hr"] == 60
    loads = [d for d in days if d.get("carb_load")]
    assert [d["date"] for d in loads] == [(today + timedelta(days=k)).strftime("%Y-%m-%d") for k in (1, 2)]
    kg = float(stride._read_env("ATHLETE_WEIGHT_LBS", "185")) * 0.4536
    assert tm["macros"]["carbs_g"] >= 7 * kg - 10 and tm["timing"]["label"] == "Carb load"
    rd = next(d for d in days if d["date"] == race_day)
    assert rd["race_day"]["name"] == "Half" and rd["timing"]["label"] == "Race day"
    # Past days and today were saved as targets for the trend
    conn = stride._fuel_conn()
    saved = {r[0] for r in conn.execute("SELECT date FROM fuel_targets")}
    conn.close()
    assert today.strftime("%Y-%m-%d") in saved and tomorrow not in saved


def test_race_fuel_endpoint(authed, tmp_path, monkeypatch):
    stride, c = authed
    assert c.get("/api/fuel/race").get_json() == {"plan": None}
    day = (datetime.now() + timedelta(days=20)).strftime("%Y-%m-%d")
    (tmp_path / "race.json").write_text(json.dumps({"name": "M", "date": day, "distance": "Marathon"}))
    monkeypatch.setattr(stride, "fetch_runs_only", lambda: [])
    p = c.get("/api/fuel/race").get_json()["plan"]
    assert p["race"]["name"] == "M" and p["days_out"] == 20 and len(p["load_days"]) == 2
    assert not p["predicted"] and p["finish_min"] == 262


def test_recovery_window(authed, monkeypatch):
    stride, c = authed
    now = datetime(2026, 12, 18, 10, 0)
    monkeypatch.setattr(stride, "_feature_now", lambda: now)
    assert c.get("/api/fuel/recovery").get_json() == {"active": False}
    conn = stride._fuel_conn()
    conn.execute("INSERT INTO garmin_activities (activity_id, start_local, date, type_key, name, duration_s, distance_m, avg_hr) "
                 "VALUES (1, '2026-12-18 08:30:00', '2026-12-18', 'running', 'Long run', 4800, 16000, 145)")
    conn.commit()
    conn.close()
    r = c.get("/api/fuel/recovery").get_json()
    assert r["active"] and r["urgency"] == "critical" and r["window_closes_in"] == 20
    assert r["targets"]["protein_g"] > 0 and r["activity"]["ended"] == "09:50" and not r["done"]
    monkeypatch.setattr(stride, "_feature_now", lambda: datetime(2026, 12, 18, 12, 30))
    assert c.get("/api/fuel/recovery").get_json() == {"active": False}


def test_review_edge_cases(authed):
    stride, c = authed
    # Non-object JSON bodies are 400s, not 500s
    assert c.post("/api/food/log", json=["x"]).status_code == 400
    assert c.post("/api/fuel/sweat", json="x").status_code == 400
    # Compact dates are refused rather than stored out of order
    assert c.post("/api/fuel/gut", json={"minutes": 90, "carbs_g": 60, "gi": 4, "date": "20261218"}).status_code == 400
    # A stray "×." in a name doesn't break the recent list
    c.post("/api/food/log", json={"name": "Coffee ×.", "cal": 5})
    assert c.get("/api/food/foods").status_code == 200
    # Future days don't trigger a plan build
    monkey = []
    stride_build = stride.build_plan_days
    stride.build_plan_days = lambda **k: monkey.append(1) or stride_build(**k)
    try:
        future = (datetime.now() + timedelta(days=3)).strftime("%Y-%m-%d")
        assert c.get(f"/api/food/day?date={future}").get_json()["target"] is None and not monkey
    finally:
        stride.build_plan_days = stride_build


def test_sport_sweat_and_meal_normalising():
    assert fl.sport_sweat((1.2, "your tests"), "strength") == (0.66, "your tests, scaled for strength")
    assert fl.sport_sweat((1.2, "x"), "run") == (1.2, "x")
    assert fl.sport_sweat(None, "burn") is None
    m = fl.normalize_meal({"name": " Shake ", "protein": "40", "carbs": 30, "calories": 320, "urgency": ["critical"]})
    assert m["cal"] == 320 and m["fat"] == 0 and m["urgency"] == ["critical"] and m["name"] == "Shake"
    assert fl.normalize_meal({"name": "No macros", "cal": 100}) is None


def test_targets_saved_only_from_full_builds(authed, monkeypatch):
    stride, c = authed
    monkeypatch.setattr(stride, "fetch_all_runs", lambda: [])
    monkeypatch.setattr(stride, "fetch_runna_events", lambda now, **k: ([], "ok"))
    with stride.app.test_request_context():
        stride.build_plan_days(with_peloton=False)
    conn = stride._fuel_conn()
    assert conn.execute("SELECT COUNT(*) FROM fuel_targets").fetchone()[0] == 0
    conn.close()


def test_health_export_parse_and_totals():
    import sqlite3
    import fuel_lab
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    fuel_lab.ensure(conn)
    body = {"data": {"metrics": [
        {"name": "dietary_energy", "units": "kcal", "data": [
            {"date": "2026-12-21 22:00:00 -0600", "qty": 450, "source": "Lose It!", "externalUUID": "a", "foodType": "Oats", "foodMeal": "Breakfast"},
            {"date": "2026-12-21 22:00:00 -0600", "qty": 100, "source": "Lose It!", "externalUUID": "b", "foodType": "Honey"}]},
        {"name": "sodium", "units": "mg", "data": [{"date": "2026-12-21 08:15:00 -0600", "qty": 600, "source": "Lose It!"}]},
        {"name": "step_count", "units": "count", "data": [{"date": "2026-12-21 08:15:00 -0600", "qty": 9}]},
    ]}}
    rows = fuel_lab.parse_health_export(body)
    assert len(rows) == 3
    fuel_lab.save_health(conn, rows)
    fuel_lab.save_health(conn, rows)   # re-sent window is idempotent
    t = fuel_lab.health_totals(conn, "2026-12-21")
    assert t["cal"] == 550 and t["sodium_mg"] == 600   # same-time samples both count
    assert {f["food"] for f in fuel_lab.health_foods(conn, "2026-12-21")} >= {"Oats", "Honey"}
