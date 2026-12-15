"""Tests for the Garmin integration using payloads shaped like the Personal API
Swagger spec. No network access."""
import json
import time
from datetime import date

import pytest

from garmin import readiness
from garmin.client import GarminClient, TOKEN_URL, BASE_URL
from garmin.sync import connect, sync, upsert_recovery

TODAY = date(2026, 11, 10)


class FakeResp:
    def __init__(self, status=200, body=None):
        self.status_code = status
        self.ok = status < 400
        self._body = body
        self.content = b"" if body is None else json.dumps(body).encode()
        self.text = self.content.decode()
        self.headers = {}

    def json(self):
        return self._body

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


class FakeSession:
    def __init__(self, routes):
        self.routes = routes
        self.calls = []
        self.token_posts = 0

    def post(self, url, headers=None, timeout=None):
        assert url == TOKEN_URL
        assert headers["Authorization"] == "ApiKey test-key"
        self.token_posts += 1
        return FakeResp(200, {"accessToken": f"tok{self.token_posts}", "expiresIn": 86400})

    def get(self, url, params=None, headers=None, timeout=None):
        path = url.replace(BASE_URL, "")
        self.calls.append((path, params, headers["Authorization"]))
        for prefix, handler in self.routes.items():
            if path.startswith(prefix):
                return handler(path, params, headers)
        return FakeResp(404, {})


HRV = {"hrvSummaries": [{
    "calendarDate": "2026-11-10", "weeklyAvg": 52, "lastNightAvg": 48,
    "baseline": {"lowUpper": 40, "balancedLow": 45, "balancedUpper": 60},
    "status": "BALANCED"}]}
SLEEP = [{"calendarDate": "2026-11-10", "sleepTimeSeconds": 7 * 3600,
          "deepSleepSeconds": 5400, "lightSleepSeconds": 12600,
          "remSleepSeconds": 7200, "awakeSleepSeconds": 600,
          "avgHeartRate": 52.0, "avgSleepStress": 14.0,
          "sleepScores": {"overall": {"value": 78, "qualifierKey": "FAIR"}}}]
DAILIES = {"data": [{"calendarDate": "2026-11-10",
                     "heartRate": {"restingValue": 50},
                     "bodyBattery": {"maxValue": 82, "minValue": 20,
                                     "chargedValue": 60, "drainedValue": 55},
                     "stress": {"avgLevel": 28},
                     "respiration": {"avgValue": 14},
                     "pulseOx": {"avgValue": 96}}]}
ACTS = [{"activityId": 101, "startTimeLocal": "2026-11-09 06:00:00",
         "activityType": {"typeKey": "virtual_ride"}, "activityName": "Zwift - Watopia",
         "duration": 3600, "distance": 30000, "averageHR": 135, "maxHR": 160,
         "activityTrainingLoad": 95, "aerobicTrainingEffect": 3.1}]


def routes():
    return {
        "/hrv-service/": lambda p, q, h: FakeResp(200, HRV),
        "/sleep-service/": lambda p, q, h: FakeResp(200, SLEEP),
        "/usersummary-service/v2/dailysummaries": lambda p, q, h: FakeResp(200, DAILIES),
        "/activitylist-service/": lambda p, q, h: FakeResp(200, ACTS),
    }


@pytest.fixture
def client(tmp_path):
    return GarminClient(api_key="test-key", token_cache=tmp_path / "tok.json",
                        session=FakeSession(routes()))


def test_token_cached_across_clients(tmp_path):
    cache = tmp_path / "tok.json"
    s1 = FakeSession(routes())
    GarminClient("test-key", cache, s1).hrv(TODAY, TODAY)
    assert s1.token_posts == 1
    assert oct(cache.stat().st_mode)[-3:] == "600"
    s2 = FakeSession(routes())
    GarminClient("test-key", cache, s2).hrv(TODAY, TODAY)
    assert s2.token_posts == 0  # reused from disk
    assert s2.calls[0][2] == "Bearer tok1"


