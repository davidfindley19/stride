/* Fuel lab: numbers for fuelling each session, the post-workout recovery window,
   sweat-rate tests, gut training and race-day fuel (fuel_lab.py).
   Data: day.session_fuel from /api/fuel/plan, /api/fuel/recovery, /api/fuel/sweat,
   /api/fuel/gut, /api/fuel/race. */
import { h, api, icon, card, clear, skeleton, errorState, toast, fmtDate, fmtMin, cleanTitle, forget } from "./core.js";
import { logFood } from "./food.js";

const OZ_PER_ML = 1 / 29.5735;
const ml = (v) => `${v.toLocaleString()} ml (${Math.round(v * OZ_PER_ML)} oz)`;
const clock = (min) => `${Math.floor(min / 60)}:${String(Math.round(min % 60)).padStart(2, "0")}`;

// ── Session fuel ─────────────────────────────────────────────────────────
/** Before / during / after numbers for each session; compact = one line each (Today card). */
export function sessionFuel(list, { compact = false } = {}) {
  if (!list || !list.length) return null;
  if (compact) {
    return h("div.stack", { style: { gap: "6px", marginTop: "12px" } }, list.map((s) => h("div.inset", { style: { padding: "10px 12px" } },
      h("div", { style: { fontWeight: 650, fontSize: "13.5px" } }, `${cleanTitle(s.title)} · ${fmtMin(s.minutes)}`),
      s.status === "planned"
        ? [h("div.sub", { style: { fontSize: "13px" } }, `During: ${s.summary}`),
          s.pre && s.pre[0] ? h("div.sub", { style: { fontSize: "13px" } }, `Before: ${s.pre[0].carbs_g} g carbs ${s.pre[0].when}`) : null]
        : h("div.sub", { style: { fontSize: "13px" } }, `Done. After: ${s.post.protein_g} g protein + ${s.post.carbs_g} g carbs within ${s.post.within}`))));
  }
  return h("div.stack", list.map((s) => {
    const during = [];
    if (s.carbs_g_hr) {
      during.push(h("p", h("b", `${s.carbs_g_hr} g carbs / hour`), ` (~${s.carbs_total_g} g, ${s.gels} gel${s.gels === 1 ? "" : "s"}). First at 20 min, then one every ${s.gel_every_min} min.`));
    } else {
      during.push(h("p", s.minutes >= 30 ? "No carbs needed. Water to thirst." : "Nothing needed."));
    }
    if (s.fluid_ml_hr) during.push(h("p", h("b", `${ml(s.fluid_ml_hr)} / hour`), " of fluid", s.sodium_mg_hr ? [" with ", h("b", `${s.sodium_mg_hr} mg sodium`), " / hour"] : null, "."));
    return h("div",
      h("div", { style: { display: "flex", justifyContent: "space-between", gap: "8px", flexWrap: "wrap", marginBottom: "8px" } },
        h("b", cleanTitle(s.title)),
        h("span.sub.tnum", { style: { fontSize: "12.5px" } }, [fmtMin(s.minutes), s.status === "planned" ? "planned" : "done",
          s.indoor ? "indoors" : s.temp_f != null ? `${s.temp_f}°F` : null].filter(Boolean).join(" · "))),
      h("div.timing",
        h("div.inset", h("div.timing__label", "Before"), s.pre && s.pre.length
          ? s.pre.map((p) => h("p", h("b", `${p.carbs_g} g carbs`), ` ${p.when}: ${p.text}.`))
          : h("p", "Nothing special. Train from your normal meals.")),
        h("div.inset", h("div.timing__label", "During"), during),
        h("div.inset", h("div.timing__label", "After"),
          h("p", "Within ", s.post.within, ": ", h("b", `${s.post.protein_g} g protein + ${s.post.carbs_g} g carbs`), "."),
          s.post.fluid_ml ? h("p", `Drink ~${ml(s.post.fluid_ml)} over the next couple of hours.`) : null)),
      h("p.sub", { style: { fontSize: "12.5px", margin: "8px 0 0" } },
        `Sweat ~${s.sweat_l_hr} L/h from ${s.sweat_basis}.`, s.loss_pct ? ` Expected net loss ${s.loss_pct}% of body weight.` : ""),
      (s.notes || []).map((n) => h("p.sub", { style: { fontSize: "12.5px", margin: "4px 0 0" } }, n)));
  }));
}

