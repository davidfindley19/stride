/* Stride iPad display. ES5 only (no arrow functions, template literals or
   optional chaining) so it runs on iOS 10.3+. Pulls /api/display every 5 minutes,
   ticks a clock, reloads at midnight, and goes dark and dim overnight. */
(function () {
  "use strict";

  var REFRESH_MS = 5 * 60 * 1000;
  var NIGHT_START = 21, NIGHT_END = 6;
  var SPORT = { run: "Run", ride: "Ride", burn: "Burn", strength: "Strength", other: "Other" };
  var STATUS = { done: "Done", swapped: "Swapped", missed: "Missed", skipped: "Skipped", today: "Up next", upcoming: "Planned" };
  var loadedDay = new Date().toDateString();
  var userTheme = document.documentElement.getAttribute("data-theme");
  var lastOk = null;
  var lastError = false;   // last refresh failed: keep saying so until one works
  var reloading = false;

  function $(id) { return document.getElementById(id); }
  function el(tag, cls, text) { var n = document.createElement(tag); if (cls) n.className = cls; if (text != null) n.textContent = text; return n; }
  function clear(n) { while (n.firstChild) n.removeChild(n.firstChild); }
  function mins(m) { m = Math.round(m || 0); return m >= 60 ? Math.floor(m / 60) + "h " + (m % 60 < 10 ? "0" : "") + (m % 60) + "m" : m + " min"; }
  function fmtNum(n) { return n == null ? "—" : String(n).replace(/\B(?=(\d{3})+(?!\d))/g, ","); }

  function sessionRow(s, big) {
    var row = el("div", "sgd-sess" + (big ? " sgd-sess--big" : "") + " is-" + s.status);
    var dot = el("span", "sg-dot"); dot.setAttribute("data-sport", s.sport);
    var title = el("div", "sgd-sess__title");
    title.appendChild(dot);
    title.appendChild(el("span", null, (s.status === "done" || s.status === "swapped" ? "✓ " : "") + s.title));
    row.appendChild(title);
    var meta = (s.extra ? SPORT[s.sport] || "" : STATUS[s.status] || "") +
      (s.minutes ? " · " + mins(s.minutes) : "") + (s.time ? " at " + s.time : "") + (s.key && !s.extra ? " · key session" : "");
    row.appendChild(el("div", "sgd-sess__meta", meta));
    return row;
  }

  function render(d) {
    $("sgdDate").textContent = d.date_label;
    lastOk = new Date();
    updateSync();

    // Today
    var list = $("sgdTodayList"); clear(list);
    var ts = d.today.sessions || [];
    if (!ts.length) list.appendChild(el("div", "sgd-rest", "Rest day"));
    // Remaining work first, then what's done
    ts.slice().sort(function (a, b) { var r = function (x) { return x.status === "today" ? 0 : x.status === "upcoming" ? 1 : 2; }; return r(a) - r(b); })
      .forEach(function (s, i) { list.appendChild(sessionRow(s, i === 0)); });
    var f = d.fuel, fuel = $("sgdFuel"); clear(fuel);
    if (f && f.calories) {
      [["Calories", fmtNum(f.calories), "kcal"], ["Carbs", f.carbs, "g"], ["Protein", f.protein, "g"], ["Fat", f.fat, "g"]].forEach(function (m) {
        var c = el("div", "sgd-macro"); c.appendChild(el("span", "sg-label", m[0]));
        var v = el("span", "sgd-macro__v", String(m[1])); v.appendChild(el("small", null, " " + m[2])); c.appendChild(v);
        fuel.appendChild(c);
      });
    }

    // Readiness + brief
    var r = d.readiness, card = $("sgdReady");
    card.setAttribute("data-call", r.call || "unknown");
    $("sgdCall").textContent = r.label;
    var noScore = r.score == null;
    card.className = card.className.replace(/ is-empty/g, "") + (noScore ? " is-empty" : "");
    $("sgdScore").textContent = noScore ? "" : r.score;
    $("sgdMeter").style.width = (r.score || 0) + "%";
    var head = "", body = "";
    if (noScore) {
      head = "Waiting for today's Garmin data";
      body = "It appears after your watch syncs overnight recovery to Garmin Connect.";
    } else if (d.brief && d.brief.text) {
      var lines = d.brief.text.split(/\n+/).map(function (x) { return x.trim(); }).filter(Boolean);
      head = lines.shift() || ""; body = lines.join(" ");
    } else {
      head = (r.reasons || []).join(". ");
    }
    $("sgdBriefHead").textContent = head;
    $("sgdBriefBody").textContent = body;

    // Week
    var w = d.week, wk = $("sgdWeek"); clear(wk);
    $("sgdWeekScore").textContent = w.total ? w.completed + " of " + w.total + " done" : "";
    w.days.forEach(function (day) {
      var c = el("div", "sgd-day" + (day.is_today ? " is-today" : ""));
      c.appendChild(el("span", "sgd-day__dow", day.is_today ? "Today" : day.dow));
      var dots = el("div", "sgd-day__dots");
      if (!day.sessions.length) dots.appendChild(el("span", "sgd-day__rest", "rest"));
      day.sessions.forEach(function (s) {
        var dot = el("span", "sg-wkdot is-" + s.status); dot.setAttribute("data-sport", s.sport); dots.appendChild(dot);
      });
      c.appendChild(dots);
      var main = day.sessions.filter(function (s) { return !s.extra; })[0] || day.sessions[0];
      c.appendChild(el("span", "sgd-day__title", main ? main.title : ""));
      wk.appendChild(c);
    });

    // Recovery tiles
    var rec = d.recovery, tiles = $("sgdTiles"); clear(tiles);
    function tile(label, value, unit, note, cls) {
      var t = el("div", "sg-card sgd-tile");
      t.appendChild(el("span", "sg-label", label));
      var empty = value == null || value === "";
      var v = el("div", "sgd-tile__v" + (empty ? " is-empty" : ""), empty ? "Not yet" : String(value));
      if (unit && !empty) v.appendChild(el("small", null, " " + unit));
      t.appendChild(v);
      t.appendChild(el("div", "sgd-tile__note" + (cls ? " " + cls : ""), note || ""));
      tiles.appendChild(t);
    }
    tile("Sleep", rec.sleep, "", rec.sleep_score ? "score " + rec.sleep_score : (rec.sleep_avg ? "7-night avg " + rec.sleep_avg : ""));
    var below = rec.hrv && rec.hrv_low && rec.hrv < rec.hrv_low;
    tile("HRV", rec.hrv, "ms", rec.hrv_low ? "baseline " + rec.hrv_low + "–" + rec.hrv_high : (rec.hrv_status || ""), below ? "is-warn" : "");
    tile("Resting HR", rec.rhr, "bpm", rec.rhr_avg ? "30-day avg " + rec.rhr_avg : "", rec.rhr && rec.rhr_avg && rec.rhr - rec.rhr_avg >= 3 ? "is-warn" : "");
    tile("Body Battery", rec.bb_max, "", rec.bb_min != null ? "low " + rec.bb_min : "");
    var ld = d.load || {};
    tile("7-day load", ld.acute != null ? Math.round(ld.acute) : null, "",
      { steady: "steady", ramping: "ramping fast", easing: "below average", building: "building" }[ld.status] || "", ld.status === "ramping" ? "is-warn" : "");
    tile("Intensity", d.easy_pct != null ? d.easy_pct + "%" : null, "easy", "this week · aim 80%", d.easy_pct != null && d.easy_pct < 60 ? "is-warn" : "");

    // Tomorrow
    var nx = $("sgdNext"); clear(nx);
    if (d.tomorrow) {
      $("sgdNextLabel").textContent = "Tomorrow · " + d.tomorrow.dow;
      if (!d.tomorrow.sessions.length) nx.appendChild(el("div", "sgd-rest sgd-rest--sm", "Rest day"));
      d.tomorrow.sessions.forEach(function (s) { nx.appendChild(sessionRow(s, false)); });
    } else {
      $("sgdNextLabel").textContent = "Next week";
      nx.appendChild(el("div", "sgd-rest sgd-rest--sm", "A new week starts Monday"));
    }
  }

  function updateSync() {
    var s = $("sgdSync");
    if (lastError) { s.textContent = "Can't reach Stride. Retrying…"; s.className = "sgd-sync is-stale"; return; }
    if (!lastOk) { s.textContent = "Loading…"; return; }
    var m = Math.round((new Date() - lastOk) / 60000);
    s.textContent = m < 1 ? "Updated just now" : "Updated " + m + " min ago";
    s.className = "sgd-sync" + (m > 20 ? " is-stale" : "");
  }

  function load() {
    return fetch("/api/display", { credentials: "same-origin" })
      .then(function (r) { if (!r.ok) throw new Error(r.status); return r.json(); })
      .then(function (d) { lastError = false; render(d); updateSync(); })
      .catch(function () { lastError = true; updateSync(); });
  }

  function tick() {
    var now = new Date();
    // New day: start fresh, but only once the server answers. A reload while
    // Stride or Wi-Fi is down leaves Safari on an error page that never retries.
    if (now.toDateString() !== loadedDay && !reloading) {
      reloading = true;
      fetch("/api/version", { credentials: "same-origin", cache: "no-store" })
        .then(function (r) { if (r.ok) location.reload(); else reloading = false; })
        .catch(function () { reloading = false; });
    }
    $("sgdClock").textContent = now.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
    var night = now.getHours() >= NIGHT_START || now.getHours() < NIGHT_END;
    var html = document.documentElement;
    if (night) { html.setAttribute("data-theme", "dark"); document.body.classList.add("sgd-night"); }
    else { if (userTheme) html.setAttribute("data-theme", userTheme); else html.removeAttribute("data-theme"); document.body.classList.remove("sgd-night"); }
    updateSync();
  }

  // Keep the screen awake where Safari supports it (iPadOS 16.4+; needs a tap first)
  var wakeLock = null;
  function wake() {
    if (!("wakeLock" in navigator) || wakeLock) return;
    navigator.wakeLock.request("screen").then(function (l) { wakeLock = l; l.addEventListener("release", function () { wakeLock = null; }); }).catch(function () {});
  }
  document.addEventListener("touchend", wake, { passive: true });
  document.addEventListener("click", wake);
  document.addEventListener("visibilitychange", function () { if (!document.hidden) { wake(); load(); } });

  tick(); load();
  setInterval(tick, 15000);
  setInterval(load, REFRESH_MS);
})();
