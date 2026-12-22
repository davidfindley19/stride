"""Fuelin-style fueling for Stride.

- Food log: what you've eaten against the day's targets, what's left, and
  meals from your own meal plans that fit what's left.
- Session fuel: numbers for fuelling a workout (carbs per hour, gels, fluid,
  sodium, before and after) from its length, effort, the forecast, your
  sweat rate and how much carb your gut has been trained to take.
- Sweat-rate tests and a gut-training log that feed those numbers.
- Race fuel: carb loading for the days before a half marathon or longer, race
  breakfast and an in-race gel schedule from the predicted finish.

Guidance follows the sports-nutrition consensus (ACSM / IOC / ISSN position
stands): no carbs needed under ~45 min, 30-60 g/h for 1-2.5 h, up to 90 g/h
beyond that for a trained gut; drink to replace most (not all) of sweat loss;
carb load at ~7-10 g/kg/day for 36-48 h before races longer than ~90 min.

Pure functions first (unit-tested); the small SQLite store is at the bottom.
"""
from __future__ import annotations

import math
import re
import sqlite3
from datetime import date, datetime, timedelta
from statistics import mean, median

LB_TO_KG = 0.453592
OZ_TO_L = 0.0295735
GEL_G = 25                       # carbs in a typical gel
SODIUM_MG_PER_L = 900            # typical sweat sodium (~40 mmol/L) without a lab test
MAX_FLUID_ML_HR = 900            # most guts can't empty more than this while running
RUNNA_MIN_PER_MI = 10.5          # same estimate the Train week uses for Runna runs

MACRO_KEYS = ("cal", "protein", "carbs", "fat")


def iso_day(value) -> str:
    """A YYYY-MM-DD date string, or ValueError (fromisoformat alone also takes "20261218")."""
    v = str(value or "")
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", v):
        raise ValueError("date must be YYYY-MM-DD")
    return date.fromisoformat(v).isoformat()


def _r(x, step=5):
    """Round to a friendly step (5 g, 50 ml...)."""
    return int(step * round(float(x) / step))


# ── Food log ─────────────────────────────────────────────────────────────
SLOTS = ("breakfast", "lunch", "snack", "dinner", "pre", "during", "post")
SLOT_LABEL = {"breakfast": "Breakfast", "lunch": "Lunch", "snack": "Snack", "dinner": "Dinner",
              "pre": "Before training", "during": "During training", "post": "After training"}


def slot_for(hour: int) -> str:
    """The meal slot a time of day most likely is."""
    if hour < 11:
        return "breakfast"
    if hour < 15:
        return "lunch"
    if hour < 17:
        return "snack"
    if hour < 21:
        return "dinner"
    return "snack"


def meals_left(hour: int) -> int:
    """How many main eating occasions are usually left in the day after this hour."""
    if hour < 10:
        return 4
    if hour < 14:
        return 3
    if hour < 19:
        return 2
    return 1


def totals(entries) -> dict:
    out = {k: 0.0 for k in MACRO_KEYS}
    for e in entries:
        for k in MACRO_KEYS:
            out[k] += float(e.get(k) or 0)
    return {k: round(v) for k, v in out.items()}


def targets_from_macros(macros: dict) -> dict:
    return {"cal": macros.get("calories", 0), "protein": macros.get("protein_g", 0),
            "carbs": macros.get("carbs_g", 0), "fat": macros.get("fat_g", 0)}


def remaining(target: dict, eaten: dict) -> dict:
    return {k: round((target.get(k) or 0) - (eaten.get(k) or 0)) for k in MACRO_KEYS}


def progress(target: dict, eaten: dict) -> dict:
    """Share of each target eaten so far (0-1+, None without a target)."""
    return {k: (round(eaten.get(k, 0) / target[k], 3) if target.get(k) else None) for k in MACRO_KEYS}


_SLOT_WORDS = {
    "breakfast": ("breakfast", "pre-run", "morning"),
    "lunch": ("lunch",),
    "dinner": ("dinner",),
    "snack": ("snack",),
    "pre": ("pre-run", "pre run", "breakfast", "snack"),
    "post": ("recovery", "post-run", "post run", "drink", "shake"),
}


def _slot_match(meal: dict, slot: str) -> bool:
    words = _SLOT_WORDS.get(slot)
    t = (meal.get("type") or "").lower()
    return bool(words) and any(w in t for w in words)


def normalize_meal(m: dict) -> dict | None:
    """A meal with cal/protein/carbs/fat as numbers (p/c/f and calories accepted),
    other fields (urgency, prep, flags) kept. None without protein and carbs."""
    try:
        p, c = float(m.get("protein", m.get("p"))), float(m.get("carbs", m.get("c")))
        f = float(m.get("fat", m.get("f")) or 0)
        cal = float(m.get("cal") or m.get("calories") or 4 * p + 4 * c + 9 * f)
    except (TypeError, ValueError):
        return None
    if not (m.get("name") or "").strip():
        return None
    return {**m, "name": m["name"].strip(), "protein": round(p), "carbs": round(c), "fat": round(f), "cal": round(cal)}


