"""Lose It food in Fuel, the health report, the coach's extra context, and backups."""
import json
import os
import sqlite3
import zipfile
from datetime import date, datetime, timedelta

import pytest

import backups
import fuel_lab
import health_report as hr

TODAY = date(2026, 12, 22)


@pytest.fixture
def authed(app_client, monkeypatch, tmp_path):
    stride, c = app_client
    monkeypatch.setattr(stride, "DATA_DIR", str(tmp_path))
    with stride.app.test_request_context():
        stride._set_token("access_token", "t")
    stride._cache.clear()
    monkeypatch.setattr(stride, "strava_activities", lambda *a, **k: [])
    return stride, c


def eat(conn, day, foods):
    rows = []
    for i, (name, meal, cal, p, c, f) in enumerate(foods):
        for m, q in (("cal", cal), ("protein", p), ("carbs", c), ("fat", f), ("sodium_mg", 100)):
            rows.append((m, f"{day}-{i}", f"{day} 22:00:00 -0600", "Lose It!", day, q, name, meal))
    fuel_lab.save_health(conn, rows)


def target(conn, day, cal=2500, p=200, c=300, f=70, kind="easy"):
    conn.execute("INSERT OR REPLACE INTO fuel_targets VALUES (?,?,?,?,?,?,?)", (day, kind, "Easy", cal, p, c, f))
    conn.commit()


# ── Lose It ──────────────────────────────────────────────────────────────
def test_food_day_adds_lose_it_to_the_stride_log(authed):
    stride, c = authed
    day = (datetime.now().date() - timedelta(days=1)).isoformat()
    conn = stride._fuel_conn()
    target(conn, day)
    eat(conn, day, [("Oats", "Breakfast", 400, 20, 60, 8), ("Core Power", "Post Workout", 230, 42, 9, 3.5), ("Chips", None, 150, 2, 15, 10)])
    conn.close()
    assert c.post("/api/food/log", json={"name": "Banana", "cal": 100, "carbs": 27, "date": day}).status_code == 200
    d = c.get(f"/api/food/day?date={day}").get_json()
    assert d["eaten"] == {"cal": 880, "protein": 64, "carbs": 111, "fat": 22}
    assert (d["synced"], d["sodium_mg"], len(d["entries"])) == (3, 300, 4)
    slots = {e["name"]: e["slot"] for e in d["entries"]}
    assert slots["Core Power"] == "post" and slots["Oats"] == "breakfast" and slots["Chips"] == "snack"
    assert all(e["id"] is None for e in d["entries"] if e.get("source") == "loseit")


def test_trend_counts_lose_it_and_leaves_out_half_logged_days(authed):
    stride, _ = authed
    conn = stride._fuel_conn()
    for i, cal in ((3, 2450), (2, 900), (1, 2600)):
        d = (TODAY - timedelta(days=i)).isoformat()
        target(conn, d)
        eat(conn, d, [("Food", "Dinner", cal, cal * .08, cal * .12, 60)])
    t = fuel_lab.trend(conn, TODAY, 7)
    conn.close()
    assert t["summary"]["days_logged"] == 3 and t["summary"]["days_scored"] == 2 and t["summary"]["days_partial"] == 1
    assert t["summary"]["on_target"] == 2


# ── Health report ────────────────────────────────────────────────────────
def night(d, **kw):
    base = {"date": d.isoformat(), "hrv_last_night": 100 + d.toordinal() % 5, "hrv_baseline_low": 90, "hrv_baseline_high": 110,
            "resting_hr": 45 + d.toordinal() % 2, "sleep_seconds": 25200, "respiration_avg": 13 + (d.toordinal() % 3) * .2, "bb_max": 85}
    return {**base, **kw}


def nights(n, fn=lambda i, d: {}):
    ds = [TODAY - timedelta(days=i) for i in range(n - 1, -1, -1)]
    return [night(d, **fn((TODAY - d).days, d)) for d in ds]


def by_key(r):
    return {m["key"]: m for m in r["metrics"]}


def test_report_calls_only_clear_changes():
    m = by_key(hr.report(nights(56), [], TODAY))
    assert m["hrv_last_night"]["verdict"] == "steady" and m["resting_hr"]["verdict"] == "steady"
    m = by_key(hr.report(nights(56, lambda i, d: {"resting_hr": (44 if i < 28 else 48) + d.toordinal() % 2,
                                                  "hrv_last_night": (92 if i < 28 else 104) + d.toordinal() % 5}), [], TODAY))
    assert m["resting_hr"]["verdict"] == "better" and m["resting_hr"]["change"] == -4.0
    assert m["hrv_last_night"]["verdict"] == "worse"


def test_report_needs_enough_nights_and_survives_gaps():
    m = by_key(hr.report(nights(20), [], TODAY))
    assert m["hrv_last_night"]["verdict"] is None and m["hrv_last_night"]["change"] is None
    assert hr.report([], [], TODAY)["metrics"][0]["key"] == "train_hours"
    m = by_key(hr.report(nights(56, lambda i, d: {"bb_max": None}), [], TODAY))
    assert "bb_max" not in m


