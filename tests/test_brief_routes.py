from datetime import date

import pytest
from flask import Flask

from garmin import brief, routes
from garmin.sync import connect, upsert_recovery

TODAY = date.today()


@pytest.fixture
def db(tmp_path, monkeypatch):
    path = tmp_path / "s.db"
    monkeypatch.setenv("STRIDE_DB", str(path))
    conn = connect(path)
    upsert_recovery(conn, str(TODAY), hrv_status="BALANCED", sleep_score=82,
                    sleep_seconds=7 * 3600, bb_max=75)
    conn.commit()
    return conn


def test_fallback_without_api_key(db, monkeypatch):
    monkeypatch.setattr(brief, "read_env", lambda k, d="": "")
    out = brief.get_brief(db, TODAY)
    assert out["source"] == "rules"
    assert out["text"].startswith("Go (readiness")


def test_ai_brief_is_cached(db, monkeypatch):
    calls = []
    monkeypatch.setattr(brief, "read_env", lambda k, d="": "sk-test")
    monkeypatch.setattr(brief, "_call_claude",
                        lambda p, k: calls.append(p) or "Zwift endurance ride, 60 min Z2.")
    a = brief.get_brief(db, TODAY, planned="Zwift 60 min")
    b = brief.get_brief(db, TODAY, planned="Zwift 60 min")
    assert a["source"] == b["source"] == "ai"
    assert b["cached"] is True and len(calls) == 1
    assert "Peloton strength" in calls[0] and "Zwift 60 min" in calls[0]
    # new data -> regenerate
    upsert_recovery(db, str(TODAY), resting_hr=49)
    db.commit()
    brief.get_brief(db, TODAY, planned="Zwift 60 min")
    assert len(calls) == 2


def test_ai_failure_falls_back(db, monkeypatch):
    monkeypatch.setattr(brief, "read_env", lambda k, d="": "sk-test")

    def boom(p, k):
        raise TimeoutError()
    monkeypatch.setattr(brief, "_call_claude", boom)
    out = brief.get_brief(db, TODAY)
    assert out["source"] == "rules"


def test_routes(db, monkeypatch):
    monkeypatch.setattr(brief, "read_env", lambda k, d="": "")
    app = Flask(__name__)
    app.register_blueprint(routes.garmin_bp)
    c = app.test_client()
    r = c.get("/api/recovery/today").get_json()
    assert r["readiness"]["call"] == "go" and r["today"]["bb_max"] == 75
    assert len(c.get("/api/recovery/history?days=7").get_json()) == 1
    assert c.get("/api/brief/today").get_json()["source"] == "rules"
    monkeypatch.setattr(routes, "read_env", lambda k, d="": "")
    assert "not set" in c.post("/api/garmin/sync").get_json()["error"]
