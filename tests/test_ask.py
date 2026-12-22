"""Ask Stride and the shared Claude client. No test here talks to Claude."""
import json
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from types import SimpleNamespace as NS

import pytest

import ask
from garmin import brief, claude
from garmin.sync import connect, upsert_recovery

TODAY = date.today()


def usage(i=1000, o=200, r=0, w=0):
    return NS(input_tokens=i, output_tokens=o, cache_read_input_tokens=r, cache_creation_input_tokens=w)


def reply(*blocks, stop="end_turn", **u):
    return NS(content=list(blocks), stop_reason=stop, model=claude.OPUS, usage=usage(**u))


say = lambda t: NS(type="text", text=t)
think = NS(type="thinking", thinking="", signature="s")
use = lambda name, i="t1", **kw: NS(type="tool_use", id=i, name=name, input=kw)


class Fake:
    """Stands in for anthropic.Anthropic: plays back replies and keeps the requests."""
    def __init__(self, *replies):
        self.replies, self.sent = list(replies), []
        self.beta = NS(messages=self)

    @contextmanager
    def stream(self, **kw):
        self.sent.append({**kw, "messages": list(kw["messages"])})
        r = self.replies.pop(0)
        if isinstance(r, Exception):
            raise r
        yield NS(text_stream=[b.text for b in r.content if b.type == "text"], get_final_message=lambda: r)

    def create(self, **kw):
        self.sent.append(kw)
        return self.replies.pop(0)


@pytest.fixture
def src(tmp_path, monkeypatch):
    path = tmp_path / "s.db"
    monkeypatch.setenv("STRIDE_DB", str(path))
    monkeypatch.delenv("STRIDE_AI_MODEL", raising=False)
    monkeypatch.delenv("STRIDE_AI_DAILY_CAP", raising=False)
    conn = connect(path)
    for i in range(60):
        upsert_recovery(conn, str(TODAY - timedelta(days=i)), sleep_seconds=7 * 3600 + 240, hrv_last_night=50, resting_hr=48, bb_max=80)
    start = datetime.combine(TODAY, datetime.min.time()) + timedelta(hours=6)
    conn.execute("INSERT INTO garmin_activities (activity_id, start_local, date, type_key, name, duration_s, distance_m, avg_hr, training_load) "
                 "VALUES (1, ?, ?, 'running', 'Run', 1800, 5000, 150, 88)", (start.isoformat(sep=" "), str(TODAY)))
    conn.commit()
    act = {"start": start, "date": str(TODAY), "sport": "run", "name": "Easy", "type": "Run", "seconds": 1800, "span_s": 1800,
           "meters": 5000, "elev_m": 10, "source": "strava", "id": 77}
    return ask.Sources(connect=lambda: connect(path), activities=lambda lo, hi: ([act], {77: {"average_heartrate": 151.4, "trainer": True}}),
                       run_detail=lambda i: {"name": "Easy", "splits": [], "training": {}}, health=lambda: {}, predictions=lambda: {}, context=lambda d: {})


# ── Client ───────────────────────────────────────────────────────────────────
def test_cost_and_cap(src, monkeypatch):
    assert claude.cost(claude.OPUS, usage(1_000_000, 0)) == 4.0
    assert claude.cost("claude-sonnet-5-6", usage(0, 100_000, 1_000_000)) == pytest.approx(1.1)
    assert claude.cost("something-new", usage(1_000_000, 0)) == 5.0      # never free
    claude.check_cap()
    claude.record("ask", reply(i=250_000))
    assert claude.spent()["today"] == pytest.approx(1.004)
    with pytest.raises(claude.ClaudeError, match=r"\$1\.00 limit"):
        claude.check_cap()
    monkeypatch.setenv("STRIDE_AI_DAILY_CAP", "2")
    claude.check_cap()


