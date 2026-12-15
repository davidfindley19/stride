/* Stride athlete views:
   - Overview "This week" card: every sport, plan progress, time, load, intensity.
   - Stats > Recovery: HRV vs baseline, sleep stages, resting HR, Body Battery,
     Fitness Age, and plain-language "what changed" notes.
   Data comes from the Garmin routes (garmin/routes.py). Charts use the page's Chart.js. */
(function () {
  "use strict";

  function $(id) { return document.getElementById(id); }
  function el(tag, cls, text) { var n = document.createElement(tag); if (cls) n.className = cls; if (text != null) n.textContent = text; return n; }
  function getJSON(url) { return fetch(url, { credentials: "same-origin" }).then(function (r) { return r.ok ? r.json() : Promise.reject(r.status); }); }
  function css(name) { return getComputedStyle(document.documentElement).getPropertyValue(name).trim(); }
  function fmtMin(m) { m = Math.round(m || 0); return m >= 60 ? Math.floor(m / 60) + "h " + String(m % 60).padStart(2, "0") + "m" : m + " min"; }
  function hm(sec) { var m = Math.round((sec || 0) / 60); return Math.floor(m / 60) + "h " + String(m % 60).padStart(2, "0") + "m"; }
  function fmtDate(iso, o) { return new Date(iso + "T12:00:00").toLocaleDateString(undefined, o || { month: "short", day: "numeric" }); }
  function avg(a) { a = a.filter(function (x) { return x != null; }); return a.length ? a.reduce(function (s, x) { return s + x; }, 0) / a.length : null; }
  function round(x, d) { if (x == null) return null; var f = Math.pow(10, d || 0); return Math.round(x * f) / f; }

  // ---------------- Overview: This week ----------------
  var STATUS_ICON = { done: "✓", swapped: "⇄", missed: "✕", skipped: "–", today: "●", upcoming: "○" };

  function weekTile(label, value, sub, subCls) {
    var t = el("div", "sg-stat");
    t.appendChild(el("span", "sg-label", label));
    t.appendChild(el("span", "sg-stat__value", value));
    var s = el("span", "sg-wk__sub" + (subCls ? " " + subCls : ""), sub || "");
    t.appendChild(s);
    return t;
  }

  function renderWeek(ws, vol, load, zones) {
    var card = $("sgWeek");
    if (!card) return;
    // Day strip
    var strip = $("sgWeekDays");
    strip.textContent = "";
    ws.days.forEach(function (d) {
      var c = el("div", "sg-wkday" + (d.is_today ? " is-today" : ""));
      c.appendChild(el("span", "sg-wkday__dow", d.is_today ? "Today" : d.dow));
      var dots = el("div", "sg-wkday__dots");
      var items = d.sessions.map(function (s) { return { sport: s.status === "swapped" && s.actual ? s.actual.sport : s.sport, status: s.status, title: s.title }; })
        .concat(d.extras.map(function (a) { return { sport: a.sport, status: "done", title: a.label + " " + fmtMin(a.minutes) }; }));
      if (!items.length) dots.appendChild(el("span", "sg-wkday__rest", "rest"));
      items.forEach(function (it) {
        var dot = el("span", "sg-wkdot is-" + it.status);
        dot.dataset.sport = it.sport;
        dot.title = it.title + " · " + it.status;
        dots.appendChild(dot);
      });
      c.appendChild(dots);
      c.setAttribute("aria-label", d.dow + ": " + (items.map(function (i) { return i.title + " " + i.status; }).join(", ") || "rest"));
      strip.appendChild(c);
    });

    // Tiles
    var tiles = $("sgWeekTiles");
    tiles.textContent = "";
    var weeks = (vol && vol.weeks) || [];
    var cur = weeks[weeks.length - 1] || { total: 0 }, prev = weeks[weeks.length - 2] || { total: 0 };
    var delta = cur.total - prev.total;
    tiles.appendChild(weekTile("Training time", fmtMin(cur.total),
      prev.total ? (delta >= 0 ? "▲ " : "▼ ") + fmtMin(Math.abs(delta)) + " vs last week (" + fmtMin(prev.total) + ")" : "last week: none"));
    tiles.appendChild(weekTile("Plan", ws.total ? ws.completed + " of " + ws.total : "—",
      ws.key_total ? ws.key_done + " of " + ws.key_total + " key sessions" : "no plan this week"));
    var loadNote = { steady: "steady vs 4-week avg", ramping: "ramping fast: ease off", easing: "below 4-week avg", building: "baseline building" }[load.status] || "";
    tiles.appendChild(weekTile("7-day load", load.acute != null ? String(Math.round(load.acute)) : "—", loadNote, load.status === "ramping" ? "is-warn" : ""));
    var e = zones && zones.easy_pct;
    tiles.appendChild(weekTile("Intensity", e != null ? e + "% easy" : "—",
      e == null ? "no heart-rate data yet" : e >= 75 ? "on target (~80%)" : "aim for ~80% easy", e != null && e < 60 ? "is-warn" : ""));
  }

  function loadWeek() {
    if (!$("sgWeek")) return;
    Promise.all([
      getJSON("/api/plan/week"),
      getJSON("/api/training/volume?weeks=2").catch(function () { return null; }),
      getJSON("/api/training/load?days=14").catch(function () { return {}; }),
      getJSON("/api/hr/zones?weeks=1").catch(function () { return null; })
    ]).then(function (r) { renderWeek(r[0], r[1], r[2], r[3]); })
      .catch(function () { $("sgWeekTiles").textContent = "Weekly summary unavailable."; });
  }

  // ---------------- Stats: Recovery ----------------
  var charts = {}, recState = { days: 90, rows: null, profile: null };

  function chartBase() {
    var sub = css("--sub"), hair = css("--hairline");
    return {
      responsive: true, maintainAspectRatio: false, animation: false,
      interaction: { mode: "index", intersect: false },
      plugins: { legend: { display: false }, tooltip: {
        backgroundColor: css("--card"), titleColor: css("--text"), bodyColor: css("--text"),
        borderColor: hair, borderWidth: 1, padding: 10, cornerRadius: 10, boxPadding: 4, usePointStyle: true } },
      scales: {
        x: { grid: { display: false }, border: { color: hair }, ticks: { color: sub, maxRotation: 0, autoSkip: true, maxTicksLimit: 6 } },
        y: { beginAtZero: false, grid: { color: hair }, border: { display: false }, ticks: { color: sub, maxTicksLimit: 5 } }
      }
    };
  }
  function draw(id, cfg) { if (charts[id]) charts[id].destroy(); var c = $(id); if (c) charts[id] = new Chart(c, cfg); }
  function rolling(vals, n) {
    return vals.map(function (_, i) { var w = vals.slice(Math.max(0, i - n + 1), i + 1).filter(function (v) { return v != null; }); return w.length >= Math.min(3, n) ? round(avg(w), 1) : null; });
  }

  function recTile(label, value, unit, sub, subCls) {
    var t = el("div", "sg-card sg-rtile");
    t.appendChild(el("span", "sg-label", label));
    var v = el("div", "sg-rtile__value", value);
    if (unit) v.appendChild(el("span", "sg-mtile__unit", unit));
    t.appendChild(v);
    t.appendChild(el("div", "sg-rtile__sub" + (subCls ? " " + subCls : ""), sub || ""));
    return t;
  }

  function insights(rows) {
    var out = [];
    var last7 = rows.slice(-7), prior = rows.slice(-37, -7);
    function cmp(key) { return { now: avg(last7.map(function (r) { return r[key]; })), before: avg(prior.map(function (r) { return r[key]; })) }; }
    var hrv = cmp("hrv_last_night"), rhr = cmp("resting_hr"), sl = cmp("sleep_seconds"), bb = cmp("bb_max");
    var latest = rows[rows.length - 1] || {};
    if (hrv.now != null && latest.hrv_baseline_low) {
      if (hrv.now < latest.hrv_baseline_low) out.push(["warn", "HRV has averaged " + round(hrv.now, 1) + " ms this week, " + (latest.hrv_baseline_low - hrv.now < 3 ? "just under" : "below") + " your " + latest.hrv_baseline_low + "–" + latest.hrv_baseline_high + " ms baseline. That usually means accumulated stress (training, sleep, illness, alcohol). Keep intensity low until it rebounds."]);
      else out.push(["good", "HRV is inside your baseline (" + Math.round(hrv.now) + " ms this week vs " + latest.hrv_baseline_low + "–" + latest.hrv_baseline_high + " ms). Your body is absorbing the training."]);
    }
    var h30 = avg(rows.slice(-30).map(function (r) { return r.hrv_last_night; })), h90 = avg(rows.slice(-90, -30).map(function (r) { return r.hrv_last_night; }));
    if (h30 != null && h90 != null && Math.abs(h30 - h90) / h90 >= 0.07) {
      out.push([h30 < h90 ? "warn" : "good", "Over the last month HRV is " + (h30 < h90 ? "down " : "up ") + Math.round(Math.abs(h30 - h90) / h90 * 100) + "% from the two months before (" + Math.round(h30) + " vs " + Math.round(h90) + " ms)." + (h30 < h90 ? " A sustained slide is worth a lighter week." : "")]);
    }
    if (rhr.now != null && rhr.before != null && Math.abs(rhr.now - rhr.before) >= 2) {
      out.push([rhr.now > rhr.before ? "warn" : "good", "Resting HR is " + (rhr.now > rhr.before ? "up " : "down ") + Math.abs(round(rhr.now - rhr.before, 1)) + " bpm vs the previous month (" + round(rhr.now, 1) + " vs " + round(rhr.before, 1) + ")." + (rhr.now > rhr.before ? " A rising resting HR is an early fatigue signal." : " A falling resting HR usually tracks improving fitness.")]);
    }
    if (sl.now != null) {
      var h = sl.now / 3600;
      if (h < 7) out.push(["warn", "You're averaging " + hm(sl.now) + " of sleep this week. Under 7 hours slows recovery and blunts adaptation; even 30 extra minutes helps."]);
      else out.push(["good", "Sleep is averaging " + hm(sl.now) + " this week" + (sl.before ? " (" + hm(sl.before) + " before)" : "") + "."]);
    }
    if (bb.now != null && bb.now < 60) out.push(["warn", "Body Battery is only peaking around " + Math.round(bb.now) + " lately, so you're starting days partly drained. More sleep or a lighter day will help it recharge."]);
    return out;
  }

  function renderRecovery() {
    var rows = recState.rows || [], prof = recState.profile || {};
    var root = $("sgRec");
    if (!root) return;
    if (!rows.length) { $("sgRecTiles").textContent = "No Garmin recovery data yet."; return; }
    var latest = rows[rows.length - 1], last7 = rows.slice(-7), prior = rows.slice(-37, -7);

    // Tiles
    var tiles = $("sgRecTiles"); tiles.textContent = "";
    var fa = prof.fitness_age;
    if (fa) {
      var diff = fa.chronological_age != null ? round(fa.chronological_age - fa.fitness_age, 1) : null;
      tiles.appendChild(recTile("Fitness age", String(fa.fitness_age), "", diff != null ? (diff >= 0 ? diff + " years younger than your age" : Math.abs(diff) + " years older than your age") + (fa.achievable ? " · achievable " + fa.achievable : "") : "", diff != null && diff >= 0 ? "is-good" : ""));
    }
    var hrv7 = avg(last7.map(function (r) { return r.hrv_last_night; }));
    var inBand = hrv7 != null && latest.hrv_baseline_low && hrv7 >= latest.hrv_baseline_low;
    tiles.appendChild(recTile("HRV · 7-night avg", hrv7 != null ? String(round(hrv7, hrv7 < 100 ? 1 : 0)) : "—", "ms", latest.hrv_baseline_low ? "baseline " + latest.hrv_baseline_low + "–" + latest.hrv_baseline_high + " · " + (inBand ? "in range" : "below") : (latest.hrv_status || "").toLowerCase(), inBand ? "is-good" : "is-warn"));
    var sl7 = avg(last7.map(function (r) { return r.sleep_seconds; })), sc7 = avg(last7.map(function (r) { return r.sleep_score; }));
    tiles.appendChild(recTile("Sleep · 7-night avg", sl7 ? hm(sl7) : "—", "", sc7 ? "avg score " + Math.round(sc7) : "", sl7 && sl7 < 7 * 3600 ? "is-warn" : ""));
    var r7 = avg(last7.map(function (r) { return r.resting_hr; })), r30 = avg(prior.map(function (r) { return r.resting_hr; }));
    tiles.appendChild(recTile("Resting HR · 7-day avg", r7 ? String(round(r7, 1)) : "—", "bpm", r30 ? (r7 - r30 >= 0 ? "+" : "−") + Math.abs(round(r7 - r30, 1)) + " vs prior month" : "", r30 && r7 - r30 >= 2 ? "is-warn" : r30 && r7 - r30 <= -1 ? "is-good" : ""));

    // What changed
    var list = $("sgRecNotes"); list.textContent = "";
    insights(rows).forEach(function (n) { var li = el("li", "is-" + n[0], n[1]); list.appendChild(li); });

    var days = rows.slice(-recState.days);
    var labels = days.map(function (r) { return fmtDate(r.date); });
    var accent = css("--viz-run") || "#2a78d6", ctx = css("--viz-context") || "#8E8E93";
    var base = chartBase();

    // HRV: baseline band + nightly + 7-day average
    var hrv = days.map(function (r) { return r.hrv_last_night; });
    var hrvCfg = chartBase();
    hrvCfg.plugins.tooltip.callbacks = { label: function (c) { return c.dataset.label && c.parsed.y != null ? " " + c.dataset.label + ": " + Math.round(c.parsed.y) + " ms" : null; } };
    var bandFill = css("--ready-go") ? "rgba(52,199,89,.14)" : "rgba(52,199,89,.14)";
    draw("sgRecHrv", { type: "line", data: { labels: labels, datasets: [
      { label: "", data: days.map(function (r) { return r.hrv_baseline_low; }), borderWidth: 0, pointRadius: 0, fill: false },
      { label: "Baseline", data: days.map(function (r) { return r.hrv_baseline_high; }), borderWidth: 0, pointRadius: 0, backgroundColor: bandFill, fill: "-1" },
      { label: "Nightly", data: hrv, borderColor: ctx, backgroundColor: ctx, borderWidth: 1, pointRadius: 2, pointHoverRadius: 4, showLine: false },
      { label: "7-night avg", data: rolling(hrv, 7), borderColor: accent, backgroundColor: accent, borderWidth: 2, pointRadius: 0, pointHoverRadius: 4, tension: .3 }
    ] }, options: hrvCfg });

    // Sleep stages (hours), last N nights
    var sdays = days.slice(-Math.min(recState.days, 45));
    var dark = matchMedia("(prefers-color-scheme: dark)").matches && document.documentElement.dataset.theme !== "light" || document.documentElement.dataset.theme === "dark";
    var stageColors = dark ? ["#2a5fbd", "#5f97e0", "#c25aa3"] : ["#1d4f91", "#4f8fe6", "#c2549f"];
    var stages = [["Deep", "deep_seconds"], ["Light", "light_seconds"], ["REM", "rem_seconds"]];
    var sleepCfg = chartBase();
    sleepCfg.scales.x.stacked = true; sleepCfg.scales.y.stacked = true; sleepCfg.scales.y.beginAtZero = true;
    sleepCfg.scales.y.ticks.callback = function (v) { return v + "h"; };
    sleepCfg.plugins.tooltip.callbacks = {
      label: function (c) { return " " + c.dataset.label + ": " + hm(c.parsed.y * 3600); },
      footer: function (items) { var r = sdays[items[0].dataIndex]; return "Total " + hm(r.sleep_seconds) + (r.awake_seconds ? " · awake " + Math.round(r.awake_seconds / 60) + " min" : "") + (r.sleep_score ? " · score " + r.sleep_score : ""); }
    };
    var surface = css("--card");
    draw("sgRecSleep", { type: "bar", data: { labels: sdays.map(function (r) { return fmtDate(r.date); }), datasets: stages.map(function (st, k) {
      return { label: st[0], data: sdays.map(function (r) { return r[st[1]] != null ? round(r[st[1]] / 3600, 2) : null; }), backgroundColor: stageColors[k],
        borderColor: surface, borderWidth: k === 2 ? 0 : { top: 2, right: 0, bottom: 0, left: 0 }, borderSkipped: false,
        borderRadius: k === 2 ? { topLeft: 4, topRight: 4 } : 0, maxBarThickness: 18, categoryPercentage: .8, barPercentage: 1 };
    }) }, options: sleepCfg });
    var leg = $("sgRecSleepLegend"); leg.textContent = "";
    stages.forEach(function (st, k) {
      var li = el("li"); var key = el("span", "sg-key sg-key--rect"); key.style.background = stageColors[k];
      li.appendChild(key); li.appendChild(document.createTextNode(st[0] + " "));
      li.appendChild(el("b", null, hm(avg(last7.map(function (r) { return r[st[1]]; })))));
      leg.appendChild(li);
    });

    // Resting HR
    var rhr = days.map(function (r) { return r.resting_hr; });
    var rhrCfg = chartBase();
    rhrCfg.plugins.tooltip.callbacks = { label: function (c) { return c.parsed.y != null ? " " + c.dataset.label + ": " + c.parsed.y + " bpm" : null; } };
    draw("sgRecRhr", { type: "line", data: { labels: labels, datasets: [
      { label: "Daily", data: rhr, borderColor: ctx, backgroundColor: ctx, borderWidth: 1, pointRadius: 2, showLine: false },
      { label: "7-day avg", data: rolling(rhr, 7), borderColor: accent, backgroundColor: accent, borderWidth: 2, pointRadius: 0, tension: .3 }
    ] }, options: rhrCfg });

    // Body Battery: daily low → high range
    var bdays = days.slice(-Math.min(recState.days, 45));
    var bbCfg = chartBase();
    bbCfg.scales.y.min = 0; bbCfg.scales.y.max = 100;
    bbCfg.plugins.tooltip.callbacks = { label: function (c) { var r = bdays[c.dataIndex]; return " Low " + (r.bb_min ?? "—") + " → high " + (r.bb_max ?? "—") + (r.bb_charged != null ? " · charged +" + r.bb_charged : ""); } };
    draw("sgRecBb", { type: "bar", data: { labels: bdays.map(function (r) { return fmtDate(r.date); }), datasets: [{
      label: "Body Battery", data: bdays.map(function (r) { return r.bb_min != null && r.bb_max != null ? [r.bb_min, r.bb_max] : null; }),
      backgroundColor: accent, borderRadius: 4, borderSkipped: false, maxBarThickness: 14 }] }, options: bbCfg });

    // HR zones profile
    var hrp = prof.hr, zt = $("sgRecZones");
    if (hrp && zt) {
      var names = ["Warm-up", "Easy", "Aerobic", "Threshold", "Maximum"];
      zt.textContent = "";
      hrp.floors.forEach(function (f, i) {
        var li = el("li"); var sw = el("span", "sg-dz__sw hrz-" + (i + 1));
        li.appendChild(sw); li.appendChild(el("span", null, "Z" + (i + 1) + " " + names[i]));
        li.appendChild(el("b", null, i < 4 ? f + "–" + (hrp.floors[i + 1] - 1) + " bpm" : f + "+ bpm"));
        zt.appendChild(li);
      });
      $("sgRecZoneSrc").textContent = "Max HR " + hrp.max_hr + (hrp.lthr ? " · threshold " + hrp.lthr : "") + " · " +
        (hrp.source === "garmin" ? "from your Garmin heart-rate zones" : hrp.source === "observed" ? "estimated from your highest recorded HR (Garmin zones not synced yet)" : "default; sync Garmin to personalize");
    }
  }

  function loadRecovery() {
    var root = $("sgRec");
    if (!root || root.dataset.loaded) return;
    root.dataset.loaded = "1";
    Promise.all([getJSON("/api/recovery/history?days=120"), getJSON("/api/profile").catch(function () { return {}; })])
      .then(function (r) { recState.rows = r[0]; recState.profile = r[1]; renderRecovery(); })
      .catch(function () { $("sgRecTiles").textContent = "Recovery data unavailable."; });
  }

  function init() {
    loadWeek();
    var page = $("tab-recovery");
    if (page) {
      var check = function () { if (page.classList.contains("active")) loadRecovery(); };
      if (window.MutationObserver) new MutationObserver(check).observe(page, { attributes: true, attributeFilter: ["class"] });
      check();
    }
    var seg = $("sgRecRange");
    if (seg) seg.addEventListener("click", function (e) {
      var b = e.target.closest("button"); if (!b) return;
      recState.days = parseInt(b.dataset.days, 10);
      seg.querySelectorAll("button").forEach(function (x) { x.setAttribute("aria-pressed", String(x === b)); });
      renderRecovery();
    });
    var mq = window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)");
    var rerender = function () { if (recState.rows) renderRecovery(); };
    if (mq && mq.addEventListener) mq.addEventListener("change", rerender);
    if (window.MutationObserver) new MutationObserver(rerender).observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init);
  else init();
  window.StrideAthlete = { reloadWeek: loadWeek };
})();