def catalog(meals_json: dict | None, recovery_json: dict | None = None) -> list[dict]:
    """Every meal in meals.json (all plans) and recovery_meals.json, deduped by
    name, with the macro fields normalised to cal/protein/carbs/fat."""
    found, seen = [], set()

    def add(m, src):
        n = normalize_meal(m) if isinstance(m, dict) else None
        if not n or n["name"].lower() in seen:
            return
        seen.add(n["name"].lower())
        found.append({"name": n["name"], "type": m.get("type") or "", "cal": n["cal"], "protein": n["protein"],
                      "carbs": n["carbs"], "fat": n["fat"], "desc": m.get("desc") or "", "source": src,
                      "tags": list(m.get("tags") or [])})

    for plan in ((meals_json or {}).get("plans") or {}).values():
        if plan.get("type") == "periodized":
            for d in (plan.get("days") or {}).values():
                for m in d.get("meals") or []:
                    add(m, plan.get("label") or "Meal plan")
        elif plan.get("type") == "calendar":
            for d in plan.get("days") or []:
                for m in d.get("meals") or []:
                    add(m, plan.get("label") or "Meal plan")
        else:
            for m in plan.get("meals") or []:
                add(m, plan.get("label") or "Meal plan")
    for m in (recovery_json or {}).get("meals") or []:
        add({**m, "type": m.get("type") or "recovery"}, "Recovery meals")
    return found


def suggest(meals: list[dict], left: dict, hour: int, slot: str | None = None, limit: int = 3) -> dict:
    """Meals that best fit the next eating occasion: an even share of what's
    left (protein and carbs matter most). {slot, aim, meals, done}."""
    slot = slot or slot_for(hour)
    n = meals_left(hour)
    aim = {k: max(0, left.get(k, 0)) / n for k in MACRO_KEYS}
    if left.get("protein", 0) <= 10 and left.get("carbs", 0) <= 15:
        return {"slot": slot, "aim": None, "meals": [], "done": True}

    def score(m):
        # Relative misses, weighted toward protein and carbs; going over the
        # calories that are left costs extra
        d = (1.3 * abs(m["protein"] - aim["protein"]) / max(aim["protein"], 20)
             + 1.2 * abs(m["carbs"] - aim["carbs"]) / max(aim["carbs"], 25)
             + 0.6 * abs(m["fat"] - aim["fat"]) / max(aim["fat"], 10))
        if m["cal"] > max(left.get("cal", 0), 0) + 100:
            d += 1.5
        if _slot_match(m, slot):
            d -= 0.35
        return d

    ranked = sorted(meals, key=score)[:limit]
    return {"slot": slot, "aim": {k: round(v) for k, v in aim.items()}, "meals": ranked, "done": False}


def clean_entry(data: dict) -> dict:
    """Validate a food-log POST. Raises ValueError with a message for the user."""
    name = str(data.get("name") or "").strip()[:120]
    if not name:
        raise ValueError("Give the food a name")
    out = {"name": name}
    for k in ("protein", "carbs", "fat", "cal"):
        v = data.get(k)
        if v in (None, ""):
            out[k] = None
            continue
        v = float(v)
        if not math.isfinite(v) or v < 0 or v > (6000 if k == "cal" else 800):
            raise ValueError(f"{k} looks wrong")
        out[k] = round(v, 1)
    if out["protein"] is None and out["carbs"] is None and out["fat"] is None and out["cal"] is None:
        raise ValueError("Add calories or at least one macro")
    for k in ("protein", "carbs", "fat"):
        out[k] = out[k] or 0.0
    if out["cal"] is None:
        out["cal"] = round(4 * out["protein"] + 4 * out["carbs"] + 9 * out["fat"])
    servings = data.get("servings")
    if servings not in (None, "", 1, "1"):
        s = float(servings)
        if not math.isfinite(s) or not 0 < s <= 10:
            raise ValueError("Servings should be between 0 and 10")
        for k in MACRO_KEYS:
            out[k] = round(out[k] * s, 1)
        if s != 1:
            out["name"] = f"{name} ×{s:g}"
    slot = str(data.get("slot") or "").lower()
    out["slot"] = slot if slot in SLOTS else None
    d = str(data.get("date") or "")
    out["date"] = iso_day(d) if d else None
    return out


# ── Session fuel ─────────────────────────────────────────────────────────
SPORT_OF = {"Run": "run", "VirtualRun": "run", "TrailRun": "run", "Ride": "ride", "VirtualRide": "ride",
            "EBikeRide": "ride", "WeightTraining": "strength", "Strength": "strength", "Workout": "burn",
            "Burn": "burn", "HighIntensityIntervalTraining": "burn", "Crossfit": "burn",
            "CircuitTraining": "burn", "Session": "other", None: "run"}
INDOOR_HINTS = ("treadmill", "zwift", "virtual", "indoor", "peloton", "burn")


def entry_minutes(e: dict) -> int:
    """Length of a schedule entry: done (moving time), planned (minutes) or a
    Runna run (miles at an easy pace)."""
    if e.get("moving_time"):
        return round(e["moving_time"] / 60)
    if e.get("minutes"):
        return round(e["minutes"])
    if e.get("miles"):
        return round(e["miles"] * RUNNA_MIN_PER_MI)
    return 45


def estimated_sweat_l_hr(temp_f: float | None, sport: str = "run", intensity: str = "moderate") -> float:
    """A typical sweat rate when there's no test: ~0.8 L/h running at 60 °F,
    up ~0.1 L/h per 10 °F warmer. Strength and easy efforts sweat less."""
    t = 60 if temp_f is None else temp_f
    base = 0.8 + 0.01 * (t - 60)
    base *= {"strength": 0.55, "burn": 0.85, "ride": 0.9}.get(sport, 1.0)
    base *= {"easy": 0.85, "rest": 0.8, "hard": 1.1, "long": 1.0}.get(intensity, 1.0)
    return round(max(0.35, min(base, 2.2)), 2)


