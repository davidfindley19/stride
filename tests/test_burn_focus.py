from datetime import date, timedelta

from flask import Flask

from garmin import focus, plan, routes
from garmin.sync import connect

# Template: Burn Mon/Tue/Thu/Fri, structured Zwift Wed, Z2 Zwift Sat, long run Sun
MON = date(2026, 12, 7)
TUE, WED, THU, FRI, SAT, SUN = (MON + timedelta(days=i) for i in range(1, 7))
BURN = {"sport": "burn", "title": "Burn Boot Camp", "minutes": 45}


def _setup():
    pl = plan.load_plan()
    pl["week"]["Fri"] = [BURN]
    pl["end"] = "2027-03-07"
    plan.save_plan(pl)


def _day(d):
    return plan.sessions_for(plan.load_plan(), d)


def test_lower_tuesday_moves_structured_ride_after_upper_friday():
    _setup()
    for d, k in [(MON, "upper"), (TUE, "lower"), (THU, "full"), (FRI, "upper")]:
        focus.set_focus(d, k, today=MON)
    wed, sat = _day(WED), _day(SAT)
    assert "Zone 2" in wed[0]["title"] and wed[0]["auto"] and "Lower body" in wed[0]["why"]
    assert "structured" in sat[0]["title"].lower() and "Sat" not in sat[0]["why"]
    assert focus.is_auto_day(plan.load_plan(), WED)


def test_no_fresh_day_means_downgrade():
    _setup()
    for d, k in [(MON, "lower"), (TUE, "hiit"), (THU, "lower"), (FRI, "hiit")]:
        focus.set_focus(d, k, today=MON)
    wed, sat = _day(WED), _day(SAT)
    assert "Zone 2" in wed[0]["title"] and "stays easy" in wed[0]["why"]
    assert sat[0]["title"] == "Zwift endurance ride, Zone 2" and not sat[0].get("auto")


def test_unknown_focus_is_conservative_then_refills():
    _setup()
    focus.apply(today=MON)                      # Tue Burn has no focus yet
    assert "Zone 2" in _day(WED)[0]["title"]
    focus.set_focus(TUE, "core", today=MON)     # now posted: Wed gets intensity back
    assert "structured" in _day(WED)[0]["title"].lower()
    assert not plan.is_overridden(plan.load_plan(), WED)


def test_manual_day_wins():
    _setup()
    mine = [{"sport": "ride", "title": "Zwift structured workout", "minutes": 60}]
    plan.set_day(WED, mine, today=MON)
    focus.set_focus(TUE, "lower", today=MON)
    assert _day(WED) == mine


def test_upper_gap_adds_peloton_and_two_lowers_skip_legs():
    _setup()
    for d, k in [(MON, "lower"), (TUE, "core"), (THU, "hiit"), (FRI, "core")]:
        focus.set_focus(d, k, today=MON)
    added = [s for d in (WED, SAT, SUN) for s in _day(d) if s["sport"] == "strength"]
    assert len(added) == 1 and added[0]["target"] == "upper"
    focus.set_focus(FRI, "upper", today=MON)
    assert not [s for d in (WED, SAT, SUN) for s in _day(d) if s["sport"] == "strength"]


def test_low_readiness_softens_today():
    _setup()
    focus.set_focus(TUE, "core", today=MON)
    focus.apply(today=WED, readiness_call="rest")
    assert "Recovery is low" in _day(WED)[0]["why"]
    focus.apply(today=WED, readiness_call="go")
    assert "structured" in _day(WED)[0]["title"].lower()


def test_week_status_rolling_and_runna_flag(tmp_path):
    _setup()
    conn = connect(tmp_path / "s.db")
    focus.set_focus(FRI, "lower", today=THU)
    extra = {str(SAT): [{"sport": "run", "title": "Tempo run", "minutes": 50, "source": "runna", "key": True}]}
    ws = plan.week_status(conn, today=THU, extra=extra, start=THU)
    assert ws["days"][0]["date"] == str(THU) and ws["days"][0]["dow"] == "Thu" and len(ws["days"]) == 7
    assert ws["days"][4]["dow"] == "Mon"
    assert ws["days"][-1]["date"] == str(THU + timedelta(days=6))   # crosses into next week
    fri = next(d for d in ws["days"] if d["date"] == str(FRI))
    sat = next(d for d in ws["days"] if d["date"] == str(SAT))
    assert fri["focus"] == "lower" and fri["sessions"][0]["focus_label"] == "Lower body"
    run = next(s for s in sat["sessions"] if s.get("source") == "runna")
    assert "heavy" in run["flag"]


