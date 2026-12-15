/* Runs: summary, weekly mileage vs 4-week average, bests, easy-pace and
   efficiency trends, the run list (typed, filterable), year heatmap, shoes,
   race planner, 12-week review. Data: /api/runs (runs.py), /api/performance.
   Race predictions live in predict.js, the Runna easy-limit check in easy-check.js. */
import {
  h, api, icon, card, clear, skeleton, errorState, emptyState, fmtPace, fmtDur, fmtDate, relDay, plural, RUN_TYPE,
  makeChart, chartOptions, crosshair, col, alpha, statTile, tableToggle, infoButton, toast, todayISO,
} from "./core.js";
import { runRow } from "./today.js";
import { openRun } from "./run-detail.js";
import { renderPredictions, addRacePrediction } from "./predict.js";
import { renderEasyCheck } from "./easy-check.js";

let feed = null;
const state = { type: "all", week: null, shown: 20 };

export async function mount(root) {
  const summary = card(null, { cls: "span-12" }, skeleton(3, 28));
  const miles = card("Weekly mileage", { icon: "run", color: "var(--s-run)", info: "mileage", cls: "span-8" }, skeleton(6));
  const bests = card("Bests", { icon: "trophy", color: "var(--fuel)", info: "bests", cls: "span-4" }, skeleton(6));
  const predictions = card("Race predictions", { icon: "gauge", color: "var(--t-race)", info: "predictions", cls: "span-12" }, skeleton(2, 28));
  const pace = card("Easy pace", { icon: "timer", color: "var(--t-easy)", info: "easypace", cls: "span-6" }, skeleton(5));
  const eff = card("Aerobic efficiency", { icon: "heart", color: "var(--heart)", info: "efficiency", cls: "span-6" }, skeleton(5));
  const list = card("All runs", { icon: "layers", info: "runtypes", cls: "span-12" }, skeleton(6, 40));
  const heat = card("Year of running", { icon: "calendar", info: "heatmap", cls: "span-12" }, skeleton(3));
  const shoes = card("Shoes", { icon: "shoe", cls: "span-6" }, skeleton(3));
  const race = card("Race", { icon: "flag", cls: "span-6" }, skeleton(3));
  const review = card("12-week review", { icon: "sparkles", color: "var(--ready)", info: "review", cls: "span-12" });
  clear(root, summary, miles, bests, predictions, pace, eff, list, heat, shoes, race, review);

  try {
    feed = await api("/api/runs", { ttl: 300000 });
  } catch (e) {
    clear(summary, errorState(e, () => mount(root)));
    return;
  }
  if (!feed.runs || !feed.runs.length) {
    clear(summary, emptyState("No runs yet. Once Strava has a run, it shows up here."));
    return;
  }
  renderSummary(summary);
  renderMileage(miles, list);
  renderBests(bests);
  renderPredictions(predictions);
  renderEasyPace(pace);
  renderEasyCheck(pace);
  renderList(list);
  api("/api/performance", { ttl: 600000 }).then((p) => { renderEfficiency(eff, p); renderHeat(heat, p); })
    .catch((e) => { body(eff, errorState(e)); body(heat, errorState(e)); });
  renderShoes(shoes);
  renderRace(race);
  renderReview(review);
}

function body(cardEl, ...kids) { clear(cardEl, cardEl.querySelector(".card__head"), ...kids); }

