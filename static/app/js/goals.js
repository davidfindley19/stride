/* Goals card for Today: the race as a road from the day it was set
   to race day, then goals that track themselves. Data: /api/goals (goals.py),
   /api/race/plan and /api/race/predictions. */
import {
  h, api, icon, card, clear, ring, skeleton, errorState, openSheet, seg, toast,
  fmtDate, fmtMin, fmtHM, plural, todayISO,
} from "./core.js";
import { fmtRace } from "./predict.js";
import { calm, countUp, isDesktop } from "./desktop.js";

const LOOK = {
  run_miles: { icon: "run", color: "var(--s-run)" }, runs: { icon: "run", color: "var(--s-run)" },
  burn: { icon: "flame", color: "var(--s-burn)" }, rides: { icon: "bike", color: "var(--s-ride)" },
  sessions: { icon: "layers", color: "var(--ready)" }, hours: { icon: "timer", color: "var(--fuel)" },
  sleep: { icon: "moon", color: "var(--sleep)" },
};
const DISTANCES = ["5K", "10K", "Half Marathon", "Marathon", "50K", "50M", "100K", "100M"];
const PRED_KEY = { "5K": "5k", "10K": "10k", "Half Marathon": "half", Marathon: "marathon" };
const PER = { week: "a week", month: "a month", year: "a year" };
const num = (v) => (+v).toLocaleString("en-US", { maximumFractionDigits: 1 });

export function goalsCard(cls) {
  const el = card("Goals", { icon: "flag", color: "var(--s-run)", info: "goals", cls: `goals ${cls || ""}` }, skeleton(4));
  load(el);
  return el;
}

async function load(el) {
  const reload = () => load(el);
  try {
    const [g, r] = await Promise.all([api("/api/goals"), api("/api/race/plan")]);
    render(el, g, r, reload);
  } catch (e) {
    clear(el, el.querySelector(".card__head"), errorState(e, reload));
  }
}

function render(el, g, r, reload) {
  const head = el.querySelector(".card__head");
  head.querySelectorAll(".card__aside").forEach((x) => x.remove());
  const add = () => openGoal(null, g, reload);
  if (!g.goals.length && !r.race) {
    clear(el, head,
      h("p.sub", { style: { margin: "0 0 12px" } }, "What are you working toward? Stride tracks it from your Strava and Garmin data."),
      h("div.goal-start",
        h("button", { type: "button", onclick: () => openRace(null, reload), vars: { "--c": "var(--t-race)" } }, icon("flag"), h("b", "Set a race"), h("small", "Countdown and phases")),
        h("button", { type: "button", onclick: add, vars: { "--c": "var(--s-run)" } }, icon("trophy"), h("b", "Add a goal"), h("small", "Miles, sessions, sleep"))));
    return;
  }
  head.appendChild(h("div.card__aside",
    r.race ? null : h("button.link-btn", { type: "button", onclick: () => openRace(null, reload) }, icon("plus"), "Race"),
    h("button.link-btn", { type: "button", onclick: add }, icon("plus"), "Goal")));
  clear(el, head,
    r.race ? raceBlock(r, reload) : null,
    g.goals.length ? h("div.goal-list", g.goals.map((x) => goalRow(x, () => openGoal(x, g, reload)))) : null);
  countUp(el);
  celebrate(el, g.goals);
}

// ── Race ─────────────────────────────────────────────────────────────────
function raceBlock(r, reload) {
  const race = r.race, past = r.days_out < 0, today = r.days_out === 0;
  const edit = () => openRace(race, reload);
  const fit = h("p.race__fit", { hidden: true });
  if (!past) loadFit(fit, race);
  return h("section.race",
    h("button.race__top", { type: "button", onclick: edit, "aria-label": `${race.name}. Change race` },
      h("div", h("div.race__name", race.name),
        h("div.sub", `${race.distance} · ${fmtDate(race.date, { weekday: "short", month: "short", day: "numeric", year: "numeric" })}`)),
      h("div.race__count", past ? h("div.big", { style: { fontSize: "26px" } }, "Done") : today ? h("div.big", { style: { fontSize: "26px" } }, "Today!") : h("div.big", String(r.days_out)),
        past || today ? null : h("small", r.days_out === 1 ? "day to go" : "days to go"))),
    past ? h("p.sub", { style: { margin: 0 } }, "Hope it went well. ", h("button.link-btn", { type: "button", onclick: () => openRace(null, reload) }, "Set your next race"))
      : [road(r), fit]);
}