// ── Recovery window (Today) ──────────────────────────────────────────────
/** Hidden unless a workout finished in the last 2 hours. */
export function recoveryCard(cls) {
  const el = card("Recovery window", { icon: "timer", color: "var(--heart)", info: "recovery", cls });
  el.hidden = true;
  const load = () => api("/api/fuel/recovery", { fresh: true }).then((r) => renderRecovery(el, r, load)).catch(() => {});
  load();
  return el;
}

function renderRecovery(el, r, reload) {
  if (!r || !r.active) { el.hidden = true; return; }
  const head = el.querySelector(".card__head");
  const t = r.targets;
  const pill = r.done ? h("span.pill.pill--good", icon("check"), "Refuelled")
    : r.urgency === "critical" ? h("span.pill.pill--bad", `${r.window_closes_in} min left`)
    : h("span.pill.pill--warn", r.urgency_label);
  clear(el, head,
    h("div.hero-row", { style: { marginBottom: "8px", alignItems: "center" } },
      h("div", h("div", { style: { fontWeight: 650 } }, cleanTitle(r.activity.name || "Workout")),
        h("div.sub", { style: { fontSize: "12.5px" } }, `${fmtMin(r.activity.minutes)} · finished ${r.activity.ended} · ~${r.cal_burned} kcal · glycogen used ~${r.glycogen_pct}%`)),
      pill),
    h("p", { style: { margin: "0 0 4px", fontSize: "14px" } }, "Aim for ", h("b", `${t.protein_g} g protein + ${t.carbs_g} g carbs`),
      r.logged && (r.logged.protein || r.logged.carbs) ? h("span.sub", ` (logged so far: ${Math.round(r.logged.protein)} g P, ${Math.round(r.logged.carbs)} g C)`) : null),
    (r.notes || []).slice(0, 2).map((n) => h("p.sub", { style: { margin: "2px 0", fontSize: "13px" } }, n)),
    r.done || !(r.meals || []).length ? null : h("div.stack", { style: { gap: "6px", marginTop: "10px" } }, r.meals.map((m) => h("div.food-row",
      h("div", { style: { minWidth: 0 } }, h("div.row__title", m.name), h("div.row__meta", `${m.protein}g P · ${m.carbs}g C · ${m.cal} kcal${m.prep === "instant" ? " · instant" : ""}`)),
      h("button.btn.btn--quiet.btn--small", { type: "button", onclick: async (ev) => {
        const btn = ev.currentTarget;
        btn.disabled = true;
        try { await logFood({ ...m, slot: "post" }); toast(`Logged ${m.name}`); reload(); }
        catch (e) { btn.disabled = false; toast((e && e.error) || "Couldn't log that."); }
      } }, icon("plus"), "Log")))));
  el.hidden = false;
}

// ── Fuel lab: sweat rate + gut training ──────────────────────────────────
export function labCard(cls = "span-6") {
  const el = card("Fuel lab", { icon: "drop", color: "var(--info)", info: "fuellab", cls }, skeleton(4));
  renderLab(el);
  return el;
}

async function renderLab(el) {
  const head = el.querySelector(".card__head");
  let sw, gut;
  try { [sw, gut] = await Promise.all([api("/api/fuel/sweat", { fresh: true }), api("/api/fuel/gut", { fresh: true })]); }
  catch (e) { return clear(el, head, errorState(e, () => renderLab(el))); }
  const changed = () => { forget("/api/fuel"); renderLab(el); };
  clear(el, head, sweatSection(sw, changed), h("hr.hair"), gutSection(gut, changed));
}

function numField(label, name, attrs = {}) {
  const i = h("input.input", { type: "number", inputmode: "decimal", name, ...attrs });
  return [h("label.field", label, i), i];
}

function form(fields, submitLabel, url, onDone, extra = () => ({})) {
  const err = h("p.sub", { role: "alert", style: { color: "var(--bad)", margin: 0, fontSize: "13px" } });
  const btn = h("button.btn.btn--small", { type: "button" }, submitLabel);
  btn.addEventListener("click", async () => {
    const body = { ...extra() };
    fields.forEach(([, i]) => { body[i.name] = i.value; });
    btn.disabled = true;
    try { await api(url, { method: "POST", body }); toast("Saved"); onDone(); }
    catch (e) { btn.disabled = false; err.textContent = (e && e.error) || "Couldn't save that."; }
  });
  return h("div.stack", { style: { gap: "8px", marginTop: "10px" } }, h("div.form-row", fields.map(([f]) => f)), err, btn);
}

