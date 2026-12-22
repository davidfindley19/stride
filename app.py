import os, re, math, secrets, logging, threading
import json as _json_mod
import json
from datetime import datetime, timedelta
from collections import defaultdict
from flask import Flask, redirect, request, session, jsonify, render_template_string, send_from_directory
import requests

HERE = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = HERE   # weight_log.json, shoes.json, race.json, goals.json (tests point this elsewhere)
log = logging.getLogger("stride")
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")


class _RedactKey(logging.Filter):
    """Shortcuts send the passcode as ?key=; keep it out of stride.log's request lines."""
    def filter(self, record):
        msg = record.getMessage()
        if "key" in msg.lower():
            record.msg, record.args = re.sub(r"((?:[?&]|%3F|%26)key(?:=|%3D))[^&\s\"%]*", r"\1***", msg,
                                             flags=re.I), None
        return True


logging.getLogger("werkzeug").addFilter(_RedactKey())


def _read_env(key, default=""):
    """Environment first, then .env next to app.py."""
    val = os.environ.get(key, "")
    if val:
        return val
    try:
        with open(os.path.join(HERE, ".env")) as f:
            for line in f:
                line = line.strip()
                if line.startswith(key + "="):
                    return line.split("=", 1)[1].strip().strip('"').strip("'")
    except OSError:
        pass
    return default


def _secret_key():
    """FLASK_SECRET_KEY from .env, else a random key generated once and kept in .flask_secret."""
    key = _read_env("FLASK_SECRET_KEY")
    if key:
        return key
    path = os.path.join(HERE, ".flask_secret")
    try:
        with open(path) as f:
            return f.read().strip()
    except OSError:
        key = secrets.token_hex(32)
        with open(path, "w") as f:
            f.write(key)
        os.chmod(path, 0o600)
        return key


import mimetypes
mimetypes.add_type("application/manifest+json", ".webmanifest")

# Data files (.env, tokens, weight log, shoes, race) are read-modify-written by
# threaded request handlers. Writes go to a temp file that replaces the original,
# so a reader never sees a half-written file and a crash can't truncate one.
_data_lock = threading.RLock()


def _write_atomic(path, text, mode=None):
    """Replace path's contents in one step, keeping its permissions (.env and
    tokens.json hold secrets and are 0600) unless mode is given."""
    if mode is None:
        try:
            mode = os.stat(path).st_mode & 0o777
        except FileNotFoundError:
            pass
    tmp = f"{path}.{os.getpid()}.{threading.get_ident()}.tmp"
    with open(tmp, "w") as f:
        f.write(text)
    if mode is not None:
        os.chmod(tmp, mode)
    os.replace(tmp, path)


def _read_json_list(path):
    """A JSON list from disk, [] if the file doesn't exist yet. Raises if it
    exists but can't be parsed, so a save never overwrites data it couldn't read."""
    if not os.path.exists(path):
        return []
    with open(path) as f:
        data = json.load(f)
    if not isinstance(data, list):
        raise ValueError(f"{os.path.basename(path)} is not a list")
    return data


def _finite(value, default=0.0):
    """float(value), rejecting NaN/inf (which would end up in files and break JSON)."""
    v = float(value if value is not None else default)
    if not math.isfinite(v):
        raise ValueError("not a finite number")
    return v

app = Flask(__name__)
app.secret_key = _secret_key()

# ── Passcode for other devices on the network ────────────────────────────────
# With STRIDE_PASSCODE set in .env, a phone/iPad/browser enters it once and
# stays trusted (a signed cookie, renewed on every visit, kept a year). The Mac
# itself is never asked. Shortcuts can pass ?key=<passcode> or X-Stride-Key.
import hmac as _hmac, hashlib as _hashlib, time as _time, html as _html
from urllib.parse import quote as _quote, urlencode as _urlencode
app.config.update(PERMANENT_SESSION_LIFETIME=timedelta(days=365), SESSION_COOKIE_SAMESITE="Lax")
_OPEN_PREFIXES = ("/static/", "/favicon", "/manifest", "/apple-touch-icon")
_OPEN_PATHS = {"/unlock", "/api/version"}
# ip -> [failure times], kept apart so a Shortcut with an old key can't lock
# the phone's browser out of the unlock form (and vice versa)
_fails = {"form": {}, "key": {}}
_unlock_fails, _key_fails = _fails["form"], _fails["key"]
_fails_lock = threading.Lock()
FAIL_WINDOW, FAILS_PER_IP, FAILS_TOTAL = 600, 5, 30   # wrong passcodes / keys per 10 minutes


def _same_code(given, code):
    """Constant-time compare (bytes, so a non-ASCII guess can't raise)."""
    return _hmac.compare_digest((given or "").strip().encode(), code.encode())


def _locked_out(ip, kind="form"):
    """Too many wrong passcodes from this address, or from everywhere (guessing
    from many addresses). Trusted devices aren't affected; new ones wait."""
    now = _time.time()
    with _fails_lock:
        recent = {k: [t for t in v if now - t < FAIL_WINDOW] for k, v in _fails[kind].items()}
    return len(recent.get(ip, [])) >= FAILS_PER_IP or sum(map(len, recent.values())) >= FAILS_TOTAL


def _note_fail(ip, kind="form"):
    now = _time.time()
    with _fails_lock:
        book = _fails[kind]
        for k in list(book):
            book[k] = [t for t in book[k] if now - t < FAIL_WINDOW]
            if not book[k]:
                del book[k]
        book.setdefault(ip, []).append(now)


def _safe_next(nxt):
    """Only a path on this site: no //host, /\\host, control characters or spaces
    (browsers drop tabs, so "/\t/host" would become "//host")."""
    return nxt if nxt and re.fullmatch(r"/(?![/\\])[\x21-\x7e]*", nxt) else "/"


def _passcode():
    return (_read_env("STRIDE_PASSCODE") or "").strip()


def _passcode_tag(code):
    """What the cookie stores: changing the passcode signs every device out."""
    key = app.secret_key.encode() if isinstance(app.secret_key, str) else app.secret_key
    return _hmac.new(key, code.encode(), _hashlib.sha256).hexdigest()[:32]


def _is_local():
    """The Mac itself. A tunnel or proxy on the Mac (ssh -L, tailscale serve,
    cloudflared) makes every visitor look local: set STRIDE_TRUST_LOCALHOST=0 then."""
    if (_read_env("STRIDE_TRUST_LOCALHOST") or "1").strip() == "0":
        return False
    return request.remote_addr in ("127.0.0.1", "::1")


@app.before_request
def _require_passcode():
    code = _passcode()
    if not code or _is_local():
        return None
    path = request.path
    if path in _OPEN_PATHS or path.startswith(_OPEN_PREFIXES):
        return None
    given = request.args.get("key") or request.headers.get("X-Stride-Key") or ""
    if given and not _locked_out(request.remote_addr, "key"):
        if _same_code(given, code):
            return None
        _note_fail(request.remote_addr, "key")   # wrong keys are throttled like wrong passcodes
    if session.get("trusted") == _passcode_tag(code):
        return None
    if path.startswith("/api/"):
        return jsonify({"error": "locked", "unlock": "/unlock"}), 401
    args = [(k, v) for k, v in request.args.items(multi=True) if k != "key"]
    nxt = _safe_next(path + ("?" + _urlencode(args) if args else ""))
    return redirect("/unlock?next=" + _quote(nxt))


UNLOCK_PAGE = """<!DOCTYPE html><html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="apple-mobile-web-app-capable" content="yes"><title>Stride</title></head>
<body style="margin:0;padding:48px 20px;background:#0f1115;color:#e9e9ec;font-family:-apple-system,Helvetica,Arial,sans-serif;text-align:center">
<div style="max-width:320px;margin:0 auto">
<div style="font-size:28px;font-weight:700;margin-bottom:6px">Stride</div>
<div style="color:#8c8c93;font-size:15px;margin-bottom:24px">Enter the passcode once on this device.</div>
<form method="post" action="/unlock">
<input type="hidden" name="next" value="{next}">
<input name="passcode" type="password" inputmode="numeric" autocomplete="current-password" autofocus
 style="width:100%;box-sizing:border-box;font-size:22px;padding:12px;border-radius:12px;border:1px solid #2a2a2e;background:#151517;color:#e9e9ec;text-align:center;letter-spacing:4px">
<div style="color:#ff6b6b;font-size:14px;min-height:20px;margin:10px 0">{error}</div>
<button type="submit" style="width:100%;font-size:17px;font-weight:600;padding:12px;border:0;border-radius:12px;background:#fc5200;color:#fff">Unlock</button>
</form>
<div style="color:#8c8c93;font-size:12px;margin-top:24px">The passcode is STRIDE_PASSCODE in Stride's .env on the Mac.</div>
</div></body></html>"""


@app.route("/unlock", methods=["GET", "POST"])
def unlock():
    code = _passcode()
    nxt = _safe_next(request.values.get("next") or "/")
    if not code or _is_local() or session.get("trusted") == _passcode_tag(code):
        return redirect(nxt)
    error = ""
    if request.method == "POST":
        ip = request.remote_addr
        if _locked_out(ip):
            error = "Too many tries. Wait 10 minutes."
        elif _same_code(request.form.get("passcode"), code):
            with _fails_lock:
                _unlock_fails.pop(ip, None)
            session["trusted"] = _passcode_tag(code)
            session.permanent = True
            return redirect(nxt)
        else:
            _note_fail(ip)
            error = "That's not it. Try again."
    page = UNLOCK_PAGE.format(next=_html.escape(nxt, quote=True), error=_html.escape(error))
    return page, (401 if error else 200)


def _cross_site():
    """A request another website triggered (modern browsers say so); used to
    refuse sign-outs that would wipe the stored Strava/Google logins."""
    return request.headers.get("Sec-Fetch-Site") == "cross-site"

def CLIENT_ID():     return _read_env("STRAVA_CLIENT_ID")
def CLIENT_SECRET(): return _read_env("STRAVA_CLIENT_SECRET")

# ── HTTP: every outbound call gets a timeout so a hung API can't freeze a panel ─
HTTP_TIMEOUT = 20

def http_get(url, **kw):
    kw.setdefault("timeout", HTTP_TIMEOUT)
    return requests.get(url, **kw)

def http_post(url, **kw):
    kw.setdefault("timeout", HTTP_TIMEOUT)
    return requests.post(url, **kw)


def api_error(exc, status=500):
    """Log the full traceback server-side; send the browser a short message only."""
    log.exception("request failed: %s", request.path)
    return jsonify({"error": str(exc) or exc.__class__.__name__}), status


# ── Token persistence ─────────────────────────────────────────────────────────
# OAuth tokens live only in tokens.json on this machine (mode 600), never in
# the browser cookie. Stride is single-user, so there's nothing per-session.
_TOKENS_PATH = os.path.join(HERE, "tokens.json")
_tokens_lock = threading.Lock()

def _load_tokens():
    try:
        with open(_TOKENS_PATH) as f:
            return _json_mod.load(f)
    except (OSError, ValueError):
        return {}

def _save_tokens(data):
    # Atomic, so a request reading tokens mid-refresh never sees an empty file
    _write_atomic(_TOKENS_PATH, _json_mod.dumps(data, indent=2), mode=0o600)

def _get_token(key, default=None):
    return _load_tokens().get(key) or default

def _set_token(key, value):
    with _tokens_lock:
        tokens = _load_tokens()
        tokens[key] = value
        _save_tokens(tokens)

def _clear_tokens(keys=None):
    with _tokens_lock:
        tokens = _load_tokens()
        for k in (keys or list(tokens)):
            tokens.pop(k, None)
        _save_tokens(tokens)

REDIRECT_URI = _read_env("STRIDE_REDIRECT_URI", "http://localhost:5000/callback")

# ── App version ───────────────────────────────────────────────────────────────
APP_VERSION  = "3.2.0"   # 3.2.0: dropped-session suggestions + plan refresh; 3.1.0: Burn focus auto-fill


def _build_stamp() -> str:
    """Changes whenever app.py, garmin/ or static/ files change: shown next to the
    version and appended to asset URLs so browsers fetch the new files."""
    import pathlib
    root = pathlib.Path(__file__).resolve().parent
    files = [root / "app.py", root / "display.py", *(root / "garmin").glob("*.py"),
             *(p for p in (root / "static").rglob("*") if p.is_file() and "vendor" not in p.parts)]
    newest = max((f.stat().st_mtime for f in files if f.exists()), default=0)
    return datetime.fromtimestamp(newest).strftime("%m%d.%H%M")


def asset_version() -> str:
    return f"{APP_VERSION}-{_build_stamp()}"


def _bust(html: str) -> str:
    """Add ?v=<version-build> to local CSS/JS links."""
    v = asset_version()
    build = _build_stamp()
    html = (html.replace("__STRIDE_VERSION__", f"Stride {APP_VERSION} · build {build}")
                .replace("__STRIDE_VER__", APP_VERSION).replace("__STRIDE_BUILD__", build))
    return re.sub(r'((?:href|src)="/static/[^"?]+\.(?:css|js))"', rf'\1?v={v}"', html)
APP_NAME     = "Stride"
APP_BUILT_BY = "David Findley"
APP_YEAR     = "2025–2026"
APP_STACK    = "Flask · Python · Garmin · Strava · Runna · Peloton · Claude"

STRAVA_AUTH_URL  = "https://www.strava.com/oauth/authorize"
STRAVA_TOKEN_URL = "https://www.strava.com/oauth/token"
STRAVA_API_BASE  = "https://www.strava.com/api/v3"

GOOGLE_CLIENT_ID     = lambda: _read_env("GOOGLE_CLIENT_ID")
GOOGLE_CLIENT_SECRET = lambda: _read_env("GOOGLE_CLIENT_SECRET")
GOOGLE_REDIRECT_URI  = _read_env("GOOGLE_REDIRECT_URI", "http://localhost:5000/google/callback")

GOOGLE_AUTH_URL   = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL  = "https://oauth2.googleapis.com/token"
GOOGLE_CAL_BASE   = "https://www.googleapis.com/calendar/v3"

GOOGLE_SCOPES = "https://www.googleapis.com/auth/calendar.readonly"

# ── Helpers ───────────────────────────────────────────────────────────────────
# ── Simple in-memory cache ───────────────────────────────────────────────────
_cache = {}
CACHE_TTL = 900  # 15 minutes

def cache_get(key):
    entry = _cache.get(key)
    if entry and (datetime.now() - entry["ts"]).total_seconds() < CACHE_TTL:
        return entry["val"]
    return None

def cache_set(key, val):
    _cache[key] = {"val": val, "ts": datetime.now()}

def m_to_mi(m): return round(m / 1609.344, 2)
def mps_to_pace(mps):
    if not mps or mps == 0: return "—"
    spm = 1609.344 / mps
    return f"{int(spm//60)}:{int(spm%60):02d}"
def s_to_hms(s):
    s = int(round(s or 0))
    h,m,sec = s//3600,(s%3600)//60,s%60
    return f"{h}h {m}m" if h else f"{m}m {sec}s"
def ft(m): return round((m or 0) * 3.28084)  # Strava sends None for treadmill splits
def get_headers():
    token = _get_token("access_token")
    if not token:
        return {"Authorization": "Bearer none"}
    # Auto-refresh if expired
    expiry = _get_token("strava_token_expiry", "")
    if expiry:
        try:
            if datetime.now() >= datetime.fromisoformat(expiry) - timedelta(minutes=10):
                token = _refresh_strava_token() or token
        except Exception:
            pass
    return {"Authorization": f"Bearer {token}"}

def _refresh_strava_token():
    """Use refresh token to get a new Strava access token."""
    refresh = _get_token("strava_refresh_token", "")
    if not refresh:
        return None
    try:
        resp = http_post(STRAVA_TOKEN_URL, data={
            "client_id":     CLIENT_ID(),
            "client_secret": CLIENT_SECRET(),
            "refresh_token": refresh,
            "grant_type":    "refresh_token",
        })
        data = resp.json()
        if "access_token" in data:
            _set_token("access_token",         data["access_token"])
            _set_token("strava_refresh_token", data.get("refresh_token", refresh))
            _set_token("strava_token_expiry",  (datetime.now() + timedelta(seconds=data.get("expires_in", 21600))).isoformat())
            return data["access_token"]
    except Exception:
        pass
    return None

def get_google_headers():
    token = _get_token("google_access_token")
    if not token:
        return None
    expiry_str = _get_token("google_token_expiry", "")
    if expiry_str:
        try:
            expiry = datetime.fromisoformat(expiry_str)
            if datetime.now() >= expiry - timedelta(minutes=5):
                token = _refresh_google_token()
                if not token:
                    return None
        except Exception:
            pass
    return {"Authorization": f"Bearer {token}"}

def _refresh_google_token():
    refresh_token = _get_token("google_refresh_token")
    if not refresh_token:
        return None
    try:
        resp = http_post(GOOGLE_TOKEN_URL, data={
            "client_id":     GOOGLE_CLIENT_ID(),
            "client_secret": GOOGLE_CLIENT_SECRET(),
            "refresh_token": refresh_token,
            "grant_type":    "refresh_token",
        })
        data = resp.json()
        if "access_token" in data:
            _set_token("google_access_token", data["access_token"])
            _set_token("google_token_expiry",
                       (datetime.now() + timedelta(seconds=data.get("expires_in", 3600))).isoformat())
            if data.get("refresh_token"):
                _set_token("google_refresh_token", data["refresh_token"])
            return data["access_token"]
        # invalid_grant = refresh token revoked/expired (Google expires them after
        # 7 days while an OAuth app is in "Testing"): needs a fresh sign-in
        log.warning("Google token refresh failed: %s", data.get("error"))
    except Exception:
        log.exception("Google token refresh error")
    return None

STRIDE_DB = _read_env("STRIDE_DB") or os.path.join(HERE, "stride.db")
RUN_TYPES = {"Run", "VirtualRun", "TrailRun"}


def _strava_page(page, per_page, after):
    params = {"per_page": per_page, "page": page}
    if after:
        params["after"] = after
    try:
        resp = http_get(f"{STRAVA_API_BASE}/athlete/activities", headers=get_headers(), params=params)
    except requests.RequestException:
        log.warning("Strava activities request failed", exc_info=True)
        return None
    if resp.status_code != 200:
        log.warning("Strava activities returned %s: %s", resp.status_code, resp.text[:200])
        return None
    return resp.json()


def strava_activities(types=None):
    """Every Strava activity (local store, refreshed from Strava at most every 10 min)."""
    import strava_store
    try:
        strava_store.sync(STRIDE_DB, _strava_page)
    except Exception:
        log.exception("Strava sync failed; using stored activities")
    return strava_store.activities(STRIDE_DB, types)


def fetch_all_runs():
    """All training activities (runs, rides, strength, etc.)."""
    from fuel import TRAINING_TYPES
    return strava_activities(TRAINING_TYPES)


def fetch_runs_only():
    """Runs only — used for pace/performance metrics."""
    return strava_activities(RUN_TYPES)

def compute_stats(runs):
    if not runs: return {}
    now = datetime.now()
    for r in runs:
        r["_dt"] = datetime.strptime(r["start_date_local"][:10], "%Y-%m-%d")
    runs.sort(key=lambda r: r["_dt"])

    weeks = defaultdict(lambda: {"runs":[],"miles":0,"time":0,"elev":0})
    for r in runs:
        mon = r["_dt"] - timedelta(days=r["_dt"].weekday())
        key = mon.strftime("%Y-%m-%d")
        weeks[key]["runs"].append(r)
        weeks[key]["miles"] += m_to_mi(r["distance"])
        weeks[key]["time"]  += r.get("moving_time", 0)
        weeks[key]["elev"]  += r.get("total_elevation_gain", 0)

    sorted_weeks = sorted(weeks.items(), reverse=True)[:8]
    weekly_table = []
    this_monday = (datetime.now().date() - timedelta(days=datetime.now().weekday())).strftime("%Y-%m-%d")
    for wkey, wdata in sorted_weeks:
        dt = datetime.strptime(wkey, "%Y-%m-%d")
        td = sum(r["distance"] for r in wdata["runs"])
        tt = sum(r.get("moving_time",0) for r in wdata["runs"])
        weekly_table.append({
            "week":  dt.strftime("%b %d"), "runs": len(wdata["runs"]),
            "is_current": wkey == this_monday,
            "miles": round(wdata["miles"],1), "time": s_to_hms(wdata["time"]),
            "pace":  mps_to_pace(td/tt) if td>0 and tt>0 else "—",
            "elev":  ft(wdata["elev"]),
            "run_ids": [r["id"] for r in wdata["runs"]],
            # Full run details for popover — not just IDs
            "run_details": [{
                "id":    r["id"],
                "name":  r.get("name", "Run"),
                "miles": m_to_mi(r["distance"]),
                "pace":  mps_to_pace(r.get("average_speed", 0)),
                "date":  r["_dt"].strftime("%a %b %d"),
            } for r in reversed(wdata["runs"])],
        })

    months = defaultdict(lambda: {"miles":0,"runs":0})
    for r in runs:
        key = r["_dt"].strftime("%Y-%m")
        months[key]["miles"] += m_to_mi(r["distance"])
        months[key]["runs"]  += 1
    sm = sorted(months.items())[-12:]
    monthly_chart = {
        "labels": [datetime.strptime(m[0],"%Y-%m").strftime("%b '%y") for m in sm],
        "miles":  [round(m[1]["miles"],1) for m in sm],
    }

    sorted_spark_weeks = sorted(weeks.items())[-20:]
    weekly_spark = {
        "labels": [w[0] for w in sorted_spark_weeks],
        "miles":  [round(w[1]["miles"],1) for w in sorted_spark_weeks],
        "run_details": [[{
            "id":    r["id"],
            "name":  r.get("name","Run"),
            "miles": m_to_mi(r["distance"]),
            "pace":  mps_to_pace(r.get("average_speed",0)),
            "date":  r["_dt"].strftime("%a %b %d"),
        } for r in reversed(w[1]["runs"])] for w in sorted_spark_weeks],
    }

    pace_runs = [r for r in runs if r.get("average_speed",0)>0][-30:]
    pace_trend = {
        "labels":   [r["_dt"].strftime("%b %d") for r in pace_runs],
        "pace_sec": [round(1609.344/r["average_speed"]) for r in pace_runs],
        "run_ids":  [r["id"] for r in pace_runs],
    }

    buckets = {"<3mi":0,"3-5mi":0,"5-8mi":0,"8-13mi":0,"13+mi":0}
    for r in runs:
        mi = m_to_mi(r["distance"])
        if mi<3: buckets["<3mi"]+=1
        elif mi<5: buckets["3-5mi"]+=1
        elif mi<8: buckets["5-8mi"]+=1
        elif mi<13: buckets["8-13mi"]+=1
        else: buckets["13+mi"]+=1
    dist_dist = {"labels":list(buckets.keys()),"counts":list(buckets.values())}

    # _dt is midnight, so compare against midnight: "now" kept the time of day and
    # dropped runs from earlier in the day on the first day of each period
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
    tw = [r for r in runs if r["_dt"] >= midnight-timedelta(days=now.weekday())]
    tm = [r for r in runs if r["_dt"] >= midnight.replace(day=1)]
    ty = [r for r in runs if r["_dt"] >= midnight.replace(month=1,day=1)]
    def agg(s): return {"runs":len(s),"miles":round(sum(m_to_mi(r["distance"]) for r in s),1),"time":s_to_hms(sum(r.get("moving_time",0) for r in s))}

    pr_dist = max(runs, key=lambda r: r["distance"])
    pr_long = {"miles":m_to_mi(pr_dist["distance"]),"date":pr_dist["_dt"].strftime("%b %d, %Y"),
               "name":pr_dist.get("name","Run"),"id":pr_dist["id"]}
    pr_5k=pr_10k=pr_hm=None
    for r in runs:
        d,t = r["distance"],r.get("moving_time",0)
        if d>=5000 and t>0:
            p=t/d
            if pr_5k is None or p<pr_5k["p"]: pr_5k={"p":p,"time":t,"date":r["_dt"].strftime("%b %d, %Y"),"id":r["id"]}
        if d>=10000 and t>0:
            p=t/d
            if pr_10k is None or p<pr_10k["p"]: pr_10k={"p":p,"time":t,"date":r["_dt"].strftime("%b %d, %Y"),"id":r["id"]}
        if d>=21097 and t>0:
            p=t/d
            if pr_hm is None or p<pr_hm["p"]: pr_hm={"p":p,"time":t,"date":r["_dt"].strftime("%b %d, %Y"),"id":r["id"]}
    def fmt_pr(pr, meters):
        """Best average pace among runs at least this long, and the time that
        pace works out to over the distance (Strava's list API has no split
        best-efforts, so this is an estimate, not a recorded split)."""
        if not pr: return None
        return {"pace": mps_to_pace(1/pr["p"]), "time": s_to_hms(pr["p"] * meters),
                "date": pr["date"], "id": pr["id"], "estimated": True}

    run_dates = sorted(set(r["_dt"].date() for r in runs))
    best=cur=1
    for i in range(1,len(run_dates)):
        if (run_dates[i]-run_dates[i-1]).days==1: cur+=1; best=max(best,cur)
        else: cur=1
    today=now.date(); cs=0; check=today
    while check in set(run_dates): cs+=1; check-=timedelta(days=1)
    if cs==0:
        check=today-timedelta(days=1)
        while check in set(run_dates): cs+=1; check-=timedelta(days=1)

    recent=[]
    for r in reversed(runs[-15:]):
        recent.append({
            "id":    r["id"],
            "name":  r.get("name","Run"),
            "date":  r["_dt"].strftime("%a %b %d"),
            "miles": m_to_mi(r["distance"]),
            "pace":  mps_to_pace(r.get("average_speed",0)),
            "time":  s_to_hms(r.get("moving_time",0)),
            "elev":  ft(r.get("total_elevation_gain",0)),
            "hr":    r.get("average_heartrate","—"),
        })

    return {
        "totals": {"week":agg(tw),"month":agg(tm),"year":agg(ty),
                   "all_runs":len(runs),"all_miles":round(sum(m_to_mi(r["distance"]) for r in runs),1)},
        "streaks": {"current":cs,"best":best},
        "prs": {"longest":pr_long,"5k":fmt_pr(pr_5k, 5000),"10k":fmt_pr(pr_10k, 10000),"half":fmt_pr(pr_hm, 21097.5)},
        "weekly_table":weekly_table,"monthly_chart":monthly_chart,
        "weekly_spark":weekly_spark,"pace_trend":pace_trend,
        "dist_dist":dist_dist,"recent":recent,
    }

# ── Run detail helpers ────────────────────────────────────────────────────────
def decode_polyline(encoded):
    """Decode a Google encoded polyline to list of [lat,lng]."""
    coords, idx, lat, lng = [], 0, 0, 0
    while idx < len(encoded):
        for is_lng in (False, True):
            shift, result = 0, 0
            while True:
                b = ord(encoded[idx]) - 63; idx += 1
                result |= (b & 0x1f) << shift; shift += 5
                if b < 0x20: break
            delta = ~(result >> 1) if result & 1 else result >> 1
            if is_lng: lng += delta
            else: lat += delta
        coords.append([lat/1e5, lng/1e5])
    return coords

def compute_training_load(activity, max_hr=190, floors=None):
    """TRIMP-style load and intensity from average HR (fallback when the run
    has no matching Garmin record)."""
    moving_time = activity.get("moving_time", 0)
    avg_hr = activity.get("average_heartrate")
    intensity = round(avg_hr / max_hr * 100) if avg_hr else None
    training_load = None
    if avg_hr and moving_time:
        ratio = avg_hr / max_hr
        training_load = round(moving_time / 60 * ratio * (0.64 * math.exp(1.92 * ratio)))
    return {
        "suffer_score":  activity.get("suffer_score"),
        "training_load": training_load,
        "load_source":   "trimp",
        "intensity_pct": intensity,
        "avg_hr":        avg_hr,
        "max_hr":        activity.get("max_heartrate"),
        "zone_minutes":  None,
    }

