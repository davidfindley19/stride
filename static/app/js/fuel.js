/* Fuel: 21-day calorie/macro plan (pick a day for its detail), session fuel,
   food log, race fuel, consistency, Fuel lab and meal plans.
   Data: /api/fuel/plan, /api/meals, food.js and lab.js endpoints. */
import { h, api, icon, card, clear, skeleton, errorState, emptyState, fmtDate, fmtMin, cleanTitle, infoButton } from "./core.js";
import { layoutMode, watchLayout } from "./desktop.js";
import { foodCard, trendCard } from "./food.js";
import { sessionFuel, labCard, raceCard } from "./lab.js";

const SOURCE = { strava: "From Strava", runna: "Runna plan", plan: "Winter plan", rest: "Rest day", projected: "Projected" };
const TYPE_LABEL = { rest: "Rest", easy: "Easy", moderate: "Moderate", hard: "Hard", quality: "Hard", long: "Long", race: "Race" };
let selected = null;

/** Phones get one list. Desktops get what you've eaten next to what the day asks for. */
function place(root, c, mode) {
  root.classList.toggle("view--today", mode !== "phone");
  if (mode === "phone") clear(root, c.plan, c.detail, c.food, c.race, c.trend, c.lab, c.meals);
  else clear(root, c.plan, h("div.columns.fuel-cols", h("div.stack", c.food, c.trend, c.race), h("div.stack", c.detail, c.lab)), c.meals);
}

export async function mount(root) {
  const plan = card("Fuel plan", { icon: "fuel", color: "var(--fuel)", info: "fuel", cls: "span-12" }, skeleton(4, 30));
  const detail = h("div.span-12.stack");
  const food = h("div.span-12.stack");
  const meals = card("Meals", { icon: "layers", cls: "span-12" }, skeleton(5));
  const c = { plan, detail, food, race: raceCard("span-12"), trend: trendCard("span-6"), lab: labCard("span-6"), meals };
  place(root, c, layoutMode());
  watchLayout("fuel", (mode) => place(root, c, mode));

  let f;
  try { f = await api("/api/fuel/plan", { ttl: 300000 }); }
  catch (e) { clear(plan, plan.querySelector(".card__head"), errorState(e, () => mount(root))); return; }
  const days = f.days || [];
  if (!selected || !days.some((d) => d.date === selected)) selected = (days.find((d) => d.is_today) || days[0] || {}).date;

  const head = plan.querySelector(".card__head");
  head.appendChild(h("div.card__aside", runnaChip(f), f.weight_lbs ? h("a.pill", { href: "#health", title: "Log weight on Health" }, `${f.weight_lbs} lbs`) : null));
  const strip = h("div.fstrip", { role: "listbox", "aria-label": "Days" }, days.map((d) => {
    const t = d.effective_type || d.day_type;
    const b = h("button.fday", { type: "button", role: "option", class: `dtype-${t} ${d.is_past ? "is-past" : ""}`, "aria-pressed": String(d.date === selected), "aria-label": `${fmtDate(d.date, { weekday: "long", month: "short", day: "numeric" })}: ${TYPE_LABEL[t] || t}, ${d.macros.calories} kcal` },
      h("span.fday__dow", d.is_today ? "Today" : d.dow),
      h("span.fday__num", String(new Date(d.date + "T12:00").getDate())),
      h("span.fday__type"),
      h("span.fday__kcal", d.macros.calories.toLocaleString()));
    b.addEventListener("click", () => { selected = d.date; strip.querySelectorAll(".fday").forEach((x) => x.setAttribute("aria-pressed", String(x === b))); renderDetail(detail, d); renderFood(food, d); });
    return b;
  }));
  clear(plan, head, strip,
    h("ul.legend", { style: { marginTop: "8px" } },
      [["rest", "Rest"], ["easy", "Easy"], ["hard", "Moderate / hard"], ["long", "Long"]].map(([k, l]) => h("li", { class: `dtype-${k}` }, h("span.key"), l))));
  requestAnimationFrame(() => { const sel = strip.querySelector('[aria-pressed="true"]'); if (sel) strip.scrollLeft = sel.offsetLeft - strip.clientWidth / 2 + sel.clientWidth / 2; });
  renderDetail(detail, days.find((d) => d.date === selected));
  renderFood(food, days.find((d) => d.date === selected));
  renderMeals(meals, days.find((d) => d.is_today));
}

