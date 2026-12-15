/* Stride Readiness card.
   Reads /api/recovery/today, /api/recovery/history and /api/brief/today
   (garmin/routes.py). stride-shell.js calls StrideReady.load(plannedTitle)
   once it knows today's planned session, so the brief can reference it. */
(function () {
  "use strict";

  var CALL_LABEL = { go: "Go", reduce: "Go easy", rest: "Rest", unknown: "No data" };
  var SPARK_DAYS = 14;
  var SVGNS = "http://www.w3.org/2000/svg";

  // Each tile: how to read the value, format it, and whether "up" is good.
  var METRICS = [
    { key: "hrv_last_night", label: "HRV", unit: "ms", upGood: true,
      fmt: function (v) { return String(Math.round(v)); },
      note: function (row) {
        if (row.hrv_baseline_low && row.hrv_baseline_high) return "baseline " + row.hrv_baseline_low + "–" + row.hrv_baseline_high;
        return row.hrv_status ? String(row.hrv_status).toLowerCase() : null;
      } },
    { key: "sleep_seconds", label: "Sleep", unit: "", upGood: true,
      fmt: function (v) { var m = Math.round(v / 60); return Math.floor(m / 60) + "h " + String(m % 60).padStart(2, "0") + "m"; },
      deltaFmt: function (d) { return Math.round(d / 60) + " min"; },
      note: function (row) { return row.sleep_score != null ? "score " + row.sleep_score : null; } },
    { key: "resting_hr", label: "Resting HR", unit: "bpm", upGood: false,
      fmt: function (v) { return String(Math.round(v)); } },
    { key: "bb_max", label: "Body Battery", unit: "", upGood: true,
      fmt: function (v) { return String(Math.round(v)); },
      note: function (row) { return row.bb_charged != null ? "charged +" + row.bb_charged : null; } }
  ];

  var state = { planned: null, plannedKnown: false, history: [], today: null, dataReady: false, briefStarted: false };

  function $(id) { return document.getElementById(id); }
  function el(tag, cls, text) {
    var n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text != null) n.textContent = text;
    return n;
  }
  function svg(tag, attrs) {
    var n = document.createElementNS(SVGNS, tag);
    for (var k in attrs) n.setAttribute(k, attrs[k]);
    return n;
  }
  function getJSON(url, opts) {
    return fetch(url, Object.assign({ credentials: "same-origin" }, opts || {}))
      .then(function (r) { return r.ok ? r.json() : Promise.reject(r.status); });
  }
  function shortDate(iso) {
    var d = new Date(iso + "T12:00:00");
    return d.toLocaleDateString(undefined, { month: "short", day: "numeric" });
  }
  function mean(arr) { return arr.reduce(function (a, b) { return a + b; }, 0) / arr.length; }

  // ---------- Sparkline with hover / keyboard readout ----------
  function sparkline(tile, metric, rows) {
    var pts = rows.slice(-SPARK_DAYS).map(function (r) { return { date: r.date, v: r[metric.key] }; });
    var vals = pts.filter(function (p) { return p.v != null; }).map(function (p) { return p.v; });
    if (vals.length < 2) return;

    var host = el("div");
    host.style.position = "relative";
    tile.appendChild(host);
    var W = Math.max(120, tile.clientWidth - 28), H = 40, pad = 5;
    var lo = Math.min.apply(null, vals), hi = Math.max.apply(null, vals);
    if (hi === lo) { hi += 1; lo -= 1; }
    var x = function (i) { return pad + (i * (W - 2 * pad)) / Math.max(1, pts.length - 1); };
    var y = function (v) { return pad + (H - 2 * pad) * (1 - (v - lo) / (hi - lo)); };

    var s = svg("svg", { "class": "sg-spark", viewBox: "0 0 " + W + " " + H, width: W, height: H,
      tabindex: "0", role: "img",
      "aria-label": metric.label + ", last " + pts.length + " days, from " + metric.fmt(Math.min.apply(null, vals)) +
        " to " + metric.fmt(Math.max.apply(null, vals)) + (metric.unit ? " " + metric.unit : "") });

    var avg = mean(vals);
    s.appendChild(svg("line", { "class": "sg-spark__base", x1: pad, x2: W - pad, y1: y(avg), y2: y(avg) }));

    // Break the line where a day is missing
    var d = "", pen = false;
    pts.forEach(function (p, i) {
      if (p.v == null) { pen = false; return; }
      d += (pen ? "L" : "M") + x(i).toFixed(1) + " " + y(p.v).toFixed(1) + " ";
      pen = true;
    });
    s.appendChild(svg("path", { "class": "sg-spark__line", d: d }));

    var lastIdx = -1;
    for (var i = pts.length - 1; i >= 0; i--) if (pts[i].v != null) { lastIdx = i; break; }
    s.appendChild(svg("circle", { "class": "sg-spark__last", cx: x(lastIdx), cy: y(pts[lastIdx].v), r: 4 }));

    var hair = svg("line", { "class": "sg-spark__hair", y1: 0, y2: H, visibility: "hidden" });
    var dot = svg("circle", { "class": "sg-spark__dot", r: 4, visibility: "hidden" });
    s.appendChild(hair); s.appendChild(dot);
    var tip = el("div", "sg-spark__tip"); tip.hidden = true;
    tile.appendChild(tip);

    var cur = lastIdx;
    function show(idx) {
      cur = Math.max(0, Math.min(pts.length - 1, idx));
      var p = pts[cur];
      hair.setAttribute("x1", x(cur)); hair.setAttribute("x2", x(cur)); hair.setAttribute("visibility", "visible");
      tip.textContent = "";
      var b = el("b", null, p.v == null ? "—" : metric.fmt(p.v) + (metric.unit ? " " + metric.unit : ""));
      tip.appendChild(b); tip.appendChild(document.createTextNode(shortDate(p.date)));
      tip.hidden = false;
      if (p.v == null) { dot.setAttribute("visibility", "hidden"); return; }
      dot.setAttribute("cx", x(cur)); dot.setAttribute("cy", y(p.v)); dot.setAttribute("visibility", "visible");
    }
    function hide() { hair.setAttribute("visibility", "hidden"); dot.setAttribute("visibility", "hidden"); tip.hidden = true; }

    s.addEventListener("pointermove", function (e) {
      var r = s.getBoundingClientRect();
      var px = ((e.clientX - r.left) / r.width) * W;
      show(Math.round(((px - pad) / (W - 2 * pad)) * (pts.length - 1)));
    });
    s.addEventListener("pointerleave", hide);
    s.addEventListener("focus", function () { show(lastIdx); });
    s.addEventListener("blur", hide);
    s.addEventListener("keydown", function (e) {
      if (e.key === "ArrowLeft") { show(cur - 1); e.preventDefault(); }
      if (e.key === "ArrowRight") { show(cur + 1); e.preventDefault(); }
    });
    host.appendChild(s);
  }

  // ---------- Tiles ----------
  function renderTiles(today, history) {
    var wrap = $("sgReadyTiles");
    wrap.textContent = "";
    var past = history.filter(function (r) { return r.date < today.date; }).slice(-30);

    METRICS.forEach(function (m) {
      var v = today[m.key];
      var tile = el("div", "sg-mtile");
      tile.appendChild(el("span", "sg-label", m.label));

      var val = el("div", "sg-mtile__value", v == null ? "—" : m.fmt(v));
      if (v != null && m.unit) val.appendChild(el("span", "sg-mtile__unit", m.unit));
      tile.appendChild(val);

      var line = el("div", "sg-mtile__delta");
      var prior = past.map(function (r) { return r[m.key]; }).filter(function (x) { return x != null; });
      if (v != null && prior.length >= 5) {
        var delta = v - mean(prior);
        var scale = m.key === "sleep_seconds" ? 600 : 1;            // ignore < 10 min / < 1 unit
        if (Math.abs(delta) >= scale) {
          var good = (delta > 0) === m.upGood;
          var txt = (delta > 0 ? "▲ +" : "▼ −") + (m.deltaFmt ? m.deltaFmt(Math.abs(delta)) : Math.round(Math.abs(delta)));
          line.appendChild(el("b", good ? "is-good" : "is-bad", txt));
          line.appendChild(document.createTextNode(" vs 30-day avg"));
        } else {
          line.appendChild(document.createTextNode("At your 30-day avg"));
        }
      } else {
        var note = m.note && m.note(today);
        line.textContent = note || (v == null ? "Not reported today" : "Building baseline");
      }
      if (m.note && prior.length >= 5 && m.note(today)) line.title = m.note(today);
      tile.appendChild(line);

      wrap.appendChild(tile);
      sparkline(tile, m, history.concat(history.some(function (r) { return r.date === today.date; }) ? [] : [today]));
    });
  }

  // ---------- Score / call ----------
  function renderReadiness(r) {
    var card = $("sgReady");
    card.dataset.call = r.call || "unknown";
    $("sgReadyCall").textContent = CALL_LABEL[r.call] || "No data";
    $("sgReadyScore").textContent = r.score == null ? "—" : r.score;
    var meter = $("sgReadyMeter");
    meter.setAttribute("aria-valuenow", r.score == null ? 0 : r.score);
    meter.firstElementChild.style.width = (r.score || 0) + "%";

    var list = $("sgReadyReasons");
    list.textContent = "";
    (r.reasons || []).filter(function (t) { return t.charAt(0) !== "("; })
      .forEach(function (t) { list.appendChild(el("li", null, t)); });
  }

  function renderEmpty(sync) {
    var card = $("sgReady");
    card.classList.add("is-empty");
    card.dataset.call = "unknown";
    $("sgReadyCall").textContent = "No data";
    var box = $("sgReadyEmpty");
    box.textContent = "";
    var err = sync && sync.error;
    if (err && /not set/i.test(err)) {
      box.appendChild(el("p", null, "Connect Garmin to see readiness and your daily brief."));
      var p = el("p", "sg-sub");
      p.appendChild(document.createTextNode("Create a personal API key in Garmin Connect, add it to "));
      p.appendChild(el("code", null, "GARMIN_PERSONAL_API_KEY"));
      p.appendChild(document.createTextNode(" in .env, then restart Stride."));
      box.appendChild(p);
    } else if (err) {
      box.appendChild(el("p", null, "Garmin sync failed."));
      box.appendChild(el("p", "sg-sub", err));
    } else {
      box.appendChild(el("p", null, "Waiting for today's Garmin data."));
      box.appendChild(el("p", "sg-sub", "Sync your watch, then tap ↻."));
    }
  }

  // ---------- Brief ----------
  function renderBrief(b) {
    var box = $("sgBrief");
    box.classList.remove("is-pending");
    var lines = String(b.text || "").split(/\n+/).map(function (s) { return s.trim(); }).filter(Boolean);
    var head = lines.shift() || "";
    var body = lines.join(" ");
    if (b.source !== "ai") {           // rules text is one paragraph; split off the call
      var m = head.match(/^([^.]+\.)\s*(.*)$/);
      if (m) { head = m[1]; body = m[2] + (body ? " " + body : ""); }
    }
    $("sgBriefHead").textContent = head;
    $("sgBriefBody").textContent = body;
    $("sgBriefSource").textContent = b.source === "ai" ? "Coach brief · AI" : "Coach brief · rules-based";
  }

  function loadBrief(force) {
    var box = $("sgBrief");
    box.classList.add("is-pending");
    $("sgBriefHead").textContent = "Writing today's brief…";
    $("sgBriefBody").textContent = "";
    var q = [];
    if (state.planned) q.push("planned=" + encodeURIComponent(state.planned));
    if (force) q.push("force=1");
    return getJSON("/api/brief/today" + (q.length ? "?" + q.join("&") : ""))
      .then(renderBrief)
      .catch(function () {
        box.classList.remove("is-pending");
        $("sgBriefHead").textContent = "Brief unavailable right now.";
      });
  }

  // ---------- Load ----------
  // Recovery data loads right away. The brief waits for stride-shell to report
  // today's planned session (or 10s), so it's generated once with full context.
  function loadData() {
    if (!$("sgReady")) return Promise.resolve();
    var card = $("sgReady");
    card.classList.add("is-loading");
    return Promise.all([
      getJSON("/api/recovery/today"),
      getJSON("/api/recovery/history?days=45").catch(function () { return []; })
    ]).then(function (res) {
      var data = res[0], history = res[1] || [];
      state.history = history;
      state.today = data.today;
      card.classList.remove("is-loading");
      var foot = $("sgReadyFoot");
      foot.textContent = data.sync && data.sync.last_sync
        ? "Garmin synced " + new Date(data.sync.last_sync).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" })
        : "";
      if (!data.today) { renderEmpty(data.sync); return; }
      card.classList.remove("is-empty");
      renderReadiness(data.readiness);
      renderTiles(data.today, history);
      state.dataReady = true;
      maybeBrief();
    }).catch(function () {
      card.classList.remove("is-loading");
      renderEmpty({ error: "Couldn't reach Stride's recovery API." });
    });
  }

  function maybeBrief() {
    if (!state.dataReady || state.briefStarted || !state.plannedKnown) return;
    state.briefStarted = true;
    loadBrief(false);
  }

  // Called by stride-shell with today's calendar session (or null)
  function setPlanned(planned) {
    state.planned = planned || null;
    state.plannedKnown = true;
    maybeBrief();
  }

  function syncNow() {
    var btn = $("sgReadySync");
    btn.setAttribute("aria-busy", "true"); btn.disabled = true;
    getJSON("/api/garmin/sync?days=3", { method: "POST" })
      .catch(function () {})
      .then(function () { state.briefStarted = false; state.plannedKnown = true; return loadData(); })
      .then(function () { btn.removeAttribute("aria-busy"); btn.disabled = false; });
  }

  var resizeTimer;
  function init() {
    var btn = $("sgReadySync");
    if (btn) btn.addEventListener("click", syncNow);
    window.addEventListener("resize", function () {
      clearTimeout(resizeTimer);
      resizeTimer = setTimeout(function () {
        if (state.today && !$("sgReady").classList.contains("is-empty")) renderTiles(state.today, state.history);
      }, 250);
    });
    loadData();
    setTimeout(function () { if (!state.plannedKnown) setPlanned(null); }, 10000);
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init);
  else init();

  window.StrideReady = { load: setPlanned, reload: loadData, sync: syncNow, refreshBrief: function () { return loadBrief(true); } };
})();
