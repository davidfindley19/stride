/* Food log (Fuelin-style): what you've eaten against the day's targets, what's
   left, meals from your plans that fit it, a quick log sheet and a consistency trend.
   Data: /api/food/day, /api/food/log, /api/food/foods, /api/food/trend (fuel_lab.py). */
import {
  h, api, icon, card, clear, skeleton, errorState, emptyState, openSheet, toast, fmtDate, todayISO,
  seg, makeChart, chartOptions, col, tableToggle,
} from "./core.js";

export const MACROS = [["protein", "Protein", "var(--heart)"], ["carbs", "Carbs", "var(--fuel)"], ["fat", "Fat", "var(--sleep)"]];
const SLOT_ORDER = ["breakfast", "pre", "during", "post", "lunch", "snack", "dinner"];
const SLOT_LABEL = { breakfast: "Breakfast", lunch: "Lunch", snack: "Snack", dinner: "Dinner",
  pre: "Before training", during: "During training", post: "After training" };

export function slotNow(hour = new Date().getHours()) {
  return hour < 11 ? "breakfast" : hour < 15 ? "lunch" : hour < 17 ? "snack" : hour < 21 ? "dinner" : "snack";
}
const macroLine = (m) => [m.cal != null ? `${Math.round(m.cal)} kcal` : null, `${Math.round(m.protein || 0)}g P`,
  `${Math.round(m.carbs || 0)}g C`, `${Math.round(m.fat || 0)}g F`].filter(Boolean).join(" · ");

/** Eaten vs target, one bar per macro (amber once 10% over). */
export function progressBars(day) {
  const t = day.target || {}, e = day.eaten || {};
  const row = (label, k, c, unit = "g") => {
    const v = Math.round(e[k] || 0), goal = t[k] || 0;
    const pct = goal ? Math.min(100, Math.round((v / goal) * 100)) : 0;
    return h("div.macro.macro--wide", { "aria-label": `${label}: ${v} of ${goal}${unit}` },
      h("span.macro__label", label),
      h("div.macro__bar", h("span", { style: { width: pct + "%" }, vars: { "--c": goal && v > goal * 1.1 ? "var(--warn)" : c } })),
      h("span.macro__value", v.toLocaleString(), h("small.sub", { style: { fontSize: "11px", fontWeight: 500 } }, ` / ${goal.toLocaleString()}${unit}`)));
  };
  return h("div.macros", MACROS.map(([k, l, c]) => row(l, k, c)));
}

/** "1,240 of 2,900 kcal · 1,660 left" */
export function kcalHero(day) {
  const t = day.target || {}, e = day.eaten || {}, left = (t.cal || 0) - (e.cal || 0);
  return h("div.hero-row", { style: { marginBottom: "12px" } },
    h("div.big.num", Math.round(e.cal || 0).toLocaleString(), h("small", `of ${(t.cal || 0).toLocaleString()} kcal`)),
    h("span.pill", { class: left >= 0 ? "" : "pill--warn" }, left >= 0 ? `${left.toLocaleString()} left` : `${(-left).toLocaleString()} over`));
}

// ── Food log card (Fuel tab) ─────────────────────────────────────────────
/** A self-loading card for one day's log. onChange runs after any log/delete. */
export function foodCard(date, { onChange, cls = "span-12" } = {}) {
  const el = card("Food log", { icon: "check", color: "var(--fuel)", info: "foodlog", cls }, skeleton(4));
  load(el, date, onChange);
  return el;
}