def personal_sweat(tests: list[dict], temp_f: float | None) -> tuple[float, str] | None:
    """Your sweat rate from saved tests: tests in similar weather (±12 °F)
    first, else all of them shifted ~0.01 L/h per °F. (rate, basis) or None."""
    good = [t for t in tests if t.get("sweat_l_hr")]
    if not good:
        return None
    if temp_f is not None:
        near = [t for t in good if t.get("temp_f") is not None and abs(t["temp_f"] - temp_f) <= 12]
        if near:
            return round(mean(t["sweat_l_hr"] for t in near), 2), f"{len(near)} test{'s' if len(near) > 1 else ''} in similar weather"
        shifted = [t["sweat_l_hr"] + 0.01 * (temp_f - (t["temp_f"] if t.get("temp_f") is not None else 60)) for t in good]
        return round(max(0.3, mean(shifted)), 2), f"your {len(good)} test{'s' if len(good) > 1 else ''}, adjusted for temperature"
    return round(mean(t["sweat_l_hr"] for t in good), 2), f"your {len(good)} test{'s' if len(good) > 1 else ''}"


SPORT_SWEAT = {"strength": 0.55, "burn": 0.85}


def sport_sweat(sweat: tuple[float, str] | None, sport: str) -> tuple[float, str] | None:
    """Sweat tests are runs; scale them down for lifting and classes."""
    k = SPORT_SWEAT.get(sport)
    if not sweat or not k:
        return sweat
    return round(sweat[0] * k, 2), f"{sweat[1]}, scaled for {sport}"


def sweat_rate_l_hr(pre_lbs: float, post_lbs: float, fluid_oz: float, minutes: float, urine_oz: float = 0) -> float:
    """Sweat rate from a weigh-in test: weight lost plus what you drank, minus
    any bathroom stop, per hour."""
    if minutes <= 0:
        raise ValueError("minutes must be positive")
    loss_l = (pre_lbs - post_lbs) * LB_TO_KG + (fluid_oz - urine_oz) * OZ_TO_L
    return round(max(0.0, loss_l) / (minutes / 60), 2)


def carbs_per_hour(minutes: int, intensity: str, sport: str) -> int:
    """Target carbs per hour during a session (before any gut cap)."""
    if sport in ("strength", "burn"):
        return 20 if minutes >= 75 else 0      # classes and lifting run on the last meal
    if minutes < 60:
        return 0
    if minutes < 75:
        return 30 if intensity in ("hard", "long") else 0
    if minutes <= 150:
        return {"easy": 30, "moderate": 45}.get(intensity, 60)
    return 60 if intensity in ("easy", "moderate") else 80


def gut_status(logs: list[dict], today: date | None = None) -> dict:
    """What your gut has handled. capacity: the most g/h taken comfortably
    (GI 4-5) in the last 120 days; next: what to try on the next long session."""
    today = today or date.today()
    rows = []
    for g in logs:
        if not g.get("minutes") or g.get("carbs_g") is None:
            continue
        rows.append({**g, "g_hr": round(g["carbs_g"] / (g["minutes"] / 60))})
    rows.sort(key=lambda r: (r["date"], r.get("id") or 0))
    recent = [r for r in rows if (today - date.fromisoformat(r["date"])).days <= 120]
    comfy = [r["g_hr"] for r in recent if (r.get("gi") or 0) >= 4]
    capacity = max(comfy) if comfy else None
    nxt = None
    if recent:
        last = recent[-1]
        gi = last.get("gi") or 3
        if gi >= 4:
            nxt = min(90, last["g_hr"] + 10)
        elif gi == 3:
            nxt = last["g_hr"]
        else:
            nxt = max(30, last["g_hr"] - 10)
    return {"capacity_g_hr": capacity, "next_g_hr": nxt, "logs": rows[-12:]}


