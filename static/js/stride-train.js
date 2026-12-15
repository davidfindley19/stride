/* Stride Train additions: winter block week (plan vs done), weekly AI digest,
   training load and weekly volume charts, and a plan editor sheet.
   Data: /api/plan/week, /api/plan, /api/brief/week, /api/training/load,
   /api/training/volume (garmin/routes.py). Charts use the page's Chart.js. */
(function () {
  "use strict";

  var SPORTS = ["run", "ride", "burn", "strength", "other"];
  var SPORT_LABEL = { run: "Run", ride: "Ride", burn: "Burn", strength: "Strength", other: "Other" };
  var STATUS = {
    done:     { icon: "✓", label: "Done" },
    swapped:  { icon: "⇄", label: "Swapped" },
    missed:   { icon: "✕", label: "Missed" },
    skipped:  { icon: "–", label: "Skipped (optional)" },
    today:    { icon: "●", label: "Today" },
    upcoming: { icon: "○", label: "Upcoming" }
  };
  var LOAD_STATUS = {
    steady:   "Steady",
    ramping:  "Ramping fast",
    easing:   "Easing off",
    building: "Building baseline"
  };
  var charts = {};
  var data = { load: null, volume: null };
  var started = false;

  function $(id) { return document.getElementById(id); }
  function el(tag, cls, text) {
    var n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text != null) n.textContent = text;
    return n;
  }
  function getJSON(url, opts) {
    return fetch(url, Object.assign({ credentials: "same-origin" }, opts || {}))
      .then(function (r) { return r.json().then(function (j) { return r.ok ? j : Promise.reject(j); }); });
  }
  function css(name) { return getComputedStyle(document.documentElement).getPropertyValue(name).trim(); }
  function fmtDate(iso, opts) { return new Date(iso + "T12:00:00").toLocaleDateString(undefined, opts || { month: "short", day: "numeric" }); }
  function fmtMin(m) { return m >= 60 ? Math.floor(m / 60) + "h " + String(m % 60).padStart(2, "0") + "m" : m + " min"; }

  // ---------- Week: plan vs done ----------
  function sessionRow(s) {
    var st = STATUS[s.status] || STATUS.upcoming;
    var row = el("div", "sg-sess");
    row.dataset.status = s.status;
    var icon = el("span", "sg-sess__icon", st.icon);
    icon.setAttribute("aria-hidden", "true");
    row.appendChild(icon);
    var title = el("div", "sg-sess__title");
    var dot = el("span", "sg-dot"); dot.dataset.sport = s.sport;
    title.appendChild(dot);
    var name = el("span", null, s.title);
    if (s.key) { name.appendChild(document.createTextNode(" ")); name.appendChild(el("span", "sg-tag", "key")); }
    title.appendChild(name);
    row.appendChild(title);
    var meta;
    if (s.actual && s.status === "swapped") meta = st.label + ": " + SPORT_LABEL[s.actual.sport] + " " + fmtMin(s.actual.minutes);
    else if (s.actual) meta = st.label + " · " + fmtMin(s.actual.minutes) + (s.actual.time ? " at " + s.actual.time : "");
    else meta = st.label + " · " + fmtMin(s.minutes) + (s.optional ? " · optional" : "");
    row.appendChild(el("div", "sg-sess__meta", meta));
    if (s.source === "runna") row.querySelector(".sg-sess__meta").appendChild(el("span", "sg-tag", "Runna"));
    var pc = s.peloton && s.peloton.main;
    if (pc) {
      var sug = el(pc.url ? "a" : "div", "sg-sess__pelo");
      if (pc.url) { sug.href = pc.url; sug.target = "_blank"; sug.rel = "noopener"; }
      sug.appendChild(el("span", null, pc.title));
      sug.appendChild(el("span", "sg-sub", pc.instructor + " · " + pc.duration_min + " min" + (pc.url ? " ↗" : "")));
      sug.title = s.peloton.reason || "";
      row.appendChild(sug);
    }
    if (s.why) row.appendChild(el("div", "sg-sess__why", s.why));
    if (s.flag) row.appendChild(el("div", "sg-sess__why is-flag", "⚠ " + s.flag));
    row.setAttribute("aria-label", s.title + ", " + meta + (s.why ? ". " + s.why : "") + (s.flag ? ". " + s.flag : ""));
    return row;
  }

  var focusTypes = [];

  function focusChip(d) {
    var label = d.focus_label || "Set Burn focus";
    if (d.is_past) return d.focus_label ? el("span", "sg-focus is-static", d.focus_label) : null;
    var b = el("button", "sg-focus" + (d.focus ? "" : " is-unset"), label);
    b.type = "button";
    b.setAttribute("aria-label", (d.focus ? "Burn focus: " + label + ". Change" : "Set Burn focus") +
      " for " + fmtDate(d.date, { weekday: "long" }));
    b.addEventListener("click", function (e) { e.stopPropagation(); openFocus(d); });
    b.addEventListener("keydown", function (e) { e.stopPropagation(); });
    return b;
  }

  function renderWeek(ws) {
    focusTypes = ws.focus_types || focusTypes;
    var start = ws.start ? fmtDate(ws.start) : "", end = ws.end ? fmtDate(ws.end) : "";
    $("sgPlanName").textContent = ws.name || "Training plan";
    $("sgPlanRange").textContent = ws.in_block ? start + " – " + end : "Outside the block (" + start + " – " + end + ")";
    $("sgPlanGoal").textContent = ws.goal || "";
    $("sgPlanScore").textContent = ws.total ? ws.completed + " of " + ws.total + " done" : "No plan this week";
    $("sgPlanScore").title = ws.key_total ? ws.key_done + " of " + ws.key_total + " key sessions" : "";

    var wrap = $("sgPlanWeek");
    wrap.textContent = "";
    ws.days.forEach(function (d) {
      var cell = el("div", "sg-day" + (d.is_today ? " is-today" : "") + (d.is_past ? " is-past" : ""));
      if (d.is_today) cell.setAttribute("aria-current", "date");
      var dt = el("div", "sg-day__date");
      dt.appendChild(el("span", "sg-day__dow", d.is_today ? "Today" : d.dow));
      dt.appendChild(el("span", "sg-day__num", String(new Date(d.date + "T12:00:00").getDate())));
      cell.appendChild(dt);
      var list = el("div", "sg-day__list");
      if (d.has_burn) { var chip = focusChip(d); if (chip) list.appendChild(chip); }
      d.sessions.forEach(function (s) { list.appendChild(sessionRow(s)); });
      d.extras.forEach(function (a) {
        var x = el("div", "sg-sess is-extra");
        x.appendChild(el("span", "sg-sess__icon", "+"));
        var t = el("div", "sg-sess__title");
        var dot = el("span", "sg-dot"); dot.dataset.sport = a.sport;
        t.appendChild(dot);
        t.appendChild(el("span", null, a.label + " · " + fmtMin(a.minutes)));
        x.appendChild(t);
        list.appendChild(x);
      });
      if (!d.sessions.length && !d.extras.length) list.appendChild(el("span", "sg-day__rest", "Rest"));
      if (d.changed) dt.appendChild(el("span", "sg-tag sg-day__changed", "changed"));
      else if (d.auto) { var at = el("span", "sg-tag sg-day__changed is-auto", "auto"); at.title = "Adjusted around your Burn focus"; dt.appendChild(at); }
      cell.appendChild(list);
      if (!d.is_past) {
        cell.classList.add("is-editable");
        cell.tabIndex = 0;
        cell.setAttribute("role", "button");
        cell.setAttribute("aria-label", "Change " + fmtDate(d.date, { weekday: "long", month: "short", day: "numeric" }));
        var open = function () { openDay(d); };
        cell.addEventListener("click", open);
        cell.addEventListener("keydown", function (e) { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); open(); } });
      }
      wrap.appendChild(cell);
    });
  }

  function loadWeek() {
    loadDropped();
    return getJSON("/api/plan/week?rolling=1").then(renderWeek).catch(function () {
      $("sgPlanScore").textContent = "Unavailable";
    });
  }

  // ---------- Key sessions a day edit pushed out ----------
  function renderDropped(list) {
    var box = $("sgDropped");
    if (!box) return;
    box.textContent = "";
    box.hidden = !list.length;
    list.forEach(function (item) {
      var s = item.session;
      var card = el("div", "sg-dropped__item");
      card.appendChild(el("p", "sg-dropped__title",
        s.title + " (" + fmtMin(s.minutes || 0) + ") isn't on the plan for the week of " + fmtDate(item.week) + "."));
      card.appendChild(el("p", "sg-label", "Add it to:"));
      var row = el("div", "sg-dropped__slots");
      item.slots.forEach(function (slot, i) {
        var b = el("button", "sg-btn" + (i ? " sg-btn--quiet" : ""));
        b.type = "button";
        b.appendChild(el("span", null, fmtDate(slot.date, { weekday: "short", month: "short", day: "numeric" })));
        if (slot.note) b.appendChild(el("span", "sg-dropped__note", slot.note));
        b.addEventListener("click", function () { act({ action: "add", date: slot.date, session: s }); });
        row.appendChild(b);
      });
      var skip = el("button", "sg-btn sg-btn--quiet", "Skip this week");
      skip.type = "button";
      skip.addEventListener("click", function () { act({ action: "skip", week: item.week, title: s.title }); });
      row.appendChild(skip);
      card.appendChild(row);
      box.appendChild(card);
    });
  }

  function act(body) {
    return getJSON("/api/plan/dropped", { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body) })
      .then(function (r) { renderDropped(r.dropped || []); return Promise.all([reloadWeekOnly(), loadDigest(true)]); })
      .catch(function () {});
  }

  function loadDropped() {
    return getJSON("/api/plan/dropped").then(function (r) { renderDropped(r.dropped || []); }).catch(function () {});
  }

  function reloadWeekOnly() {
    return getJSON("/api/plan/week?rolling=1").then(renderWeek).catch(function () {});
  }

  function refreshPlan() {
    var b = $("sgPlanRefresh");
    b.disabled = true; b.classList.add("is-spinning");
    return getJSON("/api/plan/refresh", { method: "POST" })
      .then(function (r) { renderDropped(r.dropped || []); return Promise.all([reloadWeekOnly(), loadDigest(true)]); })
      .catch(function () { $("sgPlanScore").textContent = "Refresh failed"; })
      .then(function () { b.disabled = false; b.classList.remove("is-spinning"); });
  }

  // ---------- Weekly digest ----------
  function loadDigest(force) {
    var box = $("sgDigest");
    box.classList.add("is-pending");
    $("sgDigestText").textContent = "Writing this week's check-in…";
    return getJSON("/api/brief/week" + (force ? "?force=1" : "")).then(function (b) {
      box.classList.remove("is-pending");
      $("sgDigestText").textContent = b.text;
      $("sgDigestSource").textContent = b.source === "ai" ? "This week · AI" : "This week · rules-based";
    }).catch(function () {
      box.classList.remove("is-pending");
      $("sgDigestText").textContent = "Check-in unavailable right now.";
    });
  }

  // ---------- Charts ----------
  var crosshair = {
    id: "sgCrosshair",
    afterDatasetsDraw: function (chart) {
      var a = chart.tooltip && chart.tooltip.getActiveElements();
      if (!a || !a.length) return;
      var x = a[0].element.x, area = chart.chartArea, ctx = chart.ctx;
      ctx.save();
      ctx.strokeStyle = css("--sub"); ctx.lineWidth = 1;
      ctx.beginPath(); ctx.moveTo(x, area.top); ctx.lineTo(x, area.bottom); ctx.stroke();
      ctx.restore();
    }
  };

  function baseOptions() {
    var sub = css("--sub"), hair = css("--hairline");
    return {
      responsive: true, maintainAspectRatio: false, animation: false,
      interaction: { mode: "index", intersect: false },
      plugins: {
        legend: { display: false },
        tooltip: {
          backgroundColor: css("--card"), titleColor: css("--text"), bodyColor: css("--text"),
          borderColor: hair, borderWidth: 1, padding: 10, cornerRadius: 10, boxPadding: 4,
          titleFont: { weight: "600" }, usePointStyle: true
        }
      },
      scales: {
        x: { grid: { display: false }, border: { color: hair }, ticks: { color: sub, maxRotation: 0, autoSkip: true, maxTicksLimit: 6 } },
        y: { beginAtZero: true, grid: { color: hair }, border: { display: false }, ticks: { color: sub, maxTicksLimit: 5 } }
      }
    };
  }

  function renderLoad(l) {
    var days = l.days;
    $("sgLoadPill").textContent = LOAD_STATUS[l.status] + (l.ratio != null ? " · " + l.ratio.toFixed(2) : "");
    $("sgLoadPill").dataset.state = { steady: "good", ramping: "warn", easing: "info", building: "" }[l.status] || "";
    if (!$("sgLoadPill").dataset.state) delete $("sgLoadPill").dataset.state;
    $("sgLoadAcute").textContent = l.acute != null ? Math.round(l.acute) : "—";
    $("sgLoadChronic").textContent = l.chronic != null ? Math.round(l.chronic) : "—";
    var note = {
      steady: "Last 7 days are in line with your 4-week average.",
      ramping: "Last 7 days are well above your 4-week average. Ease off before adding more.",
      easing: "Last 7 days are below your 4-week average. There's room to add work.",
      building: "Needs about 3 weeks of Garmin history to compare."
    }[l.status];
    $("sgLoadNote").textContent = note;

    var accent = css("--viz-run"), context = css("--viz-context");
    var opts = baseOptions();
    opts.plugins.tooltip.callbacks = {
      title: function (items) { return fmtDate(days[items[0].dataIndex].date, { weekday: "short", month: "short", day: "numeric" }); },
      label: function (c) { return " " + (c.parsed.y == null ? "—" : Math.round(c.parsed.y)) + "  " + c.dataset.label; }
    };
    var cfg = {
      type: "line",
      data: {
        labels: days.map(function (d) { return fmtDate(d.date); }),
        datasets: [
          { label: "7-day load", data: days.map(function (d) { return d.acute; }), borderColor: accent, backgroundColor: accent,
            borderWidth: 2, pointRadius: 0, pointHoverRadius: 4, pointHoverBorderWidth: 2, pointHoverBorderColor: css("--card"), tension: 0.25 },
          { label: "4-week average", data: days.map(function (d) { return d.chronic; }), borderColor: context, backgroundColor: context,
            borderWidth: 2, borderDash: [5, 4], pointRadius: 0, pointHoverRadius: 4, pointHoverBorderWidth: 2, pointHoverBorderColor: css("--card"), tension: 0.25, spanGaps: false }
        ]
      },
      options: opts,
      plugins: [crosshair]
    };
    if (charts.load) charts.load.destroy();
    charts.load = new Chart($("sgLoadChart"), cfg);
    $("sgLoadKeyA").style.borderColor = accent;
    $("sgLoadKeyC").style.borderColor = context;
  }

  function renderVolume(v) {
    var weeks = v.weeks, surface = css("--card");
    var colors = {}; SPORTS.forEach(function (s) { colors[s] = css("--viz-" + s); });
    var present = SPORTS.filter(function (s) { return weeks.some(function (w) { return w[s] > 0; }); });
    if (!present.length) present = ["burn"];
    var thisWeek = weeks[weeks.length - 1] || {};

    // Legend doubles as this week's labels (visible values = contrast relief)
    var legend = $("sgVolLegend");
    legend.textContent = "";
    present.forEach(function (s) {
      var li = el("li");
      var key = el("span", "sg-key sg-key--rect"); key.style.background = colors[s];
      li.appendChild(key);
      li.appendChild(document.createTextNode(SPORT_LABEL[s] + " "));
      li.appendChild(el("b", null, fmtMin(thisWeek[s] || 0)));
      legend.appendChild(li);
    });
    $("sgVolTotal").textContent = fmtMin(thisWeek.total || 0);

    // Table view
    var t = $("sgVolTable");
    t.textContent = "";
    var head = el("tr"); head.appendChild(el("th", null, "Week of"));
    present.forEach(function (s) { head.appendChild(el("th", null, SPORT_LABEL[s])); });
    head.appendChild(el("th", null, "Total"));
    var thead = el("thead"); thead.appendChild(head); t.appendChild(thead);
    var tb = el("tbody");
    weeks.slice().reverse().forEach(function (w) {
      var tr = el("tr"); tr.appendChild(el("td", null, fmtDate(w.week_start)));
      present.forEach(function (s) { tr.appendChild(el("td", null, w[s] ? String(w[s]) : "–")); });
      tr.appendChild(el("td", null, String(w.total)));
      tb.appendChild(tr);
    });
    t.appendChild(tb);

    function topIndex(i) {
      for (var k = present.length - 1; k >= 0; k--) if (weeks[i][present[k]] > 0) return k;
      return -1;
    }
    var opts = baseOptions();
    opts.scales.x.stacked = true; opts.scales.y.stacked = true;
    opts.scales.x.ticks.maxTicksLimit = 12;
    opts.plugins.tooltip.callbacks = {
      title: function (items) { return "Week of " + fmtDate(weeks[items[0].dataIndex].week_start); },
      label: function (c) { return c.parsed.y ? " " + fmtMin(c.parsed.y) + "  " + c.dataset.label : null; },
      footer: function (items) { return "Total " + fmtMin(weeks[items[0].dataIndex].total); }
    };
    opts.plugins.tooltip.itemSort = function (a, b) { return b.datasetIndex - a.datasetIndex; };
    var cfg = {
      type: "bar",
      data: {
        labels: weeks.map(function (w) { return fmtDate(w.week_start); }),
        datasets: present.map(function (s, k) {
          return {
            label: SPORT_LABEL[s], data: weeks.map(function (w) { return w[s]; }),
            backgroundColor: colors[s], borderColor: surface, borderSkipped: false,
            borderWidth: function (c) { return k === topIndex(c.dataIndex) ? 0 : { top: 2, right: 0, bottom: 0, left: 0 }; },
            borderRadius: function (c) { return k === topIndex(c.dataIndex) ? { topLeft: 4, topRight: 4 } : 0; },
            maxBarThickness: 28, categoryPercentage: 0.7, barPercentage: 1
          };
        })
      },
      options: opts
    };
    if (charts.volume) charts.volume.destroy();
    charts.volume = new Chart($("sgVolChart"), cfg);
  }

  function loadCharts() {
    if (!window.Chart) return Promise.resolve();
    var root = $("sgTrain");
    root.classList.add("is-loading");
    return Promise.all([getJSON("/api/training/load?days=84"), getJSON("/api/training/volume?weeks=12")])
      .then(function (r) { data.load = r[0]; data.volume = r[1]; renderLoad(r[0]); renderVolume(r[1]); })
      .catch(function () { $("sgLoadNote").textContent = "Training data unavailable right now."; })
      .then(function () { root.classList.remove("is-loading"); });
  }

  function rethemeCharts() {
    if (data.load) renderLoad(data.load);
    if (data.volume) renderVolume(data.volume);
  }

  // ---------- Plan editor ----------
  var DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
  var DAY_NAME = { Mon: "Monday", Tue: "Tuesday", Wed: "Wednesday", Thu: "Thursday", Fri: "Friday", Sat: "Saturday", Sun: "Sunday" };

  function editorRow(s) {
    var row = el("div", "sg-editor__row");
    var sel = el("select"); sel.setAttribute("aria-label", "Sport");
    SPORTS.forEach(function (k) { var o = el("option", null, SPORT_LABEL[k]); o.value = k; if (k === s.sport) o.selected = true; sel.appendChild(o); });
    var title = el("input"); title.type = "text"; title.value = s.title || ""; title.placeholder = "Session"; title.setAttribute("aria-label", "Session title");
    var mins = el("input"); mins.type = "number"; mins.min = "5"; mins.max = "300"; mins.step = "5"; mins.value = s.minutes || 30; mins.setAttribute("aria-label", "Minutes");
    var del = el("button", "sg-icon-btn", "×"); del.type = "button"; del.setAttribute("aria-label", "Remove session");
    del.style.width = del.style.height = "36px";
    del.addEventListener("click", function () { row.remove(); });
    var flags = el("div", "sg-editor__flags");
    [["key", "Key session"], ["optional", "Optional"]].forEach(function (f) {
      var lab = el("label"); var cb = el("input"); cb.type = "checkbox"; cb.checked = !!s[f[0]]; cb.dataset.flag = f[0];
      lab.appendChild(cb); lab.appendChild(document.createTextNode(f[1])); flags.appendChild(lab);
    });
    row.appendChild(sel); row.appendChild(title); row.appendChild(mins); row.appendChild(del); row.appendChild(flags);
    return row;
  }

  function openEditor() {
    var sheet = $("sgPlanSheet"), body = $("sgPlanEditor");
    $("sgPlanErr").textContent = "";
    body.textContent = "Loading…";
    if (sheet.showModal) sheet.showModal(); else sheet.setAttribute("open", "");
    getJSON("/api/plan").then(function (p) {
      body.textContent = "";
      $("sgPlanEditGoal").value = p.goal || "";
      DAYS.forEach(function (dow) {
        var box = el("div", "sg-editor__day"); box.dataset.dow = dow;
        box.appendChild(el("div", "sg-editor__dow", DAY_NAME[dow]));
        var rows = el("div"); rows.style.display = "flex"; rows.style.flexDirection = "column"; rows.style.gap = "8px";
        (p.week[dow] || []).forEach(function (s) { rows.appendChild(editorRow(s)); });
        box.appendChild(rows);
        var add = el("button", "sg-linkbtn", "+ Add session"); add.type = "button";
        add.addEventListener("click", function () { rows.appendChild(editorRow({ sport: "burn", title: "", minutes: 30 })); });
        box.appendChild(add);
        body.appendChild(box);
      });
      var fbox = el("div", "sg-editor__day"); fbox.id = "sgFocusNames";
      fbox.appendChild(el("div", "sg-editor__dow", "Burn focus names"));
      fbox.appendChild(el("p", "sg-label", "Rename these to match what your Burn posts."));
      (p.focus_types || []).forEach(function (t) {
        var inp = el("input"); inp.type = "text"; inp.value = t.label; inp.maxLength = 30;
        inp.dataset.key = t.key; inp.dataset.kind = t.kind; inp.setAttribute("aria-label", "Name for " + t.label);
        inp.style.cssText = "width:100%;margin-top:6px";
        fbox.appendChild(inp);
      });
      body.appendChild(fbox);
    }).catch(function () { body.textContent = "Couldn't load the plan."; });
  }

  function savePlan() {
    var week = {};
    var bad = false;
    document.querySelectorAll("#sgPlanEditor .sg-editor__day").forEach(function (box) {
      week[box.dataset.dow] = Array.prototype.map.call(box.querySelectorAll(".sg-editor__row"), function (r) {
        var inputs = r.querySelectorAll("input");
        var s = { sport: r.querySelector("select").value, title: inputs[0].value.trim(), minutes: parseInt(inputs[1].value, 10) || 30 };
        r.querySelectorAll("input[type=checkbox]").forEach(function (cb) { if (cb.checked) s[cb.dataset.flag] = true; });
        if (!s.title) bad = true;
        return s;
      });
    });
    if (bad) { $("sgPlanErr").textContent = "Every session needs a title."; return; }
    var types = Array.prototype.map.call(document.querySelectorAll("#sgFocusNames input"), function (i) {
      return { key: i.dataset.key, kind: i.dataset.kind, label: i.value.trim() };
    });
    if (types.some(function (t) { return !t.label; })) { $("sgPlanErr").textContent = "Every Burn focus needs a name."; return; }
    var payload = { week: week, goal: $("sgPlanEditGoal").value.trim() };
    if (types.length) payload.focus_types = types;
    getJSON("/api/plan", { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload) })
      .then(function () { $("sgPlanSheet").close(); return Promise.all([loadWeek(), loadDigest(true)]); })
      .catch(function (e) { $("sgPlanErr").textContent = (e && e.error) || "Couldn't save the plan."; });
  }

  // ---------- Burn focus ----------
  var focusSheet = null, focusDay = null;

  function ensureFocusSheet() {
    if (focusSheet) return focusSheet;
    focusSheet = el("dialog", "sg-sheet sg-glass");
    focusSheet.setAttribute("aria-labelledby", "sgFocusTitle");
    var h = el("h2", "sg-card__title", "Burn focus"); h.id = "sgFocusTitle"; h.style.marginBottom = "4px";
    focusSheet.appendChild(h);
    focusSheet.appendChild(el("p", "sg-label", "Stride rebuilds the next 7 days around it. Runna runs stay put."));
    var opts = el("div", "sg-focus__opts"); opts.id = "sgFocusOpts";
    focusSheet.appendChild(opts);
    var err = el("p", "sg-editor__err"); err.id = "sgFocusErr"; err.setAttribute("role", "alert");
    focusSheet.appendChild(err);
    var row = el("div"); row.style.cssText = "display:flex;gap:8px;margin-top:12px";
    var clear = el("button", "sg-btn sg-btn--quiet", "Not posted yet"); clear.type = "button"; clear.id = "sgFocusClear"; clear.style.flex = "1";
    clear.addEventListener("click", function () { saveFocus(null); });
    var cancel = el("button", "sg-btn sg-btn--quiet", "Cancel"); cancel.type = "button"; cancel.style.flex = "1";
    cancel.addEventListener("click", function () { focusSheet.close(); });
    row.appendChild(clear); row.appendChild(cancel);
    focusSheet.appendChild(row);
    ($("sgTrain") || document.body).appendChild(focusSheet);
    return focusSheet;
  }

  function openFocus(d) {
    var sheet = ensureFocusSheet();
    focusDay = d.date;
    $("sgFocusTitle").textContent = "Burn focus · " + fmtDate(d.date, { weekday: "long", month: "short", day: "numeric" });
    $("sgFocusErr").textContent = "";
    var opts = $("sgFocusOpts"); opts.textContent = "";
    focusTypes.forEach(function (t) {
      var b = el("button", "sg-btn" + (t.key === d.focus ? "" : " sg-btn--quiet"), t.label);
      b.type = "button";
      if (t.key === d.focus) b.setAttribute("aria-pressed", "true");
      b.addEventListener("click", function () { saveFocus(t.key); });
      opts.appendChild(b);
    });
    $("sgFocusClear").hidden = !d.focus;
    if (sheet.showModal) sheet.showModal(); else sheet.setAttribute("open", "");
  }

  function saveFocus(key) {
    getJSON("/api/plan/focus", { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ date: focusDay, focus: key }) })
      .then(function () { focusSheet.close(); return Promise.all([loadWeek(), loadDigest(true)]); })
      .catch(function (e) { $("sgFocusErr").textContent = (e && e.error) || "Couldn't save the focus."; });
  }

  // ---------- One-day override ----------
  var dayEditing = null;

  function openDay(d) {
    dayEditing = d.date;
    $("sgDayTitle").textContent = "Change " + fmtDate(d.date, { weekday: "long", month: "short", day: "numeric" });
    $("sgDayErr").textContent = "";
    $("sgDayReset").hidden = !d.changed;
    var box = $("sgDayEditor");
    box.textContent = "";
    var rows = el("div"); rows.style.display = "flex"; rows.style.flexDirection = "column"; rows.style.gap = "8px";
    d.sessions.filter(function (s) { return s.source !== "runna"; }).forEach(function (s) { rows.appendChild(editorRow(s)); });
    box.appendChild(rows);
    var adds = el("div"); adds.style.display = "flex"; adds.style.flexWrap = "wrap"; adds.style.gap = "4px 14px";
    [["burn", "Burn Boot Camp", 45], ["ride", "Zwift ride", 50], ["run", "Easy run", 30], ["strength", "Peloton strength", 25], ["other", "", 30]]
      .forEach(function (p) {
        var b = el("button", "sg-linkbtn", p[1] ? "+ " + p[1] : "+ Other"); b.type = "button";
        b.addEventListener("click", function () { rows.appendChild(editorRow({ sport: p[0], title: p[1], minutes: p[2] })); });
        adds.appendChild(b);
      });
    box.appendChild(adds);
    if (d.auto)
      box.appendChild(el("p", "sg-label", "This day was adjusted around your Burn focus. Saving makes it yours, and auto-fill won't touch it again."));
    if (d.sessions.some(function (s) { return s.source === "runna"; }))
      box.appendChild(el("p", "sg-label", "Runna runs come from your calendar; change those in Runna."));
    var sheet = $("sgDaySheet");
    if (sheet.showModal) sheet.showModal(); else sheet.setAttribute("open", "");
  }

  function saveDay(sessions) {
    getJSON("/api/plan/day", { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ date: dayEditing, sessions: sessions }) })
      .then(function () { $("sgDaySheet").close(); return Promise.all([loadWeek(), loadDigest(true)]); })
      .catch(function (e) { $("sgDayErr").textContent = (e && e.error) || "Couldn't save the change."; });
  }

  function readDay() {
    var bad = false;
    var out = Array.prototype.map.call(document.querySelectorAll("#sgDayEditor .sg-editor__row"), function (r) {
      var inputs = r.querySelectorAll("input");
      var s = { sport: r.querySelector("select").value, title: inputs[0].value.trim(), minutes: parseInt(inputs[1].value, 10) || 30 };
      r.querySelectorAll("input[type=checkbox]").forEach(function (cb) { if (cb.checked) s[cb.dataset.flag] = true; });
      if (!s.title) bad = true;
      return s;
    });
    if (bad) { $("sgDayErr").textContent = "Every session needs a title."; return null; }
    return out;
  }

  // ---------- Lifecycle ----------
  function start() {
    if (started || !$("sgTrain")) return;
    started = true;
    loadWeek();
    loadDigest(false);
    loadCharts();
  }

  function init() {
    if (!$("sgTrain")) return;
    $("sgPlanEdit").addEventListener("click", openEditor);
    if ($("sgPlanRefresh")) $("sgPlanRefresh").addEventListener("click", refreshPlan);
    $("sgPlanSave").addEventListener("click", savePlan);
    $("sgDaySave").addEventListener("click", function () { var s = readDay(); if (s) saveDay(s); });
    $("sgDayReset").addEventListener("click", function () { saveDay(null); });
    $("sgDigestRefresh").addEventListener("click", function () { loadDigest(true); });
    $("sgVolTableBtn").addEventListener("click", function () {
      var t = $("sgVolTableWrap"), open = t.hidden;
      t.hidden = !open;
      this.textContent = open ? "Hide table" : "Show table";
      this.setAttribute("aria-expanded", String(open));
    });

    // Render when the Train tab first becomes visible (charts need a laid-out canvas)
    var page = $("tab-train");
    var check = function () { if (page && page.classList.contains("active")) start(); };
    if (page && window.MutationObserver) new MutationObserver(check).observe(page, { attributes: true, attributeFilter: ["class"] });
    check();

    // Follow light/dark changes
    var mq = window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)");
    if (mq && mq.addEventListener) mq.addEventListener("change", rethemeCharts);
    if (window.MutationObserver) new MutationObserver(rethemeCharts).observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init);
  else init();

  window.StrideTrain = { reload: function () { started = false; start(); } };
})();