async function load(el, date, onChange) {
  const head = el.querySelector(".card__head");
  head.querySelector(".card__aside")?.remove();
  if (date > todayISO()) return clear(el, head, emptyState("You can log food for today and earlier days."));
  let d;
  try { d = await api(`/api/food/day?date=${date}`, { fresh: true }); }
  catch (e) { clear(el, head, errorState(e, () => load(el, date, onChange))); return; }
  const refresh = () => { load(el, date, onChange); if (onChange) onChange(); };
  head.querySelector(".card__aside")?.remove();
  head.appendChild(h("div.card__aside", h("button.btn.btn--small", { type: "button", onclick: () => openLogSheet({ date, onDone: refresh }) }, icon("plus"), "Log food")));
  if (!d.target) return clear(el, head, emptyState("No targets for this day."));

  const entries = d.entries || [];
  const bySlot = SLOT_ORDER.map((s) => [s, entries.filter((x) => (x.slot || "snack") === s)]).filter(([, xs]) => xs.length);
  const list = entries.length ? h("div.list", { style: { marginTop: "14px" } }, bySlot.map(([s, xs]) => [
    h("div.sub", { style: { fontSize: "12px", fontWeight: 700, textTransform: "uppercase", letterSpacing: ".04em", padding: "10px 0 2px" } }, SLOT_LABEL[s] || s),
    xs.map((x) => h("div.food-row",
      h("div", { style: { minWidth: 0 } }, h("div.row__title", x.name), h("div.row__meta", macroLine(x))),
      x.source === "loseit" ? h("span.tag", { title: "Change this one in Lose It" }, "Lose It") : h("button.icon-btn", { type: "button", "aria-label": `Remove ${x.name}`, onclick: async () => {
        try { await api(`/api/food/log/${x.id}`, { method: "DELETE" }); toast("Removed"); refresh(); }
        catch (e) { toast((e && e.error) || "Couldn't remove that."); }
      } }, icon("x")))),
  ])) : h("p.sub", { style: { margin: "14px 0 0", fontSize: "13.5px" } },
    d.is_today ? "Nothing logged yet today. Log as you go and Stride shows what's left and what to eat next." : "Nothing logged for this day.");

  clear(el, head, kcalHero(d), progressBars(d),
    d.sodium_mg ? h("p.sub", { style: { margin: "10px 0 0", fontSize: "13px" } }, "Sodium ", h("b.tnum", { style: { color: "var(--text)" } }, `${d.sodium_mg.toLocaleString()} mg`), " from Lose It") : null,
    suggestions(d, refresh), list);
}

/** Meals that fit the next eating occasion, with one-tap logging. */
export function suggestions(d, onDone, { limit = 3, compact = false } = {}) {
  const s = d.suggest;
  if (!s) return null;
  if (s.done) return h("p", { style: { margin: "14px 0 0", fontWeight: 600, fontSize: "14px" } }, "Targets met for today. Eat to hunger from here.");
  if (!s.meals || !s.meals.length) return null;
  return h("div", { style: { marginTop: "14px" } },
    h("div", { style: { display: "flex", alignItems: "baseline", gap: "8px", flexWrap: "wrap", marginBottom: "8px" } },
      h("b", { style: { fontSize: "14px" } }, `Next: ${SLOT_LABEL[s.slot] || s.slot}`),
      s.aim ? h("span.sub.tnum", { style: { fontSize: "12.5px" } }, `aim ~${s.aim.protein}g protein, ${s.aim.carbs}g carbs`) : null),
    compact
      ? h("div.stack", { style: { gap: "6px" } }, s.meals.slice(0, limit).map((m) => h("div.food-row",
          h("div", { style: { minWidth: 0 } }, h("div.row__title", m.name), h("div.row__meta", macroLine(m))), logBtn(m))))
      : h("div.cols.cols-3", s.meals.slice(0, limit).map((m) => h("div.inset.meal",
          h("span.meal__type", m.type || m.source),
          h("span.meal__name", m.name),
          h("span.meal__macros", macroLine(m)),
          logBtn(m, { marginTop: "6px", alignSelf: "flex-start" })))));

  function logBtn(m, style) {
    return h("button.btn.btn--quiet.btn--small", { type: "button", style, onclick: async (ev) => {
      const btn = ev.currentTarget;
      btn.disabled = true;
      try { await logFood({ ...m, slot: s.slot, date: d.date }); toast(`Logged ${m.name}`); onDone && onDone(); }
      catch (e) { btn.disabled = false; toast((e && e.error) || "Couldn't log that."); }
    } }, icon("plus"), "Log");
  }
}

export function logFood(item) {
  const body = { name: item.name, cal: item.cal, protein: item.protein, carbs: item.carbs, fat: item.fat,
    slot: item.slot, date: item.date, servings: item.servings };
  return api("/api/food/log", { method: "POST", body });
}