def session_fuel(minutes: int, intensity: str, sport: str = "run", temp_f: float | None = None,
                 weight_kg: float = 84.0, sweat: tuple[float, str] | None = None,
                 gut_capacity: int | None = None, indoor: bool = False) -> dict:
    """Before / during / after numbers for one session."""
    minutes = max(1, int(minutes))
    hours = minutes / 60
    eff_temp = None if temp_f is None else temp_f
    if indoor:
        eff_temp = 72 if sport in ("ride", "run") else 68   # trainers and treadmills run warm
    if sweat:
        sweat_l_hr, sweat_basis = sweat
    else:
        sweat_l_hr = estimated_sweat_l_hr(eff_temp, sport, intensity)
        sweat_basis = "an estimate (do a sweat test to personalise)"
    notes = []

    # During: carbs
    g_hr = carbs_per_hour(minutes, intensity, sport)
    capped = False
    if g_hr > 60:
        limit = (gut_capacity + 10) if gut_capacity else 60
        if g_hr > limit:
            g_hr, capped = limit, True
            notes.append(f"Carbs held at {limit} g/h: that's {'10 above what your gut has handled' if gut_capacity else 'the safe default until you log some gut training'}. "
                         "Train up 10 g/h at a time on long runs.")
    g_hr = _r(g_hr, 5)
    fuel_minutes = max(0, minutes - 20) if g_hr else 0     # first gel ~20 min in
    carbs_total = _r(g_hr * fuel_minutes / 60, 5) if g_hr else 0
    if carbs_total < GEL_G / 2:                            # not worth carrying anything
        g_hr = carbs_total = 0
    gels = math.ceil(carbs_total / GEL_G) if carbs_total else 0
    every = round(60 / (g_hr / GEL_G)) if g_hr else None

    # During: fluid and sodium (replace ~70% of sweat loss, within what the gut empties)
    if minutes >= 60 or (eff_temp or 0) >= 75:
        fluid_ml_hr = _r(min(sweat_l_hr * 700, MAX_FLUID_ML_HR), 50)
    else:
        fluid_ml_hr = 0
    long_or_hot = minutes >= 90 or (eff_temp or 0) >= 78
    sodium_mg_hr = _r(fluid_ml_hr / 1000 * SODIUM_MG_PER_L, 50) if fluid_ml_hr and long_or_hot else 0
    loss_pct = round((sweat_l_hr - fluid_ml_hr / 1000) * hours / weight_kg * 100, 1)
    if loss_pct > 2:
        notes.append(f"Expect to lose ~{loss_pct}% of body weight. Over 2% starts to cost pace, so drink early and weigh after.")
    if (eff_temp or 0) >= 80 and not indoor:
        notes.append("Hot out: start fully hydrated (~500 ml with salt in the 2 hours before).")

    # Before
    pre = []
    endurance = sport not in ("strength", "burn")
    big = minutes >= 75 or (endurance and intensity in ("hard", "long") and minutes >= 45)
    if big:
        pre.append({"when": "2–3 h before", "carbs_g": _r(weight_kg * (1.5 if intensity == "long" or minutes >= 90 else 1.0), 5),
                    "text": "a low-fibre, low-fat carb meal"})
        pre.append({"when": "15–30 min before", "carbs_g": GEL_G if intensity in ("hard", "long") else 15,
                    "text": "a gel, banana or sports drink"})
    elif not endurance:
        pre.append({"when": "1–2 h before", "carbs_g": _r(weight_kg * 0.5, 5), "text": "with 25–30 g protein"})
    elif minutes >= 45:
        pre.append({"when": "30–60 min before", "carbs_g": 20, "text": "optional: a banana or toast if it's been 3+ hours since you ate"})

    # After: protein ~0.4 g/kg; carbs scale with how much glycogen was used
    carb_k = {"long": 1.2, "hard": 1.0, "moderate": 0.8}.get(intensity, 0.5)
    if not endurance:
        carb_k = 0.6
    post = {"within": "30 min" if intensity in ("hard", "long") else "1 h",
            "protein_g": _r(max(30, weight_kg * 0.4), 5), "carbs_g": _r(weight_kg * carb_k, 5),
            "fluid_ml": _r(loss_pct / 100 * weight_kg * 1500, 50) if loss_pct >= 1 else 0}   # 1.5 L per kg lost

    return {
        "minutes": minutes, "intensity": intensity, "sport": sport, "indoor": indoor,
        "temp_f": None if eff_temp is None else round(eff_temp),
        "carbs_g_hr": g_hr, "carbs_total_g": carbs_total, "gels": gels, "gel_every_min": every,
        "fluid_ml_hr": fluid_ml_hr, "fluid_total_ml": _r(fluid_ml_hr * hours, 50),
        "sodium_mg_hr": sodium_mg_hr, "sweat_l_hr": sweat_l_hr, "sweat_basis": sweat_basis,
        "loss_pct": max(0.0, loss_pct), "gut_capped": capped,
        "pre": pre, "post": post, "notes": notes,
        "summary": summary_line(g_hr, gels, fluid_ml_hr, sodium_mg_hr, minutes),
    }


def summary_line(g_hr, gels, fluid_ml_hr, sodium_mg_hr, minutes) -> str:
    if not g_hr and not fluid_ml_hr:
        return "Water to thirst is enough." if minutes >= 30 else "Nothing needed during."
    parts = []
    if g_hr:
        parts.append(f"{g_hr} g carbs/h ({gels} gel{'s' if gels != 1 else ''})")
    if fluid_ml_hr:
        parts.append(f"{fluid_ml_hr} ml/h fluid")
    if sodium_mg_hr:
        parts.append(f"{sodium_mg_hr} mg/h sodium")
    return ", ".join(parts)


# ── Race fuel and carb loading ───────────────────────────────────────────
RACE_MILES = {"5K": 3.1, "10K": 6.2, "Half Marathon": 13.1, "Marathon": 26.2, "50K": 31,
              "50M": 50, "100K": 62, "100M": 100}


def race_miles(distance: str | None) -> float:
    return RACE_MILES.get(distance or "", 6.2)


def carb_load_days(race: dict | None, weight_kg: float) -> dict:
    """{date: {carbs_g, g_per_kg, days_out}} for the loading days before a half
    marathon or longer (2 days; 3 for 50K+)."""
    if not race or not race.get("date"):
        return {}
    try:
        rd = date.fromisoformat(str(race["date"]))
    except ValueError:
        return {}
    miles = race_miles(race.get("distance"))
    if miles < 13:
        return {}
    gpk = 10 if miles >= 26 else 7       # a half needs a lighter load than a marathon
    n = 3 if miles > 27 else 2
    return {(rd - timedelta(days=k)).isoformat(): {"carbs_g": _r(weight_kg * gpk, 10), "g_per_kg": gpk, "days_out": k}
            for k in range(1, n + 1)}


