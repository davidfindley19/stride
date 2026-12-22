/* Today: score rings, coach, today's plan, fuel, last night's vitals, this week, recent runs. */
import {
  h, api, icon, card, clear, ring, sparkline, rangeBar, skeleton, errorState, emptyState, openSheet,
  fmtMin, fmtHM, fmtPace, fmtDate, relDay, cleanTitle, runTitle, SPORT, SPORTS, RUN_TYPE, todayISO, mean, sd,
  statTile, makeChart, chartOptions, crosshair, col, alpha, infoButton, toast, forget,
} from "./core.js";
import { openRun } from "./run-detail.js";
import { sessionRow, droppedBanner } from "./plan-ui.js";
import { weatherCard } from "./weather.js";
import { bedtimeCard } from "./bedtime.js";
import { progressBars, kcalHero, suggestions, openLogSheet } from "./food.js";
import { sessionFuel, recoveryCard } from "./lab.js";
import { goalsCard } from "./goals.js";
import { signalsCard } from "./health-report.js";
import { countUp, layoutMode, setMood, watchLayout } from "./desktop.js";

const CALL = {
  go:     { label: "Go",      pill: "pill--good", note: "Recovered. Train as planned." },
  reduce: { label: "Go easy", pill: "pill--warn", note: "Train, but keep it aerobic." },
  rest:   { label: "Rest",    pill: "pill--bad",  note: "Take it easy today." },
  none:   { label: "No data", pill: "",           note: "Waiting for Garmin." },
};
const LOAD = {
  easing:   { label: "Easing off",   note: "Room to add work" },
  steady:   { label: "Steady",       note: "In the sweet spot" },
  ramping:  { label: "Ramping fast", note: "Hold or back off" },
  building: { label: "Building",     note: "Needs ~3 weeks of data" },
};

export async function mount(root) {
  const slots = {
    rings: card(null, { cls: "span-7" }, skeleton(3, 28)),
    coach: card("Coach", { icon: "sparkles", color: "var(--ready)", info: "coach", cls: "span-5" }, skeleton(3)),
    plan: card("Today's plan", { icon: "calendar", info: "plan", cls: "span-7", aside: h("a.link-btn", { href: "#train" }, "Week", icon("chevron")) }, skeleton(3, 40)),
    fuel: card("Fuel", { icon: "fuel", color: "var(--fuel)", info: "fuel", cls: "span-5", aside: h("a.link-btn", { href: "#fuel" }, "Plan", icon("chevron")) }, skeleton(4)),
    vitals: card("Last night", { icon: "moon", color: "var(--sleep)", info: "vitals", cls: "span-5", aside: h("a.link-btn", { href: "#health" }, "Trends", icon("chevron")) }, skeleton(5)),
    week: card("This week", { icon: "layers", info: "week" }, skeleton(4)),
    recent: card("Recent runs", { icon: "run", color: "var(--s-run)", aside: h("a.link-btn", { href: "#runs" }, "All runs", icon("chevron")) }, skeleton(3, 40)),
    weather: weatherCard(),   // fills itself in (weather.js)
    bedtime: bedtimeCard(),   // hidden until the evening (bedtime.js)
    recovery: recoveryCard(), // hidden unless a workout just finished (lab.js)
  };
  place(root, slots, layoutMode());
  watchLayout("today", (mode) => place(root, slots, mode));

  const rec = api("/api/recovery/today");
  const hist = api("/api/recovery/history?days=45");
  const load = api("/api/training/load?days=28");
  const week = api("/api/plan/week");

  Promise.all([rec, hist, load]).then(([r, hs, l]) => renderRings(slots.rings, r, hs, l))
    .catch((e) => clear(slots.rings, errorState(e, () => mount(root))));
  Promise.all([rec, hist]).then(([r, hs]) => renderVitals(slots.vitals, r, hs))
    .catch((e) => replaceBody(slots.vitals, errorState(e)));
  week.then((w) => {
    renderPlan(slots.plan, w, root);
    loadCoach(slots.coach, w);
  }).catch((e) => { replaceBody(slots.plan, errorState(e)); loadCoach(slots.coach, null); });
  Promise.all([week, api("/api/training/volume?weeks=2"), api("/api/hr/zones?weeks=1").catch(() => null)])
    .then(([w, v, z]) => renderWeek(slots.week, w, v, z))
    .catch((e) => replaceBody(slots.week, errorState(e)));
  const loadFuel = () => Promise.all([api("/api/fuel/plan", { ttl: 300000 }), api(`/api/food/day?date=${todayISO()}`, { fresh: true }).catch(() => null)])
    .then(([f, food]) => renderFuel(slots.fuel, f, food, loadFuel))
    .catch((e) => replaceBody(slots.fuel, errorState(e)));
  loadFuel();
  api("/api/runs", { ttl: 300000 }).then((f) => renderRecent(slots.recent, f))
    .catch((e) => replaceBody(slots.recent, errorState(e)));
}