function renderFood(el, d) {
  if (!d) return clear(el);
  clear(el, foodCard(d.date, { cls: "" }));
}

function runnaChip(f) {
  const st = f.runna_status;
  if (f.google_connected && st === "ok") return h("span.pill.pill--good", icon("check"), "Runna connected");
  const label = st === "auth_expired" ? "Reconnect Runna" : st === "no_calendar" ? "Runna calendar not found" : "Connect Runna";
  return h("a.pill.pill--warn", { href: "/google/login" }, icon("calendar"), label);
}

function renderDetail(el, d) {
  if (!d) { clear(el, h("div.card", emptyState("No day selected."))); return; }
  const m = d.macros, t = d.timing || {};
  const type = d.effective_type || d.day_type;
  const kcal = { c: m.carbs_g * 4, p: m.protein_g * 4, f: m.fat_g * 9 };
  const tot = kcal.c + kcal.p + kcal.f || 1;
  const macroCell = (k, g, pct, c) => h("div.stat", h("div.stat__label", h("span.dot", { vars: { "--c": c }, style: { marginRight: "6px" } }), k),
    h("div.stat__value", g, h("small", "g")), h("div.stat__note", `${pct}% of calories`));
  const main = h("article.card",
    h("div.card__head", { style: { alignItems: "flex-start" } },
      h("div", h("div.sub", { style: { fontSize: "13px", fontWeight: 600 } }, fmtDate(d.date, { weekday: "long", month: "long", day: "numeric" })),
        h("h2.card__title", { style: { fontSize: "20px", marginTop: "2px" } }, t.label || TYPE_LABEL[type] || type)),
      h("div.card__aside", h("span.pill", { class: `dtype-${type}`, style: { background: "color-mix(in srgb, var(--c) 14%, transparent)", color: "var(--text)" } }, h("span.dot"), SOURCE[d.source] || d.source))),
    h("div.hero-row", { style: { marginBottom: "12px" } },
      h("div.big.num", m.calories.toLocaleString(), h("small", "kcal")),
      h("span.sub", { style: { fontSize: "13px" } }, burnText(d))),
    h("div.stackbar", { style: { height: "12px", marginBottom: "12px" } },
      h("span", { vars: { "--c": "var(--fuel)" }, style: { flex: kcal.c } }), h("span", { vars: { "--c": "var(--heart)" }, style: { flex: kcal.p } }), h("span", { vars: { "--c": "var(--sleep)" }, style: { flex: kcal.f } })),
    h("div.stat-grid.stat-grid--3",
      macroCell("Carbs", m.carbs_g, m.carb_pct ?? Math.round(kcal.c / tot * 100), "var(--fuel)"),
      macroCell("Protein", m.protein_g, m.protein_pct ?? Math.round(kcal.p / tot * 100), "var(--heart)"),
      macroCell("Fat", m.fat_g, m.fat_pct ?? Math.round(kcal.f / tot * 100), "var(--sleep)")),
    t.summary ? h("p", { style: { margin: "14px 0 0" } }, t.summary) : null,
    d.carb_load && t.notes ? h("p.sub", { style: { margin: "8px 0 0", fontSize: "13.5px" } }, t.notes) : null);

  const sfuel = (d.session_fuel || []).length ? h("article.card",
    h("div.card__head", h("h2.card__title", h("span", { style: { color: "var(--fuel)" } }, icon("bolt")), "Session fuel", infoButton("sessionfuel"))),
    sessionFuel(d.session_fuel)) : null;

  const sched = (d.entries || []).length ? h("article.card",
    h("div.card__head", h("h2.card__title", icon("calendar"), "Training this day")),
    h("div.list", d.entries.map((e, i) => h("div", { style: { display: "grid", gridTemplateColumns: "auto 1fr auto", gap: "10px", alignItems: "center", padding: "8px 0", borderTop: i ? "1px solid var(--hair)" : "0" } },
      h("span.pill", { class: e.status === "completed" || e.status === "unplanned" ? "pill--good" : "" }, e.status === "completed" ? "Done" : e.status === "unplanned" ? "Extra" : "Planned"),
      h("div", { style: { minWidth: 0 } }, h("div", { style: { fontWeight: 600 } }, cleanTitle(e.title || e.activity_type)),
        e.planned_title ? h("div.sub", { style: { fontSize: "12px" } }, `Planned: ${cleanTitle(e.planned_title)}${e.planned_miles ? ` (${e.planned_miles} mi)` : ""}`) : null),
      h("span.sub.tnum", { style: { fontSize: "13px" } }, [e.miles ? `${(+e.miles).toFixed(1)} mi` : null, e.pace ? `${e.pace}/mi` : null, !e.miles && (e.minutes || e.moving_time) ? fmtMin(e.minutes || e.moving_time / 60) : null].filter(Boolean).join(" · ")))))) : null;

  const timing = t.pre || t.during || t.post ? h("article.card",
    h("div.card__head", h("h2.card__title", icon("timer"), "Fuelling around training")),
    h("div.timing", [["Before", t.pre], ["During", t.during], ["After", t.post]].map(([k, v]) => v ? h("div.inset", h("div.timing__label", k), h("p", v)) : null)),
    t.notes ? h("p.sub", { style: { margin: "12px 0 0", fontSize: "13.5px" } }, t.notes) : null) : null;

  const pel = d.peloton && d.peloton.main;
  const peloton = pel ? h("article.card",
    h("div.card__head", h("h2.card__title", h("span", { style: { color: "var(--s-strength)" } }, icon("dumbbell")), "Suggested Peloton class")),
    h("div", { style: { display: "flex", gap: "12px", alignItems: "center", flexWrap: "wrap" } },
      h("div", { style: { flex: 1, minWidth: "200px" } }, h("div", { style: { fontWeight: 700 } }, pel.title),
        h("div.sub", { style: { fontSize: "13px" } }, `${pel.instructor} · ${pel.duration_min} min${d.peloton.category ? " · " + d.peloton.category : ""}`),
        d.peloton.reason ? h("div.sub", { style: { fontSize: "12.5px", marginTop: "4px" } }, d.peloton.reason) : null),
      pel.url ? h("a.btn.btn--small", { href: pel.url, target: "_blank", rel: "noopener" }, "Open", icon("external")) : null),
    d.peloton.core_addon ? h("div.sub", { style: { fontSize: "13px", marginTop: "10px" } }, "Add core: ",
      d.peloton.core_addon.url ? h("a", { href: d.peloton.core_addon.url, target: "_blank", rel: "noopener", style: { color: "var(--info)", fontWeight: 600, textDecoration: "none" } }, d.peloton.core_addon.title) : d.peloton.core_addon.title) : null) : null;

  clear(el, h("div.cols.cols-2", main, h("div.stack", sched, sfuel, timing, peloton)));
}