// ── Summary ──────────────────────────────────────────────────────────────
function renderSummary(el) {
  const t = feed.totals, wk = feed.weeks, cur = wk[wk.length - 1];
  const diff = t.week.miles - t.last_week_to_date.miles;
  const avg = cur.avg4;
  clear(el,
    h("div", { style: { display: "flex", gap: "24px", flexWrap: "wrap", alignItems: "flex-end" } },
      h("div", { style: { flex: "1 1 220px" } },
        h("div.sub", { style: { fontSize: "13px", fontWeight: 600 } }, "This week"),
        h("div.big.num", { style: { fontSize: "56px" } }, t.week.miles.toFixed(1), h("small", "mi")),
        h("div.sub", { style: { fontSize: "13.5px", marginTop: "4px" } },
          plural(t.week.runs, "run"), " · ",
          h("span.delta", { class: diff > 0.05 ? "delta--good" : "" }, diff >= 0 ? "+" : "−", Math.abs(diff).toFixed(1), " mi"),
          " vs this point last week",
          avg != null ? ` · usual week ${avg.toFixed(1)} mi` : "")),
      h("div.stat-grid.stat-grid--4", { style: { flex: "2 1 420px" } },
        statTile(new Date().toLocaleDateString(undefined, { month: "long" }), t.month.miles.toFixed(1), "mi", plural(t.month.runs, "run")),
        statTile(String(new Date().getFullYear()), Math.round(t.year.miles), "mi", plural(t.year.runs, "run")),
        statTile("All time", Math.round(t.all.miles).toLocaleString(), "mi", plural(t.all.runs, "run")),
        h("div.stat", h("div.stat__label", "Streak ", infoButton("streak")), h("div.stat__value", feed.streak.weeks, h("small", feed.streak.weeks === 1 ? "week" : "weeks")), h("div.stat__note", `Best ${feed.streak.best} weeks`)))));
}

// ── Weekly mileage ───────────────────────────────────────────────────────
function renderMileage(el, listCard) {
  const wk = feed.weeks;
  const box = h("div.chart.chart--lg");
  const [tbtn, twrap] = tableToggle(["Week of", "Miles", "Runs", "Longest", "4-wk avg"],
    wk.slice().reverse().map((w) => [fmtDate(w.week_start), w.miles.toFixed(1), w.runs, w.longest ? w.longest.toFixed(1) : "–", w.avg4 != null ? w.avg4.toFixed(1) : "–"]),
    { onRow: (i) => pickWeek(wk[wk.length - 1 - i].week_start, listCard) });
  const peak = Math.max(...wk.map((w) => w.miles));
  body(el,
    box,
    h("ul.legend", { style: { marginTop: "10px" } },
      h("li", h("span.key", { vars: { "--c": "var(--s-run)" } }), "Miles"),
      h("li", h("span.key", { vars: { "--c": alpha("var(--s-run)", 0.45) } }), "This week so far"),
      h("li", h("span.key.key--dash", { vars: { "--c": "var(--s-context)" } }), "4-week average")),
    h("div", { style: { display: "flex", justifyContent: "space-between", alignItems: "center", marginTop: "6px" } },
      h("span.chart-note", { style: { margin: 0 } }, `Peak ${peak.toFixed(1)} mi in the last 6 months. Tap a bar to see its runs.`), tbtn),
    twrap);
  requestAnimationFrame(() => makeChart(box, () => {
    const o = chartOptions({ xMax: 9, yTicks: (v) => v });
    o.plugins.tooltip.callbacks = {
      title: (it) => `Week of ${fmtDate(wk[it[0].dataIndex].week_start)}${wk[it[0].dataIndex].current ? " (so far)" : ""}`,
      label: (c) => (c.datasetIndex === 0 ? ` ${wk[c.dataIndex].miles.toFixed(1)} mi · ${plural(wk[c.dataIndex].runs, "run")}` : c.parsed.y != null ? ` ${c.parsed.y.toFixed(1)} mi 4-week avg` : null),
    };
    o.onClick = (evt, els, chart) => {
      const pts = chart.getElementsAtEventForMode(evt, "index", { intersect: false }, false);
      if (pts.length) pickWeek(wk[pts[0].index].week_start, listCard);
    };
    o.onHover = (evt, els, chart) => { chart.canvas.style.cursor = "pointer"; };
    const run = col("var(--s-run)");
    return {
      type: "bar",
      data: {
        labels: wk.map((w) => fmtDate(w.week_start)),
        datasets: [
          { data: wk.map((w) => w.miles), backgroundColor: wk.map((w) => (w.current ? alpha(run, 0.45) : run)), borderRadius: 4, maxBarThickness: 22, order: 1 },
          { type: "line", data: wk.map((w) => w.avg4), borderColor: col("var(--s-context)"), borderDash: [5, 4], borderWidth: 2, pointRadius: 0, tension: 0.3, order: 0 },
        ],
      },
      options: o,
    };
  }));
}

