"""iPad display: shared data, brief-cache key parity with the app, and the lite page."""
import re
from datetime import date, datetime, timedelta

import display
from garmin.sync import connect, upsert_recovery


def test_planned_label_matches_shell_js():
    # stride-shell.js: "Already completed today (Strava): " + title + (miles ? ", " + miles + " mi" : "")
    assert display.planned_label({"source": "strava", "run_name": "Morning Run", "run_miles": 3.0}) == \
        "Already completed today (Strava): Morning Run, 3 mi"
    assert display.planned_label({"source": "strava", "run_name": None, "run_miles": 2.15}) == \
        "Already completed today (Strava): Activity, 2.15 mi"
    assert display.planned_label({"source": "runna", "run_name": "Long Run"}) == "Runna: Long Run"
    assert display.planned_label({"source": "rest"}) is None and display.planned_label(None) is None


def _db(tmp_path):
    conn = connect(tmp_path / "s.db")
    today = date.today()
    for i in range(1, 20):
        upsert_recovery(conn, str(today - timedelta(days=i)), resting_hr=48, sleep_seconds=25000)
    upsert_recovery(conn, str(today), hrv_last_night=91, hrv_baseline_low=97, hrv_baseline_high=126,
                    sleep_seconds=24720, sleep_score=74, resting_hr=48, bb_max=71, bb_min=24)
    conn.commit()
    return conn


def test_display_data_shape(tmp_path):
    _db(tmp_path)
    d = display.display_data(str(tmp_path / "s.db"), ai=False,
                             plan_days=[{"is_today": True, "macros": {"calories": 2470, "carbs_g": 237, "protein_g": 205, "fat_g": 78}}])
    assert d["readiness"]["score"] is not None and d["recovery"]["sleep"] == "6h 52m"
    assert d["recovery"]["hrv"] == 91 and d["recovery"]["rhr_avg"] == 48.0
    assert len(d["week"]["days"]) == 7 and d["fuel"]["calories"] == 2470


def test_lite_is_plain_html(tmp_path):
    _db(tmp_path)
    d = display.display_data(str(tmp_path / "s.db"), ai=False)
    d["brief"] = {"text": "Ride easy <today>.\nBecause & reasons.", "source": "ai"}
    page = display.render_lite(d, now=datetime(2026, 11, 13, 9, 30))
    # Only the tiny ES3 reload probe: nothing old Safari can't parse
    scripts = re.findall(r"<script>(.*?)</script>", page, re.S)
    assert len(scripts) == 1 and "XMLHttpRequest" in scripts[0]
    assert not re.search(r"=>|\blet\b|\bconst\b|`|\bclass\b|\bfetch\(", scripts[0])
    assert not re.search(r"display\s*:\s*(flex|grid)|var\(--|\bgap\s*:", page)
    assert 'http-equiv="refresh"' in page and "&lt;today&gt;" in page      # escaped (noscript fallback)
    night = display.render_lite(d, now=datetime(2026, 11, 13, 22, 30))
    assert "background:#000" in night


def test_display_routes(tmp_path, monkeypatch):
    _db(tmp_path)
    monkeypatch.setenv("STRIDE_DB", str(tmp_path / "s.db"))
    monkeypatch.setenv("FLASK_SECRET_KEY", "t")
    import importlib, app as stride
    importlib.reload(stride)
    monkeypatch.setattr(stride, "_TOKENS_PATH", str(tmp_path / "tokens.json"))
    monkeypatch.setattr(display, "display_data", lambda db, **k: display.__dict__["_real"](db, ai=False, **{x: y for x, y in k.items() if x != "ai"}))
    c = stride.app.test_client()
    assert b"/display/lite" in c.get("/display").data            # old-browser redirect present
    assert c.get("/api/display").get_json()["recovery"]["hrv"] == 91
    lite = c.get("/display/lite")
    assert lite.status_code == 200 and b"Readiness" in lite.data


display._real = display.display_data
