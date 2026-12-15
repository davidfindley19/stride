"""Regression tests for the December 2026 bug sweep."""
from datetime import datetime, timedelta

import strava_store


def _acts(n, start="2026-01-01T08:00:00Z"):
    t0 = datetime.fromisoformat(start.replace("Z", ""))
    return [{"id": i, "type": "Run", "distance": 5000,
             "start_date": (t0 + timedelta(days=i)).isoformat() + "Z"} for i in range(n)]


def _fetcher(pool, fail_on=None):
    def fetch(page, per, after):
        if fail_on and page == fail_on:
            return None
        items = [a for a in reversed(pool) if after is None or strava_store._epoch(a["start_date"]) > after]
        return items[(page - 1) * per: page * per]
    return fetch


def test_strava_deletions_are_removed(tmp_path):
    db = str(tmp_path / "s.db")
    acts = _acts(30)
    strava_store.sync(db, _fetcher(acts))
    # newest activity deleted on Strava (inside the incremental overlap window)
    del acts[-2]
    strava_store.mark_stale(db)
    strava_store.sync(db, _fetcher(acts))
    ids = {a["id"] for a in strava_store.activities(db)}
    assert 28 not in ids and len(ids) == 29
    # an old one outside the window survives an incremental sync...
    del acts[0]
    strava_store.mark_stale(db)
    strava_store.sync(db, _fetcher(acts))
    assert 0 in {a["id"] for a in strava_store.activities(db)}
    # ...and goes on a forced full sync
    strava_store.sync(db, _fetcher(acts), force=True)
    assert 0 not in {a["id"] for a in strava_store.activities(db)}


def test_failed_first_backfill_keeps_pages_and_restarts_full(tmp_path, monkeypatch):
    monkeypatch.setattr(strava_store, "PER_PAGE", 10)
    db = str(tmp_path / "s.db")
    acts = _acts(35)
    assert strava_store.sync(db, _fetcher(acts, fail_on=3))["mode"] == "error"
    assert len(strava_store.activities(db)) == 20          # pages 1-2 kept
    r = strava_store.sync(db, _fetcher(acts))
    assert r["mode"] == "full" and len(strava_store.activities(db)) == 35


def test_race_countdown_and_phases(app_client, monkeypatch, tmp_path):
    stride, c = app_client
    monkeypatch.setattr(stride, "DATA_DIR", str(tmp_path))
    with stride.app.test_request_context():
        stride._set_token("access_token", "t")
    tomorrow = (datetime.now() + timedelta(days=1)).strftime("%Y-%m-%d")
    assert c.post("/api/race/plan", json={"name": "X"}).status_code == 400
    assert c.post("/api/race/plan", json={"name": "Turkey Trot", "date": tomorrow, "distance": "5K"}).status_code == 200
    assert (tmp_path / "race.json").exists()
    assert c.get("/api/race/plan").get_json()["days_out"] == 1
    six_weeks = (datetime.now() + timedelta(weeks=6, days=1)).strftime("%Y-%m-%d")
    c.post("/api/race/plan", json={"name": "M", "date": six_weeks, "distance": "Marathon"})
    r = c.get("/api/race/plan").get_json()
    assert sum(p["weeks"] for p in r["phases"]) == r["weeks_out"] == 6
    assert [p["name"] for p in r["phases"]] == ["Build", "Taper"]


def test_unreadable_data_file_is_not_overwritten(app_client, monkeypatch, tmp_path):
    stride, c = app_client
    monkeypatch.setattr(stride, "DATA_DIR", str(tmp_path))
    with stride.app.test_request_context():
        stride._set_token("access_token", "t")
    (tmp_path / "weight_log.json").write_text('[{"date": "2026-12-01", "weight": 180},')   # truncated
    assert c.post("/api/weight/history", json={"weight_lbs": 181}).status_code == 500
    assert (tmp_path / "weight_log.json").read_text().endswith(",")


def test_bad_numbers_rejected(app_client):
    stride, c = app_client
    with stride.app.test_request_context():
        stride._set_token("access_token", "t")
    assert c.post("/api/weight/history", json={"weight_lbs": "nan"}).status_code == 400
    assert c.post("/api/fuel/weight", json={"weight_lbs": "inf"}).status_code == 400
    assert c.post("/api/shoes", json={"name": "Pegasus", "alert_miles": 0}).status_code == 400


def test_failed_backfill_survives_mark_stale(tmp_path, monkeypatch):
    """'Refresh all data' after a failed first backfill must not turn it incremental."""
    monkeypatch.setattr(strava_store, "PER_PAGE", 10)
    db = str(tmp_path / "s.db")
    acts = _acts(35)
    strava_store.sync(db, _fetcher(acts, fail_on=3))
    strava_store.mark_stale(db)
    assert strava_store.sync(db, _fetcher(acts))["mode"] == "full"
    assert len(strava_store.activities(db)) == 35


def test_atomic_write_keeps_secret_file_private(app_client, tmp_path):
    stride, _ = app_client
    import os
    p = tmp_path / ".env"
    p.write_text("A=1\n")
    os.chmod(p, 0o600)
    stride._write_atomic(str(p), "A=2\n")
    assert p.read_text() == "A=2\n" and oct(os.stat(p).st_mode)[-3:] == "600"


def test_concurrent_plan_saves(tmp_path):
    import threading
    from garmin import plan
    plan.save_plan(plan.DEFAULT_PLAN)
    errors = []

    def work():
        try:
            for _ in range(100):
                plan.save_plan(plan.load_plan())
        except Exception as e:  # noqa: BLE001
            errors.append(e)
    threads = [threading.Thread(target=work) for _ in range(4)]
    for t in threads: t.start()
    for t in threads: t.join()
    assert not errors and plan.load_plan()["name"] == plan.DEFAULT_PLAN["name"]
