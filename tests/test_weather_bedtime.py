"""Run weather and bedtime target: pure logic, Garmin sleep fields, the sleep
backfill, and both endpoints. No network: Open-Meteo is mocked."""
import json
import math
import sqlite3
from datetime import date, datetime, timedelta

import pytest

import bedtime
import weather
from garmin import plan
from garmin import routes as groutes
from garmin.sync import connect, map_sleep, upsert_recovery

DAY = date(2026, 12, 15)            # a Tuesday


# ── Helpers ──────────────────────────────────────────────────────────────
def forecast_payload(day=DAY, temp=None, code=None, pop=None, wind=None, gust=None, precip=None):
    """Open-Meteo shaped: yesterday + today + tomorrow, hourly. Each override is
    a function of the hour's datetime."""
    start = datetime.combine(day - timedelta(days=1), datetime.min.time())
    hrs = [start + timedelta(hours=i) for i in range(72)]
    base = [20 + 12 * math.sin((t.hour - 9) / 24 * 2 * math.pi) for t in hrs]   # peaks mid-afternoon
    t = [temp(x) if temp else b for x, b in zip(hrs, base)]
    days = [day - timedelta(days=1), day, day + timedelta(days=1)]
    return {
        "utc_offset_seconds": -21600,
        "hourly": {
            "time": [x.isoformat(timespec="minutes") for x in hrs],
            "temperature_2m": t,
            "apparent_temperature": [v - 7 for v in t],
            "precipitation_probability": [pop(x) if pop else 0 for x in hrs],
            "precipitation": [precip(x) if precip else 0 for x in hrs],
            "wind_speed_10m": [wind(x) if wind else 8 for x in hrs],
            "wind_gusts_10m": [gust(x) if gust else 15 for x in hrs],
            "weather_code": [code(x) if code else 2 for x in hrs],
        },
        "daily": {"time": [str(d) for d in days], "sunrise": [f"{d}T07:33" for d in days],
                  "sunset": [f"{d}T16:46" for d in days]},
    }


class FakeResp:
    def __init__(self, body, status=200):
        self.body, self.status_code = body, status

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")

    def json(self):
        return self.body


@pytest.fixture(autouse=True)
def _fresh_weather_cache():
    weather._cache.clear()
    yield
    weather._cache.clear()


def _add_activity(conn, aid, type_key, lat=None, lon=None, day="2026-12-10"):
    raw = {"activityId": aid}
    if lat is not None:
        raw.update(startLatitude=lat, startLongitude=lon)
    conn.execute("INSERT INTO garmin_activities (activity_id, start_local, date, type_key, raw_json) "
                 "VALUES (?,?,?,?,?)", (aid, f"{day} 07:00:00", day, type_key, json.dumps(raw)))
    conn.commit()


def _login(stride):
    with stride.app.test_request_context():
        stride._set_token("access_token", "x")


# ── Weather: location ────────────────────────────────────────────────────
def test_median_location_skips_indoor_and_bad_rows():
    rows = [("running", json.dumps({"startLatitude": 41.60, "startLongitude": -94.01})),
            ("treadmill_running", json.dumps({"startLatitude": 10.0, "startLongitude": 10.0})),
            ("indoor_cardio", json.dumps({"startLatitude": 10.0, "startLongitude": 10.0})),
            ("walking", json.dumps({"startLatitude": 41.62, "startLongitude": -94.03})),
            ("cycling", "not json"),
            ("running", json.dumps({"startLatitude": 0, "startLongitude": 0})),
            ("running", json.dumps({"startLatitude": 44.97, "startLongitude": -93.27}))]   # one trip
    lat, lon = weather.median_location(rows)
    assert (round(lat, 2), round(lon, 2)) == (41.62, -94.01)     # per-axis median
    assert weather.median_location([("strength_training", "{}")]) is None


def test_home_location_env_override_then_garmin(tmp_path):
    conn = connect(tmp_path / "s.db")
    assert weather.home_location(conn, env=lambda k: "") is None
    for i, (lat, lon) in enumerate([(41.601, -94.012), (41.598, -94.008), (41.604, -94.011)]):
        _add_activity(conn, i + 1, "running", lat, lon)
    _add_activity(conn, 9, "virtual_ride", 0.5, 0.5)
    assert weather.home_location(conn, env=lambda k: "") == {"lat": 41.6, "lon": -94.01, "source": "garmin"}
    env = {"STRIDE_LAT": "42.0308", "STRIDE_LON": "-93.6319"}
    assert weather.home_location(conn, env=lambda k: env.get(k, "")) == \
        {"lat": 42.03, "lon": -93.63, "source": "settings"}
    assert weather.home_location(conn, env=lambda k: {"STRIDE_LAT": "x"}.get(k, ""))["source"] == "garmin"