def test_text_skips_thinking_and_reports_empty(src, monkeypatch):
    fake = Fake(reply(think, say(" Easy day. ")), reply(think, stop="max_tokens"))
    monkeypatch.setattr(claude, "client", lambda key=None: fake)
    assert claude.text("p", "brief", "k") == "Easy day."
    assert fake.sent[0]["model"] == claude.OPUS and fake.sent[0]["output_config"] == {"effort": "medium"}
    with pytest.raises(claude.ClaudeError):
        claude.text("p", "brief", "k")
    assert claude.spent()["today"] > 0


def test_older_model_gets_no_effort_or_fallback(src, monkeypatch):
    monkeypatch.setenv("STRIDE_AI_MODEL", "claude-haiku-4-5-20251001")
    assert claude.request_args("brief") == {"model": "claude-haiku-4-5-20251001", "max_tokens": 6000}


def test_no_credit_message():
    import anthropic, httpx2
    r = httpx2.Response(400, request=httpx2.Request("POST", "https://x"))
    e = anthropic.BadRequestError("Your credit balance is too low", response=r, body=None)
    assert "credits have run out" in str(claude.explain(e))


def test_brief_says_why_it_is_rules_based(src, monkeypatch):
    monkeypatch.setattr(brief, "read_env", lambda k, d="": "sk-test")

    def boom(p, k):
        raise claude.ClaudeError("Your Claude API credits have run out.")
    monkeypatch.setattr(brief, "_call_claude", boom)
    out = brief.get_brief(src.connect(), TODAY)
    assert out["source"] == "rules" and "credits" in out["note"]


def test_brief_has_no_markdown_marks(src, monkeypatch):
    fake = Fake(reply(say("**Go: Burn, then repeats.**\n\n# Why\nHRV is **93**, 2 * 3 stays.")))
    monkeypatch.setattr(claude, "client", lambda key=None: fake)
    assert brief._call_claude("p", "k") == "Go: Burn, then repeats.\n\nWhy\nHRV is 93, 2 * 3 stays."


def test_new_model_means_a_new_brief(monkeypatch):
    a = brief._hash({"x": 1})
    monkeypatch.setenv("STRIDE_AI_MODEL", "claude-sonnet-5-6")
    assert brief._hash({"x": 1}) != a


# ── Lookups ──────────────────────────────────────────────────────────────────
def test_training_log(src):
    a = ask.training_log(src, str(TODAY), str(TODAY))["activities"][0]
    assert (a["pace"], a["avg_hr"], a["load"], a["treadmill"], a["run_id"]) == ("9:39/mi", 151, 88, True, 77)
    assert ask.training_log(src, str(TODAY), str(TODAY), "ride")["activities"] == []


def test_training_log_rolls_up_long_ranges(src):
    one = src.activities(None, None)[0][0]
    src.activities = lambda lo, hi: ([one] * 200, {})
    out = ask.training_log(src, str(TODAY - timedelta(days=90)), str(TODAY))
    assert out["totals_by"] == "week starting Monday"
    assert list(out["totals"].values())[0]["run"]["count"] == 200


def test_recovery_nights_then_weeks(src):
    n = ask.recovery(src, str(TODAY - timedelta(days=2)), str(TODAY))["nights"]
    assert len(n) == 3 and n[0]["sleep"] == "7h 04m" and n[0]["hrv_ms"] == 50
    assert "weekly_averages" in ask.recovery(src, str(TODAY - timedelta(days=59)), str(TODAY))


def test_plan_and_food(src):
    assert len(ask.plan_week(src, str(TODAY))["days"]) == 7
    assert ask.food_totals(src, str(TODAY), str(TODAY))["days_with_nothing_logged"] == 1
    with pytest.raises(ValueError):
        ask.food_totals(src, str(TODAY - timedelta(days=90)), str(TODAY))


def test_race_times_are_readable(src):
    src.context = lambda d: {"race": {"name": "Spring Marathon", "goal_time_s": 14400}}
    src.predictions = lambda: {"predictions": [{"label": "5K", "time_s": 1800, "pace_s": 579, "confidence": "low", "source": "a run", "vo2_time_s": None}]}
    out = ask.race_outlook(src)
    assert out["race"]["goal_time"] == "4:00:00" and "goal_time_s" not in out["race"]
    assert out["predicted_times"][0] == {"distance": "5K", "time": "0:30:00", "pace": "9:39/mi", "confidence": "low", "basis": "a run"}
    assert '"goal_time":"4:00:00"' in ask.snapshot(src, TODAY)


