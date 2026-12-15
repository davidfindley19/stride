"""Passcode gate, Strava shoes, Garmin burn, HR-zone efforts."""
from datetime import datetime, timedelta

import fuel
from garmin.sync import connect, upsert_calories

LAN = {"REMOTE_ADDR": "192.168.50.20"}


def _unlocked(stride):
    with stride.app.test_request_context():
        stride._set_token("access_token", "t")


def test_passcode_gate(app_client, monkeypatch):
    stride, c = app_client
    _unlocked(stride)
    assert c.get("/api/version", environ_base=LAN).status_code == 200      # gate off without a passcode
    monkeypatch.setenv("STRIDE_PASSCODE", "246810")
    assert c.get("/api/race/plan").status_code == 200                       # the Mac itself: never asked
    r = c.get("/api/race/plan", environ_base=LAN)
    assert r.status_code == 401 and r.get_json()["error"] == "locked"
    r = c.get("/display", environ_base=LAN)
    assert r.status_code == 302 and "/unlock?next=/display" in r.headers["Location"]
    assert c.get("/api/version", environ_base=LAN).status_code == 200       # open: the display's probe
    assert c.get("/api/race/plan?key=246810", environ_base=LAN).status_code == 200   # Shortcuts
    assert c.get("/api/race/plan", headers={"X-Stride-Key": "246810"}, environ_base=LAN).status_code == 200
    assert c.post("/unlock", data={"passcode": "nope", "next": "/"}, environ_base=LAN).status_code == 401
    r = c.post("/unlock", data={"passcode": "246810", "next": "//evil.example"}, environ_base=LAN)
    assert r.status_code == 302 and r.headers["Location"].endswith("/")
    assert c.get("/api/race/plan", environ_base=LAN).status_code == 200     # trusted now
    monkeypatch.setenv("STRIDE_PASSCODE", "135799")                         # new code: signed out
    assert c.get("/api/race/plan", environ_base=LAN).status_code == 401


def test_unlock_rate_limited(app_client, monkeypatch):
    stride, c = app_client
    monkeypatch.setenv("STRIDE_PASSCODE", "246810")
    stride._unlock_fails.clear()
    for _ in range(5):
        c.post("/unlock", data={"passcode": "0000"}, environ_base=LAN)
    r = c.post("/unlock", data={"passcode": "246810"}, environ_base=LAN)
    assert r.status_code == 401 and b"Too many tries" in r.data


def test_cross_site_logout_refused(app_client):
    stride, c = app_client
    _unlocked(stride)
    c.get("/logout", headers={"Sec-Fetch-Site": "cross-site"})
    with stride.app.test_request_context():
        assert stride._get_token("access_token") == "t"


def test_shoes_from_strava_gear(app_client, monkeypatch):
    stride, c = app_client
    _unlocked(stride)
    monkeypatch.setattr(stride, "DATA_DIR", str(c.application.root_path) + "/nonexistent")
    today = datetime.now().strftime("%Y-%m-%d")
    acts = [{"id": 1, "type": "Run", "gear_id": "g1", "distance": 8046.72, "start_date_local": today + "T07:00:00Z"},
            {"id": 2, "type": "Ride", "gear_id": "b9", "distance": 30000, "start_date_local": today + "T09:00:00Z"},
            {"id": 3, "type": "Run", "gear_id": "g2", "distance": 5000, "start_date_local": "2025-03-01T07:00:00Z"}]
    gear = {"g1": {"name": "Saucony Ride 19", "distance": 182062, "retired": False, "primary": True},
            "g2": {"name": "Old Pegasus", "distance": 700000, "retired": True}}
    monkeypatch.setattr(stride, "fetch_all_runs", lambda: acts)
    monkeypatch.setattr(stride, "fetch_runs_only", lambda: [a for a in acts if a["type"] == "Run"])
    monkeypatch.setattr(stride, "_strava_gear", lambda gid: gear.get(gid))
    shoes = c.get("/api/shoes").get_json()["shoes"]
    assert [s["name"] for s in shoes] == ["Saucony Ride 19", "Old Pegasus"]          # bikes skipped, retired last
    s = shoes[0]
    assert s["total_miles"] == 113.1 and s["miles_30d"] == 5.0 and s["alert_status"] == "ok" and s["primary"]