function pickWeek(weekStart, listCard) {
  state.week = state.week === weekStart ? null : weekStart;
  state.shown = 20;
  renderList(listCard);
  listCard.scrollIntoView({ behavior: "smooth", block: "start" });
}

// ── Bests ────────────────────────────────────────────────────────────────
function renderBests(el) {
  const cell = (x, isDist, best) => {
    if (!x) return h("td", h("span.faint", "—"));
    const main = isDist ? `${x.miles.toFixed(1)} mi` : fmtDur(x.time_s);
    const sub = isDist ? fmtDate(x.date, { month: "short", year: "numeric" }) : `${fmtPace(x.pace_s)}/mi · ${fmtDate(x.date, { month: "short", year: "2-digit" })}`;
    return h("td", { class: "is-link", style: { cursor: "pointer" }, title: x.name, onclick: () => openRun(x.id, x.name) },
      h("div.num", { style: { fontWeight: 700, fontSize: "15px" } }, main, best ? h("span", { style: { color: "var(--good)", marginLeft: "4px" }, title: "All-time best set in the last 90 days" }, "★") : null),
      h("div.sub", { style: { fontSize: "11.5px" } }, sub));
  };
  body(el,
    h("table.data.bests", { style: { fontSize: "14px" } },
      h("thead", h("tr", h("th", ""), h("th", "Last 90 days"), h("th", "All time"))),
      h("tbody", feed.bests.map((b) => {
        const isDist = b.key === "longest";
        const best = b.recent && b.all_time && b.recent.id === b.all_time.id;
        return h("tr", h("td", h("b", b.label)), cell(b.recent, isDist, best), cell(b.all_time, isDist, false));
      }))),
    h("p.chart-note", "Estimated from your fastest average pace on runs at least this long. Tap one to open the run."));
}