// ── Meals ────────────────────────────────────────────────────────────────
let mealPlan = null, mealTab = null;
async function renderMeals(el, today) {
  let m;
  try { m = await api("/api/meals", { ttl: 3600000 }); } catch (e) { clear(el, el.querySelector(".card__head"), errorState(e)); return; }
  const plans = m.plans || {};
  const keys = Object.keys(plans);
  if (!keys.length) { clear(el, el.querySelector(".card__head"), emptyState("No meal plans found.")); return; }
  // Default to the plan that follows the day's training type
  if (!mealPlan || !plans[mealPlan]) mealPlan = keys.find((k) => plans[k].type === "periodized") || keys[0];
  const head = el.querySelector(".card__head");
  const sel = h("select.input", { "aria-label": "Meal plan", style: { width: "auto", padding: "6px 10px", fontSize: "13.5px" } },
    keys.map((k) => h("option", { value: k, selected: k === mealPlan }, plans[k].label)));
  sel.addEventListener("change", () => { mealPlan = sel.value; mealTab = null; renderMeals(el, today); });
  if (!head.querySelector("select")) head.appendChild(h("div.card__aside", sel));
  else head.querySelector(".card__aside").replaceChildren(sel);

  const p = plans[mealPlan];
  let tabs = [], list = [];
  if (p.type === "periodized") {
    tabs = Object.keys(p.days).map((k) => [k, p.days[k].label || k]);
    const todayType = today && (today.effective_type || today.day_type);
    if (!mealTab || !p.days[mealTab]) mealTab = p.days[todayType] ? todayType : p.days.easy ? "easy" : tabs[0][0];
    list = [{ meals: p.days[mealTab].meals }];
  } else if (p.type === "calendar") {
    const weeks = [...new Set(p.days.map((d) => d.week))];
    tabs = weeks.map((w) => [String(w), `Week ${w}`]);
    if (!mealTab || !weeks.map(String).includes(mealTab)) mealTab = String(weeks[0]);
    list = p.days.filter((d) => String(d.week) === mealTab).map((d) => ({ title: d.day, meals: d.meals }));
  } else {
    const types = [...new Set(p.meals.map((x) => x.type))];
    tabs = types.map((t) => [t, t[0].toUpperCase() + t.slice(1)]);
    if (!mealTab || !types.includes(mealTab)) mealTab = types.includes("breakfast") ? "breakfast" : types[0];
    list = [{ meals: p.meals.filter((x) => x.type === mealTab) }];
  }
  const chips = h("div.chips", { style: { margin: "0 0 12px" } }, tabs.map(([k, label]) => h("button.chip", { type: "button", "aria-pressed": String(k === mealTab), onclick: () => { mealTab = k; renderMeals(el, today); } },
    p.type === "periodized" ? h("span.dot", { class: `dtype-${k}` }) : null, label,
    p.type === "periodized" && today && k === (today.effective_type || today.day_type) ? h("span", { style: { opacity: 0.6, fontSize: "11px" } }, "today") : null)));
  const tot = (meals) => meals.reduce((a, x) => ({ cal: a.cal + (x.cal || 0), p: a.p + (x.protein ?? x.p ?? 0), c: a.c + (x.carbs ?? x.c ?? 0), f: a.f + (x.fat ?? x.f ?? 0) }), { cal: 0, p: 0, c: 0, f: 0 });
  clear(el, head,
    p.description ? h("p.sub", { style: { margin: "-6px 0 12px", fontSize: "13.5px" } }, p.description) : null,
    chips,
    list.map((group) => {
      const t = tot(group.meals);
      return h("section", { style: { marginBottom: "16px" } },
        h("div", { style: { display: "flex", alignItems: "baseline", gap: "10px", margin: "0 2px 8px", flexWrap: "wrap" } },
          group.title ? h("b", group.title) : null,
          p.type !== "library" ? h("span.sub.tnum", { style: { fontSize: "12.5px" } }, `${Math.round(t.cal)} kcal · ${Math.round(t.p)}g protein · ${Math.round(t.c)}g carbs · ${Math.round(t.f)}g fat`) : null),
        h("div.cols.cols-3", group.meals.map(mealCard)));
    }));
}

