# Stride — Training, Recovery & Fuel Dashboard

A self-hosted dashboard that pulls together Garmin (recovery, every workout, heart-rate zones),
Strava (runs, routes, splits), your Runna plan and your nutrition targets, then tells you what to
do today. Runs on your own machine; your data stays local.

The interface is a calm, card-based health app: three score rings up top, one colour per
metric (readiness green, strain orange, sleep violet), plain-language notes, and an ⓘ on every
card that explains the number. It follows light/dark mode and can be added to a phone's home screen.

---

## What it shows

- **Today**: what you need this morning, top to bottom
  - **Readiness, Strain, Sleep rings.** Readiness is 0–100 from HRV, sleep, resting HR and Body
    Battery. Strain is your last 7 days of Garmin load as a share of your usual week. Tap any
    ring for the breakdown.
  - **Coach:** a short brief written by Claude from your data, with a rules-based fallback
  - **Ask Stride** (desktop sidebar): ask about your own training. Claude looks things up with
    read-only lookups; each answer shows what it cost
  - **Today's plan** with status, Runna runs and Peloton suggestions, plus add/skip for key sessions
    a change pushed off the plan
  - **Fuel:** today's calories and macros, with before/during/after timing
  - **Last night:** HRV, resting HR, sleep, Body Battery, respiration, SpO₂ and sleep stress, each
    shown against your own normal range
  - **Goals:** your race with a countdown, training phases and goal time, plus weekly, monthly,
    yearly (this year or next) and sleep goals that track themselves
  - **This week** by sport, and your recent runs
  - A **Heads-up** card appears only when two or more of last night's readings are off your normal
- **Train**
  - The next 7 days of your winter block, editable: tap a day to change it, set the Burn focus,
    edit the weekly template with ✎, or re-pull Runna with ↻. Plus the weekly check-in.
  - Training load with the steady zone (80–130% of usual), weekly minutes by sport against
    the 4-week average, intensity balance (time in zones, by sport), fitness / fatigue / form
- **Runs**
  - This week vs the same point last week, month / year / all-time, and a weekly-run streak
  - Weekly mileage with a 4-week average (tap a week to list its runs)
  - Bests: last 90 days next to all-time
  - Easy-pace trend (median easy outdoor pace per week) and aerobic efficiency
  - Every run typed as easy, workout, long run or race, with a route thumbnail and filters. Tap a run
    for its map, splits, Garmin training effect and time in heart-rate zones.
  - Year heatmap, shoe mileage, goal-race planner, and a 12-week review by Claude on request
- **Health:** HRV against your baseline, resting HR, sleep stages, Body Battery, fitness age,
  weight (logging also updates fuel targets), your heart-rate zones, and notes on what's changed.
  **Last 4 weeks** compares every reading with the 4 weeks before and only calls it better or worse
  when the change stands out from the noise; **Your patterns** shows what goes with better recovery
  in your own history.
- **Fuel** (ideas borrowed from Fuelin)
  - 21-day calorie and macro plan (pick any day for its details) and meal plans
  - **Session fuel:** for each session, carbs per hour and gel timing, fluid and sodium per hour,
    and grams before and after, from its length and effort, the forecast, your sweat rate and
    how much carb your gut has been trained to take
  - **Food log:** log as you go (one tap from your meal plans or recent foods, or by hand) to see
    what's left today and which of your meals fit the next one. Food logged in Lose It is
    included, by way of Apple Health and Health Auto Export (`POST /api/food/healthsync`)
  - **Recovery window** on Today for 2 hours after a workout, with recovery meals that fit
  - **Fuel lab:** sweat-rate tests and a gut-training log that personalise the numbers above
  - **Race fuel:** carb-load days before a half marathon or longer, race breakfast and an in-race
    gel schedule from your predicted finish
  - **Fuel consistency:** logged days against their targets, and whether big days get more carbs

On a desktop (900px and up) there's a sidebar, cards in columns, and details in a panel on the
right. Phones keep a single list.

