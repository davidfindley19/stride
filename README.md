# Stride — Training, Recovery & Fuel Dashboard

A self-hosted dashboard that pulls together Garmin (recovery, every workout, heart-rate zones),
Strava (runs, routes, splits), your Runna plan and your nutrition targets, then tells you what to
do today. Runs on your own machine; your data stays local.

The interface follows the iOS design language: SF system font, system colors, capsule controls,
a floating glass tab bar, automatic light/dark mode. It can be added to a phone's home screen.

---

## What it shows

- **Overview**
  - **Today:** what your plan says for today (or that it's done), with fuel targets
  - **Readiness:** a 0–100 score from HRV, sleep, resting HR and Body Battery, a go / go easy / rest
    call, and a short coach brief written by Claude from your data
  - **This week:** every sport day by day, training time vs last week, plan progress, load, intensity
  - Run mileage, streaks, best paces, pace trend and recent runs. Tap a run for its map, splits,
    Garmin training effect and time in heart-rate zones.
- **Train**
  - **Winter block:** your weekly plan (Burn, Zwift, runs, Peloton strength) against what you actually
    did; swaps count, Runna runs slot in, strength days suggest a specific Peloton class. Edit with ✎.
  - Weekly AI check-in, training load (7-day vs 4-week), weekly minutes by sport
- **Fuel**
  - **Fuel plan:** 21-day calorie and macro targets, set from completed workouts, Runna and the winter plan
  - **Meals:** periodized and 30-day meal plan templates
- **Stats**
  - **Performance:** fitness / fatigue / form on Garmin load, rolling pace, aerobic efficiency,
    pace progression, long runs, activity heatmap, 12-week AI review
  - **Recovery:** HRV vs your baseline, sleep stages, resting HR, Body Battery, Fitness Age,
    your heart-rate zones, and plain-language notes on what's changed
  - **Analytics:** intensity balance (time in zones, by sport), weight, race planner, shoe mileage

The **?** button opens the in-app guide to every metric.

### iPad display

`/display` (also in Settings → iPad display) is a one-screen, large-type view for a tablet on a
stand: today's session and fuel, readiness and the coach brief, this week, last night's recovery,
load, intensity and tomorrow. It refreshes every 5 minutes, starts fresh at midnight, turns dark
and dims from 9 PM to 6 AM, and tapping a card opens that part of the full app. Landscape fits on
one screen from 1024×768 up.

- Works on iOS 10.3 and later (iPad 4, iPad Air, iPad mini 2 and newer).
- Older iPads (1st–3rd gen, iOS 5–9) are sent to `/display/lite`: the same information as plain
  HTML with no JavaScript, refreshing itself every 5 minutes.
- Set the iPad's Auto-Lock to Never, then Share → Add to Home Screen from `/display` for a
  full-screen app.

---

## Setup

### 1. Python

Use a current Python (3.10+ recommended). Apple's bundled `/usr/bin/python3` (3.9 with LibreSSL)
cannot connect to Garmin's API. With Homebrew:

    brew install python@3.12
    cd /path/to/strava-dashboard
    "$(brew --prefix)/bin/python3.12" -m venv .venv
    .venv/bin/pip install -r requirements.txt

`start.sh` uses `.venv` automatically when it exists.

### 2. Strava

1. Create an app at https://www.strava.com/settings/api (Category: Data Importer,
   Authorization Callback Domain: `localhost` or your server's address).
2. Add to `.env`:

        STRAVA_CLIENT_ID=123456
        STRAVA_CLIENT_SECRET=abc123...

### 3. Garmin (recovery, all workouts, zones)

1. Create a personal API key at https://connect.garmin.com/app/settings/personalApiToken
   (choose the longest expiry; it's shown once).
2. Add `GARMIN_PERSONAL_API_KEY=...` to `.env`.
3. Check it: `.venv/bin/python3 -m garmin.sync --probe`

Stride backfills 120 days on first start, then syncs every 30 minutes. Link Zwift to Garmin Connect
so rides count toward load and the plan.

### 4. Optional

    ANTHROPIC_API_KEY=...        # coach brief, weekly check-in, 12-week review (Claude)
    STRIDE_AI_MODEL=...          # override the Claude model
    ATHLETE_WEIGHT_LBS=185       # starting weight for fuel targets
    GOOGLE_CLIENT_ID=...         # Runna calendar (below)
    GOOGLE_CLIENT_SECRET=...
    GOOGLE_REDIRECT_URI=http://localhost:5000/google/callback
    STRIDE_REDIRECT_URI=http://localhost:5000/callback   # if served from another host
    FLASK_SECRET_KEY=...         # otherwise one is generated into .flask_secret

**Runna calendar:** in https://console.cloud.google.com create a project, enable the Google Calendar
API, create a Web OAuth client with the redirect URI above, add the
`calendar.readonly` scope, then use **Connect Runna calendar** on the Fuel tab.
Set the consent screen's publishing status to **In production** (fine for a personal, unverified
app). In **Testing** status Google expires refresh tokens after 7 days, which disconnects Runna
every week.

---

## Running

    ./start.sh

or `nohup .venv/bin/python3 app.py > stride.log 2>&1 &` to run in the background.
Open http://localhost:5000 (or the server's LAN address) and connect Strava.
On a phone, use Share → Add to Home Screen for a full-screen app.

Tests: `.venv/bin/pip install pytest && .venv/bin/python3 -m pytest -q tests`

---

## Data and privacy

- `stride.db` (SQLite) holds Garmin recovery and activities, your Strava activity history,
  cached AI briefs and the Garmin profile. Delete it to start fresh.
- OAuth tokens live in `tokens.json` (mode 600) on this machine only, never in browser cookies.
- `winter_plan.json` is your editable training template.
- `.env`, tokens, the database and the plan are all in `.gitignore`.

---

## Troubleshooting

- **Garmin "SSL: TLSV1_ALERT_PROTOCOL_VERSION"** — you're on Apple's Python 3.9; use the `.venv` above.
- **Runna disconnects weekly** — set the Google OAuth consent screen to *In production* (see above).
- **Port 5000 in use** — on macOS turn off AirPlay Receiver (System Settings → General →
  AirDrop & Handoff), or `lsof -i :5000` then `kill <PID>`.
- **Numbers look stale** — Settings → Refresh data pulls new Strava activities immediately;
  the Readiness card's ↻ button syncs Garmin.

---

## Files

    strava-dashboard/
    ├── app.py              — Flask app: Strava/Runna routes, page markup
    ├── display.py          — iPad display (data, lite HTML, page shell)
    ├── strava_store.py     — local Strava activity history (incremental sync)
    ├── fuel.py             — fuel day types and macro targets
    ├── peloton.py          — Peloton class library and picks
    ├── garmin/             — Garmin Personal API client, sync, readiness, load,
    │                         winter plan, HR profile, AI brief/digest, routes
    ├── meals.json          — meal plan templates
    ├── static/
    │   ├── dashboard.js    — data loading, charts, run drawer
    │   ├── css/            — glass design tokens, legacy component styles,
    │   │                     readiness, train, and polish (new views) layers
    │   ├── js/             — shell (nav), readiness, train, athlete (This week, Recovery)
    │   ├── vendor/         — Chart.js 4.4.0, Leaflet 1.9.4 (served locally)
    │   ├── icons/          — app icons;  manifest.webmanifest — home-screen app
    ├── tests/              — pytest suite
    ├── start.sh
    └── requirements.txt