LOAD_TIMING = {
    "label": "Carb load",
    "color": "green",
    "summary": "Carb-loading day: fill your glycogen for race day. Training is light, so the extra carbs get stored rather than burned.",
    "pre": None,
    "during": None,
    "post": None,
    "notes": "Spread carbs over 5–6 meals and snacks. Swap high-fibre foods for white rice, pasta, bagels, potatoes without skin, juice and sports drink. Keep fat low so the carbs fit, and expect 1–2 lbs of water weight (that's the glycogen).",
}


def apply_carb_load(day: dict, load: dict) -> dict:
    """Raise a planned day's carbs to the loading target (fat comes down to fit)."""
    m = dict(day["macros"])
    c = max(m["carbs_g"], load["carbs_g"])
    p = min(m["protein_g"], 180)
    f = min(m["fat_g"], 60)
    cal = 4 * c + 4 * p + 9 * f
    m.update(carbs_g=c, protein_g=p, fat_g=f, calories=cal, carb_pct=round(400 * c / cal),
             protein_pct=round(400 * p / cal), fat_pct=round(900 * f / cal))
    timing = {**LOAD_TIMING, "summary": f"{LOAD_TIMING['summary']} Aim for ~{load['g_per_kg']} g of carbs per kg ({c} g)."}
    return {**day, "macros": m, "timing": timing, "carb_load": load}


def race_plan(race: dict | None, weight_kg: float, today: date, finish_s: float | None = None,
              gut_capacity: int | None = None, sweat: tuple[float, str] | None = None) -> dict | None:
    """Race-week fuel: loading days, race breakfast and an in-race schedule."""
    if not race or not race.get("date"):
        return None
    try:
        rd = date.fromisoformat(str(race["date"]))
    except ValueError:
        return None
    days_out = (rd - today).days
    if days_out < 0:
        return None
    miles = race_miles(race.get("distance"))
    predicted = bool(finish_s)
    if not finish_s:
        finish_s = miles * 10 * 60            # 10:00/mi if there's no prediction
    minutes = round(finish_s / 60)
    pace_min = minutes / miles

    loads = carb_load_days(race, weight_kg)
    if minutes < 75:
        breakfast = {"when": "2–3 h before", "carbs_g": _r(weight_kg * 1.0, 5),
                     "text": "a familiar, low-fibre breakfast (toast or a bagel, banana, honey)"}
    else:
        breakfast = {"when": "3–4 h before", "carbs_g": _r(weight_kg * 2.0, 10),
                     "text": "a familiar, low-fibre, low-fat breakfast (bagel, oats, rice, banana, juice)"}

    # In-race carbs by finish time, capped by what the gut has handled (+10)
    if minutes < 60:
        g_hr = 0
    elif minutes < 90:
        g_hr = 30
    elif minutes <= 150:
        g_hr = 60
    else:
        g_hr = 75 if not gut_capacity else min(90, max(60, gut_capacity))
    if gut_capacity and g_hr > gut_capacity + 10:
        g_hr = gut_capacity + 10
    elif not gut_capacity and g_hr > 60:
        g_hr = 60
    gels = []
    if g_hr:
        every = 60 / (g_hr / GEL_G)
        t = 25.0 if minutes >= 90 else 30.0
        while t <= minutes - 10:
            gels.append({"minute": round(t), "mile": round(t / pace_min, 1)})
            t += every
    sw = sweat or (estimated_sweat_l_hr(60, "run", "hard"), "an estimate")
    fluid = _r(min(sw[0] * 700, MAX_FLUID_ML_HR), 50) if minutes >= 60 else 0
    notes = []
    if not gut_capacity and minutes > 150:
        notes.append("Log the carbs you take on long runs (Fuel lab) so the race plan can go above 60 g/h safely.")
    if days_out > 14 and minutes >= 75:
        notes.append("Rehearse this exact plan (same gels, same timing) on your next two long runs.")
    if 0 < days_out <= 7 and loads:
        first = date.fromisoformat(min(loads))
        start = "Carb loading is under way" if first < today else \
            f"Carb loading starts {'today' if first == today else f'{first:%A}'}"
        notes.append(f"{start}. Keep training short and easy from here.")
    return {
        "race": {"name": race.get("name") or "Race", "date": rd.isoformat(), "distance": race.get("distance")},
        "days_out": days_out, "finish_min": minutes, "predicted": predicted,
        "load_days": [{"date": d, **v} for d, v in sorted(loads.items())],
        "breakfast": breakfast,
        "during": {"carbs_g_hr": g_hr, "gels": gels, "gel_count": len(gels), "fluid_ml_hr": fluid,
                   "sodium_mg_hr": _r(fluid / 1000 * SODIUM_MG_PER_L, 50) if minutes >= 90 else 0},
        "notes": notes,
    }


