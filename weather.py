"""Run weather for the Today tab: the best window to run outside today, what
to wear, and a warning when ice, storms or extreme cold make indoors smarter.

- Forecast: Open-Meteo (free, no key), fetched server-side and cached 30 min.
- Location: STRIDE_LAT / STRIDE_LON from .env, else the median start point of
  recent outdoor Garmin activities (rounded to ~1 km before it leaves the Mac).
- Everything below fetch/forecast is pure and unit-tested.
"""
from __future__ import annotations

import json
import logging
import statistics
import time
from datetime import date, datetime, timedelta

import requests

from garmin.env import read_env

log = logging.getLogger("stride")

FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
HOURLY = ("temperature_2m,apparent_temperature,precipitation_probability,precipitation,"
          "wind_speed_10m,wind_gusts_10m,weather_code")
CACHE_SECONDS = 30 * 60
RETRY_SECONDS = 5 * 60          # after a failed fetch, don't retry on every page load
TIMEOUT = 10

# Activities that never leave the house (their start point, if any, says nothing)
INDOOR_TYPES = {"treadmill_running", "indoor_running", "indoor_cardio", "strength_training", "hiit",
                "bootcamp", "boot_camp", "virtual_ride", "virtual_run", "indoor_cycling", "indoor_rowing",
                "yoga", "pilates", "breathwork", "elliptical", "stair_climbing", "floor_climbing",
                "indoor_walking", "lap_swimming", "indoor_climbing", "fitness_equipment"}

# WMO weather codes: label, short label (hourly strip), kind
CODES = {
    0: ("Clear", "Clear", "clear"), 1: ("Mostly clear", "Clear", "clear"),
    2: ("Partly cloudy", "Partly", "cloud"), 3: ("Cloudy", "Cloudy", "cloud"),
    45: ("Fog", "Fog", "fog"), 48: ("Freezing fog", "Fog", "fog"),
    51: ("Light drizzle", "Drizzle", "rain"), 53: ("Drizzle", "Drizzle", "rain"),
    55: ("Heavy drizzle", "Drizzle", "rain"),
    56: ("Freezing drizzle", "Ice", "ice"), 57: ("Freezing drizzle", "Ice", "ice"),
    61: ("Light rain", "Rain", "rain"), 63: ("Rain", "Rain", "rain"), 65: ("Heavy rain", "Rain", "rain"),
    66: ("Freezing rain", "Ice", "ice"), 67: ("Freezing rain", "Ice", "ice"),
    71: ("Light snow", "Snow", "snow"), 73: ("Snow", "Snow", "snow"), 75: ("Heavy snow", "Snow", "snow"),
    77: ("Snow grains", "Snow", "snow"),
    80: ("Showers", "Rain", "rain"), 81: ("Showers", "Rain", "rain"), 82: ("Heavy showers", "Rain", "rain"),
    85: ("Snow showers", "Snow", "snow"), 86: ("Heavy snow showers", "Snow", "snow"),
    95: ("Thunderstorm", "Storm", "storm"), 96: ("Thunderstorm, hail", "Storm", "storm"),
    99: ("Thunderstorm, hail", "Storm", "storm"),
}
SEVERITY = {"clear": 0, "cloud": 1, "fog": 2, "rain": 3, "snow": 4, "ice": 5, "storm": 6}
CODE_PENALTY = {"fog": 5, "snow": 15, "ice": 40, "storm": 50}
HEAVY_SNOW = {75, 86}

COMFORT = (45, 60)               # feels-like °F where running feels best
GOOD, FAIR = 70, 45              # hour/window score thresholds (0-100)


# ── Location ─────────────────────────────────────────────────────────────
def is_indoor(type_key: str | None) -> bool:
    t = (type_key or "").lower()
    return t in INDOOR_TYPES or any(w in t for w in ("indoor", "treadmill", "virtual"))


def median_location(rows, limit: int = 40) -> tuple[float, float] | None:
    """rows: (type_key, raw_json) newest first. Median start point of the most
    recent outdoor activities that have GPS."""
    lats, lons = [], []
    for type_key, raw in rows:
        if is_indoor(type_key) or not raw:
            continue
        try:
            j = json.loads(raw)
            lat, lon = float(j["startLatitude"]), float(j["startLongitude"])
        except (ValueError, TypeError, KeyError):
            continue
        if not (-90 <= lat <= 90 and -180 <= lon <= 180) or (lat == 0 and lon == 0):
            continue
        lats.append(lat)
        lons.append(lon)
        if len(lats) >= limit:
            break
    if not lats:
        return None
    return statistics.median(lats), statistics.median(lons)