def test_garmin_burn_measured_and_estimated(app_client, monkeypatch, tmp_path):
    stride, _ = app_client
    conn = connect(tmp_path / "s.db")
    now = datetime.now()
    for back in range(0, 15):
        d = (now - timedelta(days=back)).strftime("%Y-%m-%d")
        upsert_calories(conn, {"calendarDate": d, "calories": {"burnedTotal": 3000, "burnedActive": 500 + back, "burnedResting": 2400}})
    conn.commit(); conn.close()
    monkeypatch.setattr(stride, "fetch_all_runs", lambda: [])
    monkeypatch.setattr(stride, "fetch_runna_events", lambda now, **k: ([], "ok"))
    stride._cache.clear()
    with stride.app.test_request_context():
        days, _, _ = stride.build_plan_days(with_peloton=False)
    past = next(d for d in days if d["is_past"])
    today = next(d for d in days if d["is_today"])
    future = days[-1]
    assert past["burn"] == {"kcal": 3000, "kind": "measured"}
    assert today["burn"]["kind"] == "so_far"
    assert future["burn"]["kind"] == "estimate" and future["burn"]["kcal"] >= 2400


def test_burn_estimate_counts_training_once():
    bmr = 1850
    assert fuel.tdee_for_day(bmr, "rest") == round(bmr * fuel.BASE_MULTIPLIER)
    assert fuel.tdee_for_day(bmr, "long") - fuel.tdee_for_day(bmr, "rest") == fuel.EXTRA_BURN["long"]


def test_hr_effort_uses_watch_zones(monkeypatch):
    monkeypatch.setattr(fuel, "HR_FLOORS", [95, 114, 133, 152, 171])
    assert fuel.classify_day(3.0, 145, 1800) == "easy"       # zone 3, short: easy (was hard at 75% of max)
    assert fuel.classify_day(6.0, 145, 3600) == "moderate"
    assert fuel.classify_day(4.0, 158, 2000) == "hard"        # zone 4
    assert fuel._classify_cardio(105, 7200) != "long"          # gentle 2h hike isn't a long day
    assert fuel._classify_cardio(140, 7200) == "long"


def test_passcode_redacted_from_request_log(app_client):
    import logging
    stride, _ = app_client
    rec = logging.LogRecord("werkzeug", logging.INFO, __file__, 1,
                            '%s - - [%s] "%s" %s %s', ("192.168.50.20", "now", "GET /api/today.txt?key=246810&x=1 HTTP/1.1", "200", "-"), None)
    stride._RedactKey().filter(rec)
    assert "246810" not in rec.getMessage() and "key=***&x=1" in rec.getMessage()


def test_siri_reads_distances_as_words():
    import siri
    assert siri._spoken("3.5mi Easy Run, 37 min. 400s into 200s, 3.4 mi. 5km") == \
        "3.5 miles Easy Run, 37 min. 400s into 200s, 3.4 miles. 5 kilometres"


def test_wrong_keys_are_rate_limited_too(app_client, monkeypatch):
    stride, c = app_client
    _unlocked(stride)
    monkeypatch.setenv("STRIDE_PASSCODE", "246810")
    stride._unlock_fails.clear()
    for guess in ("1", "2", "3", "4", "é"):                      # non-ASCII guess must not 500
        assert c.get(f"/api/race/plan?key={guess}", environ_base=LAN).status_code == 401
    assert c.get("/api/race/plan?key=246810", environ_base=LAN).status_code == 401   # locked out now
    other = {"REMOTE_ADDR": "192.168.50.21"}
    assert c.get("/api/race/plan?key=246810", environ_base=other).status_code == 200  # others unaffected
    stride._unlock_fails.clear()
    for i in range(30):                                          # guessing from many addresses
        c.get("/api/race/plan?key=0", environ_base={"REMOTE_ADDR": f"10.0.0.{i}"})
    assert c.get("/api/race/plan?key=246810", environ_base=other).status_code == 401
    stride._unlock_fails.clear()


