from datetime import date, timedelta

from flask import Flask

from garmin import plan, routes
from garmin.sync import connect

TUE = date(2026, 12, 1)
BURN = {"sport": "burn", "title": "Burn Boot Camp", "minutes": 45}


def test_override_moves_burn(tmp_path):
    conn = connect(tmp_path / "s.db")
    tue_rest = [s for s in plan.DEFAULT_PLAN["week"]["Tue"] if s["sport"] != "burn"]
    plan.set_day(TUE, tue_rest, today=TUE)
    plan.set_day(TUE + timedelta(days=1), plan.DEFAULT_PLAN["week"]["Wed"] + [BURN], today=TUE)
    ws = plan.week_status(conn, TUE)
    days = {d["dow"]: d for d in ws["days"]}
    assert [s["sport"] for s in days["Tue"]["sessions"]] == ["run"]
    assert days["Tue"]["changed"] and not days["Thu"]["changed"]
    assert [s["sport"] for s in days["Wed"]["sessions"]] == ["ride", "burn"]
    assert [s["sport"] for s in days["Thu"]["sessions"]] == ["burn"]   # template untouched
    plan.set_day(TUE, None, today=TUE)
    assert not plan.is_overridden(plan.load_plan(), TUE)
    assert plan.load_plan()["week"]["Tue"][0]["sport"] == "burn"


def test_old_overrides_pruned():
    plan.set_day(date(2026, 9, 1), [], today=date(2026, 9, 1))
    plan.set_day(TUE, [], today=TUE)
    assert list(plan.load_plan()["overrides"]) == [str(TUE)]


def test_day_route(tmp_path, monkeypatch):
    monkeypatch.setenv("STRIDE_DB", str(tmp_path / "s.db"))
    connect(tmp_path / "s.db").close()
    app = Flask(__name__)
    app.register_blueprint(routes.garmin_bp)
    c = app.test_client()
    assert c.post("/api/plan/day", json={"date": "nope", "sessions": []}).status_code == 400
    assert c.post("/api/plan/day", json={"date": "2026-12-02", "sessions": [{"sport": "yoga", "title": "x"}]}).status_code == 400
    r = c.post("/api/plan/day", json={"date": "2026-12-02", "sessions": [BURN]}).get_json()
    assert r["changed"] and r["sessions"][0]["sport"] == "burn"
    assert c.post("/api/plan/day", json={"date": "2026-12-02", "sessions": None}).get_json()["changed"] is False