def home_location(conn, env=None) -> dict | None:
    """{lat, lon, source}: .env override first, else recent outdoor Garmin starts."""
    env = env or read_env
    try:
        lat, lon = float(env("STRIDE_LAT")), float(env("STRIDE_LON"))
        if -90 <= lat <= 90 and -180 <= lon <= 180:
            return {"lat": round(lat, 2), "lon": round(lon, 2), "source": "settings"}
    except (TypeError, ValueError):
        pass
    rows = conn.execute(
        "SELECT type_key, raw_json FROM garmin_activities WHERE raw_json LIKE '%startLatitude%' "
        "ORDER BY start_local DESC LIMIT 200").fetchall()
    loc = median_location([(r[0], r[1]) for r in rows])
    if not loc:
        return None
    return {"lat": round(loc[0], 2), "lon": round(loc[1], 2), "source": "garmin"}


# ── Fetch (cached) ───────────────────────────────────────────────────────
_cache: dict = {}


def fetch_forecast(lat: float, lon: float) -> dict:
    r = requests.get(FORECAST_URL, timeout=TIMEOUT, params={
        "latitude": lat, "longitude": lon, "hourly": HOURLY, "daily": "sunrise,sunset",
        "temperature_unit": "fahrenheit", "wind_speed_unit": "mph", "precipitation_unit": "inch",
        "timezone": "auto", "forecast_days": 2, "past_days": 1,   # yesterday: snow or rain that may have frozen
    })
    r.raise_for_status()
    data = r.json()
    if not isinstance(data, dict) or not (data.get("hourly") or {}).get("time"):
        raise ValueError("forecast has no hourly data")
    return data


def forecast(lat: float, lon: float) -> dict | None:
    """The raw forecast, or None if Open-Meteo can't be reached (cached either way)."""
    key = (round(lat, 2), round(lon, 2))
    hit = _cache.get(key)
    if hit and time.time() - hit[0] < (CACHE_SECONDS if hit[1] else RETRY_SECONDS):
        return hit[1]
    try:
        data = fetch_forecast(*key)
    except Exception as exc:  # noqa: BLE001 - the card just says weather is unavailable
        log.warning("weather unavailable: %s", exc)
        data = None
    _cache[key] = (time.time(), data)
    return data


# ── Parsing ──────────────────────────────────────────────────────────────
def _num(v):
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def parse_hours(raw: dict) -> list[dict]:
    h = raw.get("hourly") or {}
    times = h.get("time") or []

    def col(name):
        v = list(h.get(name) or [])
        return v + [None] * (len(times) - len(v))

    temp, feels, pop, precip = col("temperature_2m"), col("apparent_temperature"), \
        col("precipitation_probability"), col("precipitation")
    wind, gust, code = col("wind_speed_10m"), col("wind_gusts_10m"), col("weather_code")
    out = []
    for i, t in enumerate(times):
        try:
            when = datetime.fromisoformat(t)
        except (TypeError, ValueError):
            continue
        tf = _num(temp[i])
        ff = _num(feels[i])
        if tf is None and ff is None:
            continue
        c = int(code[i]) if _num(code[i]) is not None else None
        out.append({"time": when, "temp": tf if tf is not None else ff, "feels": ff if ff is not None else tf,
                    "pop": _num(pop[i]) or 0, "precip": _num(precip[i]) or 0,
                    "wind": _num(wind[i]) or 0, "gust": _num(gust[i]) or 0, "code": c})
    return out


def parse_sun(raw: dict) -> dict:
    """{date: (sunrise, sunset)}"""
    d = raw.get("daily") or {}
    out = {}
    for day, rise, sets in zip(d.get("time") or [], d.get("sunrise") or [], d.get("sunset") or []):
        try:
            out[date.fromisoformat(day)] = (datetime.fromisoformat(rise), datetime.fromisoformat(sets))
        except (TypeError, ValueError):
            continue
    return out


def kind(code) -> str:
    return CODES.get(code, ("", "", "cloud"))[2] if code is not None else "cloud"


def label(code, short: bool = False) -> str:
    c = CODES.get(code)
    return (c[1] if short else c[0]) if c else ""