# ── Weather: scoring, window, advice ─────────────────────────────────────
def _hour(**kw):
    h = {"time": datetime(2026, 12, 15, 12), "temp": 50, "feels": 50, "pop": 0, "precip": 0,
         "wind": 5, "gust": 10, "code": 1}
    h.update(kw)
    return h


def test_score_prefers_mild_dry_calm():
    ideal = weather.score_hour(_hour())
    assert ideal == 100 and weather.rating(ideal) == "good"
    assert weather.score_hour(_hour(feels=20)) < ideal
    assert weather.score_hour(_hour(feels=85)) < weather.score_hour(_hour(feels=20))     # heat costs more
    assert weather.score_hour(_hour(pop=80, precip=0.1, code=63)) < 70
    assert weather.score_hour(_hour(wind=25, gust=40)) < weather.score_hour(_hour(wind=12))
    assert weather.rating(weather.score_hour(_hour(code=66, feels=30))) == "poor"


def test_window_labels():
    assert weather.window_label(14, 16) == "2–4 pm"
    assert weather.window_label(11, 13) == "11 am–1 pm"
    assert weather.window_label(8, 10) == "8–10 am"
    assert weather.window_label(11, 12) == "11 am–12 pm"


def test_report_picks_warmest_daylight_window_today():
    r = weather.report(forecast_payload(), datetime(2026, 12, 15, 10, 20), run={"title": "Easy run"})
    w = r["window"]
    assert w["day"] == "today" and w["label"] == "2–4 pm" and (w["start"], w["end"]) == ("14:00", "16:00")
    assert w["sunset"] == "16:46" and w["rating"] in ("good", "fair")
    assert r["now"]["temp"] == 23 and r["run"] == {"title": "Easy run"}
    assert "Tights" in r["wear"] and r["alert"] is None and r["indoor"] is False
    hours = [h["hour"] for h in r["hours"]]
    assert hours == sorted(hours) and hours[0] == 10 and max(hours) <= 16    # daylight left today only
    assert [h["hour"] for h in r["hours"] if h["best"]] == [14]


def test_report_rain_moves_the_window():
    wet = lambda t: 90 if t.date() == DAY and t.hour >= 13 else 0
    r = weather.report(forecast_payload(pop=wet, precip=lambda t: 0.15 if wet(t) else 0,
                                        code=lambda t: 63 if wet(t) else 2),
                       datetime(2026, 12, 15, 9, 0))
    assert r["window"]["end"] <= "13:00"


def test_report_evening_looks_at_tomorrow_morning():
    r = weather.report(forecast_payload(), datetime(2026, 12, 15, 19, 30))
    w = r["window"]
    assert w["day"] == "tomorrow" and w["date"] == "2026-12-16" and w["start"] < "12:00"
    assert all(h["time"].startswith("2026-12-16") and h["hour"] < 12 for h in r["hours"])


def test_hazards_suggest_indoors():
    now = datetime(2026, 12, 15, 9, 0)
    ice = weather.report(forecast_payload(code=lambda t: 66 if t.date() == DAY else 3), now)
    assert ice["alert_kind"] == "ice" and ice["indoor"] and "Treadmill" in ice["alert"]
    # Rain yesterday afternoon, then a freeze: refrozen roads
    refreeze = weather.report(forecast_payload(
        temp=lambda t: 38 if t.date() < DAY else 24,
        code=lambda t: 63 if t.date() < DAY and t.hour > 12 else 3,
        precip=lambda t: 0.1 if t.date() < DAY and t.hour > 12 else 0), now)
    assert refreeze["alert_kind"] == "ice" and "traction" in refreeze["wear"]
    storm = weather.report(forecast_payload(temp=lambda t: 75, code=lambda t: 95), now)
    assert storm["alert_kind"] == "storm" and storm["indoor"]
    cold = weather.report(forecast_payload(temp=lambda t: -8, wind=lambda t: 20), now)
    assert cold["alert_kind"] == "cold" and cold["indoor"] and "frostbite" in cold["alert"]
    snow = weather.report(forecast_payload(temp=lambda t: 28, code=lambda t: 71), now)
    assert snow["alert_kind"] == "snow" and not snow["indoor"] and "traction" in snow["wear"]
    calm = weather.report(forecast_payload(temp=lambda t: 55), now)
    assert calm["alert"] is None and not calm["indoor"] and calm["window"]["rating"] == "good"