RACE_TIMING = {
    "label": "Race day",
    "color": "green",
    "summary": "Race day. Eat what you rehearsed, nothing new.",
    "pre": "3–4 h before: your rehearsed low-fibre breakfast. 15 min before: a gel with a few sips of water.",
    "during": "Follow the gel schedule on the Fuel tab. Take each gel with water, not sports drink, unless that's what you trained with.",
    "post": "Within 30 min: 30–40 g protein and 80–100 g carbs. Rehydrate with salty food and fluids over the next few hours.",
    "notes": "Don't try anything on race day you haven't done in training: not breakfast, not gels, not shoes.",
}


# ── Store (SQLite, inside stride.db) ─────────────────────────────────────
SCHEMA = """
CREATE TABLE IF NOT EXISTS food_log (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    date      TEXT NOT NULL,
    logged_at TEXT NOT NULL,
    slot      TEXT,
    name      TEXT NOT NULL,
    cal       REAL, protein REAL, carbs REAL, fat REAL
);
CREATE INDEX IF NOT EXISTS idx_food_log_date ON food_log(date);
CREATE TABLE IF NOT EXISTS health_nutrition (
    metric TEXT NOT NULL, ext_id TEXT NOT NULL, sampled_at TEXT NOT NULL, source TEXT NOT NULL DEFAULT '',
    date TEXT NOT NULL, qty REAL NOT NULL, food TEXT, meal TEXT,
    PRIMARY KEY (metric, ext_id)
);
CREATE INDEX IF NOT EXISTS idx_health_nutrition_date ON health_nutrition(date);
CREATE TABLE IF NOT EXISTS fuel_targets (
    date TEXT PRIMARY KEY, day_type TEXT, label TEXT,
    cal REAL, protein REAL, carbs REAL, fat REAL
);
CREATE TABLE IF NOT EXISTS sweat_tests (
    id INTEGER PRIMARY KEY AUTOINCREMENT, date TEXT NOT NULL, minutes REAL NOT NULL,
    pre_lbs REAL NOT NULL, post_lbs REAL NOT NULL, fluid_oz REAL NOT NULL, urine_oz REAL DEFAULT 0,
    temp_f REAL, sport TEXT, sweat_l_hr REAL NOT NULL, note TEXT
);
CREATE TABLE IF NOT EXISTS gut_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT, date TEXT NOT NULL, minutes REAL NOT NULL,
    carbs_g REAL NOT NULL, gi INTEGER NOT NULL, note TEXT
);
"""


def ensure(conn: sqlite3.Connection) -> sqlite3.Connection:
    cols = [r[1] for r in conn.execute("PRAGMA table_info(health_nutrition)")]
    if cols and "ext_id" not in cols:   # first version keyed on time and lost same-time samples; it re-syncs
        conn.execute("DROP TABLE health_nutrition")
    conn.executescript(SCHEMA)
    return conn


def _rows(cur) -> list[dict]:
    return [dict(r) for r in cur.fetchall()]


def add_food(conn, entry: dict, day: str, now: datetime) -> dict:
    cur = conn.execute("INSERT INTO food_log (date, logged_at, slot, name, cal, protein, carbs, fat) "
                       "VALUES (?,?,?,?,?,?,?,?)",
                       (day, now.isoformat(timespec="seconds"), entry.get("slot") or slot_for(now.hour), entry["name"],
                        entry["cal"], entry["protein"], entry["carbs"], entry["fat"]))
    conn.commit()
    return dict(conn.execute("SELECT * FROM food_log WHERE id=?", (cur.lastrowid,)).fetchone())


def food_for(conn, day: str) -> list[dict]:
    return _rows(conn.execute("SELECT * FROM food_log WHERE date=? ORDER BY logged_at, id", (day,)))


def delete_row(conn, table: str, row_id: int) -> bool:
    assert table in ("food_log", "sweat_tests", "gut_log")
    n = conn.execute(f"DELETE FROM {table} WHERE id=?", (row_id,)).rowcount
    conn.commit()
    return n > 0


def recent_foods(conn, limit: int = 12) -> list[dict]:
    """Distinct foods logged recently, most-used first (for one-tap re-logging).
    Servings suffixes ("×2") are folded back into the base food."""
    rows = _rows(conn.execute(
        "SELECT name, cal, protein, carbs, fat, slot, logged_at FROM food_log ORDER BY logged_at DESC LIMIT 300"))
    seen = {}
    for r in rows:   # newest first, so the first copy of a food has its latest macros
        m = re.search(r" ×(\d+(?:\.\d+)?)$", r["name"])
        if m:
            s = float(m.group(1)) or 1
            r = {**r, "name": r["name"][:m.start()],
                 **{k: round((r[k] or 0) / s, 1) for k in MACRO_KEYS}}
        k = r["name"].lower()
        if k in seen:
            seen[k]["count"] += 1
        else:
            seen[k] = {**r, "count": 1}
    # Most-used first; ties keep newest-first order (sorted() is stable)
    return sorted(seen.values(), key=lambda r: -r["count"])[:limit]


def save_targets(conn, days: list[dict]) -> None:
    """Remember each past day's target so the trend still knows it after the
    21-day plan window moves on."""
    conn.executemany(
        "INSERT INTO fuel_targets (date, day_type, label, cal, protein, carbs, fat) VALUES (?,?,?,?,?,?,?) "
        "ON CONFLICT(date) DO UPDATE SET day_type=excluded.day_type, label=excluded.label, cal=excluded.cal, "
        "protein=excluded.protein, carbs=excluded.carbs, fat=excluded.fat",
        [(d["date"], d.get("effective_type") or d.get("day_type"), (d.get("timing") or {}).get("label"),
          d["macros"]["calories"], d["macros"]["protein_g"], d["macros"]["carbs_g"], d["macros"]["fat_g"])
         for d in days])
    conn.commit()