# ── Scoring ──────────────────────────────────────────────────────────────
def score_hour(h: dict) -> int:
    """0-100: how good this hour is for a run outside."""
    feels = h["feels"]
    pen = 0.0
    if feels < COMFORT[0]:
        pen += (COMFORT[0] - feels) * 1.5
    elif feels > COMFORT[1]:
        pen += (feels - COMFORT[1]) * 2.0      # heat costs more than cold
    pen += h["pop"] * 0.3
    pen += min(30.0, h["precip"] * 100)        # inches per hour
    pen += max(0.0, h["wind"] - 10) * 1.0
    pen += max(0.0, h["gust"] - 25) * 0.5
    pen += CODE_PENALTY.get(kind(h["code"]), 0)
    return max(0, min(100, round(100 - pen)))


def rating(score: int) -> str:
    return "good" if score >= GOOD else "fair" if score >= FAIR else "poor"


def _daylight(h: dict, sun: dict) -> bool:
    rise, sets = sun.get(h["time"].date(), (None, None))
    if rise is None:
        return 7 <= h["time"].hour <= 18
    return h["time"] >= rise - timedelta(minutes=30) and h["time"] + timedelta(hours=1) <= sets + timedelta(minutes=30)


def candidates(hours: list[dict], sun: dict, now: datetime) -> tuple[list[dict], str]:
    """Daylight hours still usable today (over half the hour left), else
    tomorrow morning's."""
    today = [h for h in hours if h["time"].date() == now.date() and _daylight(h, sun)
             and h["time"] + timedelta(minutes=30) > now]
    if today:
        return today, "today"
    tomorrow = now.date() + timedelta(days=1)
    return [h for h in hours if h["time"].date() == tomorrow and _daylight(h, sun) and h["time"].hour < 12], "tomorrow"


def best_window(cands: list[dict], length: int = 2) -> list[dict]:
    """The consecutive run of `length` hours with the best average score
    (earliest wins ties); a single hour if that's all there is."""
    best, best_score = [], -1.0
    for i in range(len(cands)):
        run = cands[i:i + length]
        if len(run) < length or run[-1]["time"] - run[0]["time"] != timedelta(hours=length - 1):
            continue
        s = sum(h["score"] for h in run) / length
        if s > best_score:
            best, best_score = run, s
    if not best and cands:
        best = [max(cands, key=lambda h: h["score"])]
    return best


def clock(hour: int) -> str:
    return f"{hour % 12 or 12} {'am' if hour % 24 < 12 else 'pm'}"


def window_label(start: int, end: int) -> str:
    """'2–4 pm', '11 am–1 pm'."""
    a, b = clock(start), clock(end)
    if a[-2:] == b[-2:]:
        return f"{a[:-3]}–{b}"
    return f"{a}–{b}"


def hhmm(dt: datetime | None) -> str | None:
    return dt.strftime("%H:%M") if dt else None


# ── Advice ───────────────────────────────────────────────────────────────
def what_to_wear(feels: float, wind: float = 0, pop: float = 0, kinds=()) -> str:
    """One short line by feels-like °F, wind and rain/snow."""
    if feels >= 80:
        base = "Singlet and shorts, a cap and water"
    elif feels >= 65:
        base = "Shorts and a singlet or light tee"
    elif feels >= 55:
        base = "Shorts and a tee"
    elif feels >= 45:
        base = "Shorts and a long sleeve"
    elif feels >= 35:
        base = "Tights or shorts, long sleeve, light gloves"
    elif feels >= 25:
        base = "Tights, long sleeve, gloves and a hat"
    elif feels >= 15:
        base = "Tights, base layer and jacket, gloves and a hat"
    elif feels >= 5:
        base = "Thermal tights, two layers, mittens, hat and a neck gaiter"
    elif feels >= -10:
        base = "Thermal tights, two layers and a windproof shell, mittens, balaclava"
    else:
        base = "Full winter kit: windproof shell, mittens, every bit of skin covered"
    extras = []
    if wind >= 15 and feels < 50 and "windproof" not in base:
        extras.append("a windproof shell")
    if pop >= 50 and feels >= 35 and not {"snow", "ice"} & set(kinds):
        extras.append("a light rain jacket")
    if {"snow", "ice"} & set(kinds):
        extras.append("trail shoes or traction")
    return base + (", plus " + " and ".join(extras) if extras else "")