def test_what_to_wear():
    assert weather.what_to_wear(68).startswith("Shorts")
    assert weather.what_to_wear(30).startswith("Tights")
    assert "windproof" in weather.what_to_wear(30, wind=20)
    assert "rain jacket" in weather.what_to_wear(50, pop=70)
    assert weather.what_to_wear(-5).count("windproof") == 1
    assert "traction" in weather.what_to_wear(25, kinds={"snow"})


def test_forecast_caches_and_degrades(monkeypatch):
    calls = []

    def fake_get(url, params=None, timeout=None):
        calls.append(params)
        assert url == weather.FORECAST_URL and timeout == 10
        assert params["temperature_unit"] == "fahrenheit" and params["forecast_days"] == 2
        return FakeResp(forecast_payload())

    monkeypatch.setattr(weather.requests, "get", fake_get)
    assert weather.forecast(41.6012, -94.0099)["hourly"]
    assert weather.forecast(41.6, -94.01)["hourly"]          # same ~1 km cell: cached
    assert len(calls) == 1 and (calls[0]["latitude"], calls[0]["longitude"]) == (41.6, -94.01)

    def boom(*a, **k):
        raise ConnectionError("offline")

    weather._cache.clear()
    monkeypatch.setattr(weather.requests, "get", boom)
    assert weather.forecast(41.6, -94.01) is None
    monkeypatch.setattr(weather.requests, "get", lambda *a, **k: FakeResp({"error": True}))
    assert weather.forecast(41.6, -94.01) is None            # failure cached for a few minutes
    weather._cache.clear()
    assert weather.forecast(41.6, -94.01) is None            # no hourly data


# ── Weather: endpoint ────────────────────────────────────────────────────
def test_weather_endpoint(app_client, monkeypatch, tmp_path):
    stride, c = app_client
    assert c.get("/api/weather/today").status_code == 401
    _login(stride)
    monkeypatch.setattr(weather, "read_env", lambda k, d="": "")      # no STRIDE_LAT/LON
    assert c.get("/api/weather/today").get_json() == {"available": False, "reason": "no location"}

    conn = connect(tmp_path / "s.db")
    _add_activity(conn, 1, "running", 41.601, -94.012)
    _add_activity(conn, 2, "running", 41.603, -94.009)
    _add_activity(conn, 3, "treadmill_running", 30.0, -90.0)
    conn.close()
    week = {d: [] for d in plan.DAYS}
    week[plan.DAYS[DAY.weekday()]] = [{"sport": "run", "title": "Easy run", "minutes": 30}]
    plan.save_plan({"start": "2026-11-01", "end": "2027-03-01", "week": week})
    monkeypatch.setattr(stride, "_feature_now", lambda: datetime(2026, 12, 15, 10, 20))
    seen = []
    monkeypatch.setattr(weather.requests, "get",
                        lambda url, params=None, timeout=None: seen.append(params) or FakeResp(forecast_payload()))
    j = c.get("/api/weather/today").get_json()
    assert j["available"] and j["location"] == {"lat": 41.6, "lon": -94.01, "source": "garmin"}
    assert j["window"]["label"] == "2–4 pm" and j["hours"] and j["wear"]
    assert j["run"] == {"title": "Easy run", "minutes": 30, "source": "plan", "key": False}
    assert (seen[0]["latitude"], seen[0]["longitude"]) == (41.6, -94.01)

    weather._cache.clear()
    monkeypatch.setattr(weather.requests, "get", lambda *a, **k: FakeResp({}, status=503))
    j = c.get("/api/weather/today").get_json()
    assert j["available"] is False and j["reason"] == "forecast unavailable"


# ── Garmin sleep fields, migration, backfill ─────────────────────────────
def _local_ms(dt):
    return int((dt - datetime(1970, 1, 1)).total_seconds() * 1000)