// ── Easy pace ────────────────────────────────────────────────────────────
function renderEasyPace(el) {
  const ep = feed.easy_pace;
  const vals = ep.map((e) => e.pace_s).filter(Boolean);
  if (vals.length < 3) return body(el, emptyState("Not enough easy outdoor runs yet to show a trend."));
  const recent = ep.slice(-6).map((e) => e.pace_s).filter(Boolean);
  const before = ep.slice(-12, -6).map((e) => e.pace_s).filter(Boolean);
  const avg = (a) => a.reduce((x, y) => x + y, 0) / a.length;
  const d = recent.length && before.length ? avg(recent) - avg(before) : null;
  const box = h("div.chart");
  body(el,
    h("div.hero-row", { style: { marginBottom: "10px" } },
      h("div.big.num", recent.length ? fmtPace(avg(recent)) : "—", h("small", "/mi")),
      d != null ? h("span.pill", { class: d < -3 ? "pill--good" : d > 3 ? "pill--warn" : "" }, Math.abs(d) < 3 ? "Holding steady" : `${fmtPace(Math.abs(d))} ${d < 0 ? "faster" : "slower"} than the 6 weeks before`) : null),
    box,
    h("p.chart-note", "Median pace of easy outdoor runs each week, over 6 months. Gaps are weeks with none."));
  // Leave out weeks far slower or faster than usual (1.5x IQR) so one odd week doesn't flatten the trend
  const sorted = vals.slice().sort((a, b) => a - b);
  const q = (f) => sorted[Math.floor((sorted.length - 1) * f)];
  const iqr = q(0.75) - q(0.25), fenceLo = q(0.25) - 1.5 * iqr, fenceHi = q(0.75) + 1.5 * iqr;
  const outliers = ep.filter((e) => e.pace_s && (e.pace_s < fenceLo || e.pace_s > fenceHi));
  const kept = vals.filter((v) => v >= fenceLo && v <= fenceHi);
  const lo = Math.floor((Math.min(...kept) - 15) / 30) * 30, hi = Math.ceil((Math.max(...kept) + 15) / 30) * 30;
  if (outliers.length) box.after(h("p.chart-note", { style: { marginTop: "6px" } },
    `Left out: ${outliers.map((e) => `week of ${fmtDate(e.week_start)} (${fmtPace(e.pace_s)}/mi)`).join(", ")}, far off your usual easy pace.`));
  requestAnimationFrame(() => makeChart(box, () => {
    const o = chartOptions({ reverse: true, beginAtZero: false, yMin: lo, yMax: hi, xMax: 7, yTicks: (v) => fmtPace(v) });
    o.scales.y.ticks.stepSize = 30;
    o.plugins.tooltip.callbacks = { title: (it) => `Week of ${fmtDate(ep[it[0].dataIndex].week_start)}`, label: (c) => (c.parsed.y ? ` ${fmtPace(c.parsed.y)}/mi · ${plural(ep[c.dataIndex].runs, "easy run")}` : null) };
    return {
      type: "line",
      data: { labels: ep.map((e) => fmtDate(e.week_start)), datasets: [{ data: ep.map((e) => (e.pace_s && e.pace_s >= fenceLo && e.pace_s <= fenceHi ? e.pace_s : null)), borderColor: col("var(--t-easy)"), backgroundColor: col("var(--t-easy)"), borderWidth: 2, pointRadius: 3.5, pointHoverRadius: 6, pointBorderColor: col("var(--card)"), pointBorderWidth: 2, tension: 0.3, spanGaps: true }] },
      options: o, plugins: [crosshair],
    };
  }));
}

// ── Efficiency ───────────────────────────────────────────────────────────
function renderEfficiency(el, p) {
  const e = (p.eff_trend || []).filter((x) => x.eff);
  if (e.length < 2) return body(el, emptyState("Needs runs with heart rate to compute."));
  const first = e[0].eff, last = e[e.length - 1].eff;
  const pct = ((last - first) / first) * 100;
  const box = h("div.chart");
  body(el,
    h("div.hero-row", { style: { marginBottom: "10px" } },
      h("div.big.num", last.toFixed(2)),
      h("span.pill", { class: pct > 2 ? "pill--good" : pct < -2 ? "pill--warn" : "" }, `${pct >= 0 ? "+" : "−"}${Math.abs(pct).toFixed(0)}% over ${e.length * 4} weeks`)),
    box,
    h("p.chart-note", "Metres covered per heartbeat, in 4-week blocks. Up is better: faster at the same heart rate."));
  requestAnimationFrame(() => makeChart(box, () => {
    const o = chartOptions({ beginAtZero: false, yTicks: (v) => v.toFixed(2) });
    o.plugins.tooltip.callbacks = { label: (c) => { const x = e[c.dataIndex]; return [` Efficiency ${x.eff.toFixed(2)}`, ` ${x.pace_fmt}/mi at ${x.hr} bpm`]; } };
    return {
      type: "line",
      data: { labels: e.map((x) => x.label), datasets: [{ data: e.map((x) => x.eff), borderColor: col("var(--heart)"), backgroundColor: col("var(--heart)"), borderWidth: 2, pointRadius: 3.5, pointBorderColor: col("var(--card)"), pointBorderWidth: 2, tension: 0.3 }] },
      options: o, plugins: [crosshair],
    };
  }));
}