# ── Answering ────────────────────────────────────────────────────────────────
def test_answer_looks_up_then_answers(src):
    fake = Fake(reply(say("Let me look."), use("recovery", start=str(TODAY), end=str(TODAY)), use("recovery", "t2", start="soon", end="x"), stop="tool_use"),
                reply(think, say("You slept **7h 04m**.")))
    chat, _ = ask.open_chat(None)
    ev = list(ask.answer(chat, "How did I sleep?", src, fake))
    assert [e["t"] for e in ev] == ["text", "clear", "look", "text", "done"]
    assert ev[-1]["chat"] == chat.id and ev[-1]["cost"] == pytest.approx(0.016)
    results = fake.sent[1]["messages"][-1]["content"]
    assert "7h 04m" in results[0]["content"] and results[1]["is_error"]
    # a follow-up only adds to what was sent before
    fake.replies = [reply(say("Yes."))]
    list(ask.answer(chat, "Is that good?", src, fake))
    assert fake.sent[2]["messages"][:3] == fake.sent[1]["messages"]
    assert ask.open_chat(chat.id) == (chat, True)


def test_failure_leaves_the_chat_alone(src):
    chat, _ = ask.open_chat(None)
    ev = list(ask.answer(chat, "Hi", src, Fake(RuntimeError("nope"))))
    assert ev[-1]["t"] == "error" and chat.messages == []


def test_stopping_still_counts_the_cost(src):
    chat, _ = ask.open_chat(None)
    g = ask.answer(chat, "Hi", src, Fake(reply(say("Long answer"))))
    assert next(g)["t"] == "text"
    g.close()
    assert claude.spent()["today"] == pytest.approx(0.008) and chat.messages == []


def test_lookups_are_limited(src):
    fake = Fake(*[reply(use("trends"), stop="tool_use") for _ in range(ask.MAX_LOOKUPS)], reply(say("Done.")))
    chat, _ = ask.open_chat(None)
    assert list(ask.answer(chat, "?", src, fake))[-1]["t"] == "done"
    assert fake.sent[-1]["tool_choice"] == {"type": "none"} and "tool_choice" not in fake.sent[0]


def test_cap_stops_a_question(src, monkeypatch):
    monkeypatch.setenv("STRIDE_AI_DAILY_CAP", "0")
    chat, _ = ask.open_chat(None)
    fake = Fake()
    assert "limit" in list(ask.answer(chat, "?", src, fake))[-1]["error"] and not fake.sent


# ── Route ────────────────────────────────────────────────────────────────────
def test_route(app_client, monkeypatch):
    stride, c = app_client
    assert c.post("/api/ask", json={"question": "hi"}).status_code == 401
    monkeypatch.setattr(stride, "_get_token", lambda k, d=None: "x")
    monkeypatch.setattr(stride, "strava_activities", lambda types=None: [])
    assert c.post("/api/ask", data="question=hi").status_code == 403            # a plain form from another site
    assert c.post("/api/ask", json={"question": "hi"}, headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403
    assert c.post("/api/ask", json={"question": "  "}).status_code == 400
    assert c.post("/api/ask", json={"question": "x" * 2001}).status_code == 400
    fake = Fake(reply(use("trends"), use("race_outlook", "t2"), stop="tool_use"), reply(say("All good.")))
    monkeypatch.setattr(claude, "client", lambda key=None: fake)
    r = c.post("/api/ask", json={"question": "hi", "chat": "gone"})
    ev = [json.loads(x) for x in r.get_data(as_text=True).splitlines()]
    assert ev[0]["t"] == "forgot" and ev[-1]["t"] == "done"
    assert not any(b.get("is_error") for b in fake.sent[1]["messages"][-1]["content"]), fake.sent[1]["messages"][-1]
    assert c.get("/api/ai/usage").get_json()["cap"] == 1.0
