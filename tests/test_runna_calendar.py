"""Runna calendar parsing: local dates for timed events, completed-activity echoes."""
import time
from datetime import datetime, timedelta

import pytest


@pytest.fixture
def central(monkeypatch):
    monkeypatch.setenv("TZ", "America/Chicago")
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


class _Resp:
    def __init__(self, payload, status=200):
        self._payload, self.status_code, self.text = payload, status, ""

    def json(self):
        return self._payload


PLANNED = {"summary": "🏃 3.5mi Easy Run • 3.5mi", "start": {"date": "2026-12-15"},
           "description": "Easy Run • 3.5mi\n📲 View in the Runna app: https://club.runna.com/x/workout?dayId=1&weekIndex=2"}
# Runna's echo of a Peloton run finished at 6:50pm Central on Dec 14 (00:50Z on Dec 15)
ECHO = {"summary": "🏃 30 min 2010s Run with Marcel Dinkins",
        "start": {"dateTime": "2026-12-15T00:50:02Z", "timeZone": "America/Chicago"},
        "description": "📊 Summary:\nDistance: 2.35mi\nTime: 30:31\nAvg Pace: 12:59 /mi\n\n"
                       "📲 View in the Runna app: https://club.runna.com/x/activities?activityId=strava-1"}


def _fetch(stride, monkeypatch, items):
    monkeypatch.setattr(stride, "_get_token", lambda k: "tok")
    def fake_get(url, **kw):
        if url.endswith("/calendarList"):
            return _Resp({"items": [{"id": "runna-cal", "summary": "Runna"}]})
        return _Resp({"items": items})
    monkeypatch.setattr(stride, "_google_get", fake_get)
    return stride.fetch_runna_events(datetime(2026, 12, 15, 9, 0))


def test_event_local_date(app_client, central):
    stride, _ = app_client
    assert stride._event_local_date({"date": "2026-12-15"}) == "2026-12-15"
    assert stride._event_local_date({"dateTime": "2026-12-15T00:50:02Z"}) == "2026-12-14"
    assert stride._event_local_date({"dateTime": "2026-12-15T09:00:00-06:00"}) == "2026-12-15"
    assert stride._event_local_date({}) == ""


def test_completed_echo_dated_locally_and_flagged(app_client, monkeypatch, central):
    stride, _ = app_client
    events, status = _fetch(stride, monkeypatch, [PLANNED, ECHO])
    assert status == "ok"
    planned, echo = events
    assert planned["date"] == "2026-12-15" and not planned["completed"] and planned["miles"] == 3.5
    assert echo["date"] == "2026-12-14" and echo["completed"] and echo["miles"] == 2.35


def test_echo_title_distance_ignored(app_client, monkeypatch, central):
    """A finished interval session's distance comes from its summary, not the rep length in the title."""
    stride, _ = app_client
    ev = {**ECHO, "summary": "🏃 Over and Unders 1km",
          "description": "📊 Summary:\nDistance: 4.1mi\n📲 https://club.runna.com/x/activities?activityId=strava-2"}
    (echo,), _ = _fetch(stride, monkeypatch, [ev])
    assert echo["miles"] == 4.1


def test_unmatched_echo_never_shows_as_planned(app_client):
    stride, _ = app_client
    ds = "2026-12-15"
    echo = {"date": ds, "title": "🏃 30 min run", "day_type": "easy", "miles": 2.35, "completed": True}
    plan = {"date": ds, "title": "🏃 3.5mi Easy Run", "day_type": "easy", "miles": 3.5, "completed": False}
    with stride.app.test_request_context():
        merged = stride.merge_schedule([], [plan, echo])
    assert [e["title"] for e in merged[ds]] == ["🏃 3.5mi Easy Run"]


def test_matched_echo_marks_strava_run_completed(app_client):
    stride, _ = app_client
    ds = "2026-12-14"
    echo = {"date": ds, "title": "🏃 30 min run", "day_type": "easy", "miles": 2.35, "completed": True}
    run = {"id": 7, "type": "Run", "name": "30 min run", "distance": 2.35 * 1609.344, "moving_time": 1831,
           "start_date_local": ds + "T18:50:02Z"}
    with stride.app.test_request_context():
        merged = stride.merge_schedule([run], [echo])
    (e,) = merged[ds]
    assert e["status"] == "completed" and e["source"] == "strava"


def test_open_day_peloton_sees_plan_and_ignores_walks(app_client, monkeypatch):
    """A short walk doesn't fill an open day, and the Peloton pick looks ahead
    at winter-plan sessions (not just Strava/Runna)."""
    stride, _ = app_client
    from garmin import plan as gplan
    today = datetime.now()
    tomorrow = today + timedelta(days=1)
    week = {d: [] for d in gplan.DAYS}
    week[gplan.DAYS[tomorrow.weekday()]] = [{"sport": "burn", "title": "Burn Boot Camp", "minutes": 45}]
    gplan.save_plan({"start": "2000-01-01", "end": "2999-01-01", "week": week})
    walk = {"id": 1, "type": "Walk", "name": "Dog walk", "distance": 1600, "moving_time": 1200,
            "start_date_local": today.strftime("%Y-%m-%dT08:00:00Z")}
    monkeypatch.setattr(stride, "fetch_all_runs", lambda: [walk])
    monkeypatch.setattr(stride, "fetch_runna_events", lambda now, **k: ([], "ok"))
    stride._cache.clear()
    with stride.app.test_request_context():
        days, _, _ = stride.build_plan_days(with_peloton=True)
    t = next(d for d in days if d["is_today"])
    assert t["source"] == "rest" and t["peloton"]
    # Burn tomorrow: not the "2+ days of buffer, do legs" pick
    assert t["peloton"]["category"] != "legs"
    assert all(d["peloton"] is None for d in days if d["is_past"])