PARTIAL_PCT = 60   # % of the day's calories below which a day looks half-logged


def trend(conn, end: date, days: int = 28) -> dict:
    """Eaten vs target per day, for days with any food logged here or in Lose It."""
    start = (end - timedelta(days=days - 1)).isoformat()
    eaten = {r["date"]: r for r in _rows(conn.execute(
        "SELECT date, SUM(cal) cal, SUM(protein) protein, SUM(carbs) carbs, SUM(fat) fat, COUNT(*) n "
        "FROM food_log WHERE date BETWEEN ? AND ? GROUP BY date", (start, end.isoformat())))}
    for r in conn.execute("SELECT date, metric, SUM(qty) q FROM health_nutrition WHERE date BETWEEN ? AND ? GROUP BY date, metric",
                          (start, end.isoformat())).fetchall():
        if r["metric"] in MACRO_KEYS:
            day = eaten.setdefault(r["date"], {"date": r["date"], **{k: 0 for k in MACRO_KEYS}})
            day[r["metric"]] = (day[r["metric"]] or 0) + r["q"]
    tgt = {r["date"]: r for r in _rows(conn.execute(
        "SELECT * FROM fuel_targets WHERE date BETWEEN ? AND ?", (start, end.isoformat())))}
    out = []
    for i in range(days):
        d = (end - timedelta(days=days - 1 - i)).isoformat()
        e, t = eaten.get(d), tgt.get(d)
        row = {"date": d, "logged": bool(e), "day_type": t["day_type"] if t else None,
               "target": {k: round(t[k]) for k in MACRO_KEYS} if t else None,
               "eaten": {k: round(e[k] or 0) for k in MACRO_KEYS} if e else None}
        if e and t:
            row["pct"] = {k: round(100 * (e[k] or 0) / t[k]) if t[k] else None for k in MACRO_KEYS}
            p, c = row["pct"]["protein"] or 0, row["pct"]["carbs"] or 0
            row["on_target"] = p >= 90 and 80 <= c <= 120
            # Well under the day's calories usually means a meal never got logged
            row["partial"] = (row["pct"]["cal"] or 0) < PARTIAL_PCT
        out.append(row)
    scored = [r for r in out if r.get("pct") and not r["partial"] and r["date"] < end.isoformat()]   # today isn't over
    summary = {
        "days_logged": sum(1 for r in out if r["logged"]),
        "days_scored": len(scored),
        "days_partial": sum(1 for r in out if r.get("partial") and r["date"] < end.isoformat()),
        "on_target": sum(1 for r in scored if r.get("on_target")),
        "protein_pct": round(median(r["pct"]["protein"] for r in scored)) if scored else None,
        "carbs_pct": round(median(r["pct"]["carbs"] for r in scored)) if scored else None,
    }
    # Carb periodisation: are hard/long days actually getting more carbs than easy/rest?
    hi = [r["eaten"]["carbs"] for r in scored if r["day_type"] in ("hard", "long")]
    lo = [r["eaten"]["carbs"] for r in scored if r["day_type"] in ("rest", "easy")]
    if hi and lo:
        summary["carbs_hard_vs_easy"] = {"hard": round(mean(hi)), "easy": round(mean(lo))}
    return {"days": out, "summary": summary}


def add_sweat(conn, data: dict, today: date) -> dict:
    vals = {}
    for k, lo, hi in (("minutes", 15, 600), ("pre_lbs", 80, 400), ("post_lbs", 80, 400), ("fluid_oz", 0, 200),
                      ("urine_oz", 0, 100)):
        v = data.get(k)
        v = 0.0 if v in (None, "") and k in ("fluid_oz", "urine_oz") else float(v)
        if not math.isfinite(v) or not lo <= v <= hi:
            raise ValueError(f"{k.replace('_', ' ')} looks wrong")
        vals[k] = v
    if vals["pre_lbs"] - vals["post_lbs"] > 10 or vals["post_lbs"] > vals["pre_lbs"] + 5:
        raise ValueError("Check the before and after weights")
    temp = data.get("temp_f")
    temp = None if temp in (None, "") else float(temp)
    if temp is not None and not (math.isfinite(temp) and -20 <= temp <= 120):
        raise ValueError("temperature looks wrong")
    d = iso_day(data.get("date") or today.isoformat())
    rate = sweat_rate_l_hr(vals["pre_lbs"], vals["post_lbs"], vals["fluid_oz"], vals["minutes"], vals["urine_oz"])
    cur = conn.execute("INSERT INTO sweat_tests (date, minutes, pre_lbs, post_lbs, fluid_oz, urine_oz, temp_f, sport, "
                       "sweat_l_hr, note) VALUES (?,?,?,?,?,?,?,?,?,?)",
                       (d, vals["minutes"], vals["pre_lbs"], vals["post_lbs"], vals["fluid_oz"], vals["urine_oz"],
                        temp, str(data.get("sport") or "run")[:20], rate, str(data.get("note") or "")[:200]))
    conn.commit()
    return dict(conn.execute("SELECT * FROM sweat_tests WHERE id=?", (cur.lastrowid,)).fetchone())