def test_401_triggers_reexchange(tmp_path):
    state = {"n": 0}

    def flaky(p, q, h):
        state["n"] += 1
        return FakeResp(401, {}) if state["n"] == 1 else FakeResp(200, HRV)

    s = FakeSession({"/hrv-service/": flaky})
    c = GarminClient("test-key", tmp_path / "t.json", s)
    assert c.hrv(TODAY, TODAY)[0]["lastNightAvg"] == 48
    assert s.token_posts == 2


def test_chunking_respects_limits(client):
    client.sleep(date(2026, 1, 1), date(2026, 3, 31))  # 90 days -> 3 x 31d
    sleep_calls = [c for c in client.session.calls if c[0].startswith("/sleep")]
    assert len(sleep_calls) == 3
    assert sleep_calls[0][1] == {"startDate": "2026-01-01", "endDate": "2026-01-31"}


def test_token_response_variants():
    assert GarminClient._parse_token_response({"access_token": "a", "expires_in": 10}) == ("a", 10.0)
    assert GarminClient._parse_token_response('"raw"') == ("raw", 86400)


def test_sync_and_readiness(client, tmp_path):
    conn = connect(tmp_path / "s.db")
    # 30 days of resting HR history averaging 50
    for i in range(1, 31):
        upsert_recovery(conn, str(date.fromordinal(TODAY.toordinal() - i)), resting_hr=50)
    counts = sync(client, conn, TODAY, TODAY)
    assert {k: counts[k] for k in ("hrv", "sleep", "dailies", "activities")} == \
        {"hrv": 1, "sleep": 1, "dailies": 1, "activities": 1}

    row = conn.execute("SELECT * FROM recovery_daily WHERE date='2026-11-10'").fetchone()
    assert (row["hrv_last_night"], row["sleep_score"], row["resting_hr"], row["bb_max"]) == (48, 78, 50, 82)

    r = readiness.compute(conn, TODAY)
    assert r.call == "go"
    assert 70 <= r.score <= 95
    assert set(r.components) == {"hrv", "sleep", "rhr", "body_battery"}


def test_readiness_flags_poor_recovery(tmp_path):
    conn = connect(tmp_path / "s.db")
    for i in range(1, 31):
        upsert_recovery(conn, str(date.fromordinal(TODAY.toordinal() - i)), resting_hr=50)
    upsert_recovery(conn, "2026-11-10", hrv_last_night=32, hrv_baseline_low=45,
                    hrv_baseline_high=60, sleep_seconds=5 * 3600, sleep_score=48,
                    resting_hr=56, bb_max=38)
    r = readiness.compute(conn, TODAY)
    assert r.call == "rest"
    assert any("HRV" in x for x in r.reasons)
    assert any("Resting HR" in x for x in r.reasons)


def test_load_spike_caps_at_reduce(tmp_path):
    conn = connect(tmp_path / "s.db")
    upsert_recovery(conn, "2026-11-10", hrv_status="BALANCED", sleep_score=85, bb_max=90)
    # light 3 weeks, then a heavy week
    for i in range(7, 28):
        d = date.fromordinal(TODAY.toordinal() - i)
        conn.execute("INSERT INTO garmin_activities (activity_id, date, training_load) VALUES (?,?,?)", (i, str(d), 20))
    for i in range(0, 7):
        d = date.fromordinal(TODAY.toordinal() - i)
        conn.execute("INSERT INTO garmin_activities (activity_id, date, training_load) VALUES (?,?,?)", (100 + i, str(d), 120))
    r = readiness.compute(conn, TODAY)
    assert r.score >= 70 and r.call == "reduce"
    assert r.load_ratio > 1.3


def test_partial_failure_keeps_other_services(tmp_path):
    r = routes()
    r["/hrv-service/"] = lambda p, q, h: FakeResp(500, {})
    c = GarminClient("test-key", tmp_path / "t.json", FakeSession(r))
    counts = sync(c, connect(tmp_path / "s.db"), TODAY, TODAY)
    assert str(counts["hrv"]).startswith("error")
    assert counts["sleep"] == 1