// ── Log sheet ────────────────────────────────────────────────────────────
/** Pick from recent foods and your meal plans, or enter a food by hand. */
export async function openLogSheet({ date = todayISO(), slot = null, onDone } = {}) {
  let mode = "pick", servings = 1, chosenSlot = slot || slotNow();
  const content = h("div.stack", skeleton(4));
  const sheet = openSheet({ title: "Log food", sub: date === todayISO() ? "Today" : fmtDate(date, { weekday: "long", month: "short", day: "numeric" }), body: content, wide: true });
  let foods;
  try { foods = await api("/api/food/foods", { ttl: 60000 }); }
  catch (e) { clear(content, errorState(e)); return; }

  const slotSel = h("select.input", { "aria-label": "Meal", onchange: (e) => { chosenSlot = e.target.value; } },
    SLOT_ORDER.map((k) => h("option", { value: k, selected: k === chosenSlot }, SLOT_LABEL[k])));
  const done = (name) => { toast(`Logged ${name}`); sheet.close(); onDone && onDone(); };

  const pickView = () => {
    const q = h("input.input", { type: "search", placeholder: "Search your meals", "aria-label": "Search meals", autocomplete: "off" });
    const results = h("div.list");
    const servSeg = seg([[0.5, "½"], [1, "1"], [1.5, "1½"], [2, "2"]], servings, (v) => { servings = +v; }, "Servings");
    const row = (m, tag) => h("button.food-pick", { type: "button", onclick: async (ev) => {
      const btn = ev.currentTarget;
      btn.disabled = true;
      try { await logFood({ ...m, slot: chosenSlot, date, servings }); done(m.name); }
      catch (e) { btn.disabled = false; toast((e && e.error) || "Couldn't log that."); }
    } },
    h("div", { style: { minWidth: 0 } }, h("div.row__title", m.name, tag ? h("span.tag", tag) : null), h("div.row__meta", macroLine(m))),
    h("span", { style: { color: "var(--info)" } }, icon("plus")));
    const draw = () => {
      const term = q.value.trim().toLowerCase();
      const hit = (m) => !term || m.name.toLowerCase().includes(term) || (m.type || "").toLowerCase().includes(term);
      const recent = (foods.recent || []).filter(hit);
      const recentNames = new Set(recent.map((r) => r.name.toLowerCase()));
      const meals = (foods.meals || []).filter((m) => hit(m) && !recentNames.has(m.name.toLowerCase())).slice(0, term ? 40 : 25);
      clear(results,
        recent.length ? [h("div.food-group", "Recent"), recent.map((m) => row(m, m.count > 1 ? `${m.count}×` : null))] : null,
        meals.length ? [h("div.food-group", "From your meal plans"), meals.map((m) => row(m))] : null,
        !recent.length && !meals.length ? h("p.sub", { style: { fontSize: "13.5px" } }, "No matches. Use Custom to enter it by hand.") : null);
    };
    q.addEventListener("input", draw);
    draw();
    setTimeout(() => q.focus(), 50);
    return [h("div.form-row", h("label.field", { style: { flex: "2 1 200px" } }, "Search", q),
      h("div.field", { style: { flex: "0 0 auto" } }, "Servings", servSeg)), results];
  };

  const customView = () => {
    const f = (label, attrs) => { const i = h("input.input", { inputmode: "decimal", ...attrs }); return [h("label.field", label, i), i]; };
    const [nameF, name] = f("Food", { type: "text", inputmode: "text", placeholder: "e.g. Turkey sandwich", maxlength: 120 });
    const [calF, cal] = f("Calories", { type: "number", min: 0, step: 1, placeholder: "auto" });
    const [pF, p] = f("Protein g", { type: "number", min: 0, step: 1 });
    const [cF, c] = f("Carbs g", { type: "number", min: 0, step: 1 });
    const [fF, fat] = f("Fat g", { type: "number", min: 0, step: 1 });
    const err = h("p.sub", { role: "alert", style: { color: "var(--bad)", margin: 0, fontSize: "13px" } });
    const save = async (ev) => {
      const btn = ev.currentTarget;
      btn.disabled = true;
      try {
        await logFood({ name: name.value.trim(), cal: cal.value, protein: p.value, carbs: c.value, fat: fat.value, slot: chosenSlot, date });
        done(name.value.trim());
      } catch (e) { btn.disabled = false; err.textContent = (e && e.error) || "Couldn't log that."; }
    };
    setTimeout(() => name.focus(), 50);
    return [nameF, h("div.form-row", pF, cF, fF, calF),
      h("p.sub", { style: { margin: 0, fontSize: "12.5px" } }, "Leave calories blank to work them out from the macros."),
      err, h("button.btn", { type: "button", onclick: save }, "Log it")];
  };

  const body = h("div.stack");
  const draw = () => clear(body, mode === "pick" ? pickView() : customView());
  clear(content,
    h("div.form-row", h("div.field", { style: { flex: "1 1 auto" } }, "Add as", seg([["pick", "My meals"], ["custom", "Custom"]], mode, (v) => { mode = v; draw(); }, "How to add")),
      h("label.field", { style: { flex: "0 1 180px" } }, "Meal", slotSel)),
    body);
  draw();
}

