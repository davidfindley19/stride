"""iPad display: one glanceable screen for a tablet on a stand.

- display_data(): everything the display needs, in one call (used by both views).
- /display:      modern view (iOS 10.3+): ES5 JavaScript, auto-refresh, night dim.
- /display/lite: server-rendered HTML for very old browsers (iPad 1-3, iOS 5-9):
                 no JavaScript, tables only, refreshes itself with a meta tag.
Old browsers are redirected from /display to /display/lite automatically.
"""
from __future__ import annotations

import html
from datetime import date, datetime, timedelta

CALL_LABEL = {"go": "Go", "reduce": "Go easy", "rest": "Rest", "unknown": "No data"}
SPORT_LABEL = {"run": "Run", "ride": "Ride", "burn": "Burn", "strength": "Strength", "other": "Other"}
STATUS_TEXT = {"done": "Done", "swapped": "Swapped", "missed": "Missed", "skipped": "Skipped",
               "today": "Today", "upcoming": "Planned"}


def _avg(vals):
    v = [x for x in vals if x is not None]
    return sum(v) / len(v) if v else None


def _hm(sec):
    if not sec:
        return None
    m = int(round(sec / 60))
    return f"{m // 60}h {m % 60:02d}m"


def _mins(m):
    m = int(round(m or 0))
    return f"{m // 60}h {m % 60:02d}m" if m >= 60 else f"{m} min"


def planned_label(today_plan_day):
    """The same 'planned' string stride-shell.js sends with the brief request, so
    the display and the app share one cached brief instead of generating two."""
    if not today_plan_day:
        return None
    src, name, miles = today_plan_day.get("source"), today_plan_day.get("run_name"), today_plan_day.get("run_miles")
    if src == "strava":
        return f"Already completed today (Strava): {name or 'Activity'}" + (f", {miles:g} mi" if miles else "")
    if src == "runna":
        return f"Runna: {name}"
    return None


def display_data(db_path, plan_days=None, extra_planned=None, ai=True):
    """Aggregate for the display. plan_days: output of build_plan_days (for fuel
    and the brief's Strava/Runna context); extra_planned: Runna runs for the week."""
    from garmin import brief, plan, profile, readiness, training
    from garmin.sync import connect

    conn = connect(db_path)
    try:
        today = date.today()
        r = readiness.compute(conn, today).as_dict()
        rows = [dict(x) for x in conn.execute(
            "SELECT * FROM recovery_daily WHERE date >= ? ORDER BY date",
            (str(today - timedelta(days=37)),)).fetchall()]
        trow = next((x for x in rows if x["date"] == str(today)), None)
        prior = [x for x in rows if x["date"] < str(today)]
        last7 = prior[-7:]

        ws = plan.week_status(conn, today, extra=extra_planned or {})
        load = training.load_series(conn, 28, today)
        zones = training.zone_distribution(conn, 1, today)
        fa = profile.fitness_age(conn)

        today_pd = next((d for d in (plan_days or []) if d.get("is_today")), None)
        b = None
        if ai:
            try:
                b = brief.get_brief(conn, today, planned=planned_label(today_pd))
            except Exception:  # noqa: BLE001 - the brief is optional on the display
                b = None
    finally:
        conn.close()

    days = ws["days"]
    tday = next((d for d in days if d["is_today"]), None)
    idx = days.index(tday) if tday else -1
    tomorrow = days[idx + 1] if 0 <= idx < 6 else None

    def sessions_view(d):
        out = []
        for s in d["sessions"]:
            a = s.get("actual") or {}
            out.append({"title": s["title"], "sport": s["sport"], "status": s["status"],
                        "minutes": a.get("minutes") or s.get("minutes"), "time": a.get("time"),
                        "key": bool(s.get("key")), "optional": bool(s.get("optional"))})
        for a in d["extras"]:
            out.append({"title": a["label"], "sport": a["sport"], "status": "done", "extra": True,
                        "minutes": a["minutes"], "time": a.get("time")})
        return out

    hrv_last = trow and trow.get("hrv_last_night")
    rec = {
        "sleep": _hm(trow and trow.get("sleep_seconds")),
        "sleep_score": trow and trow.get("sleep_score"),
        "sleep_avg": _hm(_avg([x.get("sleep_seconds") for x in last7])),
        "hrv": hrv_last,
        "hrv_low": trow and trow.get("hrv_baseline_low"),
        "hrv_high": trow and trow.get("hrv_baseline_high"),
        "hrv_status": ((trow or {}).get("hrv_status") or "").lower() or None,
        "rhr": trow and trow.get("resting_hr"),
        "rhr_avg": round(_avg([x.get("resting_hr") for x in prior[-30:]]) or 0, 1) or None,
        "bb_max": trow and trow.get("bb_max"),
        "bb_min": trow and trow.get("bb_min"),
    }
    macros = (today_pd or {}).get("macros") or {}
    return {
        "generated": datetime.now().isoformat(timespec="seconds"),
        "date_label": today.strftime("%A, %B ") + str(today.day),
        "readiness": {"score": r["score"], "call": r["call"], "label": CALL_LABEL.get(r["call"], "No data"),
                      "reasons": [x for x in r["reasons"] if not x.startswith("(")]},
        "brief": {"text": b["text"], "source": b["source"]} if b else None,
        "today": {"sessions": sessions_view(tday) if tday else [], "in_block": ws["in_block"],
                  "day_type": (today_pd or {}).get("day_type")},
        "tomorrow": {"dow": tomorrow["dow"], "sessions": sessions_view(tomorrow)} if tomorrow else None,
        "week": {"days": [{"dow": d["dow"], "date": d["date"], "is_today": d["is_today"],
                           "sessions": sessions_view(d)} for d in days],
                 "completed": ws["completed"], "total": ws["total"],
                 "key_done": ws["key_done"], "key_total": ws["key_total"]},
        "recovery": rec,
        "load": {"acute": load["acute"], "chronic": load["chronic"], "ratio": load["ratio"], "status": load["status"]},
        "easy_pct": zones["easy_pct"],
        "fitness_age": fa,
        "fuel": {"calories": macros.get("calories"), "carbs": macros.get("carbs_g"),
                 "protein": macros.get("protein_g"), "fat": macros.get("fat_g")} if macros else None,
    }


