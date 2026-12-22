"""Every call Stride makes to Claude goes through here.

  MODELS        which model each feature uses, and how hard it thinks
  text()        one prompt in, text out (brief, weekly check-in, 12-week review)
  spent()       what today and this month have cost, from the ai_usage table
  check_cap()   stops everything once today's spending reaches the daily cap

Costs are worked out from the token counts Claude returns, at list price. The
Claude Console has the final bill.
"""
from __future__ import annotations

import sqlite3
from datetime import date, datetime

from .env import read_env

OPUS, SONNET = "claude-opus-5-6", "claude-sonnet-5-6"

#: feature -> (model, effort, max_tokens). Thinking counts toward max_tokens.
MODELS = {
    "brief": (SONNET, "low", 4000),       # and the weekly check-in
    "insights": (OPUS, "medium", 12000),
    "ask": (OPUS, "medium", 12000),
}

#: $ per million tokens: input, output, cache read, cache write (5 minutes)
PRICES = {
    "claude-opus-5-6": (4.0, 20.0, 0.20, 5.0),
    "claude-opus-5-5": (4.0, 20.0, 0.20, 5.0),
    "claude-sonnet-5-6": (2.0, 10.0, 0.10, 2.5),
    "claude-sonnet-5-5": (2.0, 10.0, 0.10, 2.5),
    "claude-haiku-4-5-20251001": (1.0, 5.0, 0.10, 1.25),
}
DEFAULT_PRICE = (5.0, 25.0, 0.50, 6.25)   # an unlisted model is counted high, never as free
DEFAULT_CAP = 1.00                        # dollars a day

FALLBACK_BETA = "server-side-fallback-2026-07-01"

SCHEMA = """
CREATE TABLE IF NOT EXISTS ai_usage (
    id          INTEGER PRIMARY KEY,
    at          TEXT NOT NULL,
    feature     TEXT NOT NULL,
    model       TEXT NOT NULL,
    input       INTEGER, output INTEGER, cache_read INTEGER, cache_write INTEGER,
    cost_usd    REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_ai_usage_at ON ai_usage(at);
"""


class ClaudeError(Exception):
    """Something went wrong; str() is a message to show as it is."""


# ── Settings ─────────────────────────────────────────────────────────────────
def settings(feature: str) -> tuple[str, str, int]:
    """(model, effort, max_tokens). STRIDE_AI_MODEL in .env overrides the model everywhere."""
    model, effort, max_tokens = MODELS[feature]
    return read_env("STRIDE_AI_MODEL") or model, effort, max_tokens


def request_args(feature: str) -> dict:
    """The arguments every request for this feature shares."""
    model, effort, max_tokens = settings(feature)
    args = {"model": model, "max_tokens": max_tokens}
    if model.startswith(("claude-opus-5", "claude-sonnet-5")):
        # If a safety check declines a request by mistake, another model answers it
        args.update(output_config={"effort": effort}, fallbacks="default", betas=[FALLBACK_BETA])
    return args


def daily_cap() -> float:
    try:
        return max(0.0, float(read_env("STRIDE_AI_DAILY_CAP") or DEFAULT_CAP))
    except ValueError:
        return DEFAULT_CAP


# ── Spending ─────────────────────────────────────────────────────────────────
def _conn() -> sqlite3.Connection:
    from .sync import connect
    conn = connect()
    conn.executescript(SCHEMA)
    return conn


def cost(model: str, usage) -> float:
    p_in, p_out, p_read, p_write = PRICES.get(model, DEFAULT_PRICE)
    n = lambda key: getattr(usage, key, 0) or 0
    return (n("input_tokens") * p_in + n("output_tokens") * p_out
            + n("cache_read_input_tokens") * p_read + n("cache_creation_input_tokens") * p_write) / 1e6