/** Days since the race was set, then the phases still to come. */
function road(r) {
  const day = 86400000, at = (iso) => new Date(iso + "T12:00").getTime();
  const total = Math.max(1, Math.round((at(r.race.date) - at(r.race.set_on || todayISO())) / day));
  const gone = Math.max(0, Math.min(total, total - r.days_out));
  const pct = (gone / total) * 100;
  const phases = (r.phases || []).filter((p) => p.weeks > 0);
  const now = r.current_phase;
  const COLOR = { Base: "var(--s-ride)", Build: "var(--s-burn)", Taper: "var(--sleep)" };
  return h("div",
    h("div.road", { role: "img", "aria-label": `${gone} of ${plural(total, "day")} done${now ? `. Now: ${now.name}` : ""}` },
      gone ? h("span.road__done", { style: { flex: gone } }) : null,
      phases.length ? phases.map((p) => h("span", { style: { flex: (r.days_out * p.weeks) / phases.reduce((a, x) => a + x.weeks, 0) }, vars: { "--c": COLOR[p.name] || "var(--s-run)" }, title: `${p.name}: ${plural(p.weeks, "week")}` })) : h("span", { style: { flex: Math.max(r.days_out, 0.01) }, vars: { "--c": "var(--sleep)" } }),
      h("i.road__me", { style: { left: `${Math.max(4, Math.min(92, pct))}%` } }, icon("run"))),
    phases.length ? h("ul.legend", { style: { marginTop: "14px" } }, phases.map((p) => h("li", h("span.key", { vars: { "--c": COLOR[p.name] || "var(--s-run)" } }), p.name + " ", h("b", `${p.weeks} wk`)))) : null,
    now ? h("p.race__now", h("b", `${now.name}: `), now.focus) : null);
}

async function loadFit(el, race) {
  let p; try { p = await api("/api/race/predictions", { ttl: 300000 }); } catch (e) { return; }   // the race works without it
  const t = p.race && p.race.time_s;
  const goal = race.goal_s, rough = p.race && p.race.confidence === "low" ? "roughly " : "";
  if (!t && !goal) return;
  if (!t) clear(el, "Goal ", h("b", fmtRace(goal)));
  else if (!goal) clear(el, `Finish on today's fitness: ${rough}`, h("b", fmtRace(t)));
  else {
    const gap = t - goal;
    clear(el, "Goal ", h("b", fmtRace(goal)), ` · today's fitness ${rough}`, h("b", fmtRace(t)),
      gap > 0 ? ` · ${gap < 60 ? `${Math.ceil(gap)} s` : fmtMin(Math.round(gap / 60))} to find` : h("span", { style: { color: "var(--good)", fontWeight: 650 } }, " · you're there"));
  }
  el.hidden = false;
}

// ── Goals ────────────────────────────────────────────────────────────────
function goalTitle(g) {
  const PERIOD = { ...PER, year: g.from_year && String(g.start || "").startsWith(String(g.from_year)) ? `in ${g.from_year}` : PER.year };
  if (g.metric === "sleep") return `Sleep ${num(g.target)} h a night`;
  if (g.metric === "run_miles") return `Run ${num(g.target)} mi ${PERIOD[g.period]}`;
  if (g.metric === "hours") return `Train ${num(g.target)} h ${PERIOD[g.period]}`;
  const what = { runs: "Run", burn: "Burn or strength", rides: "Ride", sessions: "Train" }[g.metric];
  return `${what} ${g.target === 1 ? "once" : `${num(g.target)}×`} ${PERIOD[g.period]}`;
}

function goalNote(g) {
  if (g.metric === "sleep") return g.value == null ? "Needs 3 nights of sleep data" : `${fmtHM(g.value * 3600)} average, last 7 nights`;
  if (g.upcoming) return g.starts_in === 1 ? "Starts tomorrow" : `Starts January 1 · ${g.starts_in} days to go`;
  const now = `${num(g.value)} of ${num(g.target)}${g.unit === "mi" || g.unit === "h" ? ` ${g.unit}` : ""}`;
  const left = g.days_left === 1 ? "last day" : `${g.days_left} days left`;
  if (g.done) return `${now} · done${g.streak > 1 ? ` · ${g.streak} weeks in a row` : ""}`;
  if (g.pace_diff == null) return `${now} · ${left}`;
  const d = Math.abs(g.pace_diff);
  return `${now} · ${d < 0.5 ? "on pace" : `${num(d)} ${g.pace_diff > 0 ? "ahead of" : "behind"} pace`} · ${left}`;
}