/** Phones get one list; desktops get the day's verdict on top and columns of
    cards that are only as tall as what's in them. Moving the real elements (not
    CSS order) keeps the reading and tab order right in every layout. */
function place(root, s, mode) {
  root.classList.toggle("view--today", mode !== "phone");
  if (!s.goals) s.goals = goalsCard();
  if (!s.signals) s.signals = signalsCard();   // hidden unless last night stands out
  if (mode === "phone") {
    clear(root, s.rings, s.coach, s.signals, s.bedtime, s.plan, s.recovery, s.weather, s.fuel, s.goals, s.vitals, s.week, s.recent);
    return;
  }
  const cols = mode === "four" ? [[s.plan, s.weather], [s.week, s.recent], [s.recovery, s.goals, s.fuel], [s.bedtime, s.vitals]]
    : mode === "three"
    ? [[s.plan, s.weather, s.week], [s.recovery, s.goals, s.fuel], [s.bedtime, s.vitals, s.recent]]
    : [[s.plan, s.weather, s.week, s.recent], [s.recovery, s.goals, s.fuel, s.bedtime, s.vitals]];
  s.plan.classList.add("is-lead");
  cols.forEach((col, c) => col.forEach((el, r) => el.style.setProperty("--i", 2 + c + r * 2)));
  clear(root, h("section.hero", { "aria-label": "How you're doing today" }, s.coach, s.rings), s.signals,
    h("div.columns", cols.map((col) => h("div.stack", col))));
}

function replaceBody(cardEl, ...kids) {
  const head = cardEl.querySelector(".card__head");
  clear(cardEl, head, ...kids);
  countUp(cardEl);
}

// ── Rings ────────────────────────────────────────────────────────────────
function renderRings(el, r, hist, l) {
  const rd = r.readiness || {}, t = r.today;
  const call = CALL[rd.call] || CALL.none;
  const ratio = l && l.ratio != null ? l.ratio : null;
  const ls = LOAD[l && l.status] || LOAD.building;
  const sleepScore = t && t.sleep_score;

  const tile = (label, ic, color, value, frac, unit, state, onclick) =>
    h("button.ring-tile", { type: "button", onclick, "aria-label": `${label}: ${value} ${unit}. ${state}. Details` },
      h("div.ring", ring(frac, color), h("div.ring__center", h("span.ring__value", value), h("span.ring__unit", unit))),
      h("span.ring-tile__label", h("span", { style: { color } }, icon(ic)), label),
      h("span.ring-tile__state", state));

  clear(el,
    h("div.rings",
      tile("Readiness", "bolt", "var(--ready)", rd.score != null ? rd.score : "—", (rd.score || 0) / 100, "of 100", call.label, () => readinessSheet(r)),
      tile("Strain", "gauge", "var(--strain)", ratio != null ? Math.round(ratio * 100) + "%" : "—", ratio != null ? ratio / 1.5 : 0, "of usual", ls.label, () => strainSheet(l)),
      tile("Sleep", "moon", "var(--sleep)", sleepScore != null ? sleepScore : "—", (sleepScore || 0) / 100, t && t.sleep_seconds ? fmtHM(t.sleep_seconds) : "score", sleepWord(sleepScore), () => sleepSheet(t, hist))),
    syncLine(r));
  setMood(rd.call);
  countUp(el);
}
function sleepWord(s) { return s == null ? "No data" : s >= 80 ? "Good" : s >= 60 ? "Fair" : "Poor"; }