def process_streams(streams_data):
    """Turn raw Strava stream response into chart-ready arrays sampled every ~100m."""
    # streams_data may be a list OR a dict depending on key_by_type param
    if isinstance(streams_data, dict):
        by_type = {k: v.get("data", []) if isinstance(v, dict) else v
                   for k, v in streams_data.items()}
    else:
        by_type = {}
        for s in streams_data:
            if isinstance(s, dict) and "type" in s:
                by_type[s["type"]] = s.get("data", [])

    dist_raw  = by_type.get("distance", [])
    alt_raw   = by_type.get("altitude", [])
    hr_raw    = by_type.get("heartrate", [])
    vel_raw   = by_type.get("velocity_smooth", [])
    latlng    = by_type.get("latlng", [])

    if not dist_raw:
        return {"latlng": latlng, "distance":[], "elevation":[], "hr":[], "pace":[]}

    # Downsample to ~200 points max for chart performance
    n = len(dist_raw)
    step = max(1, n // 200)
    idx  = list(range(0, n, step))

    def sample(arr): return [arr[i] for i in idx] if arr else []

    dist_mi   = [round(d/1609.344, 3) for d in sample(dist_raw)]
    elev_ft   = [round(a*3.28084) for a in sample(alt_raw)] if alt_raw else []
    hr_pts    = sample(hr_raw)
    pace_pts  = []
    # Below ~1 m/s (about 27 min/mi) you're standing or stopped: leave a gap
    # instead of a huge pace value that flattens the chart's scale.
    MIN_MOVING_MPS = 1.0
    for v in sample(vel_raw):
        if v and v >= MIN_MOVING_MPS:
            pace_pts.append(round(1609.344 / v))  # seconds per mile
        else:
            pace_pts.append(None)

    # Thin latlng for map (max 1000 points)
    map_step   = max(1, len(latlng) // 1000)
    map_coords = latlng[::map_step]

    return {
        "latlng":     map_coords,
        "distance":   dist_mi,
        "elevation":  elev_ft,
        "hr":         hr_pts,
        "pace":       pace_pts,
    }

# ── Routes ────────────────────────────────────────────────────────────────────
APP_PAGE_PATH = os.path.join(HERE, "static", "app", "index.html")

@app.route("/")
def index():
    """The app (static/app/: plain HTML + ES modules over the JSON API)."""
    if not _get_token("access_token"): return _bust(render_template_string(LOGIN_PAGE))
    with open(APP_PAGE_PATH, encoding="utf-8") as f:
        return _bust(f.read())

@app.route("/classic")
def classic():
    """The previous dashboard, kept while the new app settles in."""
    if not _get_token("access_token"): return redirect("/")
    return _bust(render_template_string(DASHBOARD_PAGE))

@app.route("/login")
def login():
    url = (f"{STRAVA_AUTH_URL}?client_id={CLIENT_ID()}&redirect_uri={REDIRECT_URI}"
           f"&response_type=code&approval_prompt=auto&scope=activity:read_all")
    return redirect(url)

@app.route("/callback")
def callback():
    code = request.args.get("code")
    if not code: return "Auth failed", 400
    resp = http_post(STRAVA_TOKEN_URL, data={
        "client_id":CLIENT_ID(),"client_secret":CLIENT_SECRET(),
        "code":code,"grant_type":"authorization_code"})
    data = resp.json()
    if "access_token" not in data: return f"Token error: {data}", 400
    _set_token("access_token",          data["access_token"])
    _set_token("strava_refresh_token",  data.get("refresh_token", ""))
    _set_token("strava_token_expiry",   (datetime.now() + timedelta(seconds=data.get("expires_in", 21600))).isoformat())
    _set_token("athlete",               _json_mod.dumps(data.get("athlete", {})))
    return redirect("/")

@app.route("/api/stats")
def api_stats():
    if not _get_token("access_token"): return jsonify({"error":"not authenticated"}), 401
    cache_key = "stats"
    cached = cache_get(cache_key)
    if cached:
        return jsonify(cached)
    stats = compute_stats(fetch_runs_only())
    stats["athlete"] = _json_mod.loads(_get_token("athlete", "{}") or "{}")
    cache_set(cache_key, stats)
    return jsonify(stats)

@app.route("/api/runs")
def api_runs():
    """Every run, typed, plus weekly mileage, streak, bests and easy-pace trend (runs.py)."""
    if not _get_token("access_token"): return jsonify({"error":"not authenticated"}), 401
    cached = cache_get("runs_feed")
    if cached:
        return jsonify(cached)
    try:
        import runs as runs_mod
        from garmin.profile import hr_profile
        from garmin.sync import connect
        gconn = connect(STRIDE_DB)
        lthr = hr_profile(gconn).get("lthr")
        gconn.close()
        feed = runs_mod.build_feed(fetch_runs_only(), lthr=lthr)
        cache_set("runs_feed", feed)
        return jsonify(feed)
    except Exception as e:
        return api_error(e)

@app.route("/api/cache/clear", methods=["POST"])
def api_cache_clear():
    import strava_store
    _cache.clear()
    strava_store.mark_stale(STRIDE_DB)
    return jsonify({"ok": True, "message": "Cache cleared — next load pulls new activities from Strava"})

@app.route("/api/run/<int:run_id>")
def api_run(run_id):
    """Full activity detail + decoded route + streams."""
    if not _get_token("access_token"):
        return jsonify({"error": "not authenticated"}), 401
    try:
        # Fetch activity detail
        act_resp = http_get(f"{STRAVA_API_BASE}/activities/{run_id}",
                                headers=get_headers(), params={"include_all_efforts": False})
        if act_resp.status_code != 200:
            return jsonify({"error": f"Strava returned {act_resp.status_code}", "body": act_resp.text[:400]}), act_resp.status_code
        act = act_resp.json()

        # Decode polyline for map fallback
        poly = act.get("map", {}).get("polyline") or act.get("map", {}).get("summary_polyline", "")
        poly_coords = decode_polyline(poly) if poly else []

        # Fetch streams
        streams_resp = http_get(
            f"{STRAVA_API_BASE}/activities/{run_id}/streams",
            headers=get_headers(),
            params={"keys": "distance,altitude,heartrate,velocity_smooth,latlng", "key_by_type": "false"})
        streams = {}
        if streams_resp.status_code == 200:
            raw = streams_resp.json()
            streams = process_streams(raw)
            if not streams.get("latlng"):
                streams["latlng"] = poly_coords
        else:
            streams = {"latlng": poly_coords, "distance": [], "elevation": [], "hr": [], "pace": []}

        # Build summary
        dt = datetime.strptime(act["start_date_local"][:16], "%Y-%m-%dT%H:%M")
        from garmin.profile import hr_profile
        from garmin.sync import connect
        from garmin.training import match_activity
        gconn = connect(STRIDE_DB)
        profile = hr_profile(gconn)
        garmin = match_activity(gconn, act.get("start_date_local", ""))
        gconn.close()
        training = compute_training_load(act, profile["max_hr"], profile["floors"])
        if garmin:
            training.update({
                "training_load": garmin["training_load"] or training["training_load"],
                "load_source":   "garmin" if garmin["training_load"] else "trimp",
                "zone_minutes":  garmin["zone_minutes"] if any(garmin["zone_minutes"]) else None,
                "aerobic_te":    garmin["aerobic_te"],
                "anaerobic_te":  garmin["anaerobic_te"],
                "te_label":      garmin["te_label"],
                "stride_cm":     garmin["stride_cm"],
                "body_battery_delta": garmin["body_battery_delta"],
            })
        training["hr_floors"] = profile["floors"]
        training["hr_max"] = profile["max_hr"]
        # splits_standard = per mile; older/edited activities may only have km splits
        split_unit = "mi" if act.get("splits_standard") else "km"
        splits = []
        for sp in act.get("splits_standard") or act.get("splits_metric", []):
            mi = sp.get("distance", 0)
            t  = sp.get("moving_time", 0)
            splits.append({
                "split": sp.get("split"),
                "miles": round(mi / 1609.344, 2),
                "pace":  mps_to_pace(mi / t) if mi > 0 and t > 0 else "—",
                "hr":    round(sp["average_heartrate"]) if sp.get("average_heartrate") else "—",
                "elev":  ft(sp.get("elevation_difference", 0)),
            })

        summary = {
            "id":           act["id"],
            "name":         act.get("name", "Run"),
            "date":         dt.strftime("%A, %B %d %Y"),
            "time_start":   dt.strftime("%I:%M %p"),
            "miles":        m_to_mi(act.get("distance", 0)),
            "moving_time":  s_to_hms(act.get("moving_time", 0)),
            "elapsed_time": s_to_hms(act.get("elapsed_time", 0)),
            "avg_pace":     mps_to_pace(act.get("average_speed", 0)),
            "avg_hr":       round(act["average_heartrate"]) if act.get("average_heartrate") else "—",
            "max_hr":       round(act["max_heartrate"])     if act.get("max_heartrate")     else "—",
            "elev_gain":    ft(act.get("total_elevation_gain", 0)),
            "elev_loss":    ft(act.get("total_elevation_loss") or 0),
            "calories":     act.get("calories") or act.get("kilojoules", "—"),
            "cadence":      round(act["average_cadence"] * 2) if act.get("average_cadence") else "—",
            "temp_c":       act.get("average_temp", "—"),
            "kudos":        act.get("kudos_count", 0),
            "strava_url":   f"https://www.strava.com/activities/{run_id}",
            "training":     training,
            "splits":       splits,
            "split_unit":   split_unit,
        }

        return jsonify({"summary": summary, "streams": streams})

    except Exception as e:
        return api_error(e)


@app.route("/static/<path:filename>")
def static_files(filename):
    return send_from_directory(os.path.join(os.path.dirname(os.path.abspath(__file__)), "static"), filename)

@app.route("/logout")
def logout():
    if _cross_site():
        return redirect("/")
    trusted = session.get("trusted")
    _clear_tokens(); session.clear()
    if trusted:   # signing out of Strava doesn't make this device enter the passcode again
        session["trusted"] = trusted
        session.permanent = True
    return redirect("/")


@app.route("/google/login")
def google_login():
    if not _get_token("access_token"):
        return redirect("/")
    import urllib.parse
    params = {
        "client_id":     GOOGLE_CLIENT_ID(),
        "redirect_uri":  GOOGLE_REDIRECT_URI,
        "response_type": "code",
        "scope":         GOOGLE_SCOPES,
        "access_type":   "offline",
        "prompt":        "consent",
    }
    url = GOOGLE_AUTH_URL + "?" + urllib.parse.urlencode(params)
    return redirect(url)

@app.route("/google/callback")
def google_callback():
    code = request.args.get("code")
    if not code:
        return "Google auth failed — no code returned", 400
    resp = http_post(GOOGLE_TOKEN_URL, data={
        "client_id":     GOOGLE_CLIENT_ID(),
        "client_secret": GOOGLE_CLIENT_SECRET(),
        "code":          code,
        "redirect_uri":  GOOGLE_REDIRECT_URI,
        "grant_type":    "authorization_code",
    })
    data = resp.json()
    if "access_token" not in data:
        return f"Google token error: {data}", 400
    _set_token("google_access_token",  data["access_token"])
    _set_token("google_refresh_token", data.get("refresh_token", ""))
    _set_token("google_token_expiry",  (datetime.now() + timedelta(seconds=data.get("expires_in", 3600))).isoformat())
    _cache.pop("runna", None)
    return redirect("/")

@app.route("/google/disconnect")
def google_disconnect():
    if _cross_site():
        return redirect("/")
    _clear_tokens(["google_access_token", "google_refresh_token", "google_token_expiry"])
    _cache.pop("runna", None)
    return redirect("/")

# ── Schedule merge: Strava activities + Runna calendar, keyed by date ─────────
RUN_ACTIVITY_TYPES = ("Run", "VirtualRun", "TrailRun")
RUN_MATCH_TOLERANCE = 0.25   # planned vs actual distance, as a fraction of planned
_DAY_RANK = {"rest": 0, "easy": 1, "moderate": 2, "hard": 3, "long": 4}


def _parse_distance_mi(title, description=""):
    """Planned distance in miles from a Runna title (preferred) or description."""
    import re as _re
    def _find(text):
        vals = []
        for num, unit in _re.findall(r'(\d+(?:[.,]\d+)?)\s*(km|kilometers?|miles?|mi)\b', text or "", _re.I):
            v = float(num.replace(",", "."))
            vals.append(v * 0.621371 if unit.lower().startswith("k") else v)
        return vals
    vals = _find(title) or _find(_re.sub(r"<[^>]+>", " ", description or ""))
    return round(max(vals), 2) if vals else 0.0


def _google_get(url, **kwargs):
    """GET against Google with the stored token; on 401, refresh the token and retry once."""
    headers = get_google_headers()
    if not headers:
        return None
    resp = http_get(url, headers=headers, **kwargs)
    if resp.status_code == 401:
        token = _refresh_google_token()
        if not token:
            return resp
        resp = http_get(url, headers={"Authorization": f"Bearer {token}"}, **kwargs)
    return resp


def fetch_runna_events(now, past_days=7, future_days=14):
    """
    Runna calendar events from `past_days` ago to `future_days` ahead.
    Returns (events, status); status is "ok", "not_connected", "no_calendar",
    "auth_expired" (token rejected and could not be refreshed) or "error".
    """
    try:
        return _fetch_runna_events(now, past_days, future_days)
    except requests.RequestException as e:   # offline or Google timing out
        print(f"[runna] calendar unreachable: {e}", flush=True)
        return [], "error"


def _fetch_runna_events(now, past_days, future_days):
    from fuel import classify_runna_event
    if not _get_token("google_access_token"):
        return [], "not_connected"
    cal_resp = _google_get(f"{GOOGLE_CAL_BASE}/users/me/calendarList")
    if cal_resp is None or cal_resp.status_code == 401:
        print("[runna] Google token rejected and could not be refreshed", flush=True)
        return [], "auth_expired"
    if cal_resp.status_code != 200:
        print(f"[runna] calendarList failed: {cal_resp.status_code} {cal_resp.text[:200]}", flush=True)
        return [], "error"
    runna_cal = next((c for c in cal_resp.json().get("items", [])
                      if "runna" in c.get("summary", "").lower()), None)
    if not runna_cal:
        return [], "no_calendar"
    start = (now - timedelta(days=past_days)).replace(hour=0, minute=0, second=0, microsecond=0)
    ev_resp = _google_get(
        f"{GOOGLE_CAL_BASE}/calendars/{runna_cal['id']}/events",
        params={
            # Local times, sent with their UTC offset (not mislabelled as Z)
            "timeMin":      start.astimezone().isoformat(timespec="seconds"),
            "timeMax":      (now + timedelta(days=future_days)).astimezone().isoformat(timespec="seconds"),
            "singleEvents": "true",
            "orderBy":      "startTime",
            "maxResults":   100,
        }
    )
    if ev_resp is None or ev_resp.status_code != 200:
        print(f"[runna] events fetch failed: {ev_resp is not None and ev_resp.status_code}", flush=True)
        return [], "error"
    events = []
    for ev in ev_resp.json().get("items", []):
        title = ev.get("summary", "")
        desc  = ev.get("description") or ""
        ds    = _event_local_date(ev.get("start", {}))
        if title and ds:
            done = _is_runna_completed(desc)
            events.append({
                "date":      ds,
                "title":     title,
                "day_type":  classify_runna_event(title, desc),
                # A finished workout's real distance is in its summary; the title
                # can name a rep length ("Over and Unders 1km")
                "miles":     _parse_distance_mi("", desc) if done else _parse_distance_mi(title, desc),
                "completed": done,
                "description": desc,
            })
    _record_runna_targets(events, (now + timedelta(days=future_days)).date())
    return events, "ok"


def _event_local_date(start):
    """Local calendar date (YYYY-MM-DD) of a Google Calendar event start.
    All-day events carry a plain date; timed ones are UTC instants, so an
    evening workout in Central time is already tomorrow in UTC."""
    if start.get("date"):
        return start["date"]
    raw = start.get("dateTime") or ""
    if not raw:
        return ""
    try:
        return datetime.fromisoformat(raw.replace("Z", "+00:00")).astimezone().strftime("%Y-%m-%d")
    except ValueError:
        return raw[:10]


def _is_runna_completed(description):
    """Runna writes each finished activity (including non-Runna ones synced from
    Strava) back to its calendar as a timed event with a summary. Those record
    what was done, not what is planned."""
    return "📊 Summary" in description or "activityId=" in description


def merge_schedule(strava_acts, runna_events):
    """
    Merge Strava activities and Runna planned workouts by date.
    Returns {date: [entry, ...]} where entry["status"] is:
      completed - Strava run matched a Runna workout (same day, run type, distance
                  within RUN_MATCH_TOLERANCE); carries the actual Strava data
      unplanned - Strava activity with no matching Runna workout
      planned   - Runna workout with no matching Strava run
    """
    from fuel import classify_activity
    by_date = {}

    strava_by_date = defaultdict(list)
    for a in strava_acts:
        strava_by_date[a["start_date_local"][:10]].append(a)
    runna_by_date = defaultdict(list)
    for ev in runna_events:
        runna_by_date[ev["date"]].append(ev)

    for ds in set(strava_by_date) | set(runna_by_date):
        acts, plans = strava_by_date.get(ds, []), runna_by_date.get(ds, [])

        # One-to-one match, closest distance first
        pairs = []
        for pi, pl in enumerate(plans):
            if pl["day_type"] == "rest":
                continue
            for ai, a in enumerate(acts):
                if a.get("type") not in RUN_ACTIVITY_TYPES:
                    continue
                actual = m_to_mi(a["distance"])
                if pl["miles"] > 0:
                    diff = abs(actual - pl["miles"]) / pl["miles"]
                    if diff > RUN_MATCH_TOLERANCE:
                        continue
                else:
                    diff = 1.0   # no planned distance to compare; match on day + type only
                # Real plans claim a run before Runna's records of finished ones
                pairs.append((bool(pl.get("completed")), diff, pi, ai))
        pairs.sort()
        match, used_p, used_a = {}, set(), set()
        for _, _, pi, ai in pairs:
            if pi not in used_p and ai not in used_a:
                match[pi] = ai; used_p.add(pi); used_a.add(ai)

        def strava_entry(a, status):
            at    = a.get("type", "Run")
            miles = m_to_mi(a["distance"])
            is_run = at in RUN_ACTIVITY_TYPES
            return {
                "status":        status,
                "source":        "strava",
                "title":         a.get("name", "Activity"),
                "activity_type": at,
                "miles":         miles if is_run else 0.0,
                "distance_mi":   miles,
                "day_type":      classify_activity(at, miles, a.get("average_heartrate"), a.get("moving_time", 0)),
                "moving_time":   a.get("moving_time", 0),
                "pace":          mps_to_pace(a.get("average_speed")) if is_run else None,
                "avg_hr":        a.get("average_heartrate"),
                "strava_id":     a.get("id"),
            }

        entries = []
        for pi, pl in enumerate(plans):
            if pi in match:
                e = strava_entry(acts[match[pi]], "completed")
                e["planned_title"] = pl["title"]
                e["planned_miles"] = pl["miles"]
                entries.append(e)
            elif pl.get("completed"):
                # Runna's record of a finished activity: Strava is the source of
                # truth for what was done, so never show it as still to do
                continue
            else:
                entries.append({
                    "status": "planned", "source": "runna", "title": pl["title"],
                    "activity_type": None, "miles": pl["miles"], "distance_mi": pl["miles"],
                    "day_type": pl["day_type"],
                })
        for ai, a in enumerate(acts):
            if ai not in used_a:
                entries.append(strava_entry(a, "unplanned"))
        by_date[ds] = entries
    return by_date


def primary_entry(entries, is_past, is_today):
    """The entry that drives fuel/peloton planning: biggest load that is done or still to come."""
    counted = [e for e in entries
               if (e["status"] in ("completed", "unplanned")
                   or (e["status"] == "planned" and not is_past))
               and _DAY_RANK.get(e["day_type"], 0) >= 1]
    if not counted:
        return None
    return max(counted, key=lambda e: (_DAY_RANK.get(e["day_type"], 0), e["distance_mi"] or 0))


_RANK_TYPE = {v: k for k, v in _DAY_RANK.items()}


def day_fuel_type(entries, is_past, is_today):
    """Fuel day type for everything on a day, not just its biggest session.
    A second real session (easy or more; short walks classify as rest) moves
    the day up one level, capped at hard unless one session is itself long.
    Returns (day_type, [titles of sessions counted])."""
    counted = [e for e in entries
               if (e["status"] in ("completed", "unplanned") or (e["status"] == "planned" and not is_past))
               and _DAY_RANK.get(e["day_type"], 0) >= 1]
    if not counted:
        return None, []
    ranks = sorted((_DAY_RANK[e["day_type"]] for e in counted), reverse=True)
    # Stacking sessions tops out at hard; only a long session makes a long day
    rank = min(ranks[0] + (1 if len(ranks) > 1 else 0), max(ranks[0], _DAY_RANK["hard"]))
    return _RANK_TYPE[rank], [e["title"] for e in counted]


def _apply_hr_profile():
    """Point fuel.py's HR-based day classification at the athlete's real max HR
    and heart-rate zones from the watch."""
    import fuel
    try:
        from garmin.profile import hr_profile
        from garmin.sync import connect
        conn = connect(STRIDE_DB)
        prof = hr_profile(conn)
        fuel.EST_MAX_HR = prof["max_hr"]
        fuel.HR_FLOORS = prof.get("floors")
        conn.close()
    except Exception:
        log.warning("HR profile unavailable; using max HR %s", fuel.EST_MAX_HR, exc_info=True)
    return fuel.EST_MAX_HR


def _runna_events_cached(now):
    hit = cache_get("runna")
    if hit is not None:
        return hit
    result = fetch_runna_events(now)
    # Cache failures too, so an expired Google token isn't re-tried on every
    # page load; connecting Google clears this entry.
    cache_set("runna", result)
    return result


STRAVA_SPORT = {"Run": "run", "VirtualRun": "run", "TrailRun": "run", "Ride": "ride", "VirtualRide": "ride",
                "EBikeRide": "ride", "WeightTraining": "strength", "Workout": "burn",
                "HighIntensityIntervalTraining": "burn", "Crossfit": "burn", "CircuitTraining": "burn"}
PLAN_SPORT_LABEL = {"run": "Run", "ride": "Ride", "burn": "Burn", "strength": "Strength", "other": "Session"}


def _plan_day_type(s):
    """Fuel day type for a winter-plan session (what the carbs should support)."""
    sport, m, key = s.get("sport"), s.get("minutes") or 0, s.get("key")
    title = (s.get("title") or "").lower()
    if sport == "run":
        return "long" if m >= 75 else "moderate" if key or m >= 50 else "easy"
    if sport == "ride":
        if m >= 90:
            return "long"
        if any(k in title for k in ("structured", "interval", "threshold", "vo2", "race", "ftp")):
            return "hard"
        return "moderate" if m >= 45 else "easy"
    if sport == "burn":
        # Lower-body and HIIT classes burn more glycogen than upper/core ones
        return "hard" if s.get("focus_kind") in ("legs", "cardio", "posterior") else "moderate"
    return "easy"


def _winter_plan_entries(d, done_today):
    """Planned entries from winter_plan.json for a date (today or later), minus
    anything already done today in the same sport."""
    from garmin.plan import load_plan, sessions_for
    pl = load_plan()
    out = []
    from garmin.focus import focus_info
    day = d.date() if hasattr(d, "date") else d
    info = focus_info(pl, day)
    for s in sessions_for(pl, day):
        if s.get("optional") or s.get("sport") in done_today:
            continue
        if s.get("sport") == "burn" and info:
            s = {**s, "focus_kind": info["kind"], "title": f"{s['title']} ({info['label']})"}
        out.append({"status": "planned", "source": "plan", "title": s["title"],
                    "activity_type": PLAN_SPORT_LABEL.get(s.get("sport"), "Session"),
                    "miles": 0.0, "distance_mi": 0.0, "minutes": s.get("minutes"),
                    "day_type": _plan_day_type(s)})
    return out


def _garmin_burn(now):
    """The watch's measured daily burn ({date: row}) and, from the last 30 full
    days, a typical non-training day (median resting + low-percentile active)
    to estimate days ahead. ({}, None) without Garmin data."""
    try:
        from garmin.sync import connect
        conn = connect(STRIDE_DB)
        rows = [dict(r) for r in conn.execute(
            "SELECT date, total, active, resting FROM garmin_daily_calories WHERE date >= ? ORDER BY date",
            ((now - timedelta(days=30)).strftime("%Y-%m-%d"),))]
        conn.close()
    except Exception:  # noqa: BLE001
        log.warning("Garmin calories unavailable", exc_info=True)
        return {}, None
    today = now.strftime("%Y-%m-%d")
    full = [r for r in rows if r["date"] < today and r["resting"]]
    base = None
    if len(full) >= 7:
        rest = sorted(r["resting"] for r in full)
        act = sorted(r["active"] or 0 for r in full)
        base = rest[len(rest) // 2] + act[len(act) // 4]
    return {r["date"]: r for r in rows}, base


def build_plan_days(with_peloton=True):
    """The 21-day schedule (past 7, today, next 13) shared by Fuel, Meals and Train.
    Each day: merged Strava + Runna entries, a day type, macro targets and
    (optionally) a Peloton suggestion for open days."""
    from fuel import plan_day
    _apply_hr_profile()
    try:  # keep Burn-focus auto-fill current so fuel sees the same week as Train
        garmin_routes.refresh_autofill()
    except Exception:  # noqa: BLE001
        log.warning("plan auto-fill unavailable", exc_info=True)
    weight_lbs = float(_read_env("ATHLETE_WEIGHT_LBS", "185"))
    runs = fetch_all_runs()
    now = datetime.now()
    from fuel import EXTRA_BURN
    burned, burn_base = _garmin_burn(now)
    runna_events, runna_status = _runna_events_cached(now)
    schedule = merge_schedule(runs, runna_events)
    fctx = _fuel_lab_context(weight_lbs, now)

    # All entries first, so an open day's Peloton pick can see the days after it
    entries_by_date = {}
    for offset in range(-7, 14):
        d = now + timedelta(days=offset)
        ds = d.strftime("%Y-%m-%d")
        entries = list(schedule.get(ds, []))
        # Winter plan sessions count too, so fuel matches Train. On days Runna
        # plans a run, Runna owns the running but Zwift/Burn/strength still count.
        if offset >= 0:
            # Only real sessions count as done: a warm-up jog or a short stretch
            # logged as a Workout shouldn't cancel the day's planned session
            done = {STRAVA_SPORT.get(e.get("activity_type")) for e in entries
                    if e["source"] == "strava" and _DAY_RANK.get(e["day_type"], 0) >= 1}
            if any(e["source"] == "runna" for e in entries):
                done.add("run")
            entries += _winter_plan_entries(d, done)
        entries_by_date[ds] = entries

    days = []
    for offset in range(-7, 14):
        d = now + timedelta(days=offset)
        ds = d.strftime("%Y-%m-%d")
        is_past, is_today = offset < 0, offset == 0
        entries = entries_by_date[ds]
        pe = primary_entry(entries, is_past, is_today)
        fuel_sessions = []
        activity_type = None
        if pe:
            day_type, source, run_name = pe["day_type"], pe["source"], pe["title"]
            run_miles = pe["miles"] if pe["source"] == "strava" else 0.0
            activity_type = pe.get("activity_type")
            combined, fuel_sessions = day_fuel_type(entries, is_past, is_today)
            if combined:
                day_type = combined
        else:
            day_type, source, run_name, run_miles = "rest", "rest", None, 0.0

        # Suggestions are for days still ahead; a past open day was a rest day
        peloton_rec = peloton_category = None
        if with_peloton and not is_past and day_type == "rest" and source == "rest":
            peloton_rec = _peloton_for_open_day(days, entries_by_date, d, offset)
            peloton_category = peloton_rec["category"] if peloton_rec else None

        day_plan = plan_day(ds, weight_lbs, day_type, source, run_name, run_miles,
                            activity_type=activity_type, peloton_category=peloton_category)
        # Burn: the watch's measured number where it exists, else an estimate
        g = burned.get(ds)
        if g and offset <= 0:
            burn = {"kcal": g["total"], "kind": "so_far" if is_today else "measured"}
        elif burn_base:
            burn = {"kcal": round(burn_base + EXTRA_BURN.get(day_plan["effective_type"], 0)), "kind": "estimate"}
        else:
            burn = {"kcal": day_plan["tdee"], "kind": "estimate"}
        day_plan.update({
            "burn": burn,
            "is_today": is_today, "is_past": is_past, "is_future": offset > 0,
            "dow": d.strftime("%a"), "display_date": d.strftime("%b %d"),
            "peloton": peloton_rec, "entries": entries,
            "fuel_sessions": fuel_sessions,
        })
        day_plan = _with_fuel_lab(day_plan, entries, is_past, fctx)
        days.append(day_plan)
    if with_peloton:   # without the Peloton pick an open day's targets are rest-day ones
        _save_fuel_targets([d for d in days if not d["is_future"]])
    return days, weight_lbs, runna_status


# ── Fuel lab: session fuel, carb loading, race day (fuel_lab.py) ─────────────
def _fuel_conn():
    import fuel_lab
    from garmin.sync import connect
    return fuel_lab.ensure(connect(STRIDE_DB))


def _fuel_temps():
    """Mean daytime (7 AM-7 PM) feels-like temperature per date from the
    forecast the Run weather card uses (cached there), {} without one."""
    try:
        import weather as weather_mod
        from garmin.sync import connect
        conn = connect(STRIDE_DB)
        try:
            loc = weather_mod.home_location(conn)
        finally:
            conn.close()
        raw = weather_mod.forecast(loc["lat"], loc["lon"]) if loc else None
        if not raw:
            return {}
        by = defaultdict(list)
        for hr in weather_mod.parse_hours(raw):
            if 7 <= hr["time"].hour <= 19:
                by[hr["time"].date().isoformat()].append(hr["feels"])
        return {d: round(sum(v) / len(v)) for d, v in by.items() if v}
    except Exception:  # noqa: BLE001 - fuel falls back to typical weather
        log.warning("fuel: forecast unavailable", exc_info=True)
        return {}


def _fuel_lab_context(weight_lbs, now):
    """What every day's session fuel needs, read once per plan build."""
    import fuel_lab
    kg = weight_lbs * fuel_lab.LB_TO_KG
    ctx = {"kg": kg, "temps": _fuel_temps(), "sweat": [], "gut_cap": None, "race": _goal_race(), "loads": {}}
    try:
        conn = _fuel_conn()
        try:
            ctx["sweat"] = fuel_lab.sweat_tests(conn)
            ctx["gut_cap"] = fuel_lab.gut_status(fuel_lab.gut_logs(conn), now.date())["capacity_g_hr"]
        finally:
            conn.close()
    except Exception:  # noqa: BLE001
        log.warning("fuel lab data unavailable", exc_info=True)
    ctx["loads"] = fuel_lab.carb_load_days(ctx["race"], kg)
    return ctx


def _session_fuels(entries, is_past, ds, ctx):
    """Before/during/after numbers for each real session on a day."""
    import fuel_lab
    out = []
    for e in entries:
        if _DAY_RANK.get(e.get("day_type"), 0) < 1 or (e.get("status") == "planned" and is_past):
            continue
        at = e.get("activity_type")
        sport = fuel_lab.SPORT_OF.get(at, "other")
        title = (e.get("title") or "").lower()
        indoor = sport in ("burn", "strength") or (at or "").startswith("Virtual") or \
            any(w in title for w in fuel_lab.INDOOR_HINTS)
        temp = ctx["temps"].get(ds)
        sweat = fuel_lab.sport_sweat(fuel_lab.personal_sweat(ctx["sweat"], 72 if indoor else temp), sport)
        sf = fuel_lab.session_fuel(fuel_lab.entry_minutes(e), e["day_type"], sport, temp, ctx["kg"],
                                   sweat, ctx["gut_cap"], indoor)
        sf.update(title=e.get("title") or at or "Session", status=e.get("status"))
        out.append(sf)
    return out


def _with_fuel_lab(day_plan, entries, is_past, ctx):
    """Add session fuel, and swap in carb-load / race-day targets around the goal race."""
    import fuel_lab
    from fuel import macros_for_day
    ds = day_plan["date"]
    try:
        day_plan["session_fuel"] = _session_fuels(entries, is_past, ds, ctx)
    except Exception:  # noqa: BLE001
        log.warning("session fuel failed for %s", ds, exc_info=True)
        day_plan["session_fuel"] = []
    race = ctx.get("race")
    if race and race.get("date") == ds:
        if fuel_lab.race_miles(race.get("distance")) >= 13:
            day_plan["macros"] = macros_for_day(0, "long")
        day_plan["timing"] = fuel_lab.RACE_TIMING
        day_plan["race_day"] = {"name": race.get("name") or "Race", "distance": race.get("distance")}
    elif ds in ctx.get("loads", {}):
        day_plan = fuel_lab.apply_carb_load(day_plan, ctx["loads"][ds])
    return day_plan


def _save_fuel_targets(days):
    import fuel_lab
    try:
        conn = _fuel_conn()
        try:
            fuel_lab.save_targets(conn, days)
        finally:
            conn.close()
    except Exception:  # noqa: BLE001
        log.warning("couldn't save fuel targets", exc_info=True)


def _peloton_for_open_day(days_so_far, entries_by_date, d, offset):
    """Pick a Peloton class for a day with nothing scheduled, based on the
    previous training day and the next planned one (Runna, Strava or the
    winter plan)."""
    try:
        from peloton import recommend_workout
        prev_idx = next((i for i in range(len(days_so_far) - 1, -1, -1)
                         if days_so_far[i].get("day_type") not in ("rest", None)), None)
        prev_type = days_so_far[prev_idx]["day_type"] if prev_idx is not None else "rest"
        days_since = max(1, len(days_so_far) - prev_idx) if prev_idx is not None else 99
        next_type, days_until = "rest", 99
        for look in range(1, 8):
            fe = primary_entry(entries_by_date.get((d + timedelta(days=look)).strftime("%Y-%m-%d"), []), False, False)
            if fe:
                next_type, days_until = fe["day_type"], look
                break
        return recommend_workout(day_offset=offset, prev_run_type=prev_type, next_run_type=next_type,
                                 days_since_run=days_since, days_until_run=days_until)
    except Exception:
        log.warning("Peloton recommendation failed", exc_info=True)
        return None


@app.route("/api/fuel/plan")
def api_fuel_plan():
    if not _get_token("access_token"):
        return jsonify({"error": "not authenticated"}), 401
    try:
        days, weight_lbs, runna_status = build_plan_days(with_peloton=True)
        return jsonify({
            "days":             days,
            "weight_lbs":       weight_lbs,
            "google_connected": bool(_get_token("google_access_token")),
            "runna_status":     runna_status,
        })
    except Exception as e:
        return api_error(e)


@app.route("/api/fuel/weight", methods=["POST"])
def api_fuel_weight():
    """Update ATHLETE_WEIGHT_LBS in the .env file."""
    if not _get_token("access_token"):
        return jsonify({"error": "not authenticated"}), 401
    try:
        data = request.get_json() or {}
        try:
            weight = _finite(data.get("weight_lbs"))
        except (TypeError, ValueError):
            return jsonify({"error": "invalid weight"}), 400
        if not 100 <= weight <= 400:
            return jsonify({"error": "invalid weight"}), 400
 
        here = os.path.dirname(os.path.abspath(__file__))
        env_path = os.path.join(here, ".env")
 
        _data_lock.acquire()
        # Read existing .env
        try:
            with open(env_path) as f:
                lines = f.readlines()
        except FileNotFoundError:
            lines = []
 
        # Update or append ATHLETE_WEIGHT_LBS
        updated = False
        new_lines = []
        for line in lines:
            if line.strip().startswith("ATHLETE_WEIGHT_LBS="):
                new_lines.append(f"ATHLETE_WEIGHT_LBS={weight}\n")
                updated = True
            else:
                new_lines.append(line)
        if not updated:
            new_lines.append(f"ATHLETE_WEIGHT_LBS={weight}\n")
 
        _write_atomic(env_path, "".join(new_lines))
 
        return jsonify({"ok": True, "weight_lbs": weight})
 
    except Exception as e:
        return jsonify({"error": str(e)}), 500
    finally:
        try:
            _data_lock.release()
        except RuntimeError:   # failed before acquiring
            pass


@app.route("/api/meals")
def api_meals():
    """Serve the meals database JSON."""
    if not _get_token("access_token"):
        return jsonify({"error": "not authenticated"}), 401
    try:
        import json as _json
        meals_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "meals.json")
        with open(meals_path) as f:
            return jsonify(_json.load(f))
    except FileNotFoundError:
        return jsonify({"error": "meals.json not found — add it to your Stride folder"}), 404
    except Exception as e:
        return jsonify({"error": str(e)}), 500


# ── Food log, Fuel lab, race fuel, recovery window (fuel_lab.py) ─────────────
_GARMIN_AS_STRAVA = {"running": "Run", "treadmill_running": "Run", "trail_running": "Run", "track_running": "Run",
                     "cycling": "Ride", "road_biking": "Ride", "indoor_cycling": "Ride", "virtual_ride": "Ride",
                     "strength_training": "WeightTraining", "hiit": "HighIntensityIntervalTraining",
                     "indoor_cardio": "HighIntensityIntervalTraining", "bootcamp": "HighIntensityIntervalTraining"}


def _json_file(name):
    try:
        with open(os.path.join(HERE, name)) as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def _meal_catalog():
    import fuel_lab
    hit = cache_get("meal_catalog")
    if hit is None:
        hit = fuel_lab.catalog(_json_file("meals.json"), _json_file("recovery_meals.json"))
        cache_set("meal_catalog", hit)
    return hit


def _fuel_target(conn, ds):
    """The day's macro targets: saved by the last plan build, else built now."""
    import fuel_lab
    row = conn.execute("SELECT * FROM fuel_targets WHERE date=?", (ds,)).fetchone()
    if row is None:
        if ds > datetime.now().strftime("%Y-%m-%d"):
            return None, None, None      # nothing to log against yet
        days, _, _ = build_plan_days(with_peloton=True)
        d = next((x for x in days if x["date"] == ds), None)
        if not d:
            return None, None, None
        return fuel_lab.targets_from_macros(d["macros"]), d.get("effective_type"), (d.get("timing") or {}).get("label")
    return {k: round(row[k] or 0) for k in fuel_lab.MACRO_KEYS}, row["day_type"], row["label"]


def _json_body():
    """The request's JSON object; anything else (a list, a string) is a 400."""
    data = request.get_json(silent=True)
    if data is None:
        return {}
    if not isinstance(data, dict):
        raise ValueError("Send a JSON object")
    return data


def _day_arg():
    ds = request.args.get("date") or datetime.now().strftime("%Y-%m-%d")
    datetime.strptime(ds, "%Y-%m-%d")
    return ds


@app.route("/api/food/day")
def api_food_day():
    """Food logged for a day against its targets, what's left, and meals that fit it."""
    if not _get_token("access_token"): return jsonify({"error": "not authenticated"}), 401
    import fuel_lab
    try:
        ds = _day_arg()
    except ValueError:
        return jsonify({"error": "date must be YYYY-MM-DD"}), 400
    try:
        now = _feature_now()
        conn = _fuel_conn()
        try:
            target, day_type, label = _fuel_target(conn, ds)
            entries = fuel_lab.day_foods(conn, ds)
        finally:
            conn.close()
        eaten = fuel_lab.totals(entries)
        out = {"date": ds, "is_today": ds == now.strftime("%Y-%m-%d"), "day_type": day_type, "label": label,
               "target": target, "eaten": eaten, "entries": entries, "slots": fuel_lab.SLOT_LABEL,
               "synced": sum(1 for e in entries if e.get("source") == "loseit"),
               "sodium_mg": round(sum(e.get("sodium_mg") or 0 for e in entries))}
        if target:
            left = fuel_lab.remaining(target, eaten)
            out.update(left=left, progress=fuel_lab.progress(target, eaten))
            if out["is_today"]:
                out["suggest"] = fuel_lab.suggest(_meal_catalog(), left, now.hour)
        return jsonify(out)
    except Exception as e:
        return api_error(e)


@app.route("/api/food/healthsync", methods=["POST"])
def api_food_healthsync():
    """Health Auto Export (REST API automation) posts Apple Health nutrition here;
    Lose It writes it to Health. Send X-Stride-Key: <passcode> from the phone."""
    import fuel_lab
    try:
        rows = fuel_lab.parse_health_export(_json_body())
    except (TypeError, ValueError, AttributeError) as e:
        return jsonify({"error": f"Unreadable Health Auto Export payload: {e}"}), 400
    conn = _fuel_conn()
    try:
        n = fuel_lab.save_health(conn, rows)
    finally:
        conn.close()
    return jsonify({"ok": True, "saved": n})


@app.route("/api/food/synced")
def api_food_synced():
    """Day totals from Apple Health (Lose It), incl. sodium: ?date=YYYY-MM-DD, default today."""
    import fuel_lab
    try:
        ds = _day_arg()
    except ValueError:
        return jsonify({"error": "date must be YYYY-MM-DD"}), 400
    conn = _fuel_conn()
    try:
        target, day_type, label = _fuel_target(conn, ds)
        eaten = fuel_lab.health_totals(conn, ds)
        foods = fuel_lab.health_foods(conn, ds)
    finally:
        conn.close()
    return jsonify({"date": ds, "day_type": day_type, "target": target, "eaten": eaten, "foods": foods})


@app.route("/api/food/log", methods=["POST"])
def api_food_log():
    """Log a food: {name, cal?, protein?, carbs?, fat?, servings?, slot?, date?}."""
    if not _get_token("access_token"): return jsonify({"error": "not authenticated"}), 401
    import fuel_lab
    try:
        entry = fuel_lab.clean_entry(_json_body())
    except (TypeError, ValueError) as e:
        return jsonify({"error": str(e) if str(e) and "could not convert" not in str(e) else "Numbers only for calories and macros"}), 400
    now = datetime.now()
    conn = _fuel_conn()
    try:
        row = fuel_lab.add_food(conn, entry, entry["date"] or now.strftime("%Y-%m-%d"), now)
    finally:
        conn.close()
    return jsonify({"ok": True, "entry": row})


@app.route("/api/food/log/<int:row_id>", methods=["DELETE"])
def api_food_delete(row_id):
    if not _get_token("access_token"): return jsonify({"error": "not authenticated"}), 401
    import fuel_lab
    conn = _fuel_conn()
    try:
        ok = fuel_lab.delete_row(conn, "food_log", row_id)
    finally:
        conn.close()
    return (jsonify({"ok": True}), 200) if ok else (jsonify({"error": "not found"}), 404)


@app.route("/api/food/foods")
def api_food_foods():
    """What the Log food sheet offers: recent foods and every meal in your meal plans."""
    if not _get_token("access_token"): return jsonify({"error": "not authenticated"}), 401
    import fuel_lab
    conn = _fuel_conn()
    try:
        recent = fuel_lab.recent_foods(conn)
    finally:
        conn.close()
    return jsonify({"recent": recent, "meals": _meal_catalog(), "slots": fuel_lab.SLOT_LABEL})


@app.route("/api/food/trend")
def api_food_trend():
    """Eaten vs target for the last N days (default 28) and how consistent it's been."""
    if not _get_token("access_token"): return jsonify({"error": "not authenticated"}), 401
    import fuel_lab
    try:
        days = max(7, min(int(request.args.get("days", 28)), 90))
    except ValueError:
        days = 28
    conn = _fuel_conn()
    try:
        return jsonify(fuel_lab.trend(conn, datetime.now().date(), days))
    finally:
        conn.close()


def _lab_collection(kind):
    """GET list / POST add for sweat tests and gut-training logs."""
    if not _get_token("access_token"): return jsonify({"error": "not authenticated"}), 401
    import fuel_lab
    today = datetime.now().date()
    conn = _fuel_conn()
    try:
        if request.method == "POST":
            try:
                add = fuel_lab.add_sweat if kind == "sweat" else fuel_lab.add_gut
                row = add(conn, _json_body(), today)
            except (TypeError, ValueError) as e:
                msg = str(e)
                return jsonify({"error": msg if msg and "could not convert" not in msg and "invalid literal" not in msg
                                else "Fill in every number"}), 400
            return jsonify({"ok": True, "entry": row})
        if kind == "sweat":
            tests = fuel_lab.sweat_tests(conn)
            temps = _fuel_temps()
            today_temp = temps.get(today.isoformat())
            p = fuel_lab.personal_sweat(tests, today_temp)
            return jsonify({"tests": tests, "today_temp_f": today_temp,
                            "rate_l_hr": p[0] if p else None, "basis": p[1] if p else None,
                            "estimate_l_hr": fuel_lab.estimated_sweat_l_hr(today_temp)})
        return jsonify(fuel_lab.gut_status(fuel_lab.gut_logs(conn), today))
    finally:
        conn.close()


@app.route("/api/fuel/sweat", methods=["GET", "POST"])
def api_fuel_sweat():
    """Sweat-rate tests: {date?, minutes, pre_lbs, post_lbs, fluid_oz, urine_oz?, temp_f?, sport?, note?}."""
    return _lab_collection("sweat")


@app.route("/api/fuel/gut", methods=["GET", "POST"])
def api_fuel_gut():
    """Gut-training log: {date?, minutes, carbs_g, gi (1-5), note?}."""
    return _lab_collection("gut")


@app.route("/api/fuel/<kind>/<int:row_id>", methods=["DELETE"])
def api_fuel_lab_delete(kind, row_id):
    if not _get_token("access_token"): return jsonify({"error": "not authenticated"}), 401
    import fuel_lab
    table = {"sweat": "sweat_tests", "gut": "gut_log"}.get(kind)
    if not table:
        return jsonify({"error": "not found"}), 404
    conn = _fuel_conn()
    try:
        ok = fuel_lab.delete_row(conn, table, row_id)
    finally:
        conn.close()
    return (jsonify({"ok": True}), 200) if ok else (jsonify({"error": "not found"}), 404)


@app.route("/api/fuel/race")
def api_fuel_race():
    """Race fuel for the goal race: carb-load days, breakfast and an in-race gel schedule."""
    if not _get_token("access_token"): return jsonify({"error": "not authenticated"}), 401
    import fuel_lab
    try:
        race = _goal_race()
        if not race:
            return jsonify({"plan": None})
        today = datetime.now().date()
        kg = float(_read_env("ATHLETE_WEIGHT_LBS", "185")) * fuel_lab.LB_TO_KG
        finish = None
        try:
            pred = api_race_predictions().get_json() or {}
            finish = (pred.get("race") or {}).get("time_s")
        except Exception:  # noqa: BLE001 - plan from a 10:00/mi guess instead
            log.warning("race fuel: no prediction", exc_info=True)
        conn = _fuel_conn()
        try:
            gut = fuel_lab.gut_status(fuel_lab.gut_logs(conn), today)["capacity_g_hr"]
            sweat = fuel_lab.personal_sweat(fuel_lab.sweat_tests(conn), 60)
        finally:
            conn.close()
        return jsonify({"plan": fuel_lab.race_plan(race, kg, today, finish, gut, sweat)})
    except Exception as e:
        return api_error(e)


@app.route("/api/fuel/recovery")
def api_fuel_recovery():
    """The recovery window after a workout that finished in the last 2 hours:
    targets from the session itself and recovery meals that fit. {active: false} otherwise."""
    if not _get_token("access_token"): return jsonify({"error": "not authenticated"}), 401
    import fuel, fuel_lab
    try:
        now = _feature_now()
        conn = _fuel_conn()
        try:
            rows = [dict(r) for r in conn.execute(
                "SELECT start_local, type_key, name, duration_s, distance_m, avg_hr FROM garmin_activities "
                "WHERE date >= ? ORDER BY start_local DESC LIMIT 6", ((now - timedelta(days=1)).strftime("%Y-%m-%d"),))]
            act = end = None
            for r in rows:
                try:
                    start = datetime.fromisoformat(r["start_local"])
                except (TypeError, ValueError):
                    continue
                fin = start + timedelta(seconds=r["duration_s"] or 0)
                if (r["type_key"] or "") in ("walking", "hiking", "casual_walking") or (r["duration_s"] or 0) < 20 * 60:
                    continue
                if timedelta(0) <= now - fin <= timedelta(minutes=120):
                    act, end = r, fin
                break   # only the latest real workout counts
            if not act:
                return jsonify({"active": False})
            logged = conn.execute("SELECT name, protein, carbs FROM food_log WHERE date = ? AND logged_at >= ? "
                                  "ORDER BY logged_at", (now.strftime("%Y-%m-%d"), end.isoformat(timespec="seconds"))).fetchall()
            # Lose It doesn't say when, only "Post Workout": that's this workout if it's today's only one
            real = [r for r in rows if (r["start_local"] or "")[:10] == now.strftime("%Y-%m-%d") and (r["duration_s"] or 0) >= 20 * 60
                    and (r["type_key"] or "") not in ("walking", "hiking", "casual_walking")]
            if len(real) == 1:
                logged = list(logged) + [f for f in fuel_lab.synced_for(conn, now.strftime("%Y-%m-%d")) if f["slot"] == "post"]
        finally:
            conn.close()
        at = _GARMIN_AS_STRAVA.get(act["type_key"] or "", "Workout")
        weight = float(_read_env("ATHLETE_WEIGHT_LBS", "185"))
        rec = fuel.post_run_nutrition(weight, (act["distance_m"] or 0) / 1609.344, int(act["duration_s"] or 0),
                                      (now - end).total_seconds() / 60, act["avg_hr"], at)
        import fuel_lab
        raw = ((_json_file("recovery_meals.json") or {}).get("meals")) or []
        meals = [m for m in (fuel_lab.normalize_meal(x) for x in raw if isinstance(x, dict)) if m] or \
            [m for m in _meal_catalog() if re.search(r"recovery|post", m["type"], re.I)]
        ranked = sorted(meals, key=lambda m: -fuel.score_recovery_meal(m, rec["targets"], rec["urgency"],
                                                                     rec["is_long_run"], rec["is_strength"]))[:3]
        got = {"protein": sum(r["protein"] or 0 for r in logged), "carbs": sum(r["carbs"] or 0 for r in logged)}
        return jsonify({"active": True, "activity": {"name": act["name"], "type": act["type_key"],
                                                     "minutes": round((act["duration_s"] or 0) / 60),
                                                     "ended": end.strftime("%H:%M")},
                        **rec, "meals": ranked, "logged": got,
                        "done": got["protein"] >= rec["targets"]["protein_g"] * 0.75})
    except Exception as e:
        return api_error(e)


@app.route("/api/weight/history", methods=["GET","POST"])
def api_weight_history():
    """Store and retrieve weight log entries."""
    if not _get_token("access_token"): return jsonify({"error":"not authenticated"}), 401
    import json as _json
    weight_log_path = os.path.join(DATA_DIR, "weight_log.json")

    if request.method == "POST":
        data = request.get_json() or {}
        date = data.get("date") or datetime.now().strftime("%Y-%m-%d")
        try:
            weight = _finite(data.get("weight_lbs"))
            datetime.strptime(date, "%Y-%m-%d")
        except (TypeError, ValueError):
            return jsonify({"error": "invalid weight or date"}), 400
        if not 100 <= weight <= 400:
            return jsonify({"error": "invalid weight"}), 400
        with _data_lock:
            try:
                log = _read_json_list(weight_log_path)
            except (OSError, ValueError) as e:
                return jsonify({"error": f"weight_log.json is unreadable, not overwriting it: {e}"}), 500
            # Update or append
            existing = next((e for e in log if e["date"] == date), None)
            if existing:
                existing["weight"] = weight
            else:
                log.append({"date": date, "weight": weight})
            log.sort(key=lambda x: x["date"])
            _write_atomic(weight_log_path, _json.dumps(log, indent=2))
        return jsonify({"ok": True, "entries": len(log)})
    else:
        try:
            log = _read_json_list(weight_log_path)
        except (OSError, ValueError):
            log = []
        return jsonify({"entries": log})


@app.route("/api/shoes", methods=["GET","POST","DELETE"])
def api_shoes():
    """Shoe tracker — log shoes with mileage alerts."""
    if not _get_token("access_token"): return jsonify({"error":"not authenticated"}), 401
    import json as _json
    shoes_path = os.path.join(DATA_DIR, "shoes.json")

    if request.method == "POST":
        data   = request.get_json() or {}
        name   = (data.get("name") or "").strip()
        try:
            miles = _finite(data.get("start_miles"), 0)
            alert = int(_finite(data.get("alert_miles"), 400))
        except (TypeError, ValueError):
            return jsonify({"error": "invalid mileage"}), 400
        if miles < 0 or alert < 1:
            return jsonify({"error": "mileage must be positive"}), 400
        shoe_id = data.get("id") or datetime.now().strftime("%Y%m%d%H%M%S")
        if not name: return jsonify({"error":"name required"}), 400
        with _data_lock:
            try:
                shoes = _read_json_list(shoes_path)
            except (OSError, ValueError) as e:
                return jsonify({"error": f"shoes.json is unreadable, not overwriting it: {e}"}), 500
            existing = next((s for s in shoes if s["id"] == shoe_id), None)
            if existing:
                existing.update({"name":name,"start_miles":miles,"alert_miles":alert})
            else:
                shoes.append({"id":shoe_id,"name":name,"start_miles":miles,"alert_miles":alert,"added":datetime.now().strftime("%Y-%m-%d")})
            _write_atomic(shoes_path, _json.dumps(shoes, indent=2))
        return jsonify({"ok": True})

    elif request.method == "DELETE":
        shoe_id = request.args.get("id")
        with _data_lock:
            try:
                shoes = _read_json_list(shoes_path)
            except (OSError, ValueError) as e:
                return jsonify({"error": f"shoes.json is unreadable, not overwriting it: {e}"}), 500
            shoes = [s for s in shoes if s["id"] != shoe_id]
            _write_atomic(shoes_path, _json.dumps(shoes, indent=2))
        return jsonify({"ok": True})

    else:
        # GET — shoes from Strava gear (Garmin Connect syncs gear to Strava), plus
        # any pairs added by hand on the classic page
        try:
            shoes = _read_json_list(shoes_path)
        except (OSError, ValueError):
            shoes = []
        for s in shoes:
            s["source"] = "manual"
        runs = fetch_runs_only()
        auto = _strava_shoes(fetch_all_runs())
        # Try to match by gear_id from Strava, otherwise sum all runs since added date
        for shoe in shoes:
            gear_id  = shoe.get("gear_id")
            added_dt = shoe.get("added", "2020-01-01")
            if gear_id:
                shoe_runs = [r for r in runs if r.get("gear_id") == gear_id]
            else:
                shoe_runs = [r for r in runs if r.get("start_date_local","") >= added_dt]
            run_miles = round(sum(m_to_mi(r["distance"]) for r in shoe_runs), 1)
            shoe["run_miles"]   = run_miles
            shoe["total_miles"] = round(run_miles + shoe.get("start_miles",0), 1)
            shoe["alert_pct"]   = round(shoe["total_miles"] / (shoe.get("alert_miles") or 400) * 100)
            shoe["alert_status"] = "ok" if shoe["alert_pct"] < 80 else ("warning" if shoe["alert_pct"] < 100 else "replace")
        return jsonify({"shoes": auto + shoes, "source": "strava" if auto else "manual"})


_gear_cache = {}   # gear_id -> (fetched_at, dict or None); Strava gear changes slowly
GEAR_TTL = 6 * 3600
GEAR_RETRY = 300   # a failed lookup with nothing to fall back on is retried after 5 minutes


def _strava_gear(gear_id):
    hit = _gear_cache.get(gear_id)
    if hit and (datetime.now() - hit[0]).total_seconds() < (GEAR_TTL if hit[1] else GEAR_RETRY):
        return hit[1]
    try:
        r = http_get(f"{STRAVA_API_BASE}/gear/{gear_id}", headers=get_headers(), timeout=8)
        data = r.json() if r.status_code == 200 else None
    except (requests.RequestException, ValueError):
        data = None
    if data is None and hit and hit[1]:
        _gear_cache[gear_id] = (datetime.now(), hit[1])   # keep the last good answer, ask again in 6 h
        return hit[1]
    _gear_cache[gear_id] = (datetime.now(), data)
    return data


def _strava_shoes(activities):
    """Shoes worn on Strava activities, with Strava's own total distance (which
    includes any starting miles set in Garmin Connect or Strava)."""
    alert = int(_read_env("STRIDE_SHOE_ALERT_MILES") or 400)
    used = defaultdict(list)
    for a in activities:
        g = a.get("gear_id")
        if g and str(g).startswith("g"):        # g… = shoes, b… = bikes
            used[g].append(a)
    since = (datetime.now() - timedelta(days=30)).strftime("%Y-%m-%d")
    get_headers()                      # refresh an expired token once, before the parallel lookups
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=4) as pool:
        gears = dict(zip(used, pool.map(_strava_gear, used)))
    out = []
    for gid, acts in used.items():
        gear = gears.get(gid)
        if not gear:
            continue
        total = m_to_mi(gear.get("distance") or 0)
        pct = round(total / alert * 100) if alert else 0
        out.append({
            "id": gid, "name": " ".join((gear.get("name") or gear.get("model_name") or "Shoe").split()),
            "brand": gear.get("brand_name"), "model": gear.get("model_name"),
            "retired": bool(gear.get("retired")), "primary": bool(gear.get("primary")),
            "total_miles": round(total, 1), "alert_miles": alert, "alert_pct": pct,
            "alert_status": "ok" if pct < 80 else ("warning" if pct < 100 else "replace"),
            "activities": len(acts),
            "last_used": max(a.get("start_date_local", "")[:10] for a in acts),
            "miles_30d": round(sum(m_to_mi(a.get("distance") or 0) for a in acts
                                   if a.get("start_date_local", "") >= since), 1),
            "source": "strava",
        })
    active = sorted([s for s in out if not s["retired"]], key=lambda s: s["last_used"], reverse=True)
    return active + [s for s in out if s["retired"]]


@app.route("/api/hr/zones")
def api_hr_zones():
    """Time in HR zones over the last N weeks, from the watch's own zone timers
    (all training, walking excluded), with the zone boundaries in bpm."""
    if not _get_token("access_token"): return jsonify({"error":"not authenticated"}), 401
    try:
        from garmin.profile import hr_profile
        from garmin.sync import connect
        from garmin.training import zone_distribution
        weeks = max(1, min(int(request.args.get("weeks", 4)), 26))
        conn = connect(STRIDE_DB)
        dist = zone_distribution(conn, weeks)
        prof = hr_profile(conn)
        conn.close()
        f = prof["floors"]
        names = ["Warm-up", "Easy", "Aerobic", "Threshold", "Maximum"]
        bounds = [f"{f[i]}–{f[i+1]-1} bpm" if i < 4 else f"{f[4]}+ bpm" for i in range(5)]
        total = dist["total_minutes"] or 0
        zones = [{
            "zone": f"z{z['zone']}", "label": f"Z{z['zone']} {names[i]}", "range": bounds[i],
            "minutes": z["minutes"], "pct": round(z["minutes"] / total * 100) if total else 0,
        } for i, z in enumerate(dist["zones"])]
        weekly = []
        for w in dist["weekly"]:
            tt = sum(w["minutes"]) or 1
            row = {"label": datetime.strptime(w["week_start"], "%Y-%m-%d").strftime("%b %d"),
                   "total": sum(w["minutes"])}
            row.update({f"z{i+1}": round(m / tt * 100) for i, m in enumerate(w["minutes"])})
            weekly.append(row)
        return jsonify({
            "zones": zones, "weekly": weekly, "weeks": weeks,
            "total_hours": round(total / 60, 1), "easy_pct": dist["easy_pct"],
            "by_sport": dist["by_sport"], "max_hr": prof["max_hr"], "hr_source": prof["source"],
        })
    except Exception as e:
        return api_error(e)


@app.route("/api/race/plan", methods=["GET","POST","DELETE"])
def api_race_plan():
    """Race planner — store race and return training structure."""
    if not _get_token("access_token"): return jsonify({"error":"not authenticated"}), 401
    import json as _json
    race_path = os.path.join(DATA_DIR, "race.json")

    if request.method == "POST":
        data = request.get_json() or {}
        try:
            datetime.strptime(str(data.get("date")), "%Y-%m-%d")
        except ValueError:
            return jsonify({"error": "race date must be YYYY-MM-DD"}), 400
        import goals
        race = {"name": str(data.get("name") or "").strip() or "Race", "date": data["date"],
                "distance": str(data.get("distance") or "5K")}
        old = _goal_race() or {}
        # When this race was set, so the countdown can show how far along you are
        same_day = old.get("date") == race["date"]
        race["set_on"] = (same_day and old.get("set_on")) or str(datetime.now().date())
        race["goal_s"] = None
        if "goal_time" in data:
            try:
                race["goal_s"] = goals.parse_race_time(data["goal_time"])
            except ValueError as e:
                return jsonify({"error": str(e)}), 400
        elif old.get("distance") == race["distance"]:
            race["goal_s"] = old.get("goal_s")   # the Runs form doesn't ask, so don't lose it
        with _data_lock:
            _write_atomic(race_path, _json.dumps(race, indent=2))
        return jsonify({"ok": True})

    if request.method == "DELETE":
        with _data_lock:
            if os.path.exists(race_path):
                os.remove(race_path)
        return jsonify({"ok": True})

    try:
        race = _json.load(open(race_path)) if os.path.exists(race_path) else None
        race_date = datetime.strptime(race["date"], "%Y-%m-%d").date() if race else None
    except Exception:
        race = None

    if not race:
        return jsonify({"race": None})

    # Calendar days, so the day before is "1 day to go" and race day is 0
    days_out  = (race_date - datetime.now().date()).days
    weeks_out = max(days_out, 0) // 7

    # Build phase structure based on distance and time available
    distance = race.get("distance", "5K")
    dist_map = {"5K":3.1,"10K":6.2,"Half Marathon":13.1,"Marathon":26.2,"50K":31,"50M":50,"100K":62,"100M":100}
    dist_miles = dist_map.get(distance, 6.2)

    # Phase structure. Phases always add up to the weeks left: Taper first,
    # then Build up to its usual length, and Base only if there's time left.
    def fit(taper, build_max, focus):
        build = min(build_max, weeks_out - taper)
        base = weeks_out - taper - build
        out = [{"name": "Base", "weeks": base, "focus": focus[0]}] if base > 0 else []
        return out + [{"name": "Build", "weeks": build, "focus": focus[1]},
                      {"name": "Taper", "weeks": taper, "focus": focus[2]}]

    if days_out < 0:
        phases = []
    elif weeks_out <= 4:
        phases = [{"name":"Taper","weeks":weeks_out,"focus":"Easy runs, stay sharp, trust your training"}]
    elif dist_miles <= 6.2:
        phases = [
            {"name":"Build","weeks":weeks_out-2,"focus":"Speed work, tempo runs, increase mileage"},
            {"name":"Taper","weeks":2,"focus":"Cut volume 40%, keep intensity, race-pace work"},
        ]
    elif dist_miles <= 13.1:
        phases = fit(2, 4, ("Easy mileage, aerobic base building",
                            "Long runs, tempo, lactate threshold work",
                            "Cut volume 40%, keep intensity, race-day prep"))
    else:
        phases = fit(3, 6, ("Easy mileage, build to long run distance",
                            "Peak long runs, back-to-back long efforts, fueling practice",
                            "Cut volume 50%, maintain frequency, trust the process"))

    # Fuel adjustment for race week
    fuel_note = ""
    if days_out < 0:
        pass
    elif days_out <= 7:
        fuel_note = "Race week: carb load 3 days out. 487g+ carbs/day. Reduce fiber. Race morning: familiar breakfast 2-3 hrs before."
    elif days_out <= 14:
        fuel_note = "Two weeks out: practice race-day nutrition on your long run this weekend."

    return jsonify({
        "race":       race,
        "days_out":   days_out,
        "weeks_out":  weeks_out,
        "phases":     phases,
        "dist_miles": dist_miles,
        "fuel_note":  fuel_note,
        # Phases run forward from today (Base → Build → Taper), so you're in the first one with weeks left
        "current_phase": next((p for p in phases if p["weeks"] > 0), phases[-1]) if phases else None,
    })


@app.after_request
def _no_cache_pages(resp):
    """Pages are always re-fetched (so a restart shows up on the next load);
    versioned CSS/JS can be cached because their URLs change with each build."""
    if resp.mimetype == "text/html":
        resp.headers["Cache-Control"] = "no-cache, must-revalidate"
    return resp


@app.route("/api/version")
def api_version():
    """App version and build info."""
    import sys
    return jsonify({
        "name":       APP_NAME,
        "version":    APP_VERSION,
        "build":      _build_stamp(),
        "built_by":   APP_BUILT_BY,
        "year":       APP_YEAR,
        "stack":      APP_STACK,
        "python":     sys.version.split()[0],
        "flask":      __import__('flask').__version__,
    })

@app.route("/api/performance")
def api_performance():
    if not _get_token("access_token"): return jsonify({"error":"not authenticated"}), 401
    try:
        cache_key = "perf"
        cached = cache_get(cache_key)
        if cached:
            return jsonify(cached)
        runs = fetch_runs_only()
        if not runs: return jsonify({"error":"no runs found"}), 404
        now = datetime.now()
        for r in runs:
            r["_dt"] = datetime.strptime(r["start_date_local"][:10], "%Y-%m-%d")
        runs.sort(key=lambda r: r["_dt"])

        EST_MAX_HR = _apply_hr_profile()

        # ── ATL/CTL (Acute/Chronic Training Load) ──────────────────────────────
        # TRIMP per run
        def trimp(r):
            hr = r.get("average_heartrate")
            t  = r.get("moving_time", 0)
            if not hr or not t: return m_to_mi(r["distance"]) * 10  # fallback: ~10pts/mile
            ratio = hr / EST_MAX_HR
            return t / 60 * ratio * (0.64 * math.exp(1.92 * ratio))

        # Daily load: Garmin's per-activity training load covers every sport
        # (Burn, Zwift, strength); days before Garmin history fall back to
        # run TRIMP so the long-term curve still has a baseline.
        daily_load = defaultdict(float)
        garmin_days = set()
        try:
            from garmin.sync import connect
            gconn = connect(STRIDE_DB)
            for ds, load in gconn.execute(
                    "SELECT date, SUM(COALESCE(training_load,0)) FROM garmin_activities GROUP BY date"):
                d0 = datetime.strptime(ds, "%Y-%m-%d").date()
                daily_load[d0] += load
                garmin_days.add(d0)
            first_garmin = gconn.execute("SELECT MIN(date) FROM garmin_activities").fetchone()[0]
            gconn.close()
        except Exception:
            first_garmin = None
            log.warning("Garmin load unavailable for fitness curve", exc_info=True)
        first_garmin = datetime.strptime(first_garmin, "%Y-%m-%d").date() if first_garmin else None
        for r in runs:
            d0 = r["_dt"].date()
            if first_garmin is None or d0 < first_garmin:
                daily_load[d0] += trimp(r)
        load_source = "garmin" if first_garmin else "trimp"

        # Compute ATL (7d) and CTL (42d) for last 16 weeks
        ctl_days, atl_days = [], []
        today = now.date()
        start = today - timedelta(weeks=16)
        # Warm the averages up on earlier history (up to a year) so the chart
        # doesn't start from zero fitness 16 weeks ago
        first_load = min((d0 for d0, v in daily_load.items() if v), default=start)
        day = max(min(first_load, start), start - timedelta(days=365))
        ctl = atl = 0.0
        k_ctl, k_atl = 1/42, 1/7
        while day <= today:
            load = daily_load.get(day, 0)
            ctl  = ctl  + k_ctl * (load - ctl)
            atl  = atl  + k_atl * (load - atl)
            if day >= start:
                ctl_days.append(round(ctl, 1))
                atl_days.append(round(atl, 1))
            day += timedelta(days=1)
        date_labels = [(start + timedelta(days=i)).strftime("%b %d") for i in range((today-start).days+1)]
        # Thin to ~80 points
        step = max(1, len(date_labels)//80)
        fitness_curve = {
            "labels": date_labels[::step],
            "ctl":    ctl_days[::step],
            "atl":    atl_days[::step],
            "tsb":    [round(c-a,1) for c,a in zip(ctl_days[::step], atl_days[::step])],
        }
        current_ctl = round(ctl, 1)
        current_atl = round(atl, 1)
        current_tsb = round(ctl - atl, 1)

        # ── Aerobic efficiency trend (pace per HR beat) ──────────────────────
        # Group by 4-week blocks, last 12 months
        eff_blocks = defaultdict(list)
        for r in runs:
            if r.get("average_heartrate") and r.get("average_speed",0)>0:
                age_weeks = (now - r["_dt"]).days // 7
                block = age_weeks // 4
                if block < 13:  # last ~12 months
                    pace_sec = 1609.344 / r["average_speed"]
                    eff = r["average_speed"] * 60 / r["average_heartrate"]  # metres per heartbeat: up = fitter
                    eff_blocks[block].append((pace_sec, r["average_heartrate"], eff))
        eff_trend = []
        for block in sorted(eff_blocks.keys(), reverse=True):
            pts = eff_blocks[block]
            avg_pace = round(sum(p[0] for p in pts)/len(pts))
            avg_hr   = round(sum(p[1] for p in pts)/len(pts))
            # aerobic efficiency = speed / hr (higher = more efficient)
            avg_eff  = round(sum(p[2] for p in pts)/len(pts), 3)
            dt_approx = now - timedelta(weeks=block*4+2)
            eff_trend.append({
                "label": dt_approx.strftime("%b %d"),
                "pace":  avg_pace,
                "pace_fmt": mps_to_pace(1609.344/avg_pace) if avg_pace>0 else "—",
                "hr":    avg_hr,
                "eff":   avg_eff,
            })

        # ── Rolling 6-week pace trend ─────────────────────────────────────────
        weekly_pace = []
        for i in range(11, -1, -1):
            wk_end   = now - timedelta(weeks=i)
            wk_start = wk_end - timedelta(weeks=6)
            bucket   = [r for r in runs if wk_start <= r["_dt"] <= wk_end
                        and r.get("average_speed",0)>0 and r.get("distance",0)>3000]
            if bucket:
                avg = sum(1609.344/r["average_speed"] for r in bucket) / len(bucket)
                weekly_pace.append({"label": wk_end.strftime("%b %d"), "pace_sec": round(avg),
                                    "pace_fmt": mps_to_pace(1609.344/avg*60/1609.344) if avg>0 else "—"})
        # fix pace fmt
        for wp in weekly_pace:
            s = wp["pace_sec"]
            wp["pace_fmt"] = f"{int(s//60)}:{int(s%60):02d}"

        # ── PR progression over time ──────────────────────────────────────────
        pr_prog = {"5k":[], "10k":[], "hm":[]}
        best = {"5k": None, "10k": None, "hm": None}
        for r in runs:
            d, t = r["distance"], r.get("moving_time", 0)
            if d >= 5000 and t > 0:
                pace = t/d
                if best["5k"] is None or pace < best["5k"]:
                    best["5k"] = pace
                    pr_prog["5k"].append({"date": r["_dt"].strftime("%b %d '%y"),
                                          "pace_sec": round(1609.344*pace), "pace_fmt": mps_to_pace(1/pace)})
            if d >= 10000 and t > 0:
                pace = t/d
                if best["10k"] is None or pace < best["10k"]:
                    best["10k"] = pace
                    pr_prog["10k"].append({"date": r["_dt"].strftime("%b %d '%y"),
                                           "pace_sec": round(1609.344*pace), "pace_fmt": mps_to_pace(1/pace)})
            if d >= 21097 and t > 0:
                pace = t/d
                if best["hm"] is None or pace < best["hm"]:
                    best["hm"] = pace
                    pr_prog["hm"].append({"date": r["_dt"].strftime("%b %d '%y"),
                                          "pace_sec": round(1609.344*pace), "pace_fmt": mps_to_pace(1/pace)})

        # ── Activity heatmap (last 52 weeks) ─────────────────────────────────
        run_date_set = defaultdict(float)
        for r in runs:
            run_date_set[r["_dt"].date()] += m_to_mi(r["distance"])
        heatmap = []
        cal_start = today - timedelta(weeks=52)
        # align to Monday
        cal_start -= timedelta(days=cal_start.weekday())
        d = cal_start
        while d <= today:
            miles = run_date_set.get(d, 0)
            heatmap.append({
                "date": d.isoformat(),
                "miles": round(miles, 1),
                "level": 0 if miles==0 else 1 if miles<3 else 2 if miles<6 else 3 if miles<10 else 4,
            })
            d += timedelta(days=1)

        # ── Long run progression ──────────────────────────────────────────────
        long_runs = sorted(
            [r for r in runs if r["distance"] >= 12000],
            key=lambda r: r["_dt"]
        )[-20:]
        long_run_chart = {
            "labels": [r["_dt"].strftime("%b %d '%y") for r in long_runs],
            "miles":  [m_to_mi(r["distance"]) for r in long_runs],
            "pace":   [round(1609.344/r["average_speed"]) if r.get("average_speed",0)>0 else None for r in long_runs],
        }

        # ── Summary stats for cards ───────────────────────────────────────────
        last8w = [r for r in runs if r["_dt"] >= now - timedelta(weeks=8)]
        prev8w = [r for r in runs if now - timedelta(weeks=16) <= r["_dt"] < now - timedelta(weeks=8)]

        def avg_pace_sec(rs):
            rs2 = [r for r in rs if r.get("average_speed",0)>0 and r.get("distance",0)>3000]
            if not rs2: return None
            return round(sum(1609.344/r["average_speed"] for r in rs2)/len(rs2))

        def avg_miles_pw(rs):
            if not rs: return 0
            weeks = max(1, len(set((r["_dt"] - timedelta(days=r["_dt"].weekday())).date() for r in rs)))
            return round(sum(m_to_mi(r["distance"]) for r in rs)/weeks, 1)

        curr_pace = avg_pace_sec(last8w)
        prev_pace = avg_pace_sec(prev8w)
        pace_delta = None
        if curr_pace and prev_pace:
            pace_delta = prev_pace - curr_pace  # positive = got faster

        curr_mpw = avg_miles_pw(last8w)
        prev_mpw = avg_miles_pw(prev8w)

        result = {
            "fitness_curve":   fitness_curve,
            "current_ctl":     current_ctl,
            "current_atl":     current_atl,
            "current_tsb":     current_tsb,
            "load_source":     load_source,
            "eff_trend":       eff_trend,
            "weekly_pace":     weekly_pace,
            "pr_prog":         pr_prog,
            "heatmap":         heatmap,
            "long_run_chart":  long_run_chart,
            "summary": {
                "curr_pace":   curr_pace,
                "prev_pace":   prev_pace,
                "pace_delta":  pace_delta,
                "curr_mpw":    curr_mpw,
                "prev_mpw":    prev_mpw,
                "total_runs":  len(runs),
            }
        }
        cache_key = "perf"
        cache_set(cache_key, result)
        return jsonify(result)
    except Exception as e:
        return api_error(e)


@app.route("/api/ai/status")
@app.route("/api/ollama/models")          # old name, kept for cached pages
def api_ai_status():
    """Whether the AI features (brief, digest, insights) have an API key."""
    from garmin import claude
    available = bool(_read_env("ANTHROPIC_API_KEY"))
    return jsonify({"available": available, "models": sorted({claude.settings(f)[0] for f in claude.MODELS}) if available else []})


def _insights_context():
    """12 weeks of training across every source, as compact text for the model."""
    from garmin.sync import connect
    from garmin import training as gtrain
    from garmin.profile import fitness_age, hr_profile
    runs = fetch_runs_only()
    now = datetime.now()
    weeks = defaultdict(lambda: {"miles": 0.0, "runs": 0, "paces": [], "hrs": []})
    for r in runs:
        dt = datetime.strptime(r["start_date_local"][:10], "%Y-%m-%d")
        if dt < now - timedelta(weeks=12):
            continue
        wk = (dt - timedelta(days=dt.weekday())).strftime("%Y-%m-%d")
        weeks[wk]["miles"] += m_to_mi(r["distance"])
        weeks[wk]["runs"] += 1
        if r.get("average_speed", 0) > 0 and r.get("distance", 0) > 3000:
            weeks[wk]["paces"].append(1609.344 / r["average_speed"])
        if r.get("average_heartrate"):
            weeks[wk]["hrs"].append(r["average_heartrate"])
    run_lines = []
    for wk, w in sorted(weeks.items()):
        pace = sum(w["paces"]) / len(w["paces"]) if w["paces"] else None
        hr = round(sum(w["hrs"]) / len(w["hrs"])) if w["hrs"] else None
        run_lines.append(f"  {wk}: {w['runs']} runs, {w['miles']:.1f} mi, pace "
                         f"{f'{int(pace//60)}:{int(pace%60):02d}/mi' if pace else 'n/a'}, avg HR {hr or 'n/a'}")

    conn = connect(STRIDE_DB)
    vol = gtrain.weekly_volume(conn, 12)
    zones = gtrain.zone_distribution(conn, 4)
    load = gtrain.load_series(conn, 28)
    prof = hr_profile(conn)
    fa = fitness_age(conn)
    rec = conn.execute(
        "SELECT date, hrv_last_night, sleep_seconds, sleep_score, resting_hr, bb_max FROM recovery_daily "
        "WHERE date >= ? ORDER BY date", (str((now - timedelta(days=90)).date()),)).fetchall()
    conn.close()

    def avg(rows, i):
        v = [r[i] for r in rows if r[i] is not None]
        return round(sum(v) / len(v), 1) if v else None
    last30, prior = rec[-30:], rec[:-30]
    recovery = {name: {"last_30d": avg(last30, i), "prior_60d": avg(prior, i)}
                for i, name in [(1, "hrv_ms"), (2, "sleep_seconds"), (3, "sleep_score"), (4, "resting_hr"), (5, "body_battery_peak")]}
    minutes = "\n".join(f"  {w['week_start']}: " + ", ".join(f"{c} {w[c]}" for c in gtrain.CATEGORIES if w[c]) + f" (total {w['total']} min)"
                        for w in vol["weeks"])
    return f"""Running by week (Strava, last 12 weeks):
{chr(10).join(run_lines) or '  no runs'}

Training minutes by sport and week (Garmin; burn = Burn Boot Camp):
{minutes}

Heart-rate zones, last 4 weeks (minutes in Z1..Z5): {[z['minutes'] for z in zones['zones']]}; share easy (Z1-2): {zones['easy_pct']}%
By sport (Z1..Z5 minutes): {json.dumps(zones['by_sport'])}
Max HR used: {prof['max_hr']} ({prof['source']})
Training load: 7-day {load['acute']}, 4-week weekly average {load['chronic']}, ratio {load['ratio']} ({load['status']})
Recovery (Garmin), last 30 days vs prior 60: {json.dumps(recovery)}
Fitness age: {json.dumps(fa) if fa else 'n/a'}"""


@app.route("/api/insights")
def api_insights():
    """12-week AI review of training across Strava and Garmin."""
    if not _get_token("access_token"): return jsonify({"error":"not authenticated"}), 401
    try:
        from garmin import claude
        from garmin.brief import GROUND_RULES
        from garmin.plan import season_context
        api_key = _read_env("ANTHROPIC_API_KEY")
        if not api_key:
            return jsonify({"insights": "**No API key found.**\n\nAdd `ANTHROPIC_API_KEY=sk-ant-...` to `.env`, then restart Stride.", "weeks_analyzed": 0})
        cached = cache_get("insights")
        if cached and request.args.get("force") != "1":
            return jsonify(cached)
        athlete = _json_mod.loads(_get_token("athlete", "{}") or "{}")
        prompt = f"""You are an experienced endurance coach reviewing {athlete.get('firstname', 'the athlete')}'s last 12 weeks.
Season context: {season_context()}
{GROUND_RULES}
Race, goals and food logged: {_json_mod.dumps(_coach_context(datetime.now().date())) or 'none'}

{_insights_context()}

Write a review with these bold section headers (markdown **Header**):
**Where you are** - 2-3 sentences on fitness and consistency across all sports.
**What the data says** - 3-4 specific observations with numbers (volume, intensity balance, recovery trends, consistency).
**Next 4 weeks** - 2-3 concrete, specific actions.
**Doing well** - one thing worth keeping.
Be direct and specific; under 350 words."""
        try:
            text = claude.text(prompt, "insights", api_key)
        except claude.ClaudeError as e:
            return jsonify({"error": str(e)}), 503
        result = {"insights": text, "weeks_analyzed": 12, "model": "Claude"}
        cache_set("insights", result)
        return jsonify(result)
    except Exception as e:
        return api_error(e)

# ── Templates ─────────────────────────────────────────────────────────────────
LOGIN_PAGE = """<!DOCTYPE html>
<html lang="en"><head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta name="theme-color" content="#F2F2F7" media="(prefers-color-scheme: light)">
<meta name="theme-color" content="#000000" media="(prefers-color-scheme: dark)">
<title>Stride</title>
<link rel="icon" type="image/png" sizes="32x32" href="/static/icons/icon-32.png">
<link rel="icon" type="image/png" sizes="192x192" href="/static/icons/icon-192.png">
<link rel="apple-touch-icon" href="/static/icons/apple-touch-icon.png">
<link rel="manifest" href="/static/manifest.webmanifest">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-title" content="Stride">
<meta name="apple-mobile-web-app-status-bar-style" content="default">
<link rel="stylesheet" href="/static/css/stride-glass.css">
<script src="/static/js/stride-glass.js"></script>
<style>
body.sg{min-height:100vh;min-height:100dvh;display:flex;align-items:center;justify-content:center;padding:24px;box-sizing:border-box}
.login{width:min(400px,100%);padding:40px 32px 32px;border-radius:32px;gap:0;text-align:center;align-items:center}
.login__mark{width:56px;height:56px;border-radius:18px;background:var(--accent-tint);color:var(--accent);display:flex;align-items:center;justify-content:center;margin-bottom:20px}
.login__title{font-size:2.5rem;font-weight:700;letter-spacing:-.03em;line-height:1;margin:0 0 10px}
.login__lede{font-size:1rem;color:var(--sub);line-height:1.5;margin:0 0 6px}
.login__sources{font-size:.875rem;color:var(--sub);margin:0 0 32px}
.login__strava{width:100%;box-sizing:border-box;min-height:52px;border-radius:16px;background:#FC4C02;color:#fff;gap:10px}
.login__strava:hover{background:#E34402}
.login__note{font-size:.8125rem;color:var(--sub);line-height:1.6;margin:20px 0 0}
</style>
</head><body class="sg">
<main class="sg-card login">
  <div class="login__mark" aria-hidden="true">
    <svg width="30" height="26" viewBox="3 7 21 18" fill="none">
      <path d="M11 12h10M11 12v5h10v5H11M21 22h-10" stroke="currentColor" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round"/>
      <line x1="6" y1="10" x2="9" y2="10" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" opacity=".6"/>
      <line x1="5" y1="13.5" x2="8" y2="13.5" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" opacity=".4"/>
    </svg>
  </div>
  <h1 class="login__title">Stride</h1>
  <p class="login__lede">Your running, fueling and training in one place.</p>
  <p class="login__sources">Strava, Runna and Peloton</p>
  <a href="/login" class="sg-btn login__strava">
    <svg width="16" height="16" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><path d="M15.387 17.944l-2.089-4.116h-3.065L15.387 24l5.15-10.172h-3.066m-7.008-5.599l2.836 5.598h4.172L10.463 0l-7 13.828h4.169"/></svg>
    Connect with Strava
  </a>
  <p class="login__note">Runs on your own server with read-only Strava access.</p>
</main>
</body></html>"""



DASHBOARD_PAGE = """<!DOCTYPE html>
<html lang="en"><head>
<meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta name="theme-color" content="#F2F2F7" media="(prefers-color-scheme: light)">
<meta name="theme-color" content="#000000" media="(prefers-color-scheme: dark)">
<title>Stride — Dashboard</title>
<link rel="icon" type="image/png" sizes="32x32" href="/static/icons/icon-32.png">
<link rel="icon" type="image/png" sizes="192x192" href="/static/icons/icon-192.png">
<link rel="apple-touch-icon" href="/static/icons/apple-touch-icon.png">
<link rel="manifest" href="/static/manifest.webmanifest">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-title" content="Stride">
<meta name="apple-mobile-web-app-status-bar-style" content="default">
<link rel="stylesheet" href="/static/vendor/leaflet-1.9.4/leaflet.css">
<script src="/static/vendor/chart-4.4.0.umd.min.js"></script>
<script src="/static/vendor/leaflet-1.9.4/leaflet.js"></script>
<style>
*{box-sizing:border-box;margin:0;padding:0}
:root{
  --bg:#111217;--bg2:#0d0e12;--surface:#181a20;--surface2:#1e2028;
  --border:#252830;--border2:#2e3140;
  --orange:#f5a623;--orange2:#fc4c02;
  --green:#73bf69;--blue:#5794f2;--purple:#b877d9;--red:#f2495c;--yellow:#fade2a;
  --text:#d4d8e2;--muted:#5a5f72;--muted2:#8b90a0;
  --mono:'JetBrains Mono',monospace;--sans:'Syne',sans-serif;
  --drawer-w:680px;
  --radius:6px;--radius-sm:4px;
  --shadow-sm:0 2px 8px rgba(0,0,0,.18);
  --shadow-md:0 8px 24px rgba(0,0,0,.3);
  --ease:cubic-bezier(.4,0,.2,1);
}
html{font-size:13px}
body{background:var(--bg);color:var(--text);font-family:var(--mono);line-height:1.5;min-height:100vh;overflow-x:hidden}
body::before{content:'';position:fixed;top:-10%;left:50%;transform:translateX(-50%);width:900px;height:500px;border-radius:50%;background:radial-gradient(circle,rgba(245,166,35,.05) 0%,transparent 70%);pointer-events:none;z-index:0}

/* topbar */
.topbar{display:flex;align-items:center;justify-content:space-between;background:var(--bg2);border-bottom:1px solid var(--border);padding:0 14px;height:38px;position:sticky;top:0;z-index:200;box-shadow:0 1px 0 rgba(0,0,0,.3)}
.logo{font-family:var(--sans);font-size:.95rem;font-weight:700;letter-spacing:.12em;color:var(--orange)}
.bread{display:flex;align-items:center;gap:8px;font-size:.7rem;color:var(--muted);margin-left:12px}
.bread span{color:var(--muted2)}
.topbar-l{display:flex;align-items:center}
.topbar-r{display:flex;align-items:center;gap:10px}
.athl{font-size:.72rem;color:var(--muted2)}
.logout{font-size:.68rem;color:var(--muted);text-decoration:none;border:1px solid var(--border2);padding:3px 10px;border-radius:var(--radius-sm);transition:color .15s var(--ease),border-color .15s var(--ease)}
.logout:hover{color:var(--orange);border-color:var(--orange)}

/* tabs */
.tabs{display:flex;align-items:center;background:var(--bg2);border-bottom:1px solid var(--border);padding:0 14px;height:34px;gap:2px;position:sticky;top:38px;z-index:190}
.tab{font-size:.7rem;letter-spacing:.06em;text-transform:uppercase;color:var(--muted);padding:0 14px;height:34px;display:flex;align-items:center;cursor:pointer;border-bottom:2px solid transparent;border-radius:var(--radius-sm) var(--radius-sm) 0 0;transition:color .15s var(--ease),border-color .15s var(--ease),background .15s var(--ease);white-space:nowrap}
.tab:hover{color:var(--text);background:rgba(255,255,255,.03)}
.tab.active{color:var(--orange);border-bottom-color:var(--orange);background:rgba(245,166,35,.06)}

/* page */
.tab-page{display:none;padding:10px 12px 60px}
.tab-page.active{display:block;animation:fadein .25s var(--ease) both}
@keyframes fadein{from{opacity:0;transform:translateY(4px)}to{opacity:1;transform:none}}
.tab-page.drawer-open{margin-right:var(--drawer-w)}
.row{display:grid;gap:8px;margin-bottom:8px}
.c5{grid-template-columns:repeat(5,1fr)}
.c4{grid-template-columns:repeat(4,1fr)}
.c3{grid-template-columns:1fr 1fr 1fr}
.c2{grid-template-columns:1fr 1fr}
.c31{grid-template-columns:3fr 1fr}
.cs2{grid-column:span 2}
.cs3{grid-column:span 3}

/* panels */
.panel{background:var(--surface);border:1px solid var(--border);border-radius:var(--radius);overflow:hidden;box-shadow:var(--shadow-sm);transition:border-color .2s var(--ease),transform .2s var(--ease),box-shadow .2s var(--ease)}
.ph{display:flex;align-items:center;justify-content:space-between;padding:6px 12px;border-bottom:1px solid var(--border);background:var(--bg2)}
.pt{font-size:.68rem;font-weight:600;letter-spacing:.08em;text-transform:uppercase;color:var(--muted2)}
.ptag{font-size:.62rem;color:var(--muted)}
.pb{padding:10px 12px}

/* stat tiles */
.tile{padding:13px 15px}
.tlabel{font-size:.62rem;letter-spacing:.08em;text-transform:uppercase;color:var(--muted);margin-bottom:4px}
.tval{font-family:var(--sans);font-size:1.85rem;font-weight:700;line-height:1;margin-bottom:3px;letter-spacing:-.01em}
.tval.sm{font-size:1.2rem}
.tval.or{color:var(--orange)}.tval.gr{color:var(--green)}.tval.bl{color:var(--blue)}.tval.rd{color:var(--red)}.tval.pu{color:var(--purple)}
.tsub{font-size:.65rem;color:var(--muted)}
.tdelta{font-size:.68rem;margin-top:4px;display:inline-flex;align-items:center;gap:3px}
.tdelta.up{color:var(--green)}.tdelta.dn{color:var(--red)}.tdelta.neu{color:var(--muted)}
.tdelta.up::before{content:'▲';font-size:.6em}
.tdelta.dn::before{content:'▼';font-size:.6em}

/* charts */
.cw{position:relative;width:100%}.h90{height:90px}.h110{height:110px}.h150{height:150px}.h180{height:180px}.h200{height:200px}.h220{height:220px}

/* tables */
.dt{width:100%;border-collapse:collapse;font-size:.73rem}
.dt th{font-size:.62rem;letter-spacing:.08em;text-transform:uppercase;color:var(--muted);padding:7px 12px;text-align:left;border-bottom:1px solid var(--border);background:var(--bg2);font-weight:500}
.dt td{padding:7px 12px;border-bottom:1px solid var(--border);transition:background .12s var(--ease)}
.dt tr:last-child td{border-bottom:none}
.dt tr:nth-child(even) td{background:rgba(255,255,255,.012)}
.dt tr.clickable{cursor:pointer}
.dt tr.clickable:hover td{background:var(--surface2);color:var(--orange)}
.tn{color:var(--muted2);font-variant-numeric:tabular-nums}
.bk{display:inline-block;padding:1px 5px;border-radius:2px;font-size:.62rem;font-weight:600}
.bkg{background:rgba(115,191,105,.15);color:var(--green)}
.bkb{background:rgba(87,148,242,.15);color:var(--blue)}
.bko{background:rgba(245,166,35,.15);color:var(--orange)}
.bkr{background:rgba(242,73,92,.15);color:var(--red)}
.bkp{background:rgba(184,119,217,.15);color:var(--purple)}
.run-link{color:var(--text);cursor:pointer}
.run-link:hover{color:var(--orange)}

/* PRs */
.pr-grid{display:grid;grid-template-columns:repeat(4,1fr)}
.pr-item{padding:12px 14px;border-right:1px solid var(--border);cursor:pointer;transition:background .15s var(--ease),transform .15s var(--ease)}
.pr-item:last-child{border-right:none}
.pr-item:hover{background:var(--surface2);transform:translateY(-1px)}
.pr-type{font-size:.6rem;text-transform:uppercase;letter-spacing:.1em;color:var(--muted);margin-bottom:4px}
.pr-val{font-family:var(--sans);font-size:1.25rem;font-weight:700;color:var(--orange);line-height:1}
.pr-det{font-size:.63rem;color:var(--muted);margin-top:3px}

/* heatmap */
.heatmap-wrap{padding:8px 10px;overflow-x:auto}
.heatmap-grid{display:grid;grid-template-rows:repeat(7,10px);grid-auto-flow:column;gap:2px;width:max-content}
.hm-cell{width:10px;height:10px;border-radius:2px;cursor:default;transition:transform .1s var(--ease)}
.hm-cell:hover{transform:scale(1.3)}
.hm-0{background:#1a1c22}
.hm-1{background:rgba(115,191,105,.3)}
.hm-2{background:rgba(115,191,105,.55)}
.hm-3{background:rgba(115,191,105,.8)}
.hm-4{background:#73bf69}
.hm-month-labels{display:flex;padding:0 10px 4px;gap:0;font-size:.6rem;color:var(--muted);overflow:hidden}

/* insights */
.insights-box{padding:14px 16px;font-size:.78rem;line-height:1.9;color:var(--text)}
.insights-box strong{color:var(--orange);font-weight:600}
.insights-loading{display:flex;align-items:center;gap:10px;padding:20px;color:var(--muted);font-size:.75rem}
.insight-btn{background:var(--surface2);border:1px solid var(--border2);color:var(--muted2);font-family:var(--mono);font-size:.7rem;padding:5px 14px;cursor:pointer;border-radius:var(--radius-sm);transition:all .15s var(--ease)}
.insight-btn:hover{color:var(--orange);border-color:var(--orange)}
.insight-btn:disabled{opacity:.4;cursor:default}

/* fitness status badge */
.status-badge{display:inline-flex;align-items:center;gap:6px;padding:4px 12px;border-radius:var(--radius-sm);font-size:.68rem;font-weight:600;margin-bottom:8px}

/* drawer */
.drawer{position:fixed;top:0;right:0;bottom:0;width:var(--drawer-w);background:var(--surface);border-left:1px solid var(--border2);z-index:300;overflow-y:auto;transform:translateX(100%);transition:transform .3s ease}
.drawer.open{transform:translateX(0)}
.drawer-topbar{display:flex;align-items:center;justify-content:space-between;padding:0 14px;height:38px;background:var(--bg2);border-bottom:1px solid var(--border);position:sticky;top:0;z-index:10}
.drawer-title{font-family:var(--sans);font-size:.85rem;font-weight:700;color:var(--text);white-space:nowrap;overflow:hidden;text-overflow:ellipsis;max-width:460px}
.drawer-close{background:none;border:1px solid var(--border2);color:var(--muted);font-family:var(--mono);font-size:.7rem;padding:3px 10px;cursor:pointer;border-radius:2px}
.drawer-close:hover{color:var(--orange);border-color:var(--orange)}
.drawer-body{padding:12px}
#runMap{height:260px;width:100%;background:var(--bg2);border-radius:2px;margin-bottom:10px}
.leaflet-container{background:#1a1c22}
.meta-grid{display:grid;grid-template-columns:repeat(4,1fr);gap:6px;margin-bottom:10px}
.meta-cell{background:var(--bg2);border:1px solid var(--border);border-radius:2px;padding:8px 10px}
.meta-label{font-size:.6rem;text-transform:uppercase;letter-spacing:.08em;color:var(--muted);margin-bottom:2px}
.meta-val{font-family:var(--sans);font-size:1.1rem;font-weight:700;color:var(--text)}
.meta-val.or{color:var(--orange)}.meta-val.gr{color:var(--green)}.meta-val.bl{color:var(--blue)}.meta-val.rd{color:var(--red)}
.training-block{display:grid;grid-template-columns:repeat(3,1fr);gap:6px;margin-bottom:10px}
.t-cell{background:var(--bg2);border:1px solid var(--border);padding:8px 10px;border-radius:2px}
.t-label{font-size:.6rem;text-transform:uppercase;letter-spacing:.08em;color:var(--muted);margin-bottom:3px}
.t-val{font-family:var(--sans);font-size:1.4rem;font-weight:700;color:var(--orange)}
.t-sub{font-size:.62rem;color:var(--muted);margin-top:2px}
.zone-bar{display:flex;gap:2px;height:8px;border-radius:2px;overflow:hidden;margin-top:6px}
.zs{height:100%}
.stream-charts{display:grid;grid-template-columns:1fr 1fr;gap:8px;margin-bottom:10px}
.sc-panel{background:var(--bg2);border:1px solid var(--border);border-radius:2px;padding:8px}
.sc-title{font-size:.62rem;text-transform:uppercase;letter-spacing:.08em;color:var(--muted);margin-bottom:6px}
.sc-wrap{position:relative;height:100px}
.splits-panel{background:var(--bg2);border:1px solid var(--border);border-radius:2px;margin-bottom:10px;overflow:hidden}
.strava-link{display:inline-flex;align-items:center;gap:6px;background:#fc4c02;color:#fff;font-family:var(--sans);font-size:.75rem;font-weight:700;padding:6px 14px;border-radius:2px;text-decoration:none;margin-top:4px}
.strava-link:hover{opacity:.85}

/* loading */
.loading{display:flex;flex-direction:column;align-items:center;justify-content:center;min-height:80vh;gap:12px}
.perf-loading{display:flex;flex-direction:column;align-items:center;justify-content:center;min-height:60vh;gap:12px}
.spin{width:28px;height:28px;border:2px solid var(--border2);border-top-color:var(--orange);border-radius:50%;animation:sp .7s linear infinite}
@keyframes sp{to{transform:rotate(360deg)}}
.lmsg{font-size:.72rem;color:var(--muted)}
.drawer-loading{display:flex;flex-direction:column;align-items:center;justify-content:center;height:300px;gap:12px}
/* ── Info tab ── */
.info-grid{display:grid;grid-template-columns:repeat(3,1fr);gap:10px;margin-bottom:10px}
.info-card{background:var(--surface);border:1px solid var(--border);border-radius:2px;padding:14px 16px}
.info-card-title{font-family:var(--sans);font-size:.85rem;font-weight:700;color:var(--orange);margin-bottom:6px}
.info-card-sub{font-size:.62rem;text-transform:uppercase;letter-spacing:.08em;color:var(--muted);margin-bottom:8px}
.info-card p{font-size:.75rem;color:var(--muted2);line-height:1.8;margin-bottom:6px}
.info-card p:last-child{margin-bottom:0}
.info-tag{display:inline-block;padding:1px 7px;border-radius:2px;font-size:.62rem;font-weight:600;margin-right:4px;margin-bottom:4px}
.info-formula{background:var(--bg2);border:1px solid var(--border);border-radius:2px;padding:6px 10px;font-size:.68rem;color:var(--green);margin:6px 0;font-family:var(--mono)}
.info-section-head{font-family:var(--sans);font-size:1rem;font-weight:700;color:var(--text);margin:18px 0 10px;padding-bottom:6px;border-bottom:1px solid var(--border)}
.info-section-head:first-child{margin-top:0}

/* ── Bottom nav (mobile only) ── */
.bottom-nav{display:none}

/* ── Mobile responsive ── */
@media(max-width:768px){
  :root{--drawer-w:100vw;--bottom-nav-h:58px}
  html{font-size:12px}

  .bread{display:none}
  .topbar-r .athl{display:none}
  .logout{font-size:.68rem;padding:6px 10px;min-height:32px;display:inline-flex;align-items:center}

  /* top tab strip is replaced by the bottom nav on mobile */
  .tabs{display:none}
  .bottom-nav{
    display:flex;position:fixed;left:0;right:0;bottom:0;z-index:250;
    height:var(--bottom-nav-h);
    padding-bottom:env(safe-area-inset-bottom,0);
    background:var(--bg2);border-top:1px solid var(--border);
    box-shadow:0 -4px 16px rgba(0,0,0,.25);
  }
  .bottom-nav .tab{
    flex:1;min-width:0;height:100%;padding:0;
    display:flex;flex-direction:column;align-items:center;justify-content:center;gap:3px;
    font-size:.56rem;letter-spacing:.02em;text-transform:none;
    color:var(--muted);border-bottom:none;
  }
  .bottom-nav .tab svg{width:18px;height:18px;stroke:currentColor;fill:none;stroke-width:1.8}
  .bottom-nav .tab span{white-space:nowrap;overflow:hidden;text-overflow:ellipsis;max-width:56px}
  .bottom-nav .tab.active{color:var(--orange)}

  .tab-page{padding:8px 8px calc(var(--bottom-nav-h) + 16px)}

  .row.c5,.row.c4{
    display:flex;overflow-x:auto;gap:8px;scroll-snap-type:x proximity;
    -webkit-overflow-scrolling:touch;padding-bottom:2px;
  }
  .row.c5>.panel,.row.c4>.panel{flex:0 0 42vw;scroll-snap-align:start}
  .row.c3,.row.c2,.row.c31{grid-template-columns:1fr}
  .cs2,.cs3{grid-column:span 1}

  .info-grid{grid-template-columns:1fr}

  .pr-grid{grid-template-columns:1fr 1fr}
  .pr-item{padding:12px}
  .pr-item:nth-child(2n){border-right:none}
  .pr-item:nth-child(n+3){border-top:1px solid var(--border)}

  .meta-grid{grid-template-columns:1fr 1fr}
  .training-block{grid-template-columns:1fr}
  .stream-charts{grid-template-columns:1fr}

  .dt{display:block;overflow-x:auto;-webkit-overflow-scrolling:touch;white-space:nowrap}
  .dt th,.dt td{padding:8px 10px;font-size:.7rem}

  .panel{border-radius:2px}
  .tile{padding:12px 13px}
  .tval{font-size:1.5rem}

  .h110,.h150,.h180,.h200,.h220{height:150px}

  .heatmap-wrap{padding:6px 4px}
  .hm-cell{width:9px;height:9px}
  .heatmap-grid{gap:1px}

  .drawer{top:0}
  .drawer-topbar{height:48px}
  .drawer-close{padding:8px 14px;min-height:38px}
  #runMap{height:200px}

  /* touch targets */
  .insight-btn{padding:8px 16px;min-height:36px}
  .meals-day-tab{padding:8px 14px;min-height:36px}
  .fuel-cell{min-width:68px;padding:9px 6px}
  .meals-select{padding:8px 10px;min-height:36px}
  button,.btn,a.strava-link{min-height:36px}
}

@media(max-width:480px){
  .row.c5>.panel,.row.c4>.panel{flex-basis:62vw}
  .topbar{padding:0 10px}
  .logo{font-size:.85rem}
}

#dash-tab{display:none}

.fuel-strip{display:flex;flex-wrap:nowrap;gap:4px;min-width:max-content}
.fuel-cell{min-width:62px;background:var(--bg2);border:1px solid var(--border);border-radius:2px;padding:7px 5px;text-align:center;cursor:pointer;transition:border-color .15s,background .15s;flex-shrink:0}
.fuel-cell:hover{border-color:var(--border2);background:var(--surface2)}
.fuel-cell-active{border-color:var(--orange) !important;background:var(--surface2) !important}
.fuel-cell-today{border-color:var(--border2)}
.fuel-cell-future{opacity:.85}
.fuel-cell-dow{font-size:.6rem;text-transform:uppercase;letter-spacing:.06em;color:var(--muted);margin-bottom:2px}
.fuel-cell-date{font-size:.62rem;color:var(--muted2);margin-bottom:5px}
.fuel-cell-dot{width:8px;height:8px;border-radius:50%;margin:0 auto 3px}
.fuel-cell-type{font-size:.58rem;text-transform:uppercase;letter-spacing:.04em;margin-bottom:3px}
.fuel-cell-cal{font-size:.65rem;color:var(--muted)}
.fuel-cell-pelo{font-size:.55rem;color:var(--purple);letter-spacing:.03em;margin-bottom:1px}
.fuel-detail-header{display:flex;justify-content:space-between;align-items:flex-start;margin-bottom:8px;padding-bottom:8px;border-bottom:1px solid var(--border)}
.fuel-macro-row{display:grid;grid-template-columns:repeat(4,1fr);gap:6px;margin-top:8px}
.fuel-macro-cell{background:var(--bg2);border:1px solid var(--border);border-radius:2px;padding:7px 8px}
.fuel-macro-label{font-size:.6rem;text-transform:uppercase;letter-spacing:.08em;color:var(--muted);margin-bottom:2px}
.fuel-macro-val{font-family:var(--sans);font-size:1.1rem;font-weight:700;line-height:1}
.fuel-macro-sub{font-size:.6rem;color:var(--muted);margin-top:2px}
.fuel-timing-grid{display:grid;grid-template-columns:1fr;gap:6px;margin-bottom:8px}
.fuel-timing-cell{background:var(--bg2);border:1px solid var(--border);border-radius:2px;padding:8px 10px}
.fuel-timing-label{font-size:.6rem;text-transform:uppercase;letter-spacing:.1em;color:var(--orange);font-weight:600;margin-bottom:3px}
.fuel-timing-text{font-size:.72rem;color:var(--muted2);line-height:1.7}

.train-week{display:grid;grid-template-columns:repeat(7,1fr);gap:6px;margin-bottom:16px}
@media(max-width:900px){.train-week{grid-template-columns:repeat(4,1fr)}}
@media(max-width:500px){.train-week{grid-template-columns:repeat(2,1fr)}}
.train-day{background:var(--surface);border:1px solid var(--border);border-radius:3px;overflow:hidden;transition:border-color .15s}
.train-day:hover{border-color:var(--border2)}
.train-day.today{border-color:var(--border2)}
.train-day-header{padding:7px 9px 5px;border-bottom:1px solid var(--border);background:var(--surface2)}
.train-day-dow{font-family:var(--mono);font-size:.58rem;text-transform:uppercase;letter-spacing:.08em;color:var(--muted)}
.train-day-date{font-size:.7rem;color:var(--muted2)}
.train-day-body{padding:7px 9px 8px}
.train-run-badge{display:inline-block;font-family:var(--mono);font-size:.58rem;text-transform:uppercase;letter-spacing:.06em;padding:2px 6px;border-radius:2px;margin-bottom:5px}
.train-run-name{font-size:.72rem;font-weight:600;color:var(--text);margin-bottom:2px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.train-run-meta{font-family:var(--mono);font-size:.62rem;color:var(--muted);margin-bottom:6px}
.train-pelo-divider{border:none;border-top:1px dashed var(--border);margin:6px 0}
.train-pelo-label{font-family:var(--mono);font-size:.55rem;text-transform:uppercase;letter-spacing:.1em;color:var(--purple);margin-bottom:3px}
.train-pelo-title{font-size:.7rem;color:var(--text);margin-bottom:1px;line-height:1.4}
.train-pelo-meta{font-family:var(--mono);font-size:.6rem;color:var(--muted);margin-bottom:4px}
.train-pelo-reason{font-size:.62rem;color:var(--muted2);line-height:1.5;font-style:italic;margin-bottom:5px}
.train-pelo-link{display:inline-block;font-family:var(--mono);font-size:.6rem;color:var(--purple);text-decoration:none;border:1px solid rgba(168,85,247,.3);padding:2px 7px;border-radius:2px;background:rgba(168,85,247,.07)}
.train-pelo-link:hover{background:rgba(168,85,247,.15);border-color:rgba(168,85,247,.5)}
.train-core-addon{margin-top:5px;padding:5px 7px;background:rgba(87,148,242,.07);border:1px solid rgba(87,148,242,.2);border-radius:2px}
.train-core-label{font-family:var(--mono);font-size:.55rem;text-transform:uppercase;letter-spacing:.1em;color:var(--blue);margin-bottom:2px}
.train-core-title{font-size:.65rem;color:var(--muted2)}
.train-rest-label{font-size:.68rem;color:var(--muted);text-align:center;padding:10px 0}
.train-run-sub{font-size:.6rem;color:var(--muted);margin:-3px 0 4px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.fuel-cell-entry{font-size:.56rem;line-height:1.35;white-space:nowrap}
.sched-list{display:flex;flex-direction:column;gap:6px;margin-bottom:12px}
.sched-entry{border-left:3px solid var(--muted);background:var(--bg2);border-radius:6px;padding:6px 10px}
.sched-entry-top{display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap}
.sched-chip{font-size:.6rem;font-weight:600;padding:1px 8px;border-radius:999px}
.sched-entry-meta{font-size:.62rem;color:var(--muted)}
.sched-entry-title{font-size:.72rem;font-weight:600;color:var(--text);margin-top:3px;overflow-wrap:anywhere}
.sched-entry-plan{font-size:.6rem;color:var(--muted);margin-top:1px;overflow-wrap:anywhere}
.train-cache-bar{display:flex;align-items:center;gap:10px;padding:8px 12px;background:var(--surface);border:1px solid var(--border);border-radius:3px;margin-bottom:12px;font-size:.68rem;color:var(--muted)}

@media(max-width:600px){
  .fuel-macro-row{grid-template-columns:repeat(2,1fr)}
  .fuel-timing-grid{grid-template-columns:1fr}
  .fuel-detail-header{flex-direction:column;gap:6px}
  .fuel-detail-header > div:last-child{text-align:left}
}
@media(max-width:600px){
  .train-cache-bar{flex-wrap:wrap;gap:6px}
  .train-day{min-width:130px}
  .train-run-name,.train-run-sub{white-space:normal;overflow-wrap:anywhere}
  .sched-entry{padding:6px 8px}
}
.meals-controls{display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin-bottom:12px}
.meals-select{background:var(--surface2);border:1px solid var(--border2);color:var(--text);font-family:var(--mono);font-size:.68rem;padding:4px 8px;border-radius:2px;cursor:pointer}
.meals-select:focus{outline:none;border-color:var(--orange)}
.meals-day-tabs{display:flex;gap:4px;overflow-x:auto;margin-bottom:12px;padding-bottom:2px;-webkit-overflow-scrolling:touch}
.meals-day-tab{font-family:var(--mono);font-size:.62rem;text-transform:uppercase;letter-spacing:.06em;padding:5px 12px;border-radius:2px;border:1px solid var(--border);background:var(--surface);color:var(--muted);cursor:pointer;white-space:nowrap;flex-shrink:0;transition:all .15s}
.meals-day-tab:hover{border-color:var(--border2);color:var(--muted2)}
.meals-day-tab.active{background:var(--orange);border-color:var(--orange);color:#fff}
.meals-day-tab .dot{width:6px;height:6px;border-radius:50%;display:inline-block;margin-right:4px;vertical-align:middle}
.meal-grid{display:grid;grid-template-columns:1fr 1fr;gap:10px}
@media(max-width:680px){.meal-grid{grid-template-columns:1fr}}
.meal-card-s{background:var(--surface);border:1px solid var(--border);border-radius:3px;overflow:hidden;transition:border-color .15s;cursor:pointer}
.meal-card-s:hover{border-color:var(--border2)}
.meal-card-s.expanded{border-color:var(--orange)}
.meal-card-header{display:flex;justify-content:space-between;align-items:center;padding:7px 11px;background:var(--surface2);border-bottom:1px solid var(--border)}
.meal-card-label{font-family:var(--mono);font-size:.58rem;text-transform:uppercase;letter-spacing:.1em;color:var(--muted)}
.meal-card-macros{display:flex;gap:6px;font-family:var(--mono);font-size:.6rem}
.meal-card-body{padding:10px 12px}
.meal-card-name{font-family:var(--sans);font-size:.92rem;font-weight:700;margin-bottom:3px;color:var(--text)}
.meal-card-desc{font-size:.7rem;color:var(--muted2);line-height:1.7;margin-bottom:6px}
.meal-card-tags{display:flex;gap:4px;flex-wrap:wrap;margin-bottom:8px}
.meal-tag{font-family:var(--mono);font-size:.56rem;padding:2px 5px;border-radius:2px;border:1px solid var(--border2);color:var(--muted)}
.meal-expand{background:var(--bg2);border:1px solid var(--border);border-radius:2px;padding:8px 10px;margin-top:6px}
.meal-expand-title{font-family:var(--mono);font-size:.58rem;text-transform:uppercase;letter-spacing:.08em;color:var(--orange);margin-bottom:5px}
.meal-expand ul{padding-left:14px;font-size:.68rem;color:var(--muted2);line-height:1.9}
.meal-expand ol{padding-left:14px;font-size:.68rem;color:var(--muted2);line-height:1.9}
.meals-day-summary{display:flex;gap:8px;flex-wrap:wrap;margin-bottom:10px;padding:8px 12px;background:var(--surface);border:1px solid var(--border);border-radius:3px;font-family:var(--mono);font-size:.65rem}
.mds-item{display:flex;flex-direction:column;align-items:center}
.mds-val{font-size:.9rem;font-weight:600;font-family:var(--sans)}
.mds-label{font-size:.55rem;text-transform:uppercase;letter-spacing:.06em;color:var(--muted);margin-top:1px}

.analytics-grid{display:grid;grid-template-columns:1fr 1fr;gap:10px;margin-bottom:12px}
@media(max-width:700px){.analytics-grid{grid-template-columns:1fr}}
.zone-donut-wrap{display:flex;align-items:center;gap:16px;flex-wrap:wrap}
.zone-legend{display:flex;flex-direction:column;gap:5px;flex:1;min-width:140px}
.zone-legend-item{display:flex;align-items:center;gap:6px;font-size:.7rem}
.zone-bar-full{height:10px;border-radius:2px;background:var(--border);overflow:hidden;margin-bottom:2px}
.zone-bar-fill{height:100%;border-radius:2px;transition:width .4s}
.shoe-card{background:var(--surface);border:1px solid var(--border);border-radius:3px;padding:10px 12px;margin-bottom:8px}
.shoe-card.warning{border-color:var(--yellow)}
.shoe-card.replace{border-color:var(--red)}
.shoe-progress{height:6px;border-radius:3px;background:var(--border);overflow:hidden;margin:6px 0}
.shoe-progress-fill{height:100%;border-radius:3px;transition:width .4s}
.race-phase{background:var(--surface);border:1px solid var(--border);border-radius:3px;padding:10px 12px;margin-bottom:6px}
.race-phase.current{border-color:var(--orange)}
.race-phase-name{font-family:var(--sans);font-size:.85rem;font-weight:700;margin-bottom:2px}
.race-phase-focus{font-size:.7rem;color:var(--muted2);line-height:1.6}
.weight-chart-wrap{padding:10px 12px}
.summary-stat{background:var(--surface2);border:1px solid var(--border);border-radius:2px;padding:8px 12px;text-align:center}
.summary-stat-val{font-family:var(--sans);font-size:1.4rem;font-weight:700}
.summary-stat-label{font-family:var(--mono);font-size:.58rem;text-transform:uppercase;letter-spacing:.06em;color:var(--muted);margin-top:2px}
.summary-grid{display:grid;grid-template-columns:repeat(4,1fr);gap:8px;margin-bottom:12px}
@media(max-width:600px){.summary-grid{grid-template-columns:repeat(2,1fr)}}
</style>
<link rel="stylesheet" href="/static/css/stride-glass.css">
<link rel="stylesheet" href="/static/css/stride-legacy.css">
<link rel="stylesheet" href="/static/css/stride-ready.css">
<link rel="stylesheet" href="/static/css/stride-train.css">
<link rel="stylesheet" href="/static/css/stride-polish.css">
<script src="/static/js/stride-glass.js"></script>
</head><body class="sg">

<!-- ══════════ Stride Glass shell (old .topbar/.tabs/.bottom-nav stay below, hidden, for dashboard.js) ══════════ -->
<header class="sg-bar">
  <span class="sg-bar__brand">Stride</span>
  <div class="sg-bar__heading">
    <div class="sg-bar__date" id="sgDate"></div>
    <h1 class="sg-bar__title" id="sgTitle">Overview</h1>
  </div>
  <div class="sg-bar__actions" style="display:flex;gap:8px">
    <button class="sg-icon-btn" type="button" data-sg-go="info" aria-label="Guide">?</button>
    <button class="sg-icon-btn" type="button" data-sg-open="sgSettings" aria-label="Settings">
      <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" aria-hidden="true"><path d="M4 7h10M18 7h2M4 17h4M12 17h8"/><circle cx="16" cy="7" r="2"/><circle cx="10" cy="17" r="2"/></svg>
    </button>
  </div>
</header>

<nav class="sg-nav sg-glass" aria-label="Main">
  <button class="sg-tab" type="button" data-group="overview" aria-current="page">
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="3.5" y="3.5" width="7" height="7" rx="2"/><rect x="13.5" y="3.5" width="7" height="7" rx="2"/><rect x="3.5" y="13.5" width="7" height="7" rx="2"/><rect x="13.5" y="13.5" width="7" height="7" rx="2"/></svg>
    <span>Overview</span>
  </button>
  <button class="sg-tab" type="button" data-group="train">
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3 12h4l3-8 4 16 3-8h4"/></svg>
    <span>Train</span>
  </button>
  <button class="sg-tab" type="button" data-group="fuel">
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 3c3 4 6 6.5 6 11a6 6 0 0 1-12 0c0-3 1.5-5 3-6.5.5 2 1.5 3 3 3.5 0-3-1-5.5 0-8z"/></svg>
    <span>Fuel</span>
  </button>
  <button class="sg-tab" type="button" data-group="stats">
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M5 20V11"/><path d="M12 20V5"/><path d="M19 20v-6"/></svg>
    <span>Stats</span>
  </button>
</nav>

<div class="sg-subnav" id="sgSubnav" hidden>
  <div class="sg-seg sg-glass" id="sgSeg" role="group" aria-label="Section"></div>
</div>

<div class="topbar">
  <div class="topbar-l">
    <div class="logo">STRIDE</div>
    <div class="bread"><span>Dashboards</span> / <span id="tabBread">Overview</span></div>
  </div>
  <div class="topbar-r">
    <span class="athl" id="topAthl"></span>
    <button class="logout" onclick="refreshData()" id="refreshBtn">↺ refresh</button>
    <button onclick="toggleVersionPanel()" title="App info" style="background:none;border:1px solid var(--border2);color:var(--muted);font-family:var(--mono);font-size:.65rem;padding:3px 9px;cursor:pointer;border-radius:2px;transition:color .15s,border-color .15s;line-height:1" onmouseover="this.style.color='var(--orange)';this.style.borderColor='var(--orange)'" onmouseout="this.style.color='var(--muted)';this.style.borderColor='var(--border2)'">v<span id="topbarVersion" style="color:var(--orange)">__STRIDE_VER__</span></button>
    <a href="/logout" class="logout">sign out</a>
  </div>
</div>

<div class="tabs">
  <div class="tab active" data-tab="overview" onclick="switchTab('overview')">Overview</div>
  <div class="tab" data-tab="performance" onclick="switchTab('performance')">Performance</div>
  <div class="tab" data-tab="info" onclick="switchTab('info')">Guide</div>
  <div class="tab" data-tab="fuel" onclick="switchTab('fuel')">Fuel</div>
  <div class="tab" data-tab="train" onclick="switchTab('train')">Train</div>
  <div class="tab" data-tab="meals" onclick="switchTab('meals')">Meals</div>
  <div class="tab" data-tab="analytics" onclick="switchTab('analytics')">Analytics</div>
</div>

<!-- mobile bottom nav — mirrors .tabs, hooks into the same switchTab() -->
<nav class="bottom-nav">
  <div class="tab active" data-tab="overview" onclick="switchTab('overview')">
    <svg viewBox="0 0 24 24"><rect x="3" y="3" width="7" height="7" rx="1"/><rect x="14" y="3" width="7" height="7" rx="1"/><rect x="3" y="14" width="7" height="7" rx="1"/><rect x="14" y="14" width="7" height="7" rx="1"/></svg>
    <span>Overview</span>
  </div>
  <div class="tab" data-tab="performance" onclick="switchTab('performance')">
    <svg viewBox="0 0 24 24"><polyline points="3 17 9 11 13 15 21 6"/><polyline points="15 6 21 6 21 12"/></svg>
    <span>Perf</span>
  </div>
  <div class="tab" data-tab="fuel" onclick="switchTab('fuel')">
    <svg viewBox="0 0 24 24"><path d="M12 2c2 3-1 4-1 7a3 3 0 0 0 6 0c0-2-1-3-1-5 3 2 4 6 4 9a8 8 0 0 1-16 0c0-4 2-7 5-11 1 3 2 4 3 0z"/></svg>
    <span>Fuel</span>
  </div>
  <div class="tab" data-tab="train" onclick="switchTab('train')">
    <svg viewBox="0 0 24 24"><rect x="3" y="4" width="18" height="17" rx="1.5"/><line x1="3" y1="9" x2="21" y2="9"/><line x1="8" y1="2" x2="8" y2="6"/><line x1="16" y1="2" x2="16" y2="6"/></svg>
    <span>Train</span>
  </div>
  <div class="tab" data-tab="meals" onclick="switchTab('meals')">
    <svg viewBox="0 0 24 24"><path d="M6 2v8a2 2 0 0 0 4 0V2"/><path d="M8 10v12"/><path d="M17 2c-1.5 0-3 1.5-3 4s1.5 4 3 4v10"/></svg>
    <span>Meals</span>
  </div>
  <div class="tab" data-tab="analytics" onclick="switchTab('analytics')">
    <svg viewBox="0 0 24 24"><line x1="5" y1="21" x2="5" y2="11"/><line x1="12" y1="21" x2="12" y2="5"/><line x1="19" y1="21" x2="19" y2="14"/></svg>
    <span>Stats</span>
  </div>
  <div class="tab" data-tab="info" onclick="switchTab('info')">
    <svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="9"/><line x1="12" y1="10.5" x2="12" y2="16"/><circle cx="12" cy="7.5" r="0.6" fill="currentColor" stroke="none"/></svg>
    <span>Guide</span>
  </div>
</nav>

<div class="loading" id="loading">
  <div class="spin"></div>
  <div class="lmsg">fetching your runs from strava...</div>
</div>

<div id="dash-tab">

<!-- ══════════════════════════ OVERVIEW TAB ══════════════════════════ -->
<div class="tab-page active" id="tab-overview">

  <section class="sg-card sg-card--hero sg-today" id="sgToday">
    <div class="sg-card__head">
      <span class="sg-label">Today</span>
      <span class="sg-pill" id="sgTodayType">Loading</span>
    </div>
    <div style="display:flex;flex-wrap:wrap;justify-content:space-between;align-items:flex-end;gap:16px">
      <div style="display:flex;flex-direction:column;gap:6px;max-width:560px">
        <h2 class="sg-hero__workout" id="sgTodayTitle">&nbsp;</h2>
        <p class="sg-hero__detail" id="sgTodayDetail"></p>
      </div>
      <a class="sg-btn" href="#" data-sg-go="train">See this week</a>
    </div>
    <div class="sg-today__macros">
      <div class="sg-inset"><span class="sg-label">Calories</span><span class="sg-value sg-accent" id="sgTodayCal">—</span><span class="sg-label">kcal target</span></div>
      <div class="sg-inset"><span class="sg-label">Carbs</span><span class="sg-value" id="sgTodayCarbs">—</span><span class="sg-label">g target</span></div>
      <div class="sg-inset"><span class="sg-label">Protein</span><span class="sg-value" id="sgTodayProtein">—</span><span class="sg-label">g target</span></div>
      <div class="sg-inset"><span class="sg-label">Fat</span><span class="sg-value" id="sgTodayFat">—</span><span class="sg-label">g target</span></div>
    </div>
  </section>

  <section class="sg-card sg-ready" id="sgReady" aria-labelledby="sgReadyTitle">
    <div class="sg-card__head">
      <h2 class="sg-card__title" id="sgReadyTitle">Readiness</h2>
      <div class="sg-ready__actions">
        <span class="sg-pill sg-ready__call" id="sgReadyCall">Loading</span>
        <button type="button" class="sg-icon-btn sg-ready__sync" id="sgReadySync" aria-label="Sync Garmin now" title="Sync Garmin now">↻</button>
      </div>
    </div>
    <div class="sg-ready__top">
      <div class="sg-ready__score">
        <div class="sg-ready__figure"><span class="sg-ready__num sg-num" id="sgReadyScore">—</span><span class="sg-label">/ 100</span></div>
        <div class="sg-meter sg-ready__meter" id="sgReadyMeter" role="meter" aria-label="Readiness score" aria-valuemin="0" aria-valuemax="100" aria-valuenow="0"><span></span></div>
        <ul class="sg-ready__reasons" id="sgReadyReasons"></ul>
      </div>
      <div class="sg-inset sg-ready__brief is-pending" id="sgBrief" aria-live="polite">
        <span class="sg-label" id="sgBriefSource">Coach brief</span>
        <p class="sg-ready__headline" id="sgBriefHead">&nbsp;</p>
        <p class="sg-ready__body" id="sgBriefBody"></p>
      </div>
    </div>
    <div class="sg-ready__tiles" id="sgReadyTiles"></div>
    <div class="sg-ready__empty" id="sgReadyEmpty"></div>
    <p class="sg-label sg-ready__foot" id="sgReadyFoot"></p>
  </section>

  <section class="sg-card sg-week" id="sgWeek" aria-labelledby="sgWeekTitle">
    <div class="sg-card__head">
      <h2 class="sg-card__title" id="sgWeekTitle">This week</h2>
      <a class="sg-linkbtn" href="#" data-sg-go="train">Open plan →</a>
    </div>
    <div class="sg-wkdays" id="sgWeekDays"></div>
    <div class="sg-strip sg-wk__tiles" id="sgWeekTiles"></div>
  </section>

  <div class="row c5">
    <div class="panel"><div class="tile"><div class="tlabel">This Week</div><div class="tval bl" id="s-wk-mi">—</div><div class="tsub" id="s-wk-sub">—</div></div></div>
    <div class="panel"><div class="tile"><div class="tlabel">This Month</div><div class="tval gr" id="s-mo-mi">—</div><div class="tsub" id="s-mo-sub">—</div></div></div>
    <div class="panel"><div class="tile"><div class="tlabel">This Year</div><div class="tval or" id="s-yr-mi">—</div><div class="tsub" id="s-yr-sub">—</div></div></div>
    <div class="panel"><div class="tile"><div class="tlabel">All-Time Miles</div><div class="tval" id="s-at-mi">—</div><div class="tsub" id="s-at-sub">—</div></div></div>
    <div class="panel"><div class="tile"><div class="tlabel">Run Streak</div><div class="tval or" id="s-str">—</div><div class="tsub" id="s-str-sub">—</div></div></div>
  </div>

  <div class="row c2">
    <div class="panel">
      <div class="ph"><span class="pt">Weekly Miles</span><span class="ptag">last 20 weeks</span></div>
      <div class="pb"><div class="cw h110"><canvas id="wkChart"></canvas></div></div>
    </div>
    <div class="panel">
      <div class="ph"><span class="pt">Monthly Miles</span><span class="ptag">last 12 months</span></div>
      <div class="pb"><div class="cw h110"><canvas id="moChart"></canvas></div></div>
    </div>
  </div>

  <div class="row c3">
    <div class="panel cs2">
      <div class="ph"><span class="pt">Avg Pace Trend</span><span class="ptag">last 30 runs · click point to open run</span></div>
      <div class="pb"><div class="cw h110"><canvas id="paceChart"></canvas></div></div>
    </div>
    <div class="panel">
      <div class="ph"><span class="pt">Distance Mix</span><span class="ptag">all runs</span></div>
      <div class="pb"><div class="cw h110"><canvas id="distChart"></canvas></div></div>
    </div>
  </div>

  <div class="panel" style="margin-bottom:6px">
    <div class="ph"><span class="pt">Personal Records</span><span class="ptag">click to open run</span></div>
    <div class="pr-grid" id="prGrid"></div>
  </div>

  <div class="row c2">
    <div class="panel">
      <div class="ph"><span class="pt">Week at a Glance</span><span class="ptag">last 8 weeks</span></div>
      <table class="dt"><thead><tr><th>Week of</th><th>Runs</th><th>Miles</th><th>Avg Pace</th><th>Time</th><th>Elev ↑</th></tr></thead>
      <tbody id="wkBody"></tbody></table>
    </div>
    <div class="panel">
      <div class="ph"><span class="pt">Recent Activities</span><span class="ptag">click row to inspect run</span></div>
      <table class="dt"><thead><tr><th>Run</th><th>Date</th><th>Mi</th><th>Pace</th><th>Time</th><th>HR</th><th>Elev</th></tr></thead>
      <tbody id="rcBody"></tbody></table>
    </div>
  </div>

</div><!-- /overview -->

<!-- ══════════════════════════ PERFORMANCE TAB ══════════════════════════ -->
<div class="tab-page" id="tab-performance">

  <div class="perf-loading" id="perfLoading">
    <div class="spin"></div>
    <div class="lmsg">computing training metrics...</div>
  </div>

  <div id="perfContent" style="display:none">

    <!-- Status cards -->
    <div class="row c4" style="margin-bottom:6px">
      <div class="panel"><div class="tile">
        <div class="tlabel">Fitness (CTL)</div>
        <div class="tval bl" id="p-ctl">—</div>
        <div class="tsub">chronic training load</div>
        <div class="tdelta" id="p-ctl-sub">—</div>
      </div></div>
      <div class="panel"><div class="tile">
        <div class="tlabel">Fatigue (ATL)</div>
        <div class="tval or" id="p-atl">—</div>
        <div class="tsub">acute training load</div>
        <div class="tdelta" id="p-atl-sub">—</div>
      </div></div>
      <div class="panel"><div class="tile">
        <div class="tlabel">Form (TSB)</div>
        <div class="tval" id="p-tsb">—</div>
        <div class="tsub">fitness − fatigue</div>
        <div class="tdelta" id="p-tsb-sub">—</div>
      </div></div>
      <div class="panel"><div class="tile">
        <div class="tlabel">Avg Pace (8wk vs prior)</div>
        <div class="tval sm" id="p-pace">—</div>
        <div class="tsub" id="p-pace-sub">—</div>
        <div class="tdelta" id="p-pace-delta">—</div>
      </div></div>
    </div>

    <!-- CTL/ATL curve -->
    <div class="row c2">
      <div class="panel cs2">
        <div class="ph"><span class="pt">Fitness / Fatigue / Form</span><span class="ptag" id="fitTag">16 weeks</span></div>
        <div class="pb"><div class="cw h180"><canvas id="fitChart"></canvas></div></div>
      </div>
    </div>

    <!-- Pace trend + aerobic efficiency -->
    <div class="row c2">
      <div class="panel">
        <div class="ph"><span class="pt">6-Week Rolling Avg Pace</span><span class="ptag">lower = faster · last 12 weeks</span></div>
        <div class="pb"><div class="cw h150"><canvas id="rollingPaceChart"></canvas></div></div>
      </div>
      <div class="panel">
        <div class="ph"><span class="pt">Aerobic Efficiency</span><span class="ptag">HR per min/mile · higher = more efficient · 4-week blocks</span></div>
        <div class="pb"><div class="cw h150"><canvas id="effChart"></canvas></div></div>
      </div>
    </div>

    <!-- PR progression + long run chart -->
    <div class="row c2">
      <div class="panel">
        <div class="ph">
          <span class="pt">PR Progression</span>
          <div style="display:flex;gap:4px">
            <button class="insight-btn" id="pr5kBtn" onclick="showPR('5k')" style="color:var(--orange);border-color:var(--orange)">5K</button>
            <button class="insight-btn" id="pr10kBtn" onclick="showPR('10k')">10K</button>
            <button class="insight-btn" id="prHmBtn" onclick="showPR('hm')">Half</button>
          </div>
        </div>
        <div class="pb"><div class="cw h150"><canvas id="prProgChart"></canvas></div></div>
      </div>
      <div class="panel">
        <div class="ph"><span class="pt">Long Run Progression</span><span class="ptag">runs ≥ 7.5 mi · last 20</span></div>
        <div class="pb"><div class="cw h150"><canvas id="longRunChart"></canvas></div></div>
      </div>
    </div>

    <!-- Activity heatmap -->
    <div class="panel" style="margin-bottom:6px">
      <div class="ph"><span class="pt">Activity Heatmap</span><span class="ptag">last 52 weeks · darker = more miles</span></div>
      <div class="heatmap-wrap"><div class="hm-months" id="hmMonthLabels"></div><div class="heatmap-grid" id="heatmapGrid"></div></div>
      <div style="display:flex;align-items:center;gap:6px;padding:6px 10px;font-size:.62rem;color:var(--muted)">
        Less <div class="hm-cell hm-0" style="display:inline-block"></div>
        <div class="hm-cell hm-1" style="display:inline-block"></div>
        <div class="hm-cell hm-2" style="display:inline-block"></div>
        <div class="hm-cell hm-3" style="display:inline-block"></div>
        <div class="hm-cell hm-4" style="display:inline-block"></div> More
      </div>
    </div>

    <!-- AI Insights -->
    <div class="panel" style="margin-bottom:6px">
      <div class="ph">
        <span class="pt">AI Coach Insights</span>
        <button class="insight-btn" id="insightBtn" onclick="loadInsights()">✦ Generate insights</button>
      </div>
      <div id="insightsBody">
        <div style="padding:14px 16px;font-size:.72rem;color:var(--muted)">
          Click "Generate insights" for an AI analysis of your last 12 weeks of training.<br>
          <span style="font-size:.65rem;opacity:.7">Requires ANTHROPIC_API_KEY in your .env file. Free to add — get one at console.anthropic.com</span>
        </div>
      </div>
    </div>

  </div><!-- /perfContent -->
</div><!-- /performance tab -->

<!-- ══════════════════════════ GUIDE TAB ══════════════════════════ -->
<div class="tab-page" id="tab-info">
<div style="max-width:900px;margin:0 auto;padding:4px 0 40px">

  <div class="info-section-head">Readiness &amp; Recovery</div>
  <div class="info-grid">
    <div class="info-card">
      <div class="info-card-title">Readiness score</div>
      <div class="info-card-sub">Overview · 0–100 · from Garmin each morning</div>
      <p>Blends last night's HRV against your personal baseline (35%), sleep (25%), resting heart rate against your 30-day average (20%) and Body Battery peak (20%). Missing inputs are skipped and the rest re-weighted.</p>
      <p><b>Go</b> 70+ · <b>Go easy</b> 50–69 · <b>Rest</b> under 50. If your last 7 days of load are ramping well above your 4-week average, a "Go" is capped at "Go easy".</p>
    </div>
    <div class="info-card">
      <div class="info-card-title">HRV &amp; your baseline</div>
      <div class="info-card-sub">Recovery tab · overnight heart-rate variability</div>
      <p>The variation between heartbeats while you sleep. Higher than your normal means your nervous system is recovered; a drop below your baseline band usually means accumulated stress: hard training, short sleep, illness or alcohol.</p>
      <p>Watch the 7-night average, not single nights. A sustained slide is the cue for a lighter week.</p>
    </div>
    <div class="info-card">
      <div class="info-card-title">Resting HR, sleep &amp; Body Battery</div>
      <div class="info-card-sub">Recovery tab</div>
      <p>Resting HR creeping up 2+ bpm over a couple of weeks is an early fatigue signal; drifting down tracks improving fitness. Under 7 hours of sleep slows recovery. Body Battery shows each day's low and high: consistently low peaks mean you start days drained.</p>
    </div>
    <div class="info-card">
      <div class="info-card-title">Fitness age</div>
      <div class="info-card-sub">Garmin · based on VO2 max, resting HR, activity</div>
      <p>Garmin's estimate of the age your fitness matches. "Achievable" is where it says consistent training could take you.</p>
    </div>
    <div class="info-card">
      <div class="info-card-title">Coach brief &amp; weekly check-in</div>
      <div class="info-card-sub">Overview · Train · written by Claude</div>
      <p>The morning brief reads readiness, recent recovery and today's plan, then recommends one thing to do. The weekly check-in reviews plan adherence, load and recovery trends and gives one focus. Both are cached and only regenerated when your data changes; without an API key you get the rules-based version.</p>
    </div>
  </div>

  <div class="info-section-head">Training Balance</div>
  <div class="info-grid">
    <div class="info-card">
      <div class="info-card-title">Training load</div>
      <div class="info-card-sub">Train · Garmin load, every sport</div>
      <p>Garmin scores each activity by its effect on your body (EPOC), so Burn, Zwift and strength count alongside runs. Stride compares your last 7 days against your 4-week weekly average.</p>
      <div class="info-formula">ratio = 7-day load ÷ (28-day load ÷ 4) · steady 0.8–1.3</div>
    </div>
    <div class="info-card">
      <div class="info-card-title">Intensity balance</div>
      <div class="info-card-sub">Stats › Analytics · time in heart-rate zones</div>
      <p>Uses your watch's own time-in-zone for every activity. Endurance coaching aims for roughly 80% of training time easy (zones 1–2). Easy runs that drift into zone 3 are the most common mistake: they add fatigue without much extra fitness.</p>
      <p>Zones come from your Garmin heart-rate settings (Recovery tab shows them in bpm).</p>
    </div>
    <div class="info-card">
      <div class="info-card-title">Winter plan statuses</div>
      <div class="info-card-sub">Train · edit with ✎</div>
      <p>✓ <b>done</b> · ⇄ <b>swapped</b> (did a ride instead of a run, or Peloton instead of Burn, same day) · ✕ <b>missed</b> · – <b>skipped</b> (optional) · ○ upcoming. Key sessions are the ones to protect when the week gets busy. Fuel uses the same plan to set carbs for upcoming days.</p>
    </div>
  </div>

  <div class="info-section-head">Training Load Metrics</div>
  <div class="info-grid">
    <div class="info-card">
      <div class="info-card-title">CTL — Fitness</div>
      <div class="info-card-sub">Chronic Training Load · 42-day average</div>
      <p>Your long-term fitness level. Built slowly over weeks and months. A rising CTL means you are getting fitter. A typical recreational runner sits between 30–60; competitive runners often exceed 80–100.</p>
      <p>It takes roughly 6–10 weeks of consistent training to meaningfully raise your CTL. You cannot shortcut this.</p>
      <div class="info-formula">CTL = previous CTL + (1/42) × (today's load − CTL)</div>
    </div>
    <div class="info-card">
      <div class="info-card-title">ATL — Fatigue</div>
      <div class="info-card-sub">Acute Training Load · 7-day average</div>
      <p>How tired you are right now. Spikes quickly after a hard week and drops fast when you rest. ATL will always be more volatile than CTL.</p>
      <p>A high ATL relative to your CTL means you have been training harder than your body is used to — which is fine in a training block but not sustainable indefinitely.</p>
      <div class="info-formula">ATL = previous ATL + (1/7) × (today's load − ATL)</div>
    </div>
    <div class="info-card">
      <div class="info-card-title">TSB — Form</div>
      <div class="info-card-sub">Training Stress Balance · CTL minus ATL</div>
      <p>The most actionable number in the model. Positive means fresh, negative means fatigued.</p>
      <p><span class="info-tag bkg">+5 to +15</span> Peak race readiness<br>
         <span class="info-tag bkb">-5 to +5</span> Normal training<br>
         <span class="info-tag bko">-10 to -20</span> Hard training block<br>
         <span class="info-tag bkr">below -25</span> Overreaching — rest</p>
      <div class="info-formula">TSB = CTL − ATL</div>
    </div>
    <div class="info-card">
      <div class="info-card-title">TRIMP Score</div>
      <div class="info-card-sub">Training Impulse · per run</div>
      <p>A single number representing the training load of one run. Accounts for both duration and intensity via heart rate. A 30-minute easy run might score 20; a hard 10-mile tempo might score 80+.</p>
      <p>Fallback load estimate for runs without a matching Garmin activity (and for the fitness curve before your Garmin history starts). Uses your real max HR from Garmin, not a fixed 190.</p>
      <div class="info-formula">TRIMP = time × HR_ratio × e^(1.92 × HR_ratio)</div>
    </div>
    <div class="info-card">
      <div class="info-card-title">Suffer Score</div>
      <div class="info-card-sub">Strava Relative Effort</div>
      <p>Strava's own version of training load. Uses your HR data to estimate how hard a workout was relative to your personal HR zones. Reported directly from Strava — only available if you ran with a HR monitor.</p>
      <p>Useful for comparing efforts within your own history, but not standardized across athletes.</p>
    </div>
    <div class="info-card">
      <div class="info-card-title">Aerobic Efficiency</div>
      <div class="info-card-sub">HR per min/mile · 4-week blocks</div>
      <p>Measures how much heart rate it costs you per unit of pace. A higher value means you are running the same pace at a lower HR — the clearest sign of aerobic improvement.</p>
      <p>Efficiency naturally improves with consistent easy running over months. Heat, altitude, illness, and fatigue all depress it temporarily.</p>
    </div>
  </div>

  <div class="info-section-head">Pace & Effort</div>
  <div class="info-grid">
    <div class="info-card">
      <div class="info-card-title">Average Pace</div>
      <div class="info-card-sub">min:sec per mile</div>
      <p>Total moving time divided by distance. Shown throughout the dashboard as mm:ss per mile. Note that Strava uses moving time (excluding stopped time), so GPS pauses at lights do not inflate your pace.</p>
      <p>The 6-week rolling average on the Performance tab smooths out outliers and shows your true trend.</p>
    </div>
    <div class="info-card">
      <div class="info-card-title">Intensity Zones</div>
      <div class="info-card-sub">Based on % of max HR (est. 190 bpm)</div>
      <p><span class="info-tag bkb">Easy Z1/Z2</span> below 70% — conversational pace, builds aerobic base<br>
         <span class="info-tag bkg">Tempo Z3</span> 70–80% — comfortably hard, lactate threshold<br>
         <span class="info-tag bko">Threshold Z4</span> 80–90% — race effort, 10K to half marathon pace<br>
         <span class="info-tag bkr">Max Z5</span> above 90% — interval/sprint effort</p>
      <p>The widely recommended distribution is 80% of miles in Z1/Z2 and 20% in Z3+. Most runners do the opposite and wonder why they plateau.</p>
    </div>
    <div class="info-card">
      <div class="info-card-title">Cadence</div>
      <div class="info-card-sub">Steps per minute (both feet)</div>
      <p>The number of foot strikes per minute. A higher cadence generally means shorter ground contact time and less impact stress on joints. The oft-cited target of 180 spm is a rough guideline, not a rule.</p>
      <p>Most runners improve efficiency by increasing their natural cadence by 5–10%. Shown in the run detail drawer if your watch records it.</p>
    </div>
  </div>

  <div class="info-section-head">Charts Explained</div>
  <div class="info-grid">
    <div class="info-card">
      <div class="info-card-title">Fitness / Fatigue / Form</div>
      <div class="info-card-sub">Performance tab · 16-week view</div>
      <p>The classic CTL/ATL/TSB chart used by coaches. Blue rising = building fitness. Orange spiking = accumulated fatigue from a hard block. Green climbing positive = freshening up for a race.</p>
      <p>The ideal taper pattern: CTL at its peak, ATL dropping for 1–2 weeks, TSB climbing from negative toward +5 to +10 on race day.</p>
    </div>
    <div class="info-card">
      <div class="info-card-title">PR Progression</div>
      <div class="info-card-sub">Performance tab · 5K / 10K / Half</div>
      <p>Each point is a new personal best at that distance — not just your fastest run of that distance, but each time you set a new PR. A staircase pattern going down over time means you are improving.</p>
      <p>Gaps in the chart are periods where you did not set a new PR, which is completely normal — PRs come in clusters after training blocks.</p>
    </div>
    <div class="info-card">
      <div class="info-card-title">Pace / HR / Elevation Streams</div>
      <div class="info-card-sub">Run detail drawer · over distance</div>
      <p>Second-by-second data from your GPS watch, plotted over distance rather than time. The pace chart Y-axis is inverted (lower = faster). Spikes in the HR chart after hills show your cardiac response to elevation.</p>
      <p>Comparing HR and pace on the same run tells you how hard you actually worked versus how fast you went — the gap between the two is your fitness.</p>
    </div>
  </div>

  <div class="info-section-head">Tips</div>
  <div class="info-grid">
    <div class="info-card">
      <div class="info-card-title">How to improve CTL safely</div>
      <div class="info-card-sub">The 10% rule and beyond</div>
      <p>Do not increase weekly mileage by more than 10% per week. More importantly, follow every 3 weeks of building with 1 recovery week at 60–70% of your peak mileage. This is when fitness actually consolidates.</p>
      <p>Watch your TSB — if it stays below −20 for more than 2 weeks in a row, take an easy week regardless of your plan.</p>
    </div>
    <div class="info-card">
      <div class="info-card-title">Refreshing your data</div>
      <div class="info-card-sub">Cache · 15-minute TTL</div>
      <p>The dashboard caches your Strava data for 15 minutes to avoid slow load times. After a run, click the <strong>↺ refresh</strong> button in the top right to force a fresh fetch and see your latest activity.</p>
      <p>The cache resets automatically when the server restarts. Run detail data (maps, streams) is always fetched live when you click a run.</p>
    </div>
    <div class="info-card">
      <div class="info-card-title">HR data quality</div>
      <div class="info-card-sub">Optical vs chest strap</div>
      <p>Many of the training load calculations rely on accurate heart rate data. Optical wrist sensors are convenient but can be unreliable at high intensities or in cold weather. Chest straps give cleaner data.</p>
      <p>Runs without HR data fall back to distance-based load estimates, which are less accurate but still useful for tracking volume trends.</p>
    </div>
  </div>

</div>
</div><!-- /info tab -->
<!-- ══════════════════════════ FUEL TAB ══════════════════════════ -->
<div class="tab-page" id="tab-fuel">

  <div class="perf-loading" id="fuelLoading">
    <div class="spin"></div>
    <div class="lmsg">building your fuel plan...</div>
  </div>

  <div id="fuelContent" style="display:none">

    <!-- Header bar -->
    <div class="row" style="margin-bottom:6px">
      <div class="panel">
        <div class="ph" style="justify-content:space-between;flex-wrap:wrap;gap:6px">
          <span class="pt">Fuel Plan</span>
          <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap">
            <span id="fuelGCStatus"></span>
            <span style="font-size:.68rem;color:var(--muted)">Weight: <span id="fuelWeight">—</span></span>
            <div style="display:flex;gap:4px;align-items:center">
              <input id="fuelWeightInput" type="number" inputmode="decimal" placeholder="lbs"
                style="width:64px;background:var(--bg2);border:1px solid var(--border2);color:var(--text);font-family:var(--mono);font-size:.68rem;padding:2px 6px;border-radius:2px"
                onkeydown="if(event.key==='Enter')updateWeight()">
              <button class="insight-btn" onclick="updateWeight()">set</button>
            </div>
          </div>
        </div>
      </div>
    </div>

    <!-- Today tiles — horizontal scroll on mobile -->
    <div style="overflow-x:auto;margin-bottom:6px;-webkit-overflow-scrolling:touch">
      <div style="display:flex;gap:6px;min-width:max-content;padding-bottom:2px">
        <div class="panel" style="min-width:120px"><div class="tile"><div class="tlabel">Today</div><div id="fuel-today-type" class="tval sm or">—</div><div class="tsub">day type</div></div></div>
        <div class="panel" style="min-width:110px"><div class="tile"><div class="tlabel">Calories</div><div id="fuel-today-cal" class="tval sm or">—</div><div class="tsub">target</div></div></div>
        <div class="panel" style="min-width:100px"><div class="tile"><div class="tlabel">Carbs</div><div id="fuel-today-carbs" class="tval sm bl">—</div><div class="tsub">grams</div></div></div>
        <div class="panel" style="min-width:100px"><div class="tile"><div class="tlabel">Protein</div><div id="fuel-today-protein" class="tval sm gr">—</div><div class="tsub">grams</div></div></div>
        <div class="panel" style="min-width:90px"><div class="tile"><div class="tlabel">Fat</div><div id="fuel-today-fat" class="tval sm">—</div><div class="tsub">grams</div></div></div>
      </div>
    </div>

    <!-- Calendar strip + detail -->
    <!-- 21-day strip — full width -->
    <div style="margin-bottom:6px">
      <div style="background:var(--surface);border:1px solid var(--border);border-radius:2px">
        <div class="ph"><span class="pt">21-Day Plan</span><span class="ptag">past 7 · today · next 13 · click any day</span></div>
        <div style="padding:8px 6px;overflow-x:auto">
          <div id="fuelStrip" class="fuel-strip"></div>
        </div>
        <div style="display:flex;align-items:center;gap:10px;padding:6px 10px;font-size:.62rem;color:var(--muted)">
          <span class="sg-legend-dot" style="--c:var(--day-rest)">Rest</span>
          <span class="sg-legend-dot" style="--c:var(--day-easy)">Easy</span>
          <span class="sg-legend-dot" style="--c:var(--day-quality)">Moderate / hard</span>
          <span class="sg-legend-dot" style="--c:var(--day-long)">Long</span>
          <span style="margin-left:auto;color:var(--muted)">◆ Runna &nbsp; ● Strava</span>
        </div>
      </div>
    </div>

    <!-- Day detail — full width below -->
    <div class="panel">
      <div class="ph"><span class="pt">Day Detail</span></div>
      <div id="fuelDetail" style="padding:10px 12px;font-size:.75rem">
        <div style="color:var(--muted);padding:20px 0;text-align:center">Select a day</div>
      </div>
    </div>

  </div>
</div><!-- /fuel tab -->
<!-- ══════════════════════════ TRAIN TAB ══════════════════════════ -->
<div class="tab-page" id="tab-train">

  <section class="sg-train" id="sgTrain" aria-label="Winter training">
    <div class="sg-card sg-plan" id="sgPlan">
      <div class="sg-card__head">
        <div class="sg-plan__meta">
          <h2 class="sg-card__title" id="sgPlanName">Winter block</h2>
          <span class="sg-label" id="sgPlanRange"></span>
        </div>
        <div class="sg-train__head-right">
          <span class="sg-pill sg-pill--status" id="sgPlanScore">Loading</span>
          <button type="button" class="sg-icon-btn" id="sgPlanRefresh" aria-label="Refresh plan" title="Re-pull Runna and rebuild the week" style="width:36px;height:36px;font-size:16px">↻</button>
          <button type="button" class="sg-icon-btn" id="sgPlanEdit" aria-label="Edit plan" title="Edit plan" style="width:36px;height:36px;font-size:15px">✎</button>
        </div>
      </div>
      <p class="sg-label" id="sgPlanGoal" style="margin:-6px 0 0"></p>
      <p class="sg-label" style="margin:0">Tap today or a later day to move or skip sessions.</p>
      <div id="sgDropped" class="sg-dropped" hidden></div>
      <div class="sg-plan__week" id="sgPlanWeek"></div>
      <div class="sg-inset sg-digest is-pending" id="sgDigest" aria-live="polite">
        <div style="display:flex;justify-content:space-between;align-items:baseline;gap:12px">
          <span class="sg-label" id="sgDigestSource">This week</span>
          <button type="button" class="sg-linkbtn" id="sgDigestRefresh">Refresh</button>
        </div>
        <p id="sgDigestText">&nbsp;</p>
      </div>
    </div>

    <div class="sg-train__charts">
      <div class="sg-card">
        <div class="sg-card__head">
          <h2 class="sg-card__title">Training load</h2>
          <span class="sg-pill sg-pill--status" id="sgLoadPill">—</span>
        </div>
        <div class="sg-viz__figure">
          <div><span class="sg-viz__big" id="sgLoadAcute">—</span> <span class="sg-label">last 7 days</span></div>
          <div><span class="sg-value sg-num" id="sgLoadChronic">—</span> <span class="sg-label">4-week weekly avg</span></div>
        </div>
        <ul class="sg-viz__legend">
          <li><span class="sg-key sg-key--line" id="sgLoadKeyA"></span>7-day load</li>
          <li><span class="sg-key sg-key--dash" id="sgLoadKeyC"></span>4-week average</li>
        </ul>
        <div class="sg-viz__canvas"><canvas id="sgLoadChart" role="img" aria-label="Training load: 7-day total versus 4-week weekly average, last 12 weeks"></canvas></div>
        <p class="sg-viz__note" id="sgLoadNote"></p>
      </div>

      <div class="sg-card">
        <div class="sg-card__head">
          <h2 class="sg-card__title">Weekly minutes</h2>
          <span class="sg-label">This week <b class="sg-num" id="sgVolTotal" style="color:var(--text)">—</b></span>
        </div>
        <ul class="sg-viz__legend" id="sgVolLegend"></ul>
        <div class="sg-viz__canvas"><canvas id="sgVolChart" role="img" aria-label="Training minutes per week by sport, last 12 weeks. Table available below."></canvas></div>
        <div style="display:flex;justify-content:space-between;gap:12px">
          <p class="sg-viz__note">Walking isn't counted.</p>
          <button type="button" class="sg-linkbtn" id="sgVolTableBtn" aria-expanded="false" aria-controls="sgVolTableWrap">Show table</button>
        </div>
        <div id="sgVolTableWrap" hidden><table class="sg-viz__table" id="sgVolTable"></table></div>
      </div>
    </div>

    <dialog class="sg-sheet sg-glass" id="sgPlanSheet" aria-label="Edit winter plan">
      <h2 class="sg-card__title" style="margin-bottom:8px">Edit plan</h2>
      <label class="sg-label" for="sgPlanEditGoal">Goal</label>
      <input type="text" id="sgPlanEditGoal" style="width:100%;margin:6px 0 10px">
      <div id="sgPlanEditor"></div>
      <p class="sg-editor__err" id="sgPlanErr" role="alert"></p>
      <div style="display:flex;gap:8px;margin-top:12px">
        <button type="button" class="sg-btn sg-btn--quiet" data-sg-close style="flex:1" onclick="this.closest('dialog').close()">Cancel</button>
        <button type="button" class="sg-btn" id="sgPlanSave" style="flex:1">Save</button>
      </div>
    </dialog>

    <dialog class="sg-sheet sg-glass" id="sgDaySheet" aria-labelledby="sgDayTitle">
      <h2 class="sg-card__title" id="sgDayTitle" style="margin-bottom:4px">Change day</h2>
      <p class="sg-label" style="margin:0 0 10px">Changes this date only. The weekly template stays the same.</p>
      <div class="sg-editor__day" id="sgDayEditor"></div>
      <p class="sg-editor__err" id="sgDayErr" role="alert"></p>
      <div style="display:flex;gap:8px;margin-top:12px;flex-wrap:wrap">
        <button type="button" class="sg-btn sg-btn--quiet" id="sgDayReset" style="flex:1">Reset to plan</button>
        <button type="button" class="sg-btn sg-btn--quiet" style="flex:1" onclick="this.closest('dialog').close()">Cancel</button>
        <button type="button" class="sg-btn" id="sgDaySave" style="flex:1">Save</button>
      </div>
    </dialog>
  </section>

</div><!-- /train tab -->
<!-- ══════════════════════════ MEALS TAB ══════════════════════════ -->
<div class="tab-page" id="tab-meals">

  <div class="perf-loading" id="mealsLoading">
    <div class="spin"></div>
    <div class="lmsg">loading meal plans...</div>
  </div>

  <div id="mealsContent" style="display:none">

    <!-- Controls -->
    <div class="row" style="margin-bottom:6px">
      <div class="panel">
        <div class="ph" style="justify-content:space-between;flex-wrap:wrap;gap:8px">
          <span class="pt">Meal Plans</span>
          <div class="meals-controls">
            <select id="mealsPlanSelect" class="meals-select" onchange="onMealsPlanChange()">
              <option value="standard_7day">Standard High-Protein — 7-Day Periodized</option>
              <option value="standard_30day">Standard High-Protein — 30-Day</option>
              <option value="paleo_30day">Paleo — 30-Day</option>
            </select>
            <span id="mealsPlanDesc" style="font-size:.65rem;color:var(--muted)"></span>
          </div>
        </div>
      </div>
    </div>

    <!-- Day tabs -->
    <div id="mealsDayTabs" class="meals-day-tabs"></div>

    <!-- Day summary bar -->
    <div id="mealsDaySummary" class="meals-day-summary" style="display:none">
      <div class="mds-item"><div class="mds-val" id="mds-cal" style="color:var(--orange)">—</div><div class="mds-label">kcal</div></div>
      <div class="mds-item"><div class="mds-val" id="mds-carbs" style="color:var(--blue)">—</div><div class="mds-label">carbs</div></div>
      <div class="mds-item"><div class="mds-val" id="mds-protein" style="color:var(--green)">—</div><div class="mds-label">protein</div></div>
      <div class="mds-item"><div class="mds-val" id="mds-fat" style="color:var(--muted2)">—</div><div class="mds-label">fat</div></div>
      <div class="mds-item" style="margin-left:auto"><div class="mds-val" id="mds-type" style="font-size:.75rem">—</div><div class="mds-label">day type</div></div>
    </div>

    <!-- Meal cards -->
    <div id="mealCards" class="meal-grid"></div>

  </div>
</div><!-- /meals tab -->
<!-- ══════════════════════════ RECOVERY TAB ══════════════════════════ -->
<div class="tab-page" id="tab-recovery">
  <section class="sg-rec" id="sgRec" aria-label="Recovery">
    <div class="sg-rec__bar">
      <div class="sg-seg" id="sgRecRange" role="group" aria-label="Range">
        <button type="button" data-days="30" aria-pressed="false">30 days</button>
        <button type="button" data-days="90" aria-pressed="true">90 days</button>
      </div>
    </div>
    <div class="sg-rec__tiles" id="sgRecTiles"></div>
    <div class="sg-card sg-rec__notes">
      <h2 class="sg-card__title">What's changed</h2>
      <ul class="sg-notes" id="sgRecNotes"></ul>
    </div>
    <div class="sg-rec__grid">
      <div class="sg-card">
        <div class="sg-card__head"><h2 class="sg-card__title">Heart-rate variability</h2><span class="sg-label">ms · higher = more recovered</span></div>
        <ul class="sg-viz__legend">
          <li><span class="sg-key sg-key--line" style="border-color:var(--viz-run)"></span>7-night average</li>
          <li><span class="sg-key sg-key--rect" style="background:var(--viz-context);width:6px;height:6px;border-radius:9px"></span>Nightly</li>
          <li><span class="sg-key sg-key--rect" style="background:rgba(52,199,89,.25)"></span>Your baseline</li>
        </ul>
        <div class="sg-viz__canvas"><canvas id="sgRecHrv" role="img" aria-label="Nightly HRV with 7-night average and personal baseline band"></canvas></div>
      </div>
      <div class="sg-card">
        <div class="sg-card__head"><h2 class="sg-card__title">Sleep</h2><span class="sg-label">7-night averages</span></div>
        <ul class="sg-viz__legend" id="sgRecSleepLegend"></ul>
        <div class="sg-viz__canvas"><canvas id="sgRecSleep" role="img" aria-label="Sleep per night by stage: deep, light, REM"></canvas></div>
      </div>
      <div class="sg-card">
        <div class="sg-card__head"><h2 class="sg-card__title">Resting heart rate</h2><span class="sg-label">bpm · lower = fitter / fresher</span></div>
        <div class="sg-viz__canvas"><canvas id="sgRecRhr" role="img" aria-label="Daily resting heart rate with 7-day average"></canvas></div>
      </div>
      <div class="sg-card">
        <div class="sg-card__head"><h2 class="sg-card__title">Body Battery</h2><span class="sg-label">daily low → high</span></div>
        <div class="sg-viz__canvas"><canvas id="sgRecBb" role="img" aria-label="Daily Body Battery range from lowest to highest"></canvas></div>
      </div>
    </div>
    <div class="sg-card">
      <div class="sg-card__head"><h2 class="sg-card__title">Your heart-rate zones</h2></div>
      <ul class="sg-dz__legend sg-dz__legend--wide" id="sgRecZones"></ul>
      <p class="sg-viz__note" id="sgRecZoneSrc"></p>
    </div>
  </section>
</div>

<!-- ══════════════════════════ ANALYTICS TAB ══════════════════════════ -->
<div class="tab-page" id="tab-analytics">

  <div class="perf-loading" id="analyticsLoading">
    <div class="spin"></div>
    <div class="lmsg">loading analytics...</div>
  </div>

  <div id="analyticsContent" style="display:none">

    <div class="analytics-grid">

      <!-- HR Zone Distribution -->
      <div class="panel">
        <div class="ph">
          <span class="pt">Intensity balance</span>
          <select id="zoneWeeksSelect" class="meals-select" onchange="loadZones()" style="font-size:.6rem;padding:2px 6px">
            <option value="4">Last 4 weeks</option>
            <option value="8">Last 8 weeks</option>
            <option value="12">Last 12 weeks</option>
          </select>
        </div>
        <div style="padding:10px 12px" id="zoneContent">
          <div style="color:var(--muted);font-size:.7rem">Loading...</div>
        </div>
      </div>

      <!-- Weight Trend -->
      <div class="panel">
        <div class="ph">
          <span class="pt">Weight Trend</span>
          <div style="display:flex;gap:6px;align-items:center">
            <input id="weightLogInput" type="number" inputmode="decimal" placeholder="lbs" style="width:60px;background:var(--bg2);border:1px solid var(--border2);color:var(--text);font-family:var(--mono);font-size:.65rem;padding:2px 5px;border-radius:2px" onkeydown="if(event.key==='Enter')logWeight()">
            <button class="insight-btn" onclick="logWeight()">log</button>
          </div>
        </div>
        <div class="weight-chart-wrap">
          <canvas id="weightChart" height="140"></canvas>
          <div id="weightEmpty" style="color:var(--muted);font-size:.7rem;text-align:center;padding:20px 0;display:none">No weight entries yet — log your first weigh-in above.</div>
        </div>
      </div>

    </div>

    <div class="analytics-grid">

      <!-- Race Planner -->
      <div class="panel">
        <div class="ph"><span class="pt">Race Planner</span></div>
        <div style="padding:10px 12px">
          <div style="display:flex;gap:6px;flex-wrap:wrap;margin-bottom:10px">
            <input id="raceNameInput" type="text" placeholder="Race name" style="flex:1;min-width:120px;background:var(--bg2);border:1px solid var(--border2);color:var(--text);font-family:var(--mono);font-size:.65rem;padding:3px 7px;border-radius:2px">
            <input id="raceDateInput" type="date" style="background:var(--bg2);border:1px solid var(--border2);color:var(--text);font-family:var(--mono);font-size:.65rem;padding:3px 7px;border-radius:2px">
            <select id="raceDistSelect" class="meals-select">
              <option>5K</option><option>10K</option><option>Half Marathon</option>
              <option>Marathon</option><option>50K</option><option>50M</option><option>100K</option><option>100M</option>
            </select>
            <button class="insight-btn" onclick="saveRace()">Set race</button>
          </div>
          <div id="racePlanContent"></div>
        </div>
      </div>

      <!-- Shoe Tracker -->
      <div class="panel">
        <div class="ph"><span class="pt">Shoe Tracker</span></div>
        <div style="padding:10px 12px">
          <div style="display:flex;gap:6px;flex-wrap:wrap;margin-bottom:10px">
            <input id="shoeNameInput" type="text" placeholder="Shoe name/model" style="flex:1;min-width:120px;background:var(--bg2);border:1px solid var(--border2);color:var(--text);font-family:var(--mono);font-size:.65rem;padding:3px 7px;border-radius:2px">
            <input id="shoeStartMiles" type="number" placeholder="Starting mi" style="width:80px;background:var(--bg2);border:1px solid var(--border2);color:var(--text);font-family:var(--mono);font-size:.65rem;padding:3px 7px;border-radius:2px" value="0">
            <input id="shoeAlertMiles" type="number" placeholder="Alert at mi" style="width:80px;background:var(--bg2);border:1px solid var(--border2);color:var(--text);font-family:var(--mono);font-size:.65rem;padding:3px 7px;border-radius:2px" value="400">
            <button class="insight-btn" onclick="addShoe()">Add</button>
          </div>
          <div id="shoeList"></div>
        </div>
      </div>

    </div>

  </div>
</div><!-- /analytics tab -->




</div><!-- /dash-tab -->

<!-- drawer -->
<div class="drawer" id="drawer">
  <div class="drawer-topbar">
    <div class="drawer-title" id="drawerTitle">Run Detail</div>
    <button class="drawer-close" onclick="closeDrawer()">✕ close</button>
  </div>
  <div class="drawer-body" id="drawerBody">
    <div class="drawer-loading"><div class="spin"></div><div class="lmsg">loading run data...</div></div>
  </div>
</div>

<script src="/static/dashboard.js"></script>
<script src="/static/js/stride-shell.js"></script>
<script src="/static/js/stride-ready.js"></script>
<script src="/static/js/stride-train.js"></script>
<script src="/static/js/stride-athlete.js"></script>
<script src="/static/js/stride-appinfo.js"></script>

<!-- Version panel -->
<div id="versionPanel" style="display:none;position:fixed;top:calc(var(--topbar-h) + 6px);right:12px;z-index:500;width:280px;background:var(--surface);border:1px solid var(--border2);border-radius:var(--radius);box-shadow:0 8px 32px rgba(0,0,0,.4);animation:fadeIn .15s ease">
  <div style="padding:10px 14px;border-bottom:1px solid var(--border);display:flex;justify-content:space-between;align-items:center">
    <span style="font-family:var(--sans);font-size:.88rem;font-weight:700;color:var(--orange)">Stride</span>
    <button onclick="toggleVersionPanel()" style="background:none;border:none;color:var(--muted);font-size:.9rem;cursor:pointer;padding:0 2px">✕</button>
  </div>
  <div id="versionPanelBody" style="padding:12px 14px;font-family:var(--mono);font-size:.65rem;line-height:2.2;color:var(--muted2)">
    Loading...
  </div>
</div>
<div id="versionOverlay" onclick="toggleVersionPanel()" style="display:none;position:fixed;inset:0;z-index:499"></div>

<dialog class="sg-sheet sg-glass" id="sgSettings" aria-label="Settings">
  <h2 class="sg-card__title" style="margin-bottom:16px">Settings</h2>
  <label class="sg-label" for="sgGlassRange">Glass effect</label>
  <div style="display:flex;align-items:center;gap:12px;margin:6px 0 20px">
    <input class="sg-range" id="sgGlassRange" type="range" min="0" max="100" step="5" data-sg-glass>
    <output for="sgGlassRange" class="sg-num" style="min-width:4ch;text-align:right"></output>
  </div>
  <label class="sg-label" for="sgTheme">Appearance</label>
  <select id="sgTheme" data-sg-theme style="display:block;width:100%;min-height:44px;margin:6px 0 24px;border-radius:12px;border:1px solid var(--hairline);background:var(--card);color:var(--text);font:inherit;padding:0 12px">
    <option value="system">Match system</option>
    <option value="light">Light</option>
    <option value="dark">Dark</option>
  </select>
  <div class="sg-sheet__actions">
    <button class="sg-btn sg-btn--quiet" type="button" data-sg-close onclick="refreshData()">Refresh data</button>
    <a class="sg-btn sg-btn--quiet" href="/display">iPad display</a>
    <button class="sg-btn sg-btn--quiet" type="button" id="sgAppInfoBtn" data-build="__STRIDE_BUILD__" aria-expanded="false" aria-controls="sgAppInfo">App info · v<span id="sgVersion">__STRIDE_VER__</span> <span class="sg-sub" style="font-weight:500">· build __STRIDE_BUILD__</span></button>
    <dl class="sg-appinfo" id="sgAppInfo" hidden></dl>
    <a class="sg-btn sg-btn--quiet" href="/logout">Sign out</a>
  </div>
  <button class="sg-btn" type="button" data-sg-close style="width:100%">Done</button>
</dialog>
</body></html>"""


# ── Garmin recovery, readiness, daily brief ──────────────────────────────────
from garmin import routes as garmin_routes
from garmin.routes import garmin_bp, start_background_sync
app.register_blueprint(garmin_bp)


def _runna_week(monday):
    """Runna's planned runs for the plan week (cached; empty if not connected)."""
    events, status = _runna_events_cached(datetime.now())
    out = {}
    for ev in events:
        d = datetime.strptime(ev["date"], "%Y-%m-%d").date()
        if not (monday <= d < monday + timedelta(days=7)) or ev["day_type"] == "rest" or ev.get("completed"):
            continue
        minutes = round(ev["miles"] * 10.5) if ev.get("miles") else 45
        out.setdefault(ev["date"], []).append({
            "sport": "run", "title": ev["title"], "minutes": minutes, "source": "runna",
            "key": ev["day_type"] in ("hard", "long"),
        })
    return out


garmin_routes.EXTRA_PLANNED = _runna_week
import garmin.plan as _garmin_plan
_garmin_plan.EXTRA_PLANNED = _runna_week
garmin_routes.ON_REFRESH = lambda: _cache.pop("runna", None)


# ── Feature: race predictions & easy-pace check ──
# Logic lives in predict.py and runna_targets.py; these are the thin routes.
def _record_runna_targets(events, until):
    """Runna deletes a planned workout once it's done, so keep its target paces
    as they're seen. Called on every successful calendar fetch; never fails it."""
    try:
        import runna_targets
        runna_targets.record(STRIDE_DB, events, datetime.now().date(), until)
    except Exception:
        log.warning("Couldn't store Runna targets", exc_info=True)


def _goal_race():
    try:
        with open(os.path.join(DATA_DIR, "race.json")) as f:
            race = json.load(f)
        return race if isinstance(race, dict) and race.get("date") else None
    except (OSError, ValueError):
        return None


@app.route("/api/race/predictions")
def api_race_predictions():
    """Predicted 5K/10K/half/marathon times with their evidence, and the goal race's finish."""
    if not _get_token("access_token"): return jsonify({"error":"not authenticated"}), 401
    try:
        import predict
        from garmin.profile import hr_profile
        from garmin.sync import connect
        today = datetime.now().date()
        inputs = cache_get("race_predictions")
        if inputs is None:
            conn = connect(STRIDE_DB)
            try:
                hard_hr = predict.hard_hr_threshold(hr_profile(conn))
                rows = predict.load_garmin_rows(conn, today)
            finally:
                conn.close()
            inputs = {"runs": fetch_runs_only(), "rows": rows, "hard_hr": hard_hr}
            cache_set("race_predictions", inputs)
        return jsonify(predict.build(inputs["runs"], inputs["rows"], today=today,
                                     hard_hr=inputs["hard_hr"], race=_goal_race()))
    except Exception as e:
        return api_error(e)


@app.route("/api/runs/easy-check")
def api_easy_check():
    """Easy and long runs against the easy pace limit Runna gave when they were planned."""
    if not _get_token("access_token"): return jsonify({"error":"not authenticated"}), 401
    try:
        import runna_targets
        try:
            _, runna_status = _runna_events_cached(datetime.now())   # files away today's targets
        except Exception:
            log.warning("Runna calendar unavailable for the easy-pace check", exc_info=True)
            runna_status = "error"
        result = runna_targets.easy_check(runna_targets.load(STRIDE_DB), fetch_runs_only(),
                                          today=datetime.now().date(), tolerance=RUN_MATCH_TOLERANCE)
        result["runna_status"] = runna_status
        return jsonify(result)
    except Exception as e:
        return api_error(e)


# ── Feature: weather & bedtime ────────────────────────────────────────────────
def _feature_now():
    """Wall-clock time for the weather and bedtime cards (tests replace it)."""
    return datetime.now()


def _plan_days_ahead(conn, today):
    """Planned sessions (winter plan + Runna) for today and the next 6 days."""
    return _garmin_plan.week_status(conn, today=today, start=today)["days"]


def _todays_outdoor_run(day):
    """Today's still-to-do run from the plan, unless it's on the treadmill."""
    for s in day["sessions"]:
        if s.get("sport") == "run" and s.get("status") == "today" \
                and "treadmill" not in (s.get("title") or "").lower():
            return {"title": s.get("title"), "minutes": s.get("minutes"),
                    "source": s.get("source", "plan"), "key": bool(s.get("key"))}
    return None


@app.route("/api/weather/today")
def api_weather_today():
    """Run weather: best window to run outside, an hourly strip, what to wear and
    hazards (weather.py). {available: false, reason} when there's no location or
    Open-Meteo can't be reached."""
    if not _get_token("access_token"): return jsonify({"error":"not authenticated"}), 401
    try:
        import weather as weather_mod
        from garmin.sync import connect
        now = _feature_now()
        conn = connect(STRIDE_DB)
        try:
            loc = weather_mod.home_location(conn)
            run = None
            if loc:
                try:
                    run = _todays_outdoor_run(_plan_days_ahead(conn, now.date())[0])
                except Exception:
                    log.warning("weather: plan unavailable", exc_info=True)
        finally:
            conn.close()
        if not loc:
            return jsonify({"available": False, "reason": "no location"})
        raw = weather_mod.forecast(loc["lat"], loc["lon"])
        if not raw:
            return jsonify({"available": False, "reason": "forecast unavailable", "location": loc})
        return jsonify({"available": True, "location": loc, **weather_mod.report(raw, now, run=run)})
    except Exception as e:
        return api_error(e)


@app.route("/api/bedtime")
def api_bedtime():
    """Tonight's bedtime target from Garmin sleep history and tomorrow's plan
    (bedtime.py). {show: false, why} before mid-afternoon or without 3+ nights."""
    if not _get_token("access_token"): return jsonify({"error":"not authenticated"}), 401
    try:
        import bedtime as bedtime_mod
        from garmin.sync import connect
        now = _feature_now()
        conn = connect(STRIDE_DB)
        try:
            nights = bedtime_mod.recent_nights(conn, now.date())
            tomorrow = []
            if now.hour >= bedtime_mod.SHOW_FROM_HOUR:
                try:
                    tomorrow = [{**s, "day_type": _plan_day_type(s)}
                                for s in _plan_days_ahead(conn, now.date())[1]["sessions"]]
                except Exception:
                    log.warning("bedtime: plan unavailable", exc_info=True)
        finally:
            conn.close()
        return jsonify(bedtime_mod.target(nights, now, tomorrow))
    except Exception as e:
        return api_error(e)


# ── iPad display (glanceable view for a tablet on a stand) ────────────────────
def _display_payload():
    import display
    plan_days = []
    if _get_token("access_token"):
        try:
            plan_days, _, _ = build_plan_days(with_peloton=False)
        except Exception:
            log.warning("display: fuel plan unavailable", exc_info=True)
    today = datetime.now().date()
    try:
        extra = _runna_week(today - timedelta(days=today.weekday()))
    except Exception:
        extra = {}
    return display.display_data(STRIDE_DB, plan_days=plan_days, extra_planned=extra)


@app.route("/api/display")
def api_display():
    try:
        return jsonify(_display_payload())
    except Exception as e:
        return api_error(e)


@app.route("/display")
def display_page():
    import display
    return _bust(display.DISPLAY_PAGE)


@app.route("/display/lite")
def display_lite():
    """Plain HTML for very old iPads (iOS 5-10): refreshes itself (tiny ES3 script)."""
    import display
    try:
        return display.render_lite(_display_payload())
    except Exception:
        log.exception("display/lite failed")
        return ("<html><head><meta http-equiv='refresh' content='60'></head><body style='font-family:Helvetica'>"
                "<p>Stride is starting up. This page will retry in a minute.</p></body></html>"), 503


# ── Feature: year in review, month calendar, Siri ──
from concurrent.futures import ThreadPoolExecutor
from datetime import date as _date
import time as _time


def _merged_activities(strava, start, end):
    """Strava + Garmin-only activities between two dates (activity_log.merge)."""
    import activity_log
    from garmin.sync import connect
    lo, hi = str(start), str(end)
    picked = [a for a in strava if lo <= (a.get("start_date_local") or "")[:10] <= hi]
    rows = []
    try:
        conn = connect(STRIDE_DB)
        try:
            rows = activity_log.garmin_rows(conn, start, end)
        finally:
            conn.close()
    except Exception:  # noqa: BLE001 - Strava alone still gives a useful answer
        log.warning("Garmin activities unavailable", exc_info=True)
    return activity_log.merge(picked, rows)


def _refresh_autofill_quietly(conn):
    """Burn-focus auto-fill for the next 7 days, so these views match the Train strip."""
    try:
        garmin_routes.refresh_autofill(conn)
    except Exception:  # noqa: BLE001 - the stored plan is still fine to show
        log.warning("plan auto-fill unavailable", exc_info=True)


@app.route("/api/review/year")
def api_year_review():
    """?year=2026 (default this year): totals across every sport, vs the year before."""
    if not _get_token("access_token"): return jsonify({"error":"not authenticated"}), 401
    today = datetime.now().date()
    try:
        year = int(request.args.get("year") or today.year)
    except ValueError:
        return jsonify({"error": "year must be a number like 2026"}), 400
    if not 2000 <= year <= today.year:
        return jsonify({"error": f"year must be between 2000 and {today.year}"}), 400
    key = f"year_review:{year}:{today}"
    cached = cache_get(key)
    if cached:
        return jsonify(cached)
    try:
        import year_review
        strava = strava_activities()
        first = min(((a.get("start_date_local") or "")[:4] for a in strava if a.get("start_date_local")), default="")
        years = list(range(today.year, min(int(first) if first.isdigit() else today.year, today.year) - 1, -1))
        acts = _merged_activities(strava, _date(year - 1, 1, 1), _date(year, 12, 31))
        out = year_review.build(acts, year, today, years=years)
        cache_set(key, out)
        return jsonify(out)
    except Exception as e:
        return api_error(e)


@app.route("/api/health/report")
def api_health_report():
    """Last 4 weeks vs the 4 before, last night's warning signs, and your own patterns (health_report.py)."""
    if not _get_token("access_token"): return jsonify({"error":"not authenticated"}), 401
    try:
        import health_report as hr
        from garmin.sync import connect
        today = datetime.now().date()
        conn = connect(STRIDE_DB)
        try:
            rows = [dict(r) for r in conn.execute("SELECT * FROM recovery_daily WHERE date >= ? ORDER BY date",
                                                  (str(today - timedelta(days=365)),))]
            loads = {r[0]: r[1] or 0 for r in conn.execute("SELECT date, SUM(training_load) FROM garmin_activities GROUP BY date")}
        finally:
            conn.close()
        acts = _merged_activities(strava_activities(), today - timedelta(days=84), today)
        return jsonify({**hr.report(rows, acts, today), "signals": hr.signals(rows, loads, today),
                        "patterns": hr.patterns(rows, loads), "nights": len(rows)})
    except Exception as e:
        return api_error(e)


def _coach_context(day):
    """What the coach should know beyond recovery and training: the race, goals and
    food. Food stops at yesterday, so logging lunch doesn't trigger a new brief."""
    import fuel_lab
    import goals
    out = {}
    race = _goal_race()
    try:
        days_out = (datetime.strptime(race["date"], "%Y-%m-%d").date() - day).days if race else -1
        if days_out >= 0:
            out["race"] = {"name": race.get("name"), "distance": race.get("distance"), "days_out": days_out,
                           "goal_time_s": race.get("goal_s")}
    except (KeyError, TypeError, ValueError):
        pass
    try:
        stored = _read_json_list(_goals_path())
        if stored:
            acts = _merged_activities(strava_activities(), goals.history_start(day), day)
            conn = _fuel_conn()
            try:
                nights = [(r[0], r[1]) for r in conn.execute("SELECT date, sleep_seconds FROM recovery_daily WHERE date >= ?",
                                                             (str(day - timedelta(days=31)),))]
            finally:
                conn.close()
            got = [goals.progress(g, acts, nights, day) for g in stored if g.get("metric") in goals.METRICS]
            out["goals"] = [{k: p.get(k) for k in ("label", "period", "target", "unit", "value", "done", "days_left", "pace_diff", "starts_in")
                             if p.get(k) is not None} for p in got]
    except Exception:  # noqa: BLE001 - the brief is still useful without goals
        log.warning("coach: goals unavailable", exc_info=True)
    try:
        import health_report as hr
        conn = _fuel_conn()
        try:
            rows = [dict(r) for r in conn.execute("SELECT * FROM recovery_daily WHERE date >= ? ORDER BY date", (str(day - timedelta(days=31)),))]
            loads = {r[0]: r[1] or 0 for r in conn.execute("SELECT date, SUM(training_load) FROM garmin_activities GROUP BY date")}
        finally:
            conn.close()
        sig = hr.signals(rows, loads, day)
        if sig["active"]:   # so the brief agrees with the heads-up card on Today
            out["last_night_warning"] = {"readings": [s["text"] for s in sig["signals"]], "yesterday_was_a_hard_day": sig["after_hard_day"]}
    except Exception:  # noqa: BLE001
        log.warning("coach: signals unavailable", exc_info=True)
    try:
        conn = _fuel_conn()
        try:
            t = fuel_lab.trend(conn, day, 8)
        finally:
            conn.close()
        full = [d for d in t["days"] if d.get("pct") and not d["partial"] and d["date"] < str(day)]
        if full:
            out["food"] = {"full_days_logged_last_7": len(full), "typical_protein_pct_of_target": t["summary"]["protein_pct"],
                           "typical_carbs_pct_of_target": t["summary"]["carbs_pct"]}
            if full[-1]["date"] == str(day - timedelta(days=1)):
                out["food"]["yesterday"] = {"eaten": full[-1]["eaten"], "target": full[-1]["target"]}
    except Exception:  # noqa: BLE001
        log.warning("coach: food unavailable", exc_info=True)
    return out


from garmin import brief as garmin_brief
garmin_brief.EXTRA_CONTEXT = _coach_context


# ── Feature: Ask Stride (ask.py) ──
def _view_json(view, *args):
    """What one of the JSON routes above returns, as a dict, so Ask Stride and the
    pages always agree."""
    with app.test_request_context("/"):
        resp = app.make_response(view(*args))
    data = resp.get_json(silent=True)
    if resp.status_code >= 400 or not isinstance(data, dict):
        raise ValueError((data or {}).get("error") or "not available right now")
    return data


def _ask_sources():
    import ask
    from garmin.sync import connect

    def activities(start, end):
        strava = strava_activities()
        return _merged_activities(strava, start, end), {a["id"]: a for a in strava}
    return ask.Sources(connect=lambda: connect(STRIDE_DB), activities=activities,
                       run_detail=lambda run_id: _view_json(api_run, run_id)["summary"],
                       health=lambda: _view_json(api_health_report), predictions=lambda: _view_json(api_race_predictions),
                       context=_coach_context)


@app.route("/api/ask", methods=["POST"])
def api_ask():
    """{question, chat?} -> one JSON object per line as Claude looks things up and answers.
    JSON only, so another website can't post here and spend money."""
    if not _get_token("access_token"): return jsonify({"error": "not authenticated"}), 401
    if _cross_site() or not request.is_json:
        return jsonify({"error": "Ask from the Stride page."}), 403
    import ask
    try:
        body = _json_body()
        question = str(body.get("question") or "").strip()
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    if not question:
        return jsonify({"error": "Type a question first."}), 400
    if len(question) > ask.MAX_QUESTION:
        return jsonify({"error": f"That's too long. Keep it under {ask.MAX_QUESTION} characters."}), 400
    wanted = body.get("chat") if isinstance(body.get("chat"), str) else None
    chat, found = ask.open_chat(wanted)
    if not chat.lock.acquire(timeout=20):   # a stopped answer takes a moment to wind down
        return jsonify({"error": "Still answering your last question."}), 409

    def lines():
        try:
            if wanted and not found:
                yield _json_mod.dumps({"t": "forgot"}) + "\n"
            for event in ask.answer(chat, question, _ask_sources()):
                yield _json_mod.dumps(event) + "\n"
        finally:
            chat.lock.release()
    return app.response_class(lines(), mimetype="application/x-ndjson", headers={"Cache-Control": "no-store"})


@app.route("/api/ai/usage")
def api_ai_usage():
    """What Claude has cost today and this month, and the daily limit."""
    from garmin import claude
    return jsonify(claude.spent())


@app.route("/api/backups")
def api_backups():
    """When Stride last copied its data (backups.py)."""
    if not _get_token("access_token"): return jsonify({"error":"not authenticated"}), 401
    import backups
    have = backups.dates(HERE)
    return jsonify({"last": have[-1] if have else None, "count": len(have), "keep": backups.KEEP})


def _goals_path():
    return os.path.join(DATA_DIR, "goals.json")


@app.route("/api/goals", methods=["GET", "POST"])
def api_goals():
    """Goals with live progress; POST {metric, period, target, id?} adds or changes one (goals.py)."""
    if not _get_token("access_token"): return jsonify({"error":"not authenticated"}), 401
    import goals
    if request.method == "POST":
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            return jsonify({"error": "Send a goal as JSON."}), 400
        try:
            new = goals.clean(data)
            gid = int(data["id"]) if data.get("id") is not None else None
        except (TypeError, ValueError) as e:
            return jsonify({"error": str(e)}), 400
        try:
            with _data_lock:
                stored = _read_json_list(_goals_path())
                try:
                    stored = goals.upsert(stored, new, gid)
                except KeyError:
                    return jsonify({"error": "That goal is gone. Reload the page."}), 404
                except ValueError as e:
                    return jsonify({"error": str(e)}), 400
                _write_atomic(_goals_path(), json.dumps(stored, indent=2))
            return jsonify({"ok": True})
        except Exception as e:
            return api_error(e)
    try:
        from garmin.sync import connect
        today = datetime.now().date()
        with _data_lock:
            stored = _read_json_list(_goals_path())
        acts = _merged_activities(strava_activities(), goals.history_start(today), today)
        nights = []
        try:
            conn = connect(STRIDE_DB)
            try:
                nights = [(r[0], r[1]) for r in conn.execute(
                    "SELECT date, sleep_seconds FROM recovery_daily WHERE date >= ?", (str(today - timedelta(days=31)),))]
            finally:
                conn.close()
        except Exception:  # noqa: BLE001 - activity goals still work without sleep
            log.warning("goals: sleep unavailable", exc_info=True)
        return jsonify({
            "goals": [goals.progress(g, acts, nights, today) for g in stored if g.get("metric") in goals.METRICS],
            "usual": goals.usual(acts, nights, today),
            "year": today.year, "year_so_far": goals.year_so_far(acts, today),
            "metrics": [{"key": k, "label": m["label"], "unit": m["unit"], "periods": m["periods"]} for k, m in goals.METRICS.items()],
        })
    except Exception as e:
        return api_error(e)


@app.route("/api/goals/<int:goal_id>", methods=["DELETE"])
def api_goal_delete(goal_id):
    if not _get_token("access_token"): return jsonify({"error":"not authenticated"}), 401
    try:
        with _data_lock:
            stored = _read_json_list(_goals_path())
            _write_atomic(_goals_path(), json.dumps([g for g in stored if g.get("id") != goal_id], indent=2))
        return jsonify({"ok": True})
    except Exception as e:
        return api_error(e)


@app.route("/api/calendar/month")
def api_calendar_month():
    """?month=2026-12 (default this month): Monday-first weeks with done and planned sessions."""
    if not _get_token("access_token"): return jsonify({"error":"not authenticated"}), 401
    import month_calendar as mc
    from garmin import plan as gplan
    from garmin.sync import connect
    today = datetime.now().date()
    try:
        first = mc.parse_month(request.args.get("month"), today)
    except ValueError:
        return jsonify({"error": "month must look like 2026-12"}), 400
    try:
        start, end = mc.grid_bounds(first)
        acts = _merged_activities(strava_activities(), start, end)
        weeks = []
        conn = connect(STRIDE_DB)
        try:
            if start <= today + timedelta(days=7) and end >= today:
                _refresh_autofill_quietly(conn)     # same week as the Train strip
            for monday in mc.mondays(first):
                try:
                    extra = _runna_week(monday)
                except Exception:  # noqa: BLE001 - Runna is optional
                    extra = {}
                try:
                    weeks.append(gplan.week_status(conn, today, extra=extra, start=monday))
                except Exception:  # noqa: BLE001 - that week just shows no plan
                    log.warning("calendar: plan for week of %s unavailable", monday, exc_info=True)
        finally:
            conn.close()
        return jsonify(mc.build(first, today, acts, weeks))
    except Exception as e:
        return api_error(e)


SIRI_TTL = 180          # seconds a /api/today answer is reused
SIRI_WAIT = 6           # seconds to wait for Runna and the fuel plan before answering without them
_siri_pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="siri")
_siri_jobs = {}


def _siri_fuel():
    """Today's macro targets from build_plan_days (kept for CACHE_TTL)."""
    today = str(datetime.now().date())
    hit = cache_get("siri_fuel")
    if hit and hit["date"] == today:
        return hit["macros"]
    days, _, _ = build_plan_days(with_peloton=False)
    d = next((x for x in days if x.get("is_today")), None)
    macros = {**(d.get("macros") or {}), "day_type": d.get("day_type")} if d else None
    cache_set("siri_fuel", {"date": today, "macros": macros})
    return macros


def _siri_job(name, fn, *args):
    """Run fn in the background, reusing a run of the same job still in flight."""
    fut = _siri_jobs.get(name)
    if fut is None or fut.done():
        fut = _siri_jobs[name] = _siri_pool.submit(fn, *args)
    return fut


def _siri_wait(fut, deadline, default):
    try:
        return fut.result(timeout=max(0.1, deadline - _time.monotonic()))
    except Exception:  # noqa: BLE001 - slow or failed: answer without it
        return default


def _siri_match_today(conn, day, today):
    """Done/extras for today against Strava + Garmin, as the month calendar does
    (week_status only sees Garmin). Reads the local Strava store without syncing,
    so it stays fast; the fuel plan's build syncs it."""
    import activity_log, strava_store
    import month_calendar as mc
    try:
        stored = strava_store.activities(STRIDE_DB)
    except Exception:  # noqa: BLE001
        stored = []
    ds = str(today)
    picked = [a for a in stored if (a.get("start_date_local") or "")[:10] == ds]
    acts = activity_log.merge(picked, activity_log.garmin_rows(conn, today, today))
    day["sessions"], used = mc.match_day(day["sessions"], acts, today, today)
    day["extras"] = [{"label": a["label"], "minutes": a["minutes"], "time": a["time"]}
                     for a in map(mc.describe, (x for x in acts if id(x) not in used))]


def _siri_payload():
    """Everything /api/today.txt|json says. Each piece degrades on its own."""
    import siri
    from garmin import plan as gplan, readiness
    from garmin.sync import connect
    today = datetime.now().date()
    hit = _cache.get("siri_today")
    if hit and hit["val"]["date"] == str(today) and (datetime.now() - hit["ts"]).total_seconds() < SIRI_TTL:
        return hit["val"]
    deadline = _time.monotonic() + SIRI_WAIT
    fuel_job = _siri_job("fuel", _siri_fuel)
    runna_job = _siri_job("runna", _runna_week, today)
    rd = rec = days = None
    try:
        conn = connect(STRIDE_DB)
        try:
            try:
                rd = readiness.compute(conn, today).as_dict()
            except Exception:  # noqa: BLE001
                log.warning("siri: readiness unavailable", exc_info=True)
            row = conn.execute("SELECT sleep_seconds, sleep_score FROM recovery_daily WHERE date=?",
                               (str(today),)).fetchone()
            rec = dict(row) if row else None
            extra = _siri_wait(runna_job, deadline, {}) or {}
            _refresh_autofill_quietly(conn)
            try:
                days = gplan.week_status(conn, today, extra=extra, start=today)["days"]
                _siri_match_today(conn, days[0], today)
            except Exception:  # noqa: BLE001
                log.warning("siri: plan unavailable", exc_info=True)
        finally:
            conn.close()
    except Exception:  # noqa: BLE001
        log.warning("siri: Garmin database unavailable", exc_info=True)
    fuel = _siri_wait(fuel_job, deadline, None)
    out = siri.payload(today, rd, rec, days, fuel)
    if fuel is not None and days is not None:     # a partial answer isn't reused
        cache_set("siri_today", out)
    return out


@app.route("/api/today.json")
def api_today_json():
    """Today for Shortcuts: date, readiness, sleep, sessions, tomorrow, fuel (any may be null)."""
    import siri
    if not _get_token("access_token"): return jsonify({"error":"not authenticated"}), 401
    try:
        return jsonify(_siri_payload())
    except Exception:  # noqa: BLE001 - never a 500 for a Shortcut
        log.exception("today.json failed")
        return jsonify(siri.payload(datetime.now().date()))


@app.route("/api/today.txt")
def api_today_txt():
    """Today in a few short lines, for Siri to read aloud or a Shortcuts widget."""
    import siri
    if not _get_token("access_token"):
        return app.response_class("Stride isn't signed in to Strava.\n", status=401, mimetype="text/plain")
    try:
        text = siri.to_text(_siri_payload())
    except Exception:  # noqa: BLE001 - never a 500 for a Shortcut
        log.exception("today.txt failed")
        text = siri.to_text(siri.payload(datetime.now().date()))
    return app.response_class(text, mimetype="text/plain")


if __name__ == "__main__":
    # STRIDE_NO_SYNC=1 skips the Garmin background sync, for a second copy (e.g. a
    # test server on another port) sharing the same database
    if not _read_env("STRIDE_NO_SYNC"):
        start_background_sync()
        import backups
        backups.start(HERE, STRIDE_DB)
    if not CLIENT_ID() or not CLIENT_SECRET():
        print("\n⚠️  Set STRAVA_CLIENT_ID and STRAVA_CLIENT_SECRET in .env\n")
    app.run(debug=False, host="0.0.0.0", port=int(_read_env("STRIDE_PORT") or 5000))