// ── Run list ─────────────────────────────────────────────────────────────
function renderList(el) {
  const counts = { all: feed.runs.length };
  feed.runs.forEach((r) => { counts[r.type] = (counts[r.type] || 0) + 1; });
  const chip = (key, label) => h("button.chip", { type: "button", "aria-pressed": String(state.type === key), onclick: () => { state.type = key; state.shown = 20; renderList(el); } },
    key !== "all" ? h("span.dot", { vars: { "--c": RUN_TYPE[key].color } }) : null, `${label} `, h("span", { style: { opacity: 0.6 } }, counts[key] || 0));
  let runs = feed.runs;
  if (state.type !== "all") runs = runs.filter((r) => r.type === state.type);
  if (state.week) {
    const end = new Date(state.week + "T12:00"); end.setDate(end.getDate() + 6);
    const endISO = `${end.getFullYear()}-${String(end.getMonth() + 1).padStart(2, "0")}-${String(end.getDate()).padStart(2, "0")}`;
    runs = runs.filter((r) => r.date >= state.week && r.date <= endISO);
  }
  const shown = runs.slice(0, state.shown);
  body(el,
    h("div.chips", { style: { marginBottom: "10px" } }, chip("all", "All"), ...Object.keys(RUN_TYPE).map((k) => chip(k, RUN_TYPE[k].label))),
    state.week ? h("div", { style: { display: "flex", alignItems: "center", gap: "8px", margin: "0 0 8px", fontSize: "13px" } },
      h("span.pill.pill--info", `Week of ${fmtDate(state.week)}`),
      h("button.link-btn", { type: "button", onclick: () => { state.week = null; renderList(el); } }, "Show all weeks")) : null,
    shown.length ? h("div.list.run-list", shown.map((r) => runRow(r, feed.type_labels))) : emptyState("No runs match."),
    runs.length > shown.length ? h("div", { style: { textAlign: "center", marginTop: "10px" } },
      h("button.btn.btn--quiet.btn--small", { type: "button", onclick: () => { state.shown += 30; renderList(el); } }, `Show more (${runs.length - shown.length} left)`)) : null);
}

// ── Heatmap ──────────────────────────────────────────────────────────────
function renderHeat(el, p) {
  const days = p.heatmap || [];
  if (!days.length) return body(el, emptyState("No data."));
  const first = new Date(days[0].date + "T12:00");
  const pad = (first.getDay() + 6) % 7; // Monday-first rows
  const grid = h("div.heat", { role: "img", "aria-label": "Daily running miles over the past year" },
    Array.from({ length: pad }, () => h("span", { style: { visibility: "hidden" } })),
    days.map((d) => h("span", { data: { l: String(d.level) }, title: `${fmtDate(d.date, { weekday: "short", month: "short", day: "numeric" })}: ${d.miles ? d.miles.toFixed(1) + " mi" : "no run"}` })));
  const active = days.filter((d) => d.miles > 0).length;
  const total = days.reduce((a, d) => a + (d.miles || 0), 0);
  body(el,
    h("div.sub", { style: { fontSize: "13px", marginBottom: "10px" } }, `${active} running days · ${Math.round(total)} mi in the last 12 months`),
    grid,
    h("ul.legend", { style: { marginTop: "8px", justifyContent: "flex-end" } },
      h("li", "Less"), [0, 1, 2, 3, 4].map((l) => h("li", h("span", { class: "heat", style: { display: "inline-block" } }, h("span", { data: { l: String(l) }, style: { display: "block" } })))), h("li", "More")));
  requestAnimationFrame(() => { grid.scrollLeft = grid.scrollWidth; });
}