def test_map_sleep_times_and_need():
    m = map_sleep({"sleepTimeSeconds": 27000,
                   "sleepStartTimestampLocal": _local_ms(datetime(2026, 11, 9, 22, 41)),
                   "sleepEndTimestampLocal": _local_ms(datetime(2026, 11, 10, 6, 12)),
                   "sleepNeed": {"baseline": 480, "actual": 500},
                   "nextSleepNeed": {"baseline": 480, "actual": 465}})
    assert m["sleep_start_local"] == "2026-11-09T22:41:00" and m["sleep_end_local"] == "2026-11-10T06:12:00"
    assert (m["sleep_need_min"], m["next_sleep_need_min"], m["sleep_need_baseline_min"]) == (500, 465, 480)
    empty = map_sleep({"sleepTimeSeconds": 100, "sleepStartTimestampLocal": None, "sleepNeed": 480})
    assert empty["sleep_start_local"] is None and empty["sleep_need_min"] is None


def test_connect_adds_new_columns_to_old_database(tmp_path):
    db = tmp_path / "old.db"
    old = sqlite3.connect(db)
    old.execute("CREATE TABLE recovery_daily (date TEXT PRIMARY KEY, sleep_seconds INTEGER, updated_at TEXT)")
    old.execute("INSERT INTO recovery_daily (date, sleep_seconds) VALUES ('2026-11-10', 25000)")
    old.commit()
    old.close()
    conn = connect(db)
    cols = {r[1] for r in conn.execute("PRAGMA table_info(recovery_daily)")}
    assert {"sleep_start_local", "sleep_end_local", "next_sleep_need_min"} <= cols
    upsert_recovery(conn, "2026-11-10", sleep_end_local="2026-11-10T06:12:00")
    row = conn.execute("SELECT * FROM recovery_daily").fetchone()
    assert (row["sleep_seconds"], row["sleep_end_local"]) == (25000, "2026-11-10T06:12:00")
    conn.close()
    connect(db).close()                                       # idempotent


def test_background_sync_backfills_sleep_times_once(tmp_path, monkeypatch):
    monkeypatch.setenv("STRIDE_DB", str(tmp_path / "s.db"))
    monkeypatch.setenv("GARMIN_PERSONAL_API_KEY", "k")
    monkeypatch.setattr(groutes, "_sleep_backfilled", False)
    monkeypatch.setattr(groutes, "_status", dict(groutes._status))
    conn = connect(tmp_path / "s.db")
    today = date.today()
    for i in range(20):
        upsert_recovery(conn, str(today - timedelta(days=i)), sleep_seconds=26000)
    conn.commit()
    assert groutes._sync_days() == groutes.SLEEP_BACKFILL_DAYS

    synced = []
    monkeypatch.setattr(groutes, "GarminClient", lambda: None)
    monkeypatch.setattr(groutes, "sync", lambda client, c, start, end: synced.append((end - start).days + 1) or {"sleep": 20})
    groutes.run_sync(groutes._sync_days())
    assert synced == [groutes.SLEEP_BACKFILL_DAYS] and groutes._sleep_backfilled
    assert groutes._sync_days() == 3                          # once only

    monkeypatch.setattr(groutes, "_sleep_backfilled", False)
    for i in range(20):
        upsert_recovery(conn, str(today - timedelta(days=i)), sleep_end_local="x")
    conn.commit()
    assert groutes._sync_days() == 3                          # times already stored
    conn.close()


# ── Bedtime ──────────────────────────────────────────────────────────────
def nights_for(today, n=28, weekday_wake=(6, 15), weekend_wake=(7, 40), need=465, score=80):
    """n nights ending on `today`, asleep ~22:40."""
    out = []
    for i in range(n):
        d = today - timedelta(days=i)
        wh, wm = weekend_wake if d.weekday() >= 5 else weekday_wake
        end = datetime(d.year, d.month, d.day, wh, wm)
        out.append({"date": str(d), "sleep_start_local": (end - timedelta(hours=7, minutes=35)).isoformat(),
                    "sleep_end_local": end.isoformat(), "sleep_seconds": 7 * 3600, "sleep_score": score,
                    "sleep_need_min": 480, "next_sleep_need_min": need if i == 0 else 470,
                    "sleep_need_baseline_min": 480})
    return sorted(out, key=lambda x: x["date"])


def test_bedtime_basic_target():
    now = datetime(2026, 12, 15, 19, 0)                    # Tuesday evening, Wednesday wake
    t = bedtime.target(nights_for(DAY), now)
    assert t["show"] and t["wake"] == "06:15" and t["wake_basis"] == "Wednesdays"
    assert (t["need_min"], t["need_source"], t["extra_min"]) == (465, "garmin", 0)
    assert t["bedtime"] == "22:15" and t["bedtime_label"] == "10:15" and not t["late"]
    assert t["line"] == "In bed by 10:15 for 7h 45m before your usual 6:15 wake-up"
    assert t["usual_asleep"] == "22:40"