The **?** button opens the guide to every metric. The previous dashboard is still at `/classic`.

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

    ANTHROPIC_API_KEY=...        # coach brief, weekly check-in, 12-week review, Ask Stride (Claude)
    STRIDE_AI_DAILY_CAP=1.00     # most Claude may cost in a day, in dollars (default 1.00)
    STRIDE_AI_MODEL=...          # override the Claude model everywhere (default: garmin/claude.py)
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

To run a second copy alongside (for example to try changes), point it at another port and skip
its Garmin background sync so the two don't sync the same database:
`STRIDE_PORT=5001 STRIDE_NO_SYNC=1 .venv/bin/python3 app.py`

---

## Data and privacy

- `stride.db` (SQLite) holds Garmin recovery and activities, your Strava activity history,
  cached AI briefs and the Garmin profile. Delete it to start fresh.
- OAuth tokens live in `tokens.json` (mode 600) on this machine only, never in browser cookies.
- `winter_plan.json` is your editable training template; `goals.json` and `race.json` hold your goals.
- With an Anthropic API key, the coach is sent your recent recovery, training, race, goals and
  daily food totals (not individual foods) to write the brief, weekly check-in and 12-week review.
  Ask Stride sends your question and whatever it looks up to answer it: workouts, splits, sleep and
  recovery, plan, daily food totals, trends and race predictions. Claude Opus 5.6 requires Anthropic
  to keep requests for 30 days. Chats aren't saved on the Mac. `ai_usage` in the database logs cost.
- **Backups:** once a day Stride zips the database, goals, race, weights, shoes and plans into
  `backup/auto/` and keeps 14. No tokens, passcodes or keys are included. They're on the same disk,
  so keep Time Machine or another copy going too. To restore: stop Stride, unzip over this folder,
  delete `stride.db-wal` and `stride.db-shm`, and start it again.
- `.env`, tokens, the database and the plan are all in `.gitignore`.

---

## Troubleshooting

- **Garmin "SSL: TLSV1_ALERT_PROTOCOL_VERSION"** — you're on Apple's Python 3.9; use the `.venv` above.
- **Runna disconnects weekly** — set the Google OAuth consent screen to *In production* (see above).
- **Port 5000 in use** — on macOS turn off AirPlay Receiver (System Settings → General →
  AirDrop & Handoff), or `lsof -i :5000` then `kill <PID>`.
- **Numbers look stale** — Settings → Refresh all data pulls new Strava activities, syncs Garmin
  and re-pulls Runna; "Sync Garmin" under the rings syncs Garmin only.

---

## Files

    strava-dashboard/
    ├── app.py              — Flask app: Strava/Runna routes and the JSON API
    ├── runs.py             — run feed: run types, weekly mileage, bests, easy-pace trend
    ├── goals.py            — goals and race goal time
    ├── ask.py              — Ask Stride: the read-only lookups and the chat with Claude
    ├── health_report.py    — 4-week report, warning signs, personal patterns
    ├── backups.py          — daily backup of the database and your settings
    ├── display.py          — iPad display (data, lite HTML, page shell)
    ├── strava_store.py     — local Strava activity history (incremental sync)
    ├── fuel.py             — fuel day types and macro targets
    ├── peloton.py          — Peloton class library and picks
    ├── garmin/             — Garmin Personal API client, sync, readiness, load,
    │                         winter plan, HR profile, AI brief/digest, Claude client and costs, routes
    ├── meals.json          — meal plan templates
    ├── static/
    │   ├── app/            — the app: index.html, stride.css, js/ (one ES module per
    │   │                     section, plus core, plan editors, run detail and the guide)
    │   ├── dashboard.js, css/, js/ — the classic dashboard (/classic)
    │   ├── vendor/         — Chart.js 4.4.0, Leaflet 1.9.4 (served locally)
    │   ├── icons/          — app icons;  manifest.webmanifest — home-screen app
    ├── tests/              — pytest suite
    ├── start.sh
    └── requirements.txt