def test_focus_route(tmp_path, monkeypatch):
    monkeypatch.setenv("STRIDE_DB", str(tmp_path / "s.db"))
    connect(tmp_path / "s.db").close()
    app = Flask(__name__)
    app.register_blueprint(routes.garmin_bp)
    c = app.test_client()
    assert c.post("/api/plan/focus", json={"date": "x", "focus": "lower"}).status_code == 400
    assert c.post("/api/plan/focus", json={"date": "2026-12-08", "focus": "legs-day"}).status_code == 400
    r = c.post("/api/plan/focus", json={"date": "2026-12-08", "focus": "lower"}).get_json()
    assert r["focus_label"] == "Lower body"
    assert c.post("/api/plan/focus", json={"date": "2026-12-08", "focus": None}).get_json()["focus"] is None
    assert c.get("/api/plan/week?rolling=1").get_json()["rolling"] is True
    p = c.get("/api/plan").get_json()
    p["focus_types"][0]["label"] = "Legs + glutes"
    assert c.post("/api/plan", json={"week": p["week"], "focus_types": p["focus_types"]}).status_code == 200
    assert c.get("/api/plan").get_json()["focus_types"][0]["label"] == "Legs + glutes"


def test_dropped_key_session_suggests_days_and_adds():
    _setup()
    focus.set_focus(MON, "full", today=MON)
    plan.set_day(TUE, [{"sport": "run", "title": "Easy run", "minutes": 30, "optional": True}], today=MON)
    plan.set_day(WED, [BURN], today=MON)                    # Burn moved Tue -> Wed, ride gone
    out = focus.dropped(plan.load_plan(), MON)
    assert len(out) == 1 and out[0]["session"]["title"] == "Zwift structured workout"
    assert out[0]["slots"][0]["date"] == str(TUE)           # day after Full body, before any Burn
    focus.add_session(TUE, out[0]["session"], today=MON)
    assert [s["sport"] for s in _day(TUE)] == ["run", "ride"]
    assert focus.dropped(plan.load_plan(), MON) == []


def test_dropped_skip_and_auto_changes_dont_count():
    _setup()
    focus.set_focus(TUE, "lower", today=MON)                # auto-fill softens Wed: not "dropped"
    assert focus.dropped(plan.load_plan(), MON) == []
    plan.set_day(SUN, [], today=MON)                        # long run removed by hand
    out = focus.dropped(plan.load_plan(), MON)
    assert out and out[0]["session"]["sport"] == "run"
    focus.dismiss(out[0]["week"], out[0]["session"]["title"])
    assert focus.dropped(plan.load_plan(), MON) == []


def test_dropped_routes(tmp_path, monkeypatch):
    monkeypatch.setenv("STRIDE_DB", str(tmp_path / "s.db"))
    connect(tmp_path / "s.db").close()
    app = Flask(__name__)
    app.register_blueprint(routes.garmin_bp)
    c = app.test_client()
    assert c.get("/api/plan/dropped").status_code == 200
    assert c.post("/api/plan/dropped", json={"action": "nope"}).status_code == 400
    assert c.post("/api/plan/refresh").get_json()["ok"] is True


def test_moved_ride_stays_after_source_day_passes():
    """Wed's structured ride moved to Sat must still be on Sat once Wed is past."""
    _setup()
    for d, k in [(MON, "upper"), (TUE, "lower"), (THU, "full"), (FRI, "upper")]:
        focus.set_focus(d, k, today=MON)
    assert "structured" in _day(SAT)[0]["title"].lower()
    focus.apply(today=THU)
    sat = _day(SAT)
    assert "structured" in sat[0]["title"].lower() and "Moved here from Wed" in sat[0]["why"]
    assert "Zone 2" in _day(WED)[0]["title"]