// ── Shoes ────────────────────────────────────────────────────────────────
async function renderShoes(el) {
  let s;
  try { s = await api("/api/shoes", { fresh: true }); } catch (e) { return body(el, errorState(e)); }
  const name = h("input.input", { type: "text", placeholder: "e.g. Pegasus 41", "aria-label": "Shoe name" });
  const start = h("input.input", { type: "number", min: "0", value: "0", "aria-label": "Starting miles" });
  const alertMi = h("input.input", { type: "number", min: "50", value: "400", "aria-label": "Replace at (miles)" });
  const err = h("p.err", { role: "alert" });
  const add = async () => {
    if (!name.value.trim()) { err.textContent = "Give the shoe a name."; return; }
    try { await api("/api/shoes", { method: "POST", body: { name: name.value.trim(), start_miles: +start.value || 0, alert_miles: +alertMi.value || 400 } }); toast("Shoe added"); renderShoes(el); }
    catch (e) { err.textContent = (e && e.error) || "Couldn't add the shoe."; }
  };
  const del = async (shoe) => {
    if (!confirm(`Remove ${shoe.name}?`)) return;
    try { await api(`/api/shoes?id=${encodeURIComponent(shoe.id)}`, { method: "DELETE" }); renderShoes(el); } catch (e) { toast("Couldn't remove it"); }
  };
  const form = h("details", { open: !(s.shoes || []).length },
    h("summary.link-btn", { style: { cursor: "pointer" } }, icon("plus"), "Add a pair"),
    h("div", { style: { marginTop: "10px", display: "grid", gap: "8px" } },
      h("label.field", "Name", name),
      h("div.form-row", h("label.field", "Miles already on them", start), h("label.field", "Replace at", alertMi)),
      h("button.btn", { type: "button", onclick: add }, "Add shoe"), err));
  body(el,
    (s.shoes || []).length ? h("div.list", s.shoes.map((x) => {
      const pct = Math.min(100, x.alert_pct || 0);
      const c = x.alert_status === "replace" ? "var(--bad)" : x.alert_status === "warning" ? "var(--warn)" : "var(--good)";
      return h("div", { style: { padding: "10px 0", borderTop: "1px solid var(--hair)" } },
        h("div", { style: { display: "flex", alignItems: "baseline", gap: "8px" } },
          h("b", x.name), h("span.sub", { style: { fontSize: "12px" } }, `since ${fmtDate(x.added, { month: "short", year: "numeric" })}`),
          h("span.num", { style: { marginLeft: "auto", fontWeight: 700 } }, `${Math.round(x.total_miles)} / ${x.alert_miles} mi`),
          h("button.info-btn", { type: "button", "aria-label": `Remove ${x.name}`, onclick: () => del(x) }, icon("x"))),
        h("div.macro__bar", { style: { marginTop: "6px" } }, h("span", { style: { width: pct + "%" }, vars: { "--c": c } })),
        x.alert_status !== "ok" ? h("div", { style: { fontSize: "12px", color: c, marginTop: "4px", fontWeight: 600 } }, x.alert_status === "replace" ? "Time to replace these" : "Getting close to replacement") : null);
    })) : h("p.sub", { style: { margin: "0 0 8px" } }, "Track mileage on your shoes so you know when to replace them."),
    h("p.chart-note", { style: { margin: "6px 0 10px" } }, "Every run since a shoe was added counts toward it."),
    form);
}