# ---------------------------------------------------------------- lite view
def _e(v):
    return html.escape("" if v is None else str(v))


def render_lite(d: dict, now: datetime | None = None) -> str:
    """Plain HTML for iOS 5-era Safari: tables, no CSS variables/flex/grid, and
    only a tiny ES3 script that reloads once the server answers."""
    now = now or datetime.now()
    night = now.hour >= 21 or now.hour < 6
    bg, card, text, sub, line = (("#000", "#151517", "#e9e9ec", "#8c8c93", "#2a2a2e") if night
                                 else ("#f2f2f7", "#ffffff", "#000", "#6c6c70", "#e5e5ea"))
    call_col = {"go": "#34c759", "reduce": "#ff9500", "rest": "#ff3b30"}.get(d["readiness"]["call"], sub)
    sport_col = {"run": "#2a78d6", "ride": "#eb6834", "burn": "#1baf7a", "strength": "#eda100", "other": "#e87ba4"}

    def sess_rows(sessions, big=False):
        if not sessions:
            return f'<div style="color:{sub};font-size:{22 if big else 15}px">Rest day</div>'
        out = []
        for s in sessions:
            st = STATUS_TEXT.get(s["status"], "")
            detail = st + (f" · {_mins(s['minutes'])}" if s.get("minutes") else "") + (f" at {s['time']}" if s.get("time") else "")
            mark = "&#10003; " if s["status"] in ("done", "swapped") else ""
            out.append(
                f'<div style="margin:0 0 8px 0"><span style="display:inline-block;width:{12 if big else 9}px;height:{12 if big else 9}px;'
                f'-webkit-border-radius:6px;border-radius:6px;background:{sport_col.get(s["sport"], sub)};margin-right:8px"></span>'
                f'<span style="font-size:{34 if big else 16}px;font-weight:bold">{mark}{_e(s["title"])}</span>'
                f'<div style="color:{sub};font-size:{17 if big else 13}px;margin-left:{20 if big else 17}px">{_e(detail)}</div></div>')
        return "".join(out)

    r = d["readiness"]
    brief = d.get("brief") or {}
    lines = [x.strip() for x in (brief.get("text") or "").split("\n") if x.strip()]
    brief_head = _e(lines[0]) if lines else _e("; ".join(r["reasons"]))
    brief_body = _e(" ".join(lines[1:])) if len(lines) > 1 else ""

    rec = d["recovery"]

    def tile(label, value, note):
        return (f'<td width="25%" valign="top" style="padding:6px"><div style="background:{card};-webkit-border-radius:16px;border-radius:16px;padding:14px">'
                f'<div style="color:{sub};font-size:14px">{_e(label)}</div>'
                f'<div style="font-size:30px;font-weight:bold;margin:4px 0">{_e(value if value not in (None, "") else "—")}</div>'
                f'<div style="color:{sub};font-size:13px">{_e(note or "")}</div></div></td>')

    hrv_note = (f"baseline {rec['hrv_low']}–{rec['hrv_high']}" if rec.get("hrv_low") else (rec.get("hrv_status") or ""))
    tiles = "".join([
        tile("Sleep", rec.get("sleep"), f"score {rec['sleep_score']}" if rec.get("sleep_score") else ""),
        tile("HRV", f"{rec['hrv']} ms" if rec.get("hrv") else None, hrv_note),
        tile("Resting HR", f"{rec['rhr']} bpm" if rec.get("rhr") else None, f"30-day avg {rec['rhr_avg']}" if rec.get("rhr_avg") else ""),
        tile("Body Battery", rec.get("bb_max"), f"low {rec['bb_min']}" if rec.get("bb_min") is not None else ""),
    ])

    week_cells = []
    for day in d["week"]["days"]:
        dots = "".join(
            f'<span style="display:inline-block;width:11px;height:11px;-webkit-border-radius:6px;border-radius:6px;margin:2px;'
            + (f'background:{sport_col.get(s["sport"], sub)}' if s["status"] in ("done", "swapped")
               else f'border:2px solid {sport_col.get(s["sport"], sub)};width:7px;height:7px')
            + '"></span>' for s in day["sessions"]) or f'<span style="color:{sub};font-size:12px">rest</span>'
        border = f"border:2px solid {call_col if day['is_today'] else card}"
        week_cells.append(
            f'<td align="center" valign="top" style="padding:4px"><div style="background:{card};{border};-webkit-border-radius:12px;border-radius:12px;padding:8px 2px">'
            f'<div style="font-size:13px;font-weight:bold;color:{text if day["is_today"] else sub}">{"Today" if day["is_today"] else _e(day["dow"])}</div>'
            f'<div style="margin-top:4px">{dots}</div></div></td>')

    tm = d.get("tomorrow")
    fuel = d.get("fuel") or {}
    fuel_line = (f'{fuel.get("calories"):,} kcal · {fuel.get("carbs")} g carbs · {fuel.get("protein")} g protein · {fuel.get("fat")} g fat'
                 if fuel.get("calories") else "")
    score = r["score"] if r["score"] is not None else "—"
    wk = d["week"]

    return f"""<!DOCTYPE html>
<html><head><meta charset="utf-8">
<noscript><meta http-equiv="refresh" content="300"></noscript>
<script>
/* ES3 only (iOS 5+). Reload every 5 min, but only once the server answers:
   a reload while Stride or Wi-Fi is down leaves Safari on an error page that
   never retries, which is what the plain meta refresh used to risk. */
(function () {{
  function probe() {{
    var x = new XMLHttpRequest();
    x.onreadystatechange = function () {{
      if (x.readyState !== 4) return;
      if (x.status === 200) {{ location.reload(); }} else {{ setTimeout(probe, 60000); }}
    }};
    try {{ x.open("GET", "/api/version?t=" + new Date().getTime(), true); x.send(null); }}
    catch (e) {{ setTimeout(probe, 60000); }}
  }}
  setTimeout(probe, 300000);
}})();
</script>
<meta name="viewport" content="width=device-width, initial-scale=1, maximum-scale=1">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-status-bar-style" content="black">
<link rel="apple-touch-icon" href="/static/icons/apple-touch-icon.png">
<title>Stride</title></head>
<body style="margin:0;padding:14px;background:{bg};color:{text};font-family:Helvetica,Arial,sans-serif;-webkit-text-size-adjust:100%">
<table width="100%" cellpadding="0" cellspacing="0"><tr>
<td style="font-size:28px;font-weight:bold;padding:4px 6px 10px">{_e(d["date_label"])}</td>
<td align="right" style="color:{sub};font-size:14px;padding:4px 6px 10px">Updated {now.strftime("%-I:%M %p")}</td></tr></table>

<table width="100%" cellpadding="0" cellspacing="0"><tr>
<td width="58%" valign="top" style="padding:6px"><div style="background:{card};-webkit-border-radius:22px;border-radius:22px;padding:20px;min-height:250px">
<div style="color:{sub};font-size:16px;margin-bottom:10px">Today</div>{sess_rows(d["today"]["sessions"], big=True)}
<div style="color:{sub};font-size:15px;margin-top:14px">{_e(fuel_line)}</div></div></td>
<td width="42%" valign="top" style="padding:6px"><div style="background:{card};-webkit-border-radius:22px;border-radius:22px;padding:20px;min-height:250px">
<div style="color:{sub};font-size:16px">Readiness</div>
<div style="margin:6px 0 10px"><span style="font-size:58px;font-weight:bold">{score}</span>
<span style="display:inline-block;margin-left:10px;padding:5px 12px;-webkit-border-radius:14px;border-radius:14px;background:{call_col};color:#fff;font-size:17px;font-weight:bold;vertical-align:18px">{_e(r["label"])}</span></div>
<div style="font-size:19px;font-weight:bold;line-height:1.3">{brief_head}</div>
<div style="font-size:15px;line-height:1.45;margin-top:6px">{brief_body}</div></div></td>
</tr></table>

<table width="100%" cellpadding="0" cellspacing="0"><tr><td style="padding:10px 6px 2px;font-size:17px;font-weight:bold">This week
<span style="color:{sub};font-weight:normal;font-size:15px"> · {wk["completed"]} of {wk["total"]} done</span></td></tr></table>
<table width="100%" cellpadding="0" cellspacing="0"><tr>{"".join(week_cells)}</tr></table>

<table width="100%" cellpadding="0" cellspacing="0"><tr>{tiles}</tr></table>

<table width="100%" cellpadding="0" cellspacing="0"><tr><td style="padding:6px"><div style="background:{card};-webkit-border-radius:16px;border-radius:16px;padding:14px">
<div style="color:{sub};font-size:14px;margin-bottom:6px">Tomorrow{(" · " + _e(tm["dow"])) if tm else ""}</div>{sess_rows(tm["sessions"]) if tm else '<div style="color:' + sub + ';font-size:15px">New week starts Monday</div>'}
</div></td></tr></table>
</body></html>"""