function syncLine(r) {
  const sync = r.sync || {};
  const at = sync.last_sync || (r.today && r.today.updated_at);
  const when = at ? new Date(at).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" }) : null;
  const btn = h("button.link-btn", { type: "button", style: { marginLeft: "auto" } }, icon("refresh"), "Sync Garmin");
  btn.addEventListener("click", async () => {
    btn.disabled = true; btn.querySelector("svg").style.animation = "spin .9s linear infinite";
    try {
      const res = await api("/api/garmin/sync?days=3", { method: "POST" });
      if (res && res.error) throw res;   // the endpoint reports sync errors with a 200
      forget(); toast("Garmin synced"); mount(document.getElementById("view-today"));
    }
    catch (e) { toast("Sync failed"); btn.disabled = false; }
  });
  let msg = when ? `Garmin synced ${when}` : "Not synced yet";
  if (sync.error) msg = /not set/i.test(sync.error) ? "Garmin isn't connected (set GARMIN_PERSONAL_API_KEY)" : "Garmin sync failed";
  return h("div.sync-line", { style: { display: "flex", alignItems: "center", marginTop: "10px", fontSize: "12px", color: "var(--sub)" } }, msg, btn);
}

function readinessSheet(r) {
  const rd = r.readiness || {}, call = CALL[rd.call] || CALL.none, c = rd.components || {};
  const parts = [["HRV", c.hrv, "35%"], ["Sleep", c.sleep, "25%"], ["Resting HR", c.rhr, "20%"], ["Body Battery", c.body_battery, "20%"]];
  openSheet({
    title: `Readiness ${rd.score ?? "—"}`,
    sub: call.note,
    body: [
      h("div", { style: { display: "flex", gap: "8px", alignItems: "center" } }, h("span.pill", { class: call.pill }, call.label), infoButton("readiness")),
      h("div.macros", parts.map(([k, v, w]) => h("div.macro",
        h("span.macro__label", k), h("div.macro__bar", h("span", { style: { width: (v || 0) + "%" }, vars: { "--c": "var(--ready)" } })),
        h("span.macro__value", v != null ? v : "—", h("small.sub", { style: { fontSize: "11px", marginLeft: "4px" } }, w))))),
      (rd.reasons || []).filter((x) => !/^\(/.test(x)).length
        ? h("ul", { style: { margin: 0, paddingLeft: "18px", color: "var(--sub)" } }, rd.reasons.filter((x) => !/^\(/.test(x)).map((x) => h("li", x)))
        : null,
      h("p.sub", { style: { margin: 0, fontSize: "13px" } }, "Each part is scored 0–100 against your own normal, then weighted."),
    ],
  });
}

function strainSheet(l) {
  if (!l) return;
  const ls = LOAD[l.status] || LOAD.building;
  const box = h("div.chart");
  openSheet({
    title: `Strain ${l.ratio != null ? Math.round(l.ratio * 100) + "%" : ""}`,
    sub: `${ls.label}. ${ls.note}.`,
    body: [
      h("div.stat-grid", statTile("Last 7 days", Math.round(l.acute ?? 0), "load"), statTile("Usual week", Math.round(l.chronic ?? 0), "load", "4-week average")),
      box,
      h("ul.legend", h("li", h("span.key.key--line", { vars: { "--c": "var(--strain)" } }), "7-day load"),
        h("li", h("span.key.key--band", { vars: { "--c": "var(--ready)" } }), "Steady zone (80–130% of usual)")),
      h("p.sub", { style: { margin: 0, fontSize: "13px" } }, "Garmin training load from every sport, so Burn and Zwift count too."),
      infoButton("strain"),
    ],
  });
  loadChart(box, l.days || [], true);
}

export function loadChart(box, days, still) {
  return makeChart(box, () => {
    const o = chartOptions({ yTicks: (v) => Math.round(v) });
    if (still) o.animation = false;
    o.plugins.tooltip.callbacks = {
      title: (it) => fmtDate(days[it[0].dataIndex].date, { weekday: "short", month: "short", day: "numeric" }),
      label: (c) => (c.datasetIndex === 0 ? ` ${Math.round(c.parsed.y)} 7-day load` : null),
      afterBody: (it) => { const d = days[it[0].dataIndex]; return d.chronic ? `Steady zone ${Math.round(d.chronic * 0.8)}–${Math.round(d.chronic * 1.3)}` : ""; },
    };
    o.plugins.tooltip.filter = (i) => i.datasetIndex === 0;
    const band = col("var(--ready)");
    return {
      type: "line",
      data: {
        labels: days.map((d) => fmtDate(d.date)),
        datasets: [
          { data: days.map((d) => d.acute), borderColor: col("var(--strain)"), borderWidth: 2, pointRadius: 0, pointHoverRadius: 4, tension: 0.3, order: 0 },
          { data: days.map((d) => (d.chronic ? d.chronic * 1.3 : null)), borderWidth: 0, pointRadius: 0, fill: "+1", backgroundColor: alpha(band, 0.13), tension: 0.3, order: 2 },
          { data: days.map((d) => (d.chronic ? d.chronic * 0.8 : null)), borderWidth: 0, pointRadius: 0, fill: false, tension: 0.3, order: 2 },
        ],
      },
      options: o, plugins: [crosshair],
    };
  });
}

function sleepSheet(t, hist) {
  const nights = hist.filter((x) => x.sleep_seconds).slice(-14);
  const box = h("div.chart.chart--sm");
  const stages = t ? [["Deep", t.deep_seconds, "var(--sleep)"], ["REM", t.rem_seconds, "var(--s-run)"], ["Light", t.light_seconds, "var(--s-ride)"], ["Awake", t.awake_seconds, "var(--z1)"]] : [];
  const tot = stages.reduce((a, s) => a + (s[1] || 0), 0);
  const avg = mean(nights.map((n) => n.sleep_seconds));
  openSheet({
    title: t && t.sleep_seconds ? `Slept ${fmtHM(t.sleep_seconds)}` : "Sleep",
    sub: t && t.sleep_score != null ? `Score ${t.sleep_score} · ${sleepWord(t.sleep_score)}${avg ? ` · 14-night average ${fmtHM(avg)}` : ""}` : "No sleep data for last night.",
    body: [
      tot ? h("div",
        h("div.stackbar", { style: { height: "14px" } }, stages.map(([k, v, c]) => v ? h("span", { vars: { "--c": c }, style: { flex: v }, title: `${k} ${fmtHM(v)}` }) : null)),
        h("ul.legend", { style: { marginTop: "8px" } }, stages.map(([k, v, c]) => h("li", h("span.key", { vars: { "--c": c } }), k + " ", h("b", fmtHM(v || 0)))))) : null,
      h("h3", { style: { margin: "6px 0 0", fontSize: "15px" } }, "Last 14 nights"),
      box,
      infoButton("sleep"),
    ],
  });
  makeChart(box, () => {
    const o = chartOptions({ yTicks: (v) => v + "h" });
    o.animation = false;
    o.plugins.tooltip.callbacks = { title: (it) => fmtDate(nights[it[0].dataIndex].date, { weekday: "short", month: "short", day: "numeric" }), label: (c) => ` ${fmtHM(nights[c.dataIndex].sleep_seconds)} · score ${nights[c.dataIndex].sleep_score ?? "—"}` };
    return { type: "bar", data: { labels: nights.map((n) => fmtDate(n.date, { weekday: "narrow" })), datasets: [{ data: nights.map((n) => +(n.sleep_seconds / 3600).toFixed(2)), backgroundColor: col("var(--sleep)"), borderRadius: 4, maxBarThickness: 22 }] }, options: o };
  });
}

// ── Coach ────────────────────────────────────────────────────────────────
function plannedLabel(w) {
  const d = w && (w.days || []).find((x) => x.is_today);
  if (!d) return "";
  const done = d.sessions.filter((s) => s.status === "done" || s.status === "swapped").map((s) => cleanTitle(s.title));
  const extras = (d.extras || []).map((x) => `${x.label} ${x.minutes} min`);
  const todo = d.sessions.filter((s) => s.status === "today").map((s) => `${cleanTitle(s.title)} (${s.minutes} min)`);
  const parts = [];
  if (done.length || extras.length) parts.push("Already done today: " + done.concat(extras).join(", "));
  if (todo.length) parts.push("Planned: " + todo.join(", "));
  return parts.join(". ");
}

async function loadCoach(el, w, force) {
  el.classList.add("is-pending");
  const head = el.querySelector(".card__head");
  if (!el.querySelector(".coach")) replaceBody(el, h("div.coach", h("div.coach__avatar", icon("sparkles")), h("div", h("p.coach__head", "Writing today's brief…"), h("p.coach__body", ""))));
  const planned = plannedLabel(w);
  try {
    const b = await api(`/api/brief/today?${planned ? "planned=" + encodeURIComponent(planned) : ""}${force ? "&force=1" : ""}`, { ttl: 600000, fresh: force });
    const lines = (b.text || "").split("\n").map((x) => x.trim()).filter(Boolean);
    let headline = lines[0] || "", rest = lines.slice(1).join("\n");
    if (b.source !== "ai" && lines.length === 1) {
      const m = headline.match(/^(.+?[.!])\s+(.*)$/);
      if (m) { headline = m[1]; rest = m[2]; }
    }
    const refresh = h("button.link-btn", { type: "button", onclick: () => loadCoach(el, w, true) }, icon("refresh"), "Rewrite");
    clear(el, head, h("div.coach",
      h("div.coach__avatar", icon("sparkles")),
      h("div", { style: { minWidth: 0 } },
        h("p.coach__head", headline), rest ? h("p.coach__body", rest) : null,
        h("div.coach__src", { style: { display: "flex", alignItems: "center", gap: "10px" } },
          b.source === "ai" ? "Written by Claude from your data" : (b.note ? `Rules-based. ${b.note}` : "Rules-based (add an Anthropic API key for a written brief)"), refresh))));
  } catch (e) {
    replaceBody(el, errorState(e, () => loadCoach(el, w, true)));
  } finally {
    el.classList.remove("is-pending");
  }
}

// ── Today's plan ─────────────────────────────────────────────────────────
function renderPlan(el, w, root) {
  const d = (w.days || []).find((x) => x.is_today);
  const kids = [];
  if (!w.in_block) kids.push(h("p.sub", { style: { margin: "0 0 10px" } }, "You're outside the plan's dates."));
  if (!d || (!d.sessions.length && !(d.extras || []).length)) {
    kids.push(h("div.session", { vars: { "--c": "var(--s-context)" } },
      h("div.session__icon", icon("moon")), h("div", h("div.session__title", "Rest day"), h("div.session__meta", "Nothing planned. Recovery is training too.")), h("span")));
  } else {
    kids.push(h("div.sessions",
      d.sessions.map((s) => sessionRow(s)),
      (d.extras || []).map((x) => sessionRow({ title: x.name || x.label, sport: x.sport, minutes: x.minutes, status: "done", actual: { minutes: x.minutes, time: x.time }, extra: true, miles: x.miles }))));
  }
  const holder = h("div");
  kids.push(holder);
  replaceBody(el, ...kids);
  api("/api/plan/dropped").then((r) => {
    if ((r.dropped || []).length) clear(holder, h("div", { style: { marginTop: "12px" } }, droppedBanner(r.dropped, () => mount(root))));
  }).catch(() => {});
}

// ── Fuel ─────────────────────────────────────────────────────────────────
function renderFuel(el, f, food, reload) {
  const d = (f.days || []).find((x) => x.is_today);
  if (!d) return replaceBody(el, emptyState("No fuel plan for today."));
  const t = d.timing || {};
  const typePill = h("span.pill", { class: `dtype-${d.effective_type || d.day_type}`, style: { background: "color-mix(in srgb, var(--c) 14%, transparent)", color: "var(--text)" } },
    h("span.dot"), t.label || d.display_type);
  const logBtn = h("button.btn.btn--small", { type: "button", onclick: () => openLogSheet({ onDone: reload }) }, icon("plus"), "Log food");
  // Once anything is logged: eaten vs target, what's left and what to eat next
  if (food && food.target && (food.entries || []).length) {
    return replaceBody(el,
      kcalHero(food),
      progressBars(food),
      suggestions(food, reload, { limit: 2, compact: true }),
      sessionFuel(d.session_fuel, { compact: true }),
      h("div", { style: { display: "flex", gap: "8px", alignItems: "center", marginTop: "12px", flexWrap: "wrap" } }, logBtn, typePill));
  }
  return renderTargets(el, d, t, typePill, logBtn);
}

function renderTargets(el, d, t, typePill, logBtn) {
  const m = d.macros || {};
  const kcal = (g, per) => g * per;
  const total = (m.carbs_g || 0) * 4 + (m.protein_g || 0) * 4 + (m.fat_g || 0) * 9 || 1;
  const row = (k, g, per, c) => h("div.macro", h("span.macro__label", k),
    h("div.macro__bar", h("span", { style: { width: Math.round((kcal(g, per) / total) * 100) + "%" }, vars: { "--c": c } })),
    h("span.macro__value", g, h("small.sub", { style: { fontSize: "11px" } }, " g")));
  replaceBody(el,
    h("div.hero-row", { style: { marginBottom: "14px" } },
      h("div.big.num", (m.calories || 0).toLocaleString(), h("small", "kcal")),
      typePill),
    h("div.macros",
      row("Carbs", m.carbs_g || 0, 4, "var(--fuel)"),
      row("Protein", m.protein_g || 0, 4, "var(--heart)"),
      row("Fat", m.fat_g || 0, 9, "var(--sleep)")),
    t.summary ? h("p.sub", { style: { margin: "14px 0 0", fontSize: "13.5px" } }, t.summary) : null,
    t.pre || t.post ? h("details", { style: { marginTop: "10px", fontSize: "13.5px" } },
      h("summary.link-btn", { style: { cursor: "pointer" } }, "Before, during and after"),
      h("div.timing", { style: { marginTop: "10px" } },
        [["Before", t.pre], ["During", t.during], ["After", t.post]].map(([k, v]) => v ? h("div.inset", h("div.timing__label", k), h("p", v)) : null))) : null,
    sessionFuel(d.session_fuel, { compact: true }),
    h("div", { style: { marginTop: "12px" } }, logBtn));
}

// ── Vitals ───────────────────────────────────────────────────────────────
function renderVitals(el, r, hist) {
  const t = r.today;
  if (!t) return replaceBody(el, emptyState(r.sync && r.sync.error ? "Garmin isn't connected yet." : "Waiting for last night's data from Garmin."));
  const prior = hist.filter((x) => x.date < t.date).slice(-30);
  const band = (key, k = 1) => {
    const vals = prior.map((x) => x[key]).filter((v) => v != null);
    if (vals.length < 5) return [null, null, null];
    const m = mean(vals), s = sd(vals) || 0;
    return [m - k * s, m + k * s, m];
  };
  const spark = (key) => prior.slice(-13).map((x) => x[key]).concat([t[key]]);
  const vital = (ic, color, label, value, unit, lo, hi, avg, scale, note, sparkKey) => {
    if (value == null) return null;
    const vals = [value, lo, hi].filter((v) => v != null);
    const min = scale ? scale[0] : Math.min(...vals) * 0.85, max = scale ? scale[1] : Math.max(...vals) * 1.15;
    return h("div.vital", { vars: { "--c": color }, title: avg != null ? `30-day average ${avg}` : null },
      h("div.vital__icon", icon(ic)),
      h("div", { style: { minWidth: 0 } }, h("div.vital__label", label), h("div.vital__note", note)),
      h("div.vital__value", value, h("small", unit)),
      rangeBar(value, lo, hi, min, max, color));
  };
  const inOut = (v, lo, hi, unit, fmt = (x) => Math.round(x)) =>
    lo == null ? "" : `${v < lo ? "Lower than usual" : v > hi ? "Higher than usual" : "Usual range"} (${fmt(lo)}–${fmt(hi)}${unit})`;

  const [rl, rh] = band("resting_hr");
  const [sl, sh] = band("sleep_seconds");
  const [bl, bh] = band("bb_max");
  const [pl, ph] = band("respiration_avg");
  const [xl, xh] = band("stress_avg");
  const hl = t.hrv_baseline_low, hh = t.hrv_baseline_high;
  replaceBody(el, h("div.vitals",
    vital("wave", "var(--ready)", "HRV", t.hrv_last_night, "ms", hl, hh, null, null, hl ? inOut(t.hrv_last_night, hl, hh, " ms") : ""),
    vital("heart", "var(--heart)", "Resting HR", t.resting_hr, "bpm", rl, rh, null, null, inOut(t.resting_hr, rl, rh, "")),
    vital("moon", "var(--sleep)", "Sleep", t.sleep_seconds != null ? +(t.sleep_seconds / 3600).toFixed(1) : null, "h", sl && sl / 3600, sh && sh / 3600, null, [3, 10], inOut(t.sleep_seconds / 3600, sl && sl / 3600, sh && sh / 3600, "h", (x) => x.toFixed(1))),
    vital("battery", "var(--fuel)", "Body Battery", t.bb_max, "", bl, bh, null, [0, 100], t.bb_charged ? `Charged +${t.bb_charged} overnight` : inOut(t.bb_max, bl, bh, "")),
    vital("lungs", "var(--s-run)", "Respiration", t.respiration_avg, "brpm", pl, ph, null, null, inOut(t.respiration_avg, pl, ph, "")),
    t.spo2_avg ? vital("drop", "var(--heart)", "Blood oxygen", t.spo2_avg, "%", 94, 100, null, [85, 100], t.spo2_avg >= 94 ? "Normal (94–100%)" : "Below 94%") : null,
    vital("bolt", "var(--strain)", "Sleep stress", t.sleep_avg_stress != null ? Math.round(t.sleep_avg_stress) : null, "", null, null, null, [0, 50], "Lower is better; under 15 is restful")));
}

// ── This week ────────────────────────────────────────────────────────────
function renderWeek(el, w, v, z) {
  const used = new Set();
  const strip = h("div.week", (w.days || []).map((d) => {
    const marks = [];
    d.sessions.forEach((s) => {
      const sp = s.status === "swapped" && s.actual ? s.actual.sport : s.sport;
      used.add(sp);
      const cls = s.status === "done" || s.status === "swapped" ? "" : s.status === "missed" ? "is-missed" : s.status === "skipped" ? "is-missed" : "is-planned";
      marks.push(h("span.mark", { class: cls, vars: { "--c": SPORT[sp] ? SPORT[sp].color : "var(--s-other)" }, title: `${cleanTitle(s.title)} · ${s.status}` }));
    });
    (d.extras || []).forEach((x) => { used.add(x.sport); marks.push(h("span.mark", { vars: { "--c": (SPORT[x.sport] || SPORT.other).color }, title: `${x.label} · ${x.minutes} min` })); });
    return h("div.wday", { class: d.is_today ? "is-today" : "", "aria-label": `${d.dow}: ${d.sessions.length + (d.extras || []).length} sessions` },
      h("span.wday__dow", d.dow.slice(0, 1) + d.dow.slice(1, 3).toLowerCase()),
      h("span.wday__num", String(new Date(d.date + "T12:00").getDate())),
      h("span.wday__marks", marks));
  }));
  const weeks = (v && v.weeks) || [];
  const cur = weeks[weeks.length - 1] || {}, prev = weeks[weeks.length - 2] || {};
  const dt = (cur.total || 0) - (prev.total || 0);
  replaceBody(el,
    strip,
    h("ul.legend", { style: { margin: "10px 0 14px" } },
      SPORTS.filter((s) => used.has(s)).map((s) => h("li", h("span.key", { vars: { "--c": SPORT[s].color } }), SPORT[s].label)),
      h("li", h("span.key.key--ring", { vars: { "--c": "var(--sub)" } }), "Planned")),
    h("div.stat-grid.stat-grid--3",
      statTile("Training time", fmtMin(cur.total || 0), null, prev.total != null ? `${dt >= 0 ? "+" : "−"}${fmtMin(Math.abs(dt))} vs last week (full)` : ""),
      statTile("Sessions", `${w.completed ?? 0}/${w.total ?? 0}`, null, w.key_total ? `${w.key_done} of ${w.key_total} key done` : "No plan this week"),
      statTile("Easy share", z && z.easy_pct != null ? z.easy_pct + "%" : "—", null, z && z.easy_pct != null ? (z.easy_pct >= 75 ? "On target (~80%)" : "Aim for ~80% in Z1–2") : "No HR data")));
}

// ── Recent runs ──────────────────────────────────────────────────────────
export function runRow(r, labels) {
  const t = RUN_TYPE[r.type] || RUN_TYPE.easy;
  return h("button.row", { type: "button", onclick: () => openRun(r.id, runTitle(r, labels)) },
    h("div.row__thumb", { vars: { "--c": t.color } }, r.route ? routeSvg(r.route) : icon(r.indoor ? "timer" : "run")),
    h("div", { style: { minWidth: 0 } },
      h("div.row__title", runTitle(r, labels)),
      h("div.row__meta", [relDay(r.date), r.pace_s ? `${fmtPace(r.pace_s)}/mi` : null, r.hr ? `${r.hr} bpm` : null].filter(Boolean).join(" · "))),
    h("div.row__right", h("div.row__big", r.miles.toFixed(2), h("small.sub", { style: { fontSize: "12px" } }, " mi")),
      h("span.type-pill", { vars: { "--c": t.color } }, t.label)));
}
export function routeSvg(d) {
  const NS = "http://www.w3.org/2000/svg";
  const s = document.createElementNS(NS, "svg");
  s.setAttribute("viewBox", "0 0 100 100"); s.setAttribute("class", "route"); s.setAttribute("aria-hidden", "true");
  const p = document.createElementNS(NS, "path");
  p.setAttribute("d", d); p.setAttribute("pathLength", "1"); p.setAttribute("fill", "none"); p.setAttribute("stroke", "currentColor");
  p.setAttribute("stroke-width", "6"); p.setAttribute("stroke-linecap", "round"); p.setAttribute("stroke-linejoin", "round");
  s.appendChild(p);
  return s;
}
function renderRecent(el, f) {
  const runs = (f.runs || []).slice(0, 4);
  if (!runs.length) return replaceBody(el, emptyState("No runs yet."));
  replaceBody(el, h("div.list", runs.map((r) => runRow(r, f.type_labels))));
}