// ── Race ─────────────────────────────────────────────────────────────────
async function renderRace(el) {
  let r;
  try { r = await api("/api/race/plan", { fresh: true }); } catch (e) { return body(el, errorState(e)); }
  const name = h("input.input", { type: "text", placeholder: "e.g. Dam to Dam", "aria-label": "Race name" });
  const date = h("input.input", { type: "date", min: todayISO(), "aria-label": "Race date" });
  const dist = h("select.input", { "aria-label": "Distance" }, ["5K", "10K", "Half Marathon", "Marathon", "50K", "50M", "100K", "100M"].map((d) => h("option", { value: d }, d)));
  const err = h("p.err", { role: "alert" });
  if (r.race) { name.value = r.race.name || ""; date.value = r.race.date || ""; dist.value = r.race.distance || "5K"; }
  const save = async () => {
    if (!name.value.trim() || !date.value) { err.textContent = "Add a name and a date."; return; }
    try { await api("/api/race/plan", { method: "POST", body: { name: name.value.trim(), date: date.value, distance: dist.value } }); toast("Race saved"); renderRace(el); }
    catch (e) { err.textContent = (e && e.error) || "Couldn't save the race."; }
  };
  const form = h("details", { open: !r.race },
    h("summary.link-btn", { style: { cursor: "pointer" } }, icon(r.race ? "edit" : "plus"), r.race ? "Change race" : "Set a goal race"),
    h("div", { style: { marginTop: "10px", display: "grid", gap: "8px" } },
      h("label.field", "Race", name), h("div.form-row", h("label.field", "Date", date), h("label.field", "Distance", dist)),
      h("button.btn", { type: "button", onclick: save }, "Save race"), err));
  if (!r.race) return body(el, h("p.sub", { style: { margin: "0 0 10px" } }, "Set a goal race to see your training phases and a countdown."), form);
  const past = r.days_out < 0;
  body(el,
    h("div.hero-row", { style: { marginBottom: "12px" } },
      h("div", h("div", { style: { fontWeight: 700, fontSize: "17px" } }, r.race.name),
        h("div.sub", { style: { fontSize: "13px" } }, `${r.race.distance} · ${fmtDate(r.race.date, { weekday: "short", month: "long", day: "numeric", year: "numeric" })}`)),
      h("div", { style: { textAlign: "right" } },
        h("div.big.num", { style: { fontSize: "36px", color: !past && r.days_out <= 14 ? "var(--strain)" : null } }, past ? "Done" : r.days_out),
        past ? null : h("div.sub", { style: { fontSize: "12px" } }, r.days_out === 1 ? "day to go" : "days to go"))),
    !past && r.phases && r.phases.length ? h("div", { style: { display: "grid", gap: "6px", gridTemplateColumns: `repeat(${r.phases.length}, minmax(0, 1fr))` } },
      r.phases.map((p) => {
        const here = r.current_phase && p.name === r.current_phase.name;
        return h("div.inset", { style: { outline: here ? "2px solid var(--accent)" : null, padding: "10px" } },
          h("div", { style: { display: "flex", justifyContent: "space-between", fontSize: "13px" } }, h("b", p.name), h("span.sub", `${p.weeks} wk`)),
          h("div.sub", { style: { fontSize: "12px", marginTop: "4px" } }, p.focus),
          here ? h("div", { style: { fontSize: "11.5px", fontWeight: 700, marginTop: "6px" } }, "You are here") : null);
      })) : null,
    r.fuel_note ? h("p.chart-note", r.fuel_note) : null,
    h("div", { style: { marginTop: "10px" } }, form));
  addRacePrediction(el, r);
}

// ── 12-week review (Claude) ──────────────────────────────────────────────
function renderReview(el) {
  const out = h("div");
  const btn = h("button.btn", { type: "button" }, icon("sparkles"), "Write my review");
  const run = async (force) => {
    btn.disabled = true;
    clear(out, h("p.sub", "Reading 12 weeks of training…"));
    try {
      const r = await api(`/api/insights${force ? "?force=1" : ""}`, { fresh: true });
      clear(out, h("div.prose", { style: { whiteSpace: "pre-line" } }, mdLite(r.insights || "")),
        h("p.chart-note", r.weeks_analyzed ? `Based on ${r.weeks_analyzed} weeks · ${r.model || "Claude"}` : ""));
      btn.lastChild.textContent = "Rewrite";
    } catch (e) {
      clear(out, errorState(e));
    } finally { btn.disabled = false; }
  };
  btn.addEventListener("click", () => run(btn.lastChild.textContent === "Rewrite"));
  body(el, h("p.sub", { style: { margin: "0 0 12px" } }, "What's working, what isn't, and what to change. It uses one Claude call, so it only runs when you ask."), btn, out);
}
/** **bold** only; everything else stays text (no HTML injection). */
function mdLite(s) {
  return s.split(/(\*\*[^*]+\*\*)/g).map((part) => (/^\*\*[^*]+\*\*$/.test(part) ? h("strong", part.slice(2, -2)) : part));
}