function history(rows, render, kind, onDone) {
  if (!rows.length) return null;
  return h("div.list", { style: { marginTop: "8px" } }, rows.map((r) => h("div.food-row",
    h("div", { style: { minWidth: 0 } }, render(r)),
    h("button.icon-btn", { type: "button", "aria-label": "Delete", onclick: async () => {
      try { await api(`/api/fuel/${kind}/${r.id}`, { method: "DELETE" }); onDone(); } catch (e) { toast((e && e.error) || "Couldn't delete."); }
    } }, icon("x")))));
}

function sweatSection(sw, onDone) {
  const fields = [numField("Minutes", "minutes", { min: 15, placeholder: "60" }), numField("Weight before (lbs)", "pre_lbs", { step: 0.1 }),
    numField("Weight after (lbs)", "post_lbs", { step: 0.1 }), numField("Drank (oz)", "fluid_oz", { min: 0, placeholder: "0" }),
    numField("Temp °F", "temp_f", { placeholder: sw.today_temp_f != null ? String(sw.today_temp_f) : "" })];
  const rate = sw.rate_l_hr ?? sw.estimate_l_hr;
  return h("section",
    h("div", { style: { display: "flex", justifyContent: "space-between", alignItems: "baseline", gap: "8px", flexWrap: "wrap" } },
      h("b", "Sweat rate"),
      h("span.sub", { style: { fontSize: "12.5px" } }, sw.rate_l_hr ? `from ${sw.basis}` : "estimate until you test")),
    h("div.hero-row", { style: { margin: "6px 0" } },
      h("div.big.num", rate.toFixed(2), h("small", "L/h")),
      h("span.sub", { style: { fontSize: "13px" } }, `≈ ${Math.round(rate * 1000 * OZ_PER_ML)} oz/h${sw.today_temp_f != null ? ` at today's ${sw.today_temp_f}°F` : ""}`)),
    h("p.sub", { style: { margin: 0, fontSize: "13px" } }, "Sets the fluid and sodium in your session fuel. Test on a 45–60 min run: weigh nude before and after, towel off, note what you drank."),
    h("details", { open: !sw.tests.length },
      h("summary.link-btn", { style: { cursor: "pointer", marginTop: "8px" } }, icon("plus"), "Add a sweat test"),
      form(fields, "Save test", "/api/fuel/sweat", onDone)),
    history(sw.tests.slice(0, 6), (t) => [h("div.row__title", `${t.sweat_l_hr} L/h`),
      h("div.row__meta", [fmtDate(t.date), `${Math.round(t.minutes)} min`, t.temp_f != null ? `${Math.round(t.temp_f)}°F` : null,
        `${(t.pre_lbs - t.post_lbs).toFixed(1)} lbs lost, ${Math.round(t.fluid_oz)} oz drunk`].filter(Boolean).join(" · "))], "sweat", onDone));
}

const GI = { 1: "Bad: had to stop", 2: "Rough", 3: "Some discomfort", 4: "Fine", 5: "Perfect" };

function gutSection(g, onDone) {
  const fields = [numField("Minutes", "minutes", { min: 20, placeholder: "90" }), numField("Carbs taken (g)", "carbs_g", { min: 0, placeholder: "e.g. 75 = 3 gels" })];
  let gi = 4;
  const giSel = h("select.input", { "aria-label": "How your gut felt", onchange: (e) => { gi = +e.target.value; } },
    [5, 4, 3, 2, 1].map((k) => h("option", { value: k, selected: k === gi }, `${k} · ${GI[k]}`)));
  const f = form(fields, "Save", "/api/fuel/gut", onDone, () => ({ gi }));
  f.querySelector(".form-row").appendChild(h("label.field", "Gut", giSel));
  return h("section",
    h("div", { style: { display: "flex", justifyContent: "space-between", alignItems: "baseline", gap: "8px", flexWrap: "wrap" } },
      h("b", "Gut training"),
      h("span.sub", { style: { fontSize: "12.5px" } }, "carbs per hour your gut handles")),
    h("div.stat-grid", { style: { margin: "8px 0" } },
      h("div.stat", h("div.stat__label", "Handled comfortably"), h("div.stat__value", g.capacity_g_hr ?? "—", h("small", g.capacity_g_hr ? "g/h" : "")), h("div.stat__note", "best with gut 4–5, last 120 days")),
      h("div.stat", h("div.stat__label", "Try next long run"), h("div.stat__value", g.next_g_hr ?? 30, h("small", "g/h")), h("div.stat__note", g.next_g_hr ? "+10 when it went fine" : "start here"))),
    h("p.sub", { style: { margin: 0, fontSize: "13px" } }, "Like legs, your gut adapts. Log the carbs you take on runs over an hour and how it felt; Stride raises the target 10 g/h at a time and caps session and race fuel at what you've trained."),
    h("details", { open: !g.logs.length },
      h("summary.link-btn", { style: { cursor: "pointer", marginTop: "8px" } }, icon("plus"), "Log a fuelled run"), f),
    history(g.logs.slice().reverse().slice(0, 6), (x) => [h("div.row__title", `${x.g_hr} g/h`),
      h("div.row__meta", `${fmtDate(x.date)} · ${Math.round(x.minutes)} min · ${Math.round(x.carbs_g)} g · gut ${x.gi}/5 (${GI[x.gi]})`)], "gut", onDone));
}

// ── Race fuel ────────────────────────────────────────────────────────────
/** Shown when a goal race is set (Runs → Race). */
export function raceCard(cls = "span-6") {
  const el = card("Race fuel", { icon: "flag", color: "var(--t-race)", info: "racefuel", cls }, skeleton(4));
  el.hidden = true;
  api("/api/fuel/race", { ttl: 300000 }).then((r) => renderRace(el, r)).catch(() => {});
  return el;
}

function renderRace(el, r) {
  const p = r && r.plan;
  if (!p) return;
  const head = el.querySelector(".card__head");
  const d = p.during;
  clear(el, head,
    h("div", { style: { marginBottom: "10px" } },
      h("div", { style: { fontWeight: 700, fontSize: "16px" } }, p.race.name),
      h("div.sub", { style: { fontSize: "13px" } }, `${p.race.distance} · ${fmtDate(p.race.date, { weekday: "short", month: "short", day: "numeric" })} · ${p.days_out === 0 ? "today" : `${p.days_out} day${p.days_out === 1 ? "" : "s"} to go`} · ${p.predicted ? "predicted" : "assumed"} finish ${clock(p.finish_min)}`)),
    h("div.stack", { style: { gap: "8px" } },
      p.load_days.length ? h("div.inset", h("div.timing__label", "Carb load"),
        p.load_days.map((x) => h("p", h("b", fmtDate(x.date, { weekday: "short", month: "short", day: "numeric" })), `: ${x.carbs_g} g carbs (${x.g_per_kg} g/kg). Low fibre, low fat.`)))
        : h("div.inset", h("div.timing__label", "Day before"), h("p", "No carb load needed at this distance. A normal, carb-forward dinner the night before.")),
      h("div.inset", h("div.timing__label", "Race breakfast"), h("p", h("b", `${p.breakfast.carbs_g} g carbs`), ` ${p.breakfast.when}: ${p.breakfast.text}.`)),
      h("div.inset", h("div.timing__label", "During"),
        d.carbs_g_hr ? h("p", h("b", `${d.carbs_g_hr} g carbs / hour`), ` · ${d.gel_count} gel${d.gel_count === 1 ? "" : "s"}`,
          d.fluid_ml_hr ? ` · ${ml(d.fluid_ml_hr)} fluid / hour` : "", d.sodium_mg_hr ? ` · ${d.sodium_mg_hr} mg sodium / hour` : "") : h("p", "Short enough to race on breakfast alone. Water if it's hot."),
        d.gels.length ? h("div.chips", { style: { marginTop: "6px", flexWrap: "wrap", overflow: "visible" } }, d.gels.map((g) => h("span.chip", { style: { cursor: "default" } }, `${clock(g.minute)} · mi ${g.mile}`))) : null)),
    (p.notes || []).map((n) => h("p.sub", { style: { margin: "8px 0 0", fontSize: "13px" } }, n)));
  el.hidden = false;
}