def test_unlock_next_cannot_leave_the_site(app_client, monkeypatch):
    stride, c = app_client
    monkeypatch.setenv("STRIDE_PASSCODE", "246810")
    stride._unlock_fails.clear()
    r = c.post("/unlock", data={"passcode": "246810", "next": "/\\evil.example"}, environ_base=LAN)
    assert r.status_code == 302 and r.headers["Location"] in ("/", "http://localhost/")


def test_unlock_next_rejects_control_characters(app_client, monkeypatch):
    stride, c = app_client
    monkeypatch.setenv("STRIDE_PASSCODE", "246810")
    stride._unlock_fails.clear()
    for bad in ("/\t/evil.example", "/\n/evil.example", "/ /x", "//evil.example", "https://evil.example"):
        assert stride._safe_next(bad) == "/"
    assert stride._safe_next("/display?x=1") == "/display?x=1"
    r = c.get("/unlock?next=/%09/evil.example")           # the Mac itself: straight through
    assert r.status_code == 302 and "evil" not in r.headers["Location"]


def test_key_never_lands_in_next(app_client, monkeypatch):
    stride, c = app_client
    monkeypatch.setenv("STRIDE_PASSCODE", "246810")
    stride._key_fails.clear()
    r = c.get("/display?key=1357&mode=dark", environ_base=LAN)
    assert r.status_code == 302 and "1357" not in r.headers["Location"] and "mode%3Ddark" in r.headers["Location"]
    stride._key_fails.clear()


def test_stale_shortcut_key_does_not_block_the_unlock_form(app_client, monkeypatch):
    stride, c = app_client
    monkeypatch.setenv("STRIDE_PASSCODE", "246810")
    stride._key_fails.clear(); stride._unlock_fails.clear()
    for _ in range(6):
        c.get("/api/today.txt?key=old-code", environ_base=LAN)
    r = c.post("/unlock", data={"passcode": "246810", "next": "/"}, environ_base=LAN)
    assert r.status_code == 302
    stride._key_fails.clear()


def test_trust_localhost_switch(app_client, monkeypatch):
    stride, c = app_client
    _unlocked(stride)
    monkeypatch.setenv("STRIDE_PASSCODE", "246810")
    assert c.get("/api/race/plan").status_code == 200
    monkeypatch.setenv("STRIDE_TRUST_LOCALHOST", "0")
    assert c.get("/api/race/plan").status_code == 401


def test_failed_gear_lookup_is_retried_soon(app_client, monkeypatch):
    stride, _ = app_client
    calls = []

    class R:
        def __init__(self, code): self.status_code = code
        def json(self): return {"name": "Ride 19", "distance": 1000}

    responses = [R(429), R(200)]
    monkeypatch.setattr(stride, "http_get", lambda *a, **k: calls.append(1) or responses.pop(0))
    stride._gear_cache.clear()
    assert stride._strava_gear("g9") is None
    assert stride._strava_gear("g9") is None and len(calls) == 1         # not hammered right away
    t, d = stride._gear_cache["g9"]
    stride._gear_cache["g9"] = (t - timedelta(seconds=stride.GEAR_RETRY + 1), d)
    assert stride._strava_gear("g9")["name"] == "Ride 19" and len(calls) == 2
    stride._gear_cache.clear()


def test_encoded_key_redacted_too(app_client):
    import logging
    stride, _ = app_client
    rec = logging.LogRecord("werkzeug", logging.INFO, __file__, 1, '"%s" %s', ("GET /unlock?next=/display%3Fkey%3D2468 HTTP/1.1", "200"), None)
    stride._RedactKey().filter(rec)
    assert "2468" not in rec.getMessage()