def sweat_tests(conn) -> list[dict]:
    return _rows(conn.execute("SELECT * FROM sweat_tests ORDER BY date DESC, id DESC LIMIT 50"))


def add_gut(conn, data: dict, today: date) -> dict:
    minutes, carbs, gi = float(data.get("minutes")), float(data.get("carbs_g")), int(data.get("gi"))
    if not (math.isfinite(minutes) and 20 <= minutes <= 900):
        raise ValueError("minutes looks wrong")
    if not (math.isfinite(carbs) and 0 <= carbs <= 1000):
        raise ValueError("carbs looks wrong")
    if not 1 <= gi <= 5:
        raise ValueError("Rate your gut 1 to 5")
    d = iso_day(data.get("date") or today.isoformat())
    cur = conn.execute("INSERT INTO gut_log (date, minutes, carbs_g, gi, note) VALUES (?,?,?,?,?)",
                       (d, minutes, carbs, gi, str(data.get("note") or "")[:200]))
    conn.commit()
    return dict(conn.execute("SELECT * FROM gut_log WHERE id=?", (cur.lastrowid,)).fetchone())


def gut_logs(conn) -> list[dict]:
    return _rows(conn.execute("SELECT * FROM gut_log ORDER BY date, id"))


# ── Apple Health nutrition (Lose It -> Health -> Health Auto Export -> here) ──
HEALTH_METRICS = {   # Health Auto Export metric name -> (our key, unit multiplier to g/mg/kcal)
    "dietary_energy": "cal", "protein": "protein", "carbohydrates": "carbs",
    "total_fat": "fat", "sodium": "sodium_mg", "fiber": "fiber", "dietary_sugar": "sugar",
    "saturated_fat": "sat_fat",
}


def parse_health_export(body: dict) -> list[tuple]:
    """Health Auto Export's REST payload -> (metric, ext_id, sampled_at, source, date, qty, food, meal).
    Samples are keyed on (metric, externalUUID), since Lose It stamps a whole day's
    entries with the same time. Re-sending a window is harmless.
    Units are expected as kcal / g / mg (the app's defaults); kJ and oz are converted."""
    metrics = ((body.get("data") or body).get("metrics")) or []
    rows = []
    for m in metrics:
        key = HEALTH_METRICS.get(str(m.get("name", "")).lower())
        if not key:
            continue
        unit = str(m.get("units", "")).lower()
        for d in m.get("data") or []:
            raw = d.get("qty", d.get("value"))
            when = str(d.get("date") or "")
            if raw is None or len(when) < 10:
                continue
            qty = float(raw)
            if key == "cal" and unit == "kj":
                qty /= 4.184
            elif key == "sodium_mg" and unit == "g":
                qty *= 1000
            elif key in ("protein", "carbs", "fat", "fiber", "sugar", "sat_fat") and unit == "mg":
                qty /= 1000
            src = str(d.get("source") or "")
            ext = str(d.get("externalUUID") or f"{when}|{src}")
            food = " ".join(x for x in (d.get("foodBrandName"), d.get("foodType")) if x) or None
            rows.append((key, ext, when, src, when[:10], qty, food, d.get("foodMeal")))
    return rows


def save_health(conn, rows: list[tuple]) -> int:
    n = 0
    for r in rows:
        n += conn.execute("INSERT OR REPLACE INTO health_nutrition VALUES (?,?,?,?,?,?,?,?)", r).rowcount
    conn.commit()
    return n


def health_totals(conn, day: str) -> dict:
    out = {k: 0.0 for k in set(HEALTH_METRICS.values())}
    n = 0
    for r in conn.execute("SELECT metric, SUM(qty) q, COUNT(*) c FROM health_nutrition WHERE date=? GROUP BY metric", (day,)):
        out[r[0]] = round(r[1], 1)
        n = max(n, r[2])
    out["samples"] = n
    return out


#: Lose It's meal names -> Stride's slots
HEALTH_SLOTS = {"breakfast": "breakfast", "lunch": "lunch", "dinner": "dinner", "snack": "snack", "snacks": "snack",
                "pre-workout": "pre", "pre workout": "pre", "post-workout": "post", "post workout": "post",
                "during workout": "during"}


def synced_for(conn, day: str) -> list[dict]:
    """The day's Lose It foods, shaped like food_log rows (no id: they're edited in Lose It)."""
    return [{"id": None, "source": "loseit", "date": day, "name": f["food"] or "Food",
             "slot": HEALTH_SLOTS.get((f["meal"] or "").strip().lower(), "snack"),
             "sodium_mg": f.get("sodium_mg"), **{k: f.get(k) or 0 for k in MACRO_KEYS}}
            for f in health_foods(conn, day)]


def day_foods(conn, day: str) -> list[dict]:
    """Everything eaten that day: logged in Stride, plus what Lose It sent."""
    return food_for(conn, day) + synced_for(conn, day)


def health_foods(conn, day: str) -> list[dict]:
    """The day's foods from Health, one row per logged item with its macros."""
    foods: dict[str, dict] = {}
    for r in conn.execute("SELECT metric, ext_id, qty, food, meal FROM health_nutrition WHERE date=? ORDER BY sampled_at", (day,)):
        f = foods.setdefault(r["ext_id"], {"food": r["food"], "meal": r["meal"]})
        f[r["metric"]] = round(r["qty"], 1)
    return list(foods.values())