def record(feature: str, response) -> float:
    """Log one response's tokens and cost. Returns the cost in dollars."""
    u, usd = response.usage, cost(response.model, response.usage)
    conn = _conn()
    try:
        conn.execute(
            "INSERT INTO ai_usage (at, feature, model, input, output, cache_read, cache_write, cost_usd) VALUES (?,?,?,?,?,?,?,?)",
            (datetime.now().isoformat(timespec="seconds"), feature, response.model, u.input_tokens, u.output_tokens,
             u.cache_read_input_tokens or 0, u.cache_creation_input_tokens or 0, usd))
        conn.commit()
    finally:
        conn.close()
    return usd


def spent(today: date | None = None) -> dict:
    today = today or date.today()
    conn = _conn()
    try:
        total = lambda prefix: conn.execute("SELECT COALESCE(SUM(cost_usd), 0) FROM ai_usage WHERE at LIKE ?", (prefix + "%",)).fetchone()[0]
        return {"today": round(total(today.isoformat()), 4), "month": round(total(today.isoformat()[:7]), 4), "cap": daily_cap()}
    finally:
        conn.close()


def check_cap() -> None:
    s = spent()
    if s["today"] >= s["cap"]:
        raise ClaudeError(f"Stride has reached today's ${s['cap']:.2f} limit for Claude. It resets at midnight.")


# ── Calls ────────────────────────────────────────────────────────────────────
def client(api_key: str | None = None):
    api_key = api_key or read_env("ANTHROPIC_API_KEY")
    if not api_key:
        raise ClaudeError("Add ANTHROPIC_API_KEY to Stride's .env file, then restart Stride.")
    try:
        import anthropic
    except ImportError as exc:
        raise ClaudeError("Stride is missing the anthropic package. Run: .venv/bin/pip install -r requirements.txt") from exc
    return anthropic.Anthropic(api_key=api_key, timeout=90.0, max_retries=1)


def explain(exc: Exception) -> ClaudeError:
    """An API failure in words that say what to do about it."""
    if isinstance(exc, ClaudeError):
        return exc
    import anthropic
    if isinstance(exc, anthropic.APIStatusError) and "credit balance" in str(exc).lower():
        return ClaudeError("Your Claude API credits have run out. Add more at platform.claude.com, under Billing.")
    if isinstance(exc, (anthropic.AuthenticationError, anthropic.PermissionDeniedError)):
        return ClaudeError("Claude didn't accept the API key. Check ANTHROPIC_API_KEY in Stride's .env file.")
    if isinstance(exc, anthropic.NotFoundError):
        return ClaudeError("Claude doesn't recognize that model. Check STRIDE_AI_MODEL in Stride's .env file.")
    if isinstance(exc, anthropic.RateLimitError):
        return ClaudeError("Claude is getting too many requests right now. Try again in a minute.")
    if isinstance(exc, anthropic.APIStatusError):
        return ClaudeError("Claude is having trouble right now. Try again in a minute." if exc.status_code >= 500
                           else f"Claude turned the request down (error {exc.status_code}).")
    if isinstance(exc, anthropic.APIConnectionError):
        return ClaudeError("Stride couldn't reach Claude. Check the Mac's internet connection.")
    return ClaudeError(f"Something went wrong asking Claude ({type(exc).__name__}).")


def answer_text(response) -> str:
    """The reply's text, without the thinking blocks that come before it."""
    return "".join(b.text for b in response.content if b.type == "text").strip()


def text(prompt: str, feature: str, api_key: str | None = None) -> str:
    """One prompt, one reply. Raises ClaudeError."""
    c = client(api_key)
    check_cap()
    try:
        response = c.beta.messages.create(messages=[{"role": "user", "content": prompt}], **request_args(feature))
    except Exception as exc:  # noqa: BLE001 - explain() sorts them out
        raise explain(exc) from exc
    record(feature, response)
    out = answer_text(response)
    if response.stop_reason == "refusal" or not out:
        raise ClaudeError("Claude didn't write an answer this time. Try again.")
    return out