# ---------------------------------------------------------------- modern view
DISPLAY_PAGE = """<!DOCTYPE html>
<html lang="en"><head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<script>
  // Browsers older than ~iOS 10.3 can't run this view: send them to the plain-HTML one.
  (function () {
    var ok = window.fetch && window.Promise && window.CSS && CSS.supports &&
             CSS.supports("display", "grid") && CSS.supports("--a", "0");
    if (!ok) location.replace("/display/lite");
  })();
</script>
<title>Stride</title>
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-title" content="Stride">
<meta name="apple-mobile-web-app-status-bar-style" content="black-translucent">
<meta name="theme-color" content="#F2F2F7" media="(prefers-color-scheme: light)">
<meta name="theme-color" content="#000000" media="(prefers-color-scheme: dark)">
<link rel="apple-touch-icon" href="/static/icons/apple-touch-icon.png">
<link rel="icon" type="image/png" sizes="32x32" href="/static/icons/icon-32.png">
<link rel="manifest" href="/static/manifest-display.webmanifest">
<link rel="stylesheet" href="/static/css/stride-glass.css">
<link rel="stylesheet" href="/static/css/stride-ready.css">
<link rel="stylesheet" href="/static/css/stride-train.css">
<link rel="stylesheet" href="/static/css/stride-polish.css">
<link rel="stylesheet" href="/static/css/stride-display.css">
</head>
<body class="sg sgd">
<main class="sgd-main" id="sgd" aria-live="polite">
  <header class="sgd-head">
    <div><h1 class="sgd-date" id="sgdDate">&nbsp;</h1><div class="sgd-sync" id="sgdSync"></div></div>
    <div class="sgd-head__right"><div class="sgd-clock sg-num" id="sgdClock"></div>
      <a class="sg-icon-btn sgd-open" href="/" aria-label="Open full app" title="Open full app">⤢</a></div>
  </header>

  <a class="sg-card sgd-card sgd-today" href="/#overview" id="sgdToday">
    <span class="sg-label">Today</span>
    <div class="sgd-today__list" id="sgdTodayList"></div>
    <div class="sgd-fuel" id="sgdFuel"></div>
  </a>

  <a class="sg-card sgd-card sgd-ready" href="/#overview" id="sgdReady">
    <div class="sgd-ready__top">
      <span class="sg-label">Readiness</span>
      <span class="sg-pill sgd-call" id="sgdCall">—</span>
    </div>
    <div class="sgd-ready__score"><span class="sgd-score sg-num" id="sgdScore">—</span><span class="sg-label">/ 100</span></div>
    <div class="sg-meter sgd-meter"><span id="sgdMeter"></span></div>
    <p class="sgd-brief__head" id="sgdBriefHead"></p>
    <p class="sgd-brief__body" id="sgdBriefBody"></p>
  </a>

  <a class="sg-card sgd-card sgd-week" href="/#train">
    <div class="sgd-row"><span class="sg-label">This week</span><span class="sg-label" id="sgdWeekScore"></span></div>
    <div class="sgd-week__days" id="sgdWeek"></div>
  </a>

  <a class="sgd-tiles" href="/#recovery" id="sgdTiles"></a>

  <a class="sg-card sgd-card sgd-next" href="/#train">
    <span class="sg-label" id="sgdNextLabel">Tomorrow</span>
    <div class="sgd-next__list" id="sgdNext"></div>
  </a>
</main>
<script src="/static/js/stride-glass.js"></script>
<script src="/static/js/stride-display.js"></script>
<p style="position:fixed;right:10px;bottom:6px;margin:0;font-size:10px;opacity:.45">__STRIDE_VERSION__</p>
</body></html>
"""