def test_signals_need_two_and_know_about_hard_days():
    assert not hr.signals(nights(40), {}, TODAY)["active"]
    one = nights(40, lambda i, d: {"hrv_last_night": 80} if i == 0 else {})
    assert not hr.signals(one, {}, TODAY)["active"] and len(hr.signals(one, {}, TODAY)["signals"]) == 1
    two = nights(40, lambda i, d: {"hrv_last_night": 80, "resting_hr": 52} if i == 0 else {})
    loads = {(TODAY - timedelta(days=i)).isoformat(): 20 + i for i in range(2, 30)}
    s = hr.signals(two, loads, TODAY)
    assert s["active"] and not s["after_hard_day"]
    assert hr.signals(two, {**loads, (TODAY - timedelta(days=1)).isoformat(): 200}, TODAY)["after_hard_day"]
    assert not hr.signals(two[:-1], loads, TODAY)["ready"]     # last night hasn't synced


def test_patterns_show_real_gaps_only():
    assert hr.patterns(nights(120), {}) == []
    rows = nights(120, lambda i, d: {"sleep_seconds": 27000, "bb_max": 92 + i % 3} if i % 2 else {"sleep_seconds": 20000, "bb_max": 78 + i % 3})
    p = {x["key"]: x for x in hr.patterns(rows, {})}
    assert "14 points higher" in p["sleep_bb"]["text"] and p["sleep_bb"]["good"] and p["sleep_bb"]["n"] == [60, 60]
    assert "sleep_hrv" not in p


def test_bedtimes_after_midnight_are_late():
    assert hr._bed_hour({"sleep_start_local": "2026-12-22T00:30:00"}) == 24.5
    assert hr._bed_hour({"sleep_start_local": "2026-12-21T22:45:00"}) == 22.75
    assert hr._bed_hour({"sleep_start_local": None}) is None
    assert hr._clock(23.12) == "11:05 pm" and hr._clock(24.5) == "12:30 am"


def test_report_endpoint(authed):
    stride, c = authed
    r = c.get("/api/health/report")
    assert r.status_code == 200 and r.get_json()["signals"]["active"] is False


# ── Coach ────────────────────────────────────────────────────────────────
def test_coach_knows_race_goals_and_yesterdays_food(authed, tmp_path):
    stride, c = authed
    assert stride._coach_context(TODAY) == {}
    (tmp_path / "race.json").write_text(json.dumps({"name": "Half", "distance": "Half Marathon", "date": "2027-04-17", "goal_s": 7500}))
    (tmp_path / "goals.json").write_text(json.dumps([{"id": 1, "metric": "runs", "period": "week", "target": 3}]))
    conn = stride._fuel_conn()
    y = (TODAY - timedelta(days=1)).isoformat()
    target(conn, y)
    eat(conn, y, [("Food", "Dinner", 2400, 190, 290, 60)])
    before = stride._coach_context(TODAY)
    target(conn, TODAY.isoformat())
    eat(conn, TODAY.isoformat(), [("Lunch", "Lunch", 700, 40, 80, 20)])
    conn.close()
    assert before["race"]["days_out"] == 116 and before["goals"][0]["target"] == 3
    assert before["food"]["yesterday"]["eaten"]["protein"] == 190
    assert stride._coach_context(TODAY) == before      # today's food doesn't trigger a new brief


def test_coach_hears_about_a_rough_night(authed):
    stride, _ = authed
    conn = stride._fuel_conn()
    for n in nights(32, lambda i, d: {"hrv_last_night": 78, "resting_hr": 53} if i == 0 else {}):
        conn.execute(f"INSERT INTO recovery_daily ({','.join(n)}) VALUES ({','.join('?' * len(n))})", list(n.values()))
    conn.commit()
    conn.close()
    assert len(stride._coach_context(TODAY)["last_night_warning"]["readings"]) == 2


def test_past_race_is_not_coached(authed, tmp_path):
    stride, _ = authed
    (tmp_path / "race.json").write_text(json.dumps({"name": "Done", "date": "2026-10-01", "distance": "5K"}))
    assert "race" not in stride._coach_context(TODAY)


# ── Backups ──────────────────────────────────────────────────────────────
def test_backup_has_data_but_no_secrets(tmp_path):
    db = tmp_path / "stride.db"
    conn = sqlite3.connect(db)
    conn.execute("CREATE TABLE t (x)")
    conn.execute("INSERT INTO t VALUES (7)")
    conn.commit()
    for name in ("goals.json", "tokens.json", ".env", ".garmin_token.json"):
        (tmp_path / name).write_text("{}")
    path = backups.make(str(tmp_path), str(db), TODAY)
    conn.close()
    assert os.stat(path).st_mode & 0o777 == 0o600
    with zipfile.ZipFile(path) as z:
        assert sorted(z.namelist()) == ["goals.json", "stride.db"]
        z.extract("stride.db", tmp_path / "out")
    assert sqlite3.connect(tmp_path / "out" / "stride.db").execute("SELECT x FROM t").fetchone() == (7,)
    assert os.listdir(backups.folder(str(tmp_path))) == ["stride-2026-12-22.zip"]


def test_backups_keep_two_weeks_and_leave_other_files(tmp_path):
    db = tmp_path / "stride.db"
    sqlite3.connect(db).execute("CREATE TABLE t (x)").connection.commit()
    assert backups.dates(str(tmp_path)) == []
    for i in range(16):
        backups.make(str(tmp_path), str(db), TODAY + timedelta(days=i))
    (tmp_path / "backup" / "auto" / "mine.zip").write_text("x")
    backups.make(str(tmp_path), str(db), TODAY + timedelta(days=16))
    have = backups.dates(str(tmp_path))
    assert len(have) == 14 and have[-1] == "2027-01-07" and (tmp_path / "backup" / "auto" / "mine.zip").exists()