def alert(window: list[dict], before: list[dict]) -> tuple[str | None, str | None, bool]:
    """(kind, text, go indoors?) for the most serious hazard in the window,
    looking back over the hours before it for rain or snow that may have frozen."""
    if not window:
        return None, None, False
    kinds = {kind(h["code"]) for h in window}
    feels = min(h["feels"] for h in window)
    hot = max(h["feels"] for h in window)
    low = min(h["temp"] for h in window)
    gust = max(h["gust"] for h in window)
    wet_before = any(kind(h["code"]) == "rain" and h["precip"] >= 0.01 for h in before)
    snow_before = any(kind(h["code"]) == "snow" for h in before)
    if "storm" in kinds:
        return "storm", "Storms possible. Treadmill or Zwift instead.", True
    if ("ice" in kinds or any(kind(h["code"]) == "ice" for h in before)
            or ("rain" in kinds and low <= 33) or (wet_before and low <= 31)):
        return "ice", "Ice risk on roads and paths. Treadmill or Zwift is safer.", True
    if feels <= -10:
        return "cold", f"Feels like {round(feels)}°: frostbite risk. Treadmill or Zwift.", True
    if hot >= 90:
        return "heat", f"Feels like {round(hot)}°. Go early and easy, or run indoors.", hot >= 95
    if any(h["code"] in HEAVY_SNOW for h in window):
        return "snow", "Heavy snow. Treadmill or Zwift is the easier call.", True
    if "snow" in kinds or (snow_before and low <= 34):
        return "snow", "Snow on the ground: expect slick spots.", False
    if gust >= 35:
        return "wind", f"Gusts to {round(gust)} mph.", gust >= 45
    return None, None, False


def strip(cands: list[dict], window: list[dict]) -> list[dict]:
    """A compact hourly strip over the candidate hours (every 1-3 h), always
    including the start of the best window."""
    n = len(cands)
    step = 1 if n <= 6 else 2 if n <= 12 else 3
    picks = cands[::step]
    if window and window[0] not in picks:
        picks = sorted(picks + [window[0]], key=lambda h: h["time"])
    best = {h["time"] for h in window}
    return [{"time": h["time"].isoformat(timespec="minutes"), "hour": h["time"].hour,
             "temp": round(h["temp"]), "feels": round(h["feels"]), "pop": round(h["pop"]),
             "wind": round(h["wind"]), "condition": label(h["code"]), "short": label(h["code"], short=True),
             "best": h["time"] in best} for h in picks]


def report(raw: dict, now: datetime, run: dict | None = None) -> dict:
    """Everything the Run weather card shows. run: today's planned outdoor run, if any."""
    hours = parse_hours(raw)
    for h in hours:
        h["score"] = score_hour(h)
    sun = parse_sun(raw)
    cur = next((h for h in hours if h["time"] <= now < h["time"] + timedelta(hours=1)), None)
    cands, day = candidates(hours, sun, now)
    win = best_window(cands)
    out = {
        "now": {"temp": round(cur["temp"]), "feels": round(cur["feels"]), "condition": label(cur["code"]),
                "wind": round(cur["wind"])} if cur else None,
        "window": None, "hours": [], "wear": None, "alert": None, "alert_kind": None, "indoor": False,
        "run": run,
    }
    if not win:
        return out
    start = win[0]["time"]
    end = win[-1]["time"] + timedelta(hours=1)
    rise, sets = sun.get(start.date(), (None, None))
    score = round(sum(h["score"] for h in win) / len(win))
    worst = max(win, key=lambda h: SEVERITY[kind(h["code"])])
    w = {
        "day": day, "date": str(start.date()), "start": hhmm(start), "end": hhmm(end),
        "label": window_label(start.hour, end.hour),
        "temp": round(sum(h["temp"] for h in win) / len(win)),
        "feels": round(sum(h["feels"] for h in win) / len(win)),
        "wind": round(max(h["wind"] for h in win)), "gust": round(max(h["gust"] for h in win)),
        "pop": round(max(h["pop"] for h in win)), "condition": label(worst["code"]),
        "score": score, "rating": rating(score),
        "sunrise": hhmm(rise), "sunset": hhmm(sets),
    }
    before = [h for h in hours if start - timedelta(hours=24) <= h["time"] < start]
    a_kind, a_text, indoor = alert(win, before)
    out.update({
        "window": w, "hours": strip(cands, win),
        # Snow or ice on the ground from earlier counts for footwear too
        "wear": what_to_wear(w["feels"], w["wind"], w["pop"],
                             {kind(h["code"]) for h in win} | ({a_kind} if a_kind in ("snow", "ice") else set())),
        "alert": a_text, "alert_kind": a_kind,
        "indoor": indoor or score < 35,
    })
    if out["indoor"] and not a_text:
        out["alert"] = "Rough out there. Treadmill or Zwift is fine today."
    return out
