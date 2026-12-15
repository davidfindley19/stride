from datetime import date, timedelta

from flask import Flask

from garmin import brief, plan, routes, training
from garmin.sync import connect, upsert_recovery

THU = date(2026, 11, 12)          # a Thursday inside the default block
MON = THU - timedelta(days=3)


def add(conn, aid, d, type_key, name="Activity", minutes=40, load=20, hour="08:30"):
    conn.execute(
        "INSERT INTO garmin_activities (activity_id, start_local, date, type_key, name, duration_s, training_load) "
        "VALUES (?,?,?,?,?,?,?)", (aid, f"{d} {hour}:00", str(d), type_key, name, minutes * 60, load))


def test_categorize():
    c = training.categorize
    assert c("indoor_cardio", "Cardio") == "burn"
    assert c("strength_training", "Cardio") == "burn"          # Burn mislogged as strength
    assert c("strength_training", "20 min Chest & Back Strength") == "strength"
    assert c("virtual_ride", "Watopia") == "ride"
    assert c("treadmill_running") == "run"
    assert c("walking", "Dallas County Walking") is None
    assert c("pickleball") == "other"


def test_load_series_and_volume(tmp_path):
    conn = connect(tmp_path / "s.db")
    for i in range(35):
        add(conn, i, THU - timedelta(days=i), "indoor_cardio", "Cardio", 45, 20)
    add(conn, 999, THU, "walking", "Walk", 60, 5)
    ls = training.load_series(conn, 28, THU)
    assert ls["status"] == "steady" and abs(ls["ratio"] - 1.0) < 0.15
    vol = training.weekly_volume(conn, 4, THU)
    this_week = vol["weeks"][-1]
    assert this_week["week_start"] == str(MON)
    assert this_week["burn"] == 4 * 45 and this_week["other"] == 0   # walking excluded


def test_load_needs_history(tmp_path):
    conn = connect(tmp_path / "s.db")
    add(conn, 1, THU, "running", "Run", 30, 50)
    assert training.load_series(conn, 14, THU)["status"] == "building"


def test_week_status_done_missed_swapped(tmp_path):
    conn = connect(tmp_path / "s.db")
    add(conn, 1, MON, "indoor_cardio", "Cardio")                          # Mon Burn: done
    add(conn, 2, MON + timedelta(days=2), "running", "Easy run", 25)      # Wed Zwift -> run: swapped
    add(conn, 3, THU, "virtual_ride", "Zwift", 60)                        # Thu: extra ride; Burn still today
    ws = plan.week_status(conn, THU)
    days = {d["dow"]: d for d in ws["days"]}
    assert days["Mon"]["sessions"][0]["status"] == "done"
    assert days["Tue"]["sessions"][0]["status"] == "missed"
    assert days["Tue"]["sessions"][1]["status"] == "skipped"            # optional run
    assert days["Wed"]["sessions"][0]["status"] == "swapped"
    assert days["Thu"]["sessions"][0]["status"] == "today"
    assert [a["sport"] for a in days["Thu"]["extras"]] == ["ride"]
    assert days["Sat"]["sessions"][0]["status"] == "upcoming"
    assert (ws["completed"], ws["key_done"]) == (2, 1)
    s = plan.today_summary(conn, THU)
    assert "Burn Boot Camp" in s and "Also done today: Ride 60 min" in s


def test_outside_block_has_no_sessions(tmp_path):
    conn = connect(tmp_path / "s.db")
    ws = plan.week_status(conn, date(2026, 8, 5))
    assert ws["in_block"] is False and all(not d["sessions"] for d in ws["days"])


def test_brief_uses_plan_and_weekly_digest(tmp_path, monkeypatch):
    conn = connect(tmp_path / "s.db")
    upsert_recovery(conn, str(THU), hrv_status="BALANCED", sleep_score=80, bb_max=75)
    add(conn, 1, THU, "indoor_cardio", "Cardio")
    prompts = []
    monkeypatch.setattr(brief, "read_env", lambda k, d="": "sk-test")
    monkeypatch.setattr(brief, "_call_claude", lambda p, k: prompts.append(p) or "ok")
    brief.get_brief(conn, THU)
    assert "Burn Boot Camp continues" in prompts[0]
    assert "Burn Boot Camp (45 min) - done" in prompts[0]
    out = brief.get_weekly(conn, THU)
    again = brief.get_weekly(conn, THU)
    assert out["source"] == "ai" and again["cached"] and len(prompts) == 2
    monkeypatch.setattr(brief, "read_env", lambda k, d="": "")
    fb = brief.get_weekly(conn, THU, force=True)
    assert fb["source"] == "rules" and "planned sessions done" in fb["text"]


def test_plan_routes(tmp_path, monkeypatch):
    monkeypatch.setenv("STRIDE_DB", str(tmp_path / "s.db"))
    connect(tmp_path / "s.db").close()
    app = Flask(__name__)
    app.register_blueprint(routes.garmin_bp)
    c = app.test_client()
    assert c.get("/api/plan").get_json()["week"]["Mon"][0]["sport"] == "burn"
    assert c.post("/api/plan", json={"week": {"Funday": []}}).status_code == 400
    assert c.post("/api/plan", json={"week": {"Mon": [{"sport": "yoga", "title": "x"}]}}).status_code == 400
    new = {"week": {**plan.DEFAULT_PLAN["week"], "Fri": [{"sport": "ride", "title": "Zwift easy", "minutes": 40}]}}
    assert c.post("/api/plan", json=new).get_json()["week"]["Fri"][0]["title"] == "Zwift easy"
    assert c.get("/api/plan/week").status_code == 200
    assert c.get("/api/training/load").get_json()["status"] == "building"
    assert len(c.get("/api/training/volume?weeks=6").get_json()["weeks"]) == 6