// ── Consistency trend ────────────────────────────────────────────────────
export function trendCard(cls = "span-12") {
  const el = card("Fuel consistency", { icon: "gauge", color: "var(--fuel)", info: "fueltrend", cls }, skeleton(3, 30));
  api("/api/food/trend?days=28", { fresh: true }).then((t) => renderTrend(el, t))
    .catch((e) => clear(el, el.querySelector(".card__head"), errorState(e)));
  return el;
}

function renderTrend(el, t) {
  const head = el.querySelector(".card__head");
  const s = t.summary || {};
  const rows = (t.days || []).filter((d) => d.pct && d.date < todayISO());   // today isn't over yet
  if (!s.days_scored) {
    return clear(el, head, emptyState(s.days_logged ? "Log a full day or two and this shows how close you get to your targets." :
      "Log what you eat for a few days to see how well you're fuelling your training."));
  }
  const box = h("div.chart.chart--sm");
  const hv = s.carbs_hard_vs_easy;
  const pc = (v) => (v == null ? "—" : `${v}%`);
  clear(el, head,
    h("div.stat-grid.stat-grid--4", { style: { marginBottom: "12px" } },
      h("div.stat", h("div.stat__label", "Days on target"), h("div.stat__value", s.on_target, h("small", `/ ${s.days_scored}`)), h("div.stat__note", "protein ≥90%, carbs 80–120%")),
      h("div.stat", h("div.stat__label", "Protein"), h("div.stat__value", pc(s.protein_pct)), h("div.stat__note", "typical day, of target")),
      h("div.stat", h("div.stat__label", "Carbs"), h("div.stat__value", pc(s.carbs_pct)), h("div.stat__note", "typical day, of target")),
      h("div.stat", h("div.stat__label", "Big-day carbs"), h("div.stat__value", hv ? `${hv.hard}` : "—", h("small", hv ? `g vs ${hv.easy} easy` : "")),
        h("div.stat__note", hv ? (hv.hard > hv.easy * 1.25 ? "Periodised well" : "Eat more on big days") : "needs both day types"))),
    box,
    h("ul.legend", { style: { marginTop: "10px" } },
      h("li", h("span.key", { vars: { "--c": "var(--heart)" } }), "Protein % of target"),
      h("li", h("span.key", { vars: { "--c": "var(--fuel)" } }), "Carbs % of target"),
      h("li", "Dashed line = 100%")),
    s.days_partial ? h("p.chart-note", `${s.days_partial === 1 ? "1 day looks" : `${s.days_partial} days look`} only partly logged (under 60% of the day's calories), so ${s.days_partial === 1 ? "it isn't" : "they aren't"} counted above.`) : null,
    ...tableToggle(["Date", "Day", "Calories", "Protein", "Carbs"], rows.map((r) => [fmtDate(r.date), r.day_type || "—",
      `${r.eaten.cal} / ${r.target.cal}`, `${r.eaten.protein} / ${r.target.protein} g`, `${r.eaten.carbs} / ${r.target.carbs} g`])));
  requestAnimationFrame(() => makeChart(box, () => {
    const o = chartOptions({ yTicks: (v) => v + "%" });
    o.plugins.tooltip.callbacks = {
      title: (it) => fmtDate(rows[it[0].dataIndex].date, { weekday: "short", month: "short", day: "numeric" }),
      label: (c) => (c.dataset.label ? ` ${c.dataset.label} ${c.parsed.y}%` : null),
      footer: (it) => { const r = rows[it[0].dataIndex]; return `${r.eaten.cal.toLocaleString()} of ${r.target.cal.toLocaleString()} kcal · ${r.day_type || ""} day`; },
    };
    const bar = (label, key, c) => ({ label, data: rows.map((r) => r.pct[key]), backgroundColor: col(c), borderRadius: 4,
      borderSkipped: "bottom", maxBarThickness: 12, categoryPercentage: 0.7, barPercentage: 0.9 });
    return {
      type: "bar",
      data: { labels: rows.map((r) => fmtDate(r.date)), datasets: [
        bar("Protein", "protein", "var(--heart)"), bar("Carbs", "carbs", "var(--fuel)"),
        { type: "line", label: "", data: rows.map(() => 100), borderColor: col("var(--axis)"), borderDash: [4, 4], borderWidth: 1.5, pointRadius: 0 },
      ] },
      options: o,
    };
  }));
}