function goalRow(g, onclick) {
  const look = LOOK[g.metric] || LOOK.sessions;
  return h("button.goal", { type: "button", onclick, class: g.done ? "is-done" : "", vars: { "--c": look.color }, "aria-label": `${goalTitle(g)}. ${goalNote(g)}. Change goal` },
    h("div.goal__ring", ring(g.pct, look.color, { size: 52, stroke: 6 }), h("span", icon(g.done ? "check" : look.icon))),
    h("div", { style: { minWidth: 0 } }, h("div.goal__title", goalTitle(g)), h("div.goal__note", goalNote(g)),
      g.history ? h("div.goal__weeks", { title: "Last 8 weeks, then this one", "aria-hidden": "true" },
        g.history.map((w) => h("i", { class: w.hit ? "is-hit" : "", title: `Week of ${fmtDate(w.start)}: ${num(w.value)}` })),
        h("i.is-now", { class: g.done ? "is-hit" : "" })) : null),
    g.upcoming ? h("span.pill", "Next") : h("div.goal__pct", `${Math.floor(g.pct * 100)}%`));
}

/** A little confetti the first time a goal is reached in each period. */
function celebrate(el, goals) {
  for (const g of goals) {
    if (!g.done || g.metric === "sleep") continue;   // a rolling average isn't a finish line
    const key = `stride.goal.${g.id}.${g.metric}.${g.target}.${g.start}`;
    try { if (localStorage.getItem(key)) continue; localStorage.setItem(key, "1"); } catch (e) { return; }
    toast(`Goal reached: ${goalTitle(g)}`, 4000);
    if (calm()) return;
    const reach = Math.min(280, el.clientWidth / 2 - 12);   // stay on a phone's screen
    const colors = ["--s-run", "--s-burn", "--s-ride", "--fuel", "--sleep", "--ready"];
    const box = h("div.confetti", { "aria-hidden": "true" }, Array.from({ length: 36 }, (_, i) => {
      const a = Math.random() * Math.PI * 2, far = reach * (0.3 + Math.random() * 0.7);
      return h("i", { vars: { "--c": `var(${colors[i % colors.length]})`, "--x": `${Math.cos(a) * far}px`, "--y": `${Math.sin(a) * far * 0.7 - 70}px`, "--r": `${Math.random() * 720 - 360}deg`, "--d": `${Math.random() * 0.15}s` } });
    }));
    el.appendChild(box);
    setTimeout(() => box.remove(), 2400);
    return;
  }
}

// ── Editors (side panel) ─────────────────────────────────────────────────
async function save(sheet, err, url, opts, msg, reload) {
  err.textContent = "";
  try { await api(url, opts); sheet.close(); toast(msg); reload(); }
  catch (e) { err.textContent = (e && e.error) || "Couldn't save that. Try again."; }
}