function mealCard(x) {
  const pr = x.protein ?? x.p, c = x.carbs ?? x.c, f = x.fat ?? x.f;
  const hasMore = (x.ingredients && x.ingredients.length) || (x.steps && x.steps.length);
  return h("div.inset.meal",
    h("span.meal__type", x.type),
    h("span.meal__name", x.name),
    h("span.meal__macros", [x.cal ? `${x.cal} kcal` : null, pr != null ? `${pr}g P` : null, c != null ? `${c}g C` : null, f != null ? `${f}g F` : null].filter(Boolean).join(" · ")),
    x.desc ? h("span.sub", { style: { fontSize: "13px" } }, x.desc) : null,
    x.tags && x.tags.length ? h("div", { style: { display: "flex", gap: "4px", flexWrap: "wrap" } }, x.tags.map((t) => h("span.tag", t))) : null,
    hasMore ? h("details", h("summary", "Ingredients & steps"),
      x.ingredients ? h("ul", x.ingredients.map((i) => h("li", i))) : null,
      x.steps ? h("ol", x.steps.map((s) => h("li", s))) : null) : null);
}

/** The day's burn: the watch's measured number where it exists, else an estimate. */
function burnText(d) {
  const b = d.burn;
  if (!b || !b.kcal) return `Est. burn ~${d.tdee?.toLocaleString() ?? "—"}`;
  const n = b.kcal.toLocaleString();
  return b.kind === "measured" ? `Burned ${n} (Garmin)` : b.kind === "so_far" ? `Burned so far ${n} (Garmin)` : `Est. burn ~${n}`;
}
