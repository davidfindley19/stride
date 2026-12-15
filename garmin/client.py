"""Garmin Connect Personal API client for Stride.

Auth flow (per developer.garmin.com/gc-developer-program/personal):
  1. Personal API key is created at connect.garmin.com/app/settings/personalApiToken
  2. POST the key to the token endpoint -> access token valid 24h (no refresh tokens)
  3. Call data endpoints on https://personal.connectapi.garmin.com with the access token

The access token is cached on disk (mode 600) so the sync job doesn't re-exchange
the key on every run.
"""
from __future__ import annotations

import json
import os
import time
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Iterator

import requests

from .env import read_env

BASE_URL = "https://personal.connectapi.garmin.com"
TOKEN_URL = (
    BASE_URL
    + "/personalapitoken-service/personal-api/personal-api-key/token"
)

# Max range (days) per request, from the Swagger descriptions.
RANGE_LIMITS = {
    "sleep": 31,
    "body_battery": 31,
    "stress": 28,
    "hrv": 31,  # not documented; 31 keeps us in line with the other services
    "dailies": 365,
}

DEFAULT_TOKEN_CACHE = Path(__file__).resolve().parent.parent / ".garmin_token.json"


class GarminAuthError(RuntimeError):
    pass


class GarminClient:
    def __init__(
        self,
        api_key: str | None = None,
        token_cache: Path | str | None = None,
        session: requests.Session | None = None,
        timeout: int = 30,
    ):
        self.api_key = api_key or read_env("GARMIN_PERSONAL_API_KEY")
        if not self.api_key:
            raise GarminAuthError(
                "GARMIN_PERSONAL_API_KEY is not set. Add it to .env."
            )
        self.token_cache = Path(token_cache or os.environ.get(
            "GARMIN_TOKEN_CACHE", DEFAULT_TOKEN_CACHE))
        self.session = session or requests.Session()
        self.timeout = timeout
        self._token: str | None = None
        self._expires_at: float = 0

    # ---------- auth ----------
    def _load_cached_token(self) -> None:
        try:
            data = json.loads(self.token_cache.read_text())
        except (FileNotFoundError, json.JSONDecodeError):
            return
        if data.get("expires_at", 0) > time.time() + 300:
            self._token = data["access_token"]
            self._expires_at = data["expires_at"]

    def _save_cached_token(self) -> None:
        self.token_cache.write_text(json.dumps(
            {"access_token": self._token, "expires_at": self._expires_at}))
        try:
            os.chmod(self.token_cache, 0o600)
        except OSError:
            pass

    @staticmethod
    def _parse_token_response(body: Any) -> tuple[str, float]:
        """The token response shape isn't in the public Swagger spec, so accept
        the common spellings and fall back to Garmin's documented 24h lifetime."""
        if isinstance(body, str):
            return body.strip().strip('"'), 24 * 3600
        token = (body.get("accessToken") or body.get("access_token")
                 or body.get("token"))
        if not token:
            raise GarminAuthError(
                f"Token response had no token field (keys: {sorted(body)})")
        ttl = body.get("expiresIn") or body.get("expires_in") or 24 * 3600
        return token, float(ttl)

    def token(self, force: bool = False) -> str:
        if not force and self._token and self._expires_at > time.time() + 300:
            return self._token
        if not force:
            self._load_cached_token()
            if self._token:
                return self._token
        resp = self.session.post(
            TOKEN_URL,
            # The token endpoint answers 406 to "Accept: application/json",
            # so accept whatever it returns; _parse_token_response handles
            # both JSON and a bare token string.
            headers={"Authorization": f"ApiKey {self.api_key}",
                     "Accept": "*/*"},
            timeout=self.timeout,
        )
        if resp.status_code in (401, 403):
            raise GarminAuthError(
                "Garmin rejected the personal API key "
                f"(HTTP {resp.status_code}). It may be expired or deleted.")
        if not resp.ok:
            raise GarminAuthError(
                f"Token request failed: HTTP {resp.status_code} "
                f"({resp.headers.get('Content-Type', '?')}): {resp.text[:200]}")
        try:
            body = resp.json()
        except ValueError:
            body = resp.text
        token, ttl = self._parse_token_response(body)
        self._token = token
        self._expires_at = time.time() + ttl
        self._save_cached_token()
        return token

    # ---------- requests ----------
    def get(self, path: str, params: dict | None = None) -> Any:
        stale = False
        for attempt in range(2):
            resp = self.session.get(
                BASE_URL + path,
                params=params,
                headers={"Authorization": f"Bearer {self.token(force=stale)}",
                         "Accept": "application/json"},
                timeout=self.timeout,
            )
            if resp.status_code == 401 and attempt == 0:
                stale = True  # cached token went stale; exchange the key again
                continue
            if resp.status_code == 204:
                return None
            if resp.status_code == 429 and attempt == 0:
                # Rate limited: wait and retry with the same token (no point
                # waiting after the last attempt, it raises below)
                time.sleep(int(resp.headers.get("Retry-After", 30)))
                continue
            resp.raise_for_status()
            return resp.json() if resp.content else None
        resp.raise_for_status()
        return None

    # ---------- endpoint helpers ----------
    @staticmethod
    def chunks(start: date, end: date, max_days: int) -> Iterator[tuple[date, date]]:
        cur = start
        while cur <= end:
            stop = min(end, cur + timedelta(days=max_days - 1))
            yield cur, stop
            cur = stop + timedelta(days=1)

    def hrv(self, start: date, end: date) -> list[dict]:
        out: list[dict] = []
        for a, b in self.chunks(start, end, RANGE_LIMITS["hrv"]):
            data = self.get(f"/hrv-service/hrv/daily/{a}/{b}") or {}
            out.extend(data.get("hrvSummaries") or [])
        return out

    def sleep(self, start: date, end: date) -> list[dict]:
        out: list[dict] = []
        for a, b in self.chunks(start, end, RANGE_LIMITS["sleep"]):
            out.extend(self.get("/sleep-service/sleep/dailySleepSummariesByDate",
                                {"startDate": str(a), "endDate": str(b)}) or [])
        return out

    def body_battery(self, start: date, end: date) -> list[dict]:
        out: list[dict] = []
        for a, b in self.chunks(start, end, RANGE_LIMITS["body_battery"]):
            out.extend(self.get("/wellness-service/wellness/bodyBattery/reports/daily",
                                {"startDate": str(a), "endDate": str(b)}) or [])
        return out

    def daily_summaries(self, start: date, end: date) -> list[dict]:
        out: list[dict] = []
        for a, b in self.chunks(start, end, RANGE_LIMITS["dailies"]):
            data = self.get("/usersummary-service/v2/dailysummaries",
                            {"startDate": str(a), "endDate": str(b)}) or {}
            out.extend(data.get("data") or [])
        return out

    def activities(self, start: date, end: date, limit: int = 100) -> list[dict]:
        out: list[dict] = []
        offset = 0
        while True:
            page = self.get("/activitylist-service/activities/search/activities", {
                "startDate": str(start), "endDate": str(end),
                "start": offset, "limit": limit, "sortOrder": "asc",
            }) or []
            out.extend(page)
            if len(page) < limit:
                return out
            offset += limit

    def activity_file(self, activity_id: int) -> bytes:
        resp = self.session.get(
            f"{BASE_URL}/download-service/files/activity/{activity_id}",
            headers={"Authorization": f"Bearer {self.token()}"},
            timeout=self.timeout,
        )
        resp.raise_for_status()
        return resp.content