function openGoal(goal, data, reload) {
  const metrics = data.metrics, usual = data.usual || {};
  // In December "year" would only mean the days that are left, so offer next year too
  const next = data.year + 1, december = new Date().getMonth() === 11 || (goal && goal.from_year === next);
  let metric = goal ? goal.metric : "run_miles", period = goal && goal.period !== "night" ? (goal.from_year === next ? "next" : goal.period) : "week";
  const PERIOD = { ...PER, year: december ? `in ${data.year}` : PER.year, next: `in ${next}` };
  const periods = [["week", "Week"], ["month", "Month"], ["year", december ? String(data.year) : "Year"]].concat(december ? [["next", String(next)]] : []);
  const target = h("input.input", { type: "number", min: "0", step: "any", inputmode: "decimal", "aria-label": "Target" });
  if (goal) target.value = goal.target;
  const unit = h("span"), hint = h("p.sub", { style: { margin: 0, fontSize: "13.5px" } }), when = h("div.goal-when"), err = h("p.err", { role: "alert" });
  const base = () => (usual[metric] == null ? null : usual[metric] * (metric === "sleep" ? 1 : { week: 1, month: 365 / 84, year: 365 / 7, next: 365 / 7 }[period]));
  const talk = () => {
    const b = base(), m = metrics.find((x) => x.key === metric);
    unit.textContent = metric === "sleep" ? "Hours a night" : `${m.label} ${PERIOD[period]}${m.unit === "mi" || m.unit === "h" ? ` (${m.unit})` : ""}`;
    const t = +target.value;
    const jump = (metric === "run_miles" || metric === "runs") && b > 0 && t > b * 1.5;
    hint.textContent = b == null ? "" : metric === "sleep" ? `You've averaged ${fmtHM(b * 3600)} over the last 30 nights.`
      : `At your last 4 weeks' rate you'd do about ${num(period === "week" ? b : Math.round(b))} ${PERIOD[period]}.${jump ? ` This is ${num(t / b)}× that, so build up to it.` : ""}${(period === "year" || period === "next") && data.year_so_far ? ` You've done ${num(data.year_so_far[metric])} so far in ${data.year}.` : ""}`;
  };
  const chips = h("div.goal-metrics", { role: "group", "aria-label": "What to track" }, metrics.map((m) => h("button.chip", { type: "button", "aria-pressed": String(m.key === metric), onclick: (e) => {
    metric = m.key;
    chips.querySelectorAll(".chip").forEach((c) => c.setAttribute("aria-pressed", String(c === e.currentTarget)));
    when.hidden = metric === "sleep"; talk();
  } }, h("span", { style: { color: LOOK[m.key].color, display: "inline-flex" } }, icon(LOOK[m.key].icon)), m.label)));
  when.appendChild(h("div.field", "How often", seg(periods, period, (v) => { period = v; talk(); }, "How often")));
  when.hidden = metric === "sleep";
  target.addEventListener("input", talk);
  const submit = () => {
    if (!(+target.value > 0)) { err.textContent = "Add a target above 0."; target.focus(); return; }
    save(sheet, err, "/api/goals", { method: "POST", body: { id: goal ? goal.id : null, metric, period: period === "next" ? "year" : period, target: +target.value,
      from_year: metric === "sleep" ? null : period === "next" ? next : period === "year" && goal && goal.from_year !== next ? goal.from_year : null } }, goal ? "Goal updated" : "Goal added", reload);
  };
  target.addEventListener("keydown", (e) => { if (e.key === "Enter") submit(); });
  const actions = [{ label: goal ? "Save" : "Add goal", onclick: submit }];
  if (goal) actions.unshift({ label: "Remove", kind: "danger", onclick: () => save(sheet, err, `/api/goals/${goal.id}`, { method: "DELETE" }, "Goal removed", reload) });
  const sheet = openSheet({ title: goal ? "Change goal" : "Add a goal", sub: "It updates itself from Strava and Garmin.", actions,
    body: [h("div.field", "Track", chips), when, h("label.field", unit, target), hint, err] });
  talk();
  if (isDesktop()) target.focus();   // on a phone the keyboard would cover the choices
}

async function openRace(race, reload) {
  const name = h("input.input", { type: "text", placeholder: "e.g. Dam to Dam", maxlength: "80" });
  const date = h("input.input", { type: "date", min: todayISO() });
  const dist = h("select.input", DISTANCES.map((d) => h("option", { value: d }, d)));
  const time = h("input.input", { type: "text", placeholder: "e.g. 1:59:30", autocomplete: "off" });
  const hint = h("p.sub", { style: { margin: 0, fontSize: "13.5px" } }), err = h("p.err", { role: "alert" });
  dist.value = "Half Marathon";
  if (race) { name.value = race.name; date.value = race.date; dist.value = race.distance; if (race.goal_s) time.value = fmtRace(race.goal_s); }
  const submit = () => {
    if (!name.value.trim() || !date.value) { err.textContent = "Add a name and a date."; return; }
    save(sheet, err, "/api/race/plan", { method: "POST", body: { name: name.value.trim(), date: date.value, distance: dist.value, goal_time: time.value.trim() } }, "Race saved", reload);
  };
  const actions = [{ label: "Save race", onclick: submit }];
  if (race) actions.unshift({ label: "Remove", kind: "danger", onclick: () => save(sheet, err, "/api/race/plan", { method: "DELETE" }, "Race removed", reload) });
  const sheet = openSheet({ title: race ? "Change race" : "Set a race", sub: "Stride builds the countdown and training phases around it.", actions,
    body: [h("label.field", "Race", name), h("div.form-row", h("label.field", "Date", date), h("label.field", "Distance", dist)), h("label.field", "Goal time (optional)", time), hint, err] });
  if (isDesktop()) name.focus();
  let preds = [];
  const talk = () => {
    const p = preds.find((x) => x.key === PRED_KEY[dist.value]);
    hint.textContent = p ? `Your recent runs point to about ${fmtRace(p.time_s)} right now (${p.confidence} confidence).` : "";
  };
  dist.addEventListener("change", talk);
  try { preds = (await api("/api/race/predictions", { ttl: 300000 })).predictions || []; talk(); } catch (e) { /* optional */ }
}