def test_bedtime_extra_before_long_run():
    tomorrow = [{"sport": "burn", "title": "Burn Boot Camp", "day_type": "moderate"},
                {"sport": "run", "title": "Long Run 10 mi", "day_type": "long", "key": True}]
    t = bedtime.target(nights_for(DAY), datetime(2026, 12, 15, 17, 0), tomorrow)
    assert t["extra_min"] == 30 and t["bedtime"] == "21:45"
    assert t["line"] == "Long run tomorrow: in bed by 9:45 for 8h 15m"


def test_bedtime_weekend_wake_and_rough_night():
    fri = date(2026, 12, 18)
    nights = nights_for(fri, n=16, score=48)               # two Saturdays: falls back to weekends
    t = bedtime.target(nights, datetime(2026, 12, 18, 20, 0))
    assert t["wake"] == "07:40" and t["wake_basis"] == "weekends"
    assert t["reason"] == "After a rough night" and t["extra_min"] == 30
    assert t["line"].startswith("After a rough night: in bed by")


def test_bedtime_late_and_hidden_cases():
    late = bedtime.target(nights_for(DAY), datetime(2026, 12, 15, 23, 0))
    assert late["late"] and late["line"] == "Past 10:15: bed now still gets you 7h 00m before 6:15"
    assert bedtime.target(nights_for(DAY), datetime(2026, 12, 15, 11, 0)) == \
        {"show": False, "why": "shown from mid-afternoon"}
    assert bedtime.target(nights_for(DAY, n=2), datetime(2026, 12, 15, 20, 0))["show"] is False
    no_times = [{**n, "sleep_end_local": None} for n in nights_for(DAY)]
    assert bedtime.target(no_times, datetime(2026, 12, 15, 20, 0))["show"] is False


def test_bedtime_need_fallbacks():
    nights = nights_for(DAY)
    for n in nights:
        n["next_sleep_need_min"] = None
    assert bedtime.sleep_need(nights, DAY) == (480, "baseline")
    for n in nights:
        n["sleep_need_baseline_min"] = None
    assert bedtime.sleep_need(nights, DAY) == (480, "default")
    assert bedtime.sleep_need(nights_for(DAY), DAY) == (465, "garmin")


def test_demand_labels():
    assert bedtime.demand([{"sport": "ride", "title": "Zwift structured workout", "day_type": "hard", "key": True}]) \
        == "Key ride tomorrow"
    assert bedtime.demand([{"sport": "ride", "title": "Zwift endurance ride", "day_type": "moderate", "key": True},
                           {"sport": "run", "title": "Long Run 6 mi", "day_type": "moderate", "key": True}]) \
        == "Long run tomorrow"
    assert bedtime.demand([{"sport": "run", "title": "Easy run", "day_type": "easy", "optional": True}]) is None
    assert bedtime.demand([{"sport": "burn", "title": "Burn Boot Camp", "day_type": "moderate"}]) is None
    assert bedtime.demand([{"sport": "run", "title": "Turkey Trot Race", "day_type": "hard", "key": True}]) \
        == "Race tomorrow"


def test_bedtime_endpoint(app_client, monkeypatch, tmp_path):
    stride, c = app_client
    assert c.get("/api/bedtime").status_code == 401
    _login(stride)
    conn = connect(tmp_path / "s.db")
    for n in nights_for(DAY):
        upsert_recovery(conn, n.pop("date"), **n)
    conn.commit()
    conn.close()
    week = {d: [] for d in plan.DAYS}
    week[plan.DAYS[(DAY + timedelta(days=1)).weekday()]] = [
        {"sport": "ride", "title": "Zwift structured workout", "minutes": 50, "key": True}]
    plan.save_plan({"start": "2026-11-01", "end": "2027-03-01", "week": week})

    monkeypatch.setattr(stride, "_feature_now", lambda: datetime(2026, 12, 15, 10, 0))
    assert c.get("/api/bedtime").get_json()["show"] is False
    monkeypatch.setattr(stride, "_feature_now", lambda: datetime(2026, 12, 15, 18, 30))
    j = c.get("/api/bedtime").get_json()
    assert j["show"] and j["reason"] == "Key ride tomorrow" and j["bedtime"] == "21:45"
    assert j["line"] == "Key ride tomorrow: in bed by 9:45 for 8h 15m"
