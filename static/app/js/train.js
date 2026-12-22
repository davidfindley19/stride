/* Train: the next 7 days (editable), weekly check-in, load, minutes by sport,
   intensity balance, fitness/fatigue/form. */
import {
  h, api, icon, card, clear, skeleton, errorState, emptyState, fmtMin, fmtDate, cleanTitle, SPORT, SPORTS, ZONES,
  makeChart, chartOptions, crosshair, col, alpha, seg, tableToggle, statTile, infoButton, toast,
} from "./core.js";
import { droppedBanner, openDayEditor, openFocusPicker, openPlanEditor, fmtTime } from "./plan-ui.js";
import { loadChart } from "./today.js";
import { monthCard } from "./month.js";

const LOAD = {
  easing: ["Easing off", "pill--info", "Last 7 days are below your usual. There's room to add work."],
  steady: ["Steady", "pill--good", "Last 7 days are in line with your usual week."],
  ramping: ["Ramping fast", "pill--warn", "Last 7 days are well above your usual. Hold here before adding more."],
  building: ["Building baseline", "", "Needs about 3 weeks of Garmin history to compare."],
};
const ST_ICON = { done: "check", swapped: "swap", missed: "x", skipped: "minus", today: "circle", upcoming: "circle" };

export async function mount(root) {
  const plan = card(null, { cls: "span-12" }, skeleton(6, 30));
  const load = card("Training load", { icon: "gauge", color: "var(--strain)", info: "load", cls: "span-6" }, skeleton(5));
  const vol = card("Weekly minutes", { icon: "timer", info: "volume", cls: "span-6" }, skeleton(5));
  const zones = card("Intensity balance", { icon: "heart", color: "var(--heart)", info: "intensity", cls: "span-6" }, skeleton(5));
  const fit = card("Fitness & form", { icon: "trophy", info: "fitness", cls: "span-6" }, skeleton(5));
  clear(root, plan, load, vol, zones, fit);
  plan.after(monthCard(() => renderPlan(plan, root)));

  renderPlan(plan, root);
  api("/api/training/load?days=84").then((l) => renderLoad(load, l)).catch((e) => body(load, errorState(e)));
  api("/api/training/volume?weeks=12").then((v) => renderVolume(vol, v)).catch((e) => body(vol, errorState(e)));
  renderZones(zones, 4);
  api("/api/performance", { ttl: 600000 }).then((p) => renderFitness(fit, p)).catch((e) => body(fit, errorState(e)));
}

function body(cardEl, ...kids) { clear(cardEl, cardEl.querySelector(".card__head"), ...kids); }

// ── Plan ─────────────────────────────────────────────────────────────────
async function renderPlan(el, root) {
  let w, dropped;
  try {
    [w, dropped] = await Promise.all([api("/api/plan/week?rolling=1", { fresh: true }), api("/api/plan/dropped", { fresh: true }).catch(() => ({ dropped: [] }))]);
  } catch (e) { clear(el, errorState(e, () => renderPlan(el, root))); return; }
  // renderPlan builds a fresh digest box and loads it (cached unless the week changed)
  const reload = () => renderPlan(el, root);
  const refreshBtn = h("button.icon-btn", { type: "button", "aria-label": "Re-pull Runna and rebuild the week", title: "Re-pull Runna and rebuild the week" }, icon("refresh"));
  refreshBtn.addEventListener("click", async () => {
    refreshBtn.classList.add("is-spinning"); refreshBtn.disabled = true;
    try { await api("/api/plan/refresh", { method: "POST" }); toast("Plan rebuilt"); reload(); }
    catch (e) { toast("Refresh failed"); refreshBtn.classList.remove("is-spinning"); refreshBtn.disabled = false; }
  });
  const range = w.start && w.end ? `${fmtDate(w.start)} – ${fmtDate(w.end)}` : "";
  const digest = h("div.inset", { style: { marginTop: "14px" } });
  clear(el,
    h("div.card__head", { style: { alignItems: "flex-start" } },
      h("div", { style: { minWidth: 0 } },
        h("h2.card__title", { style: { fontSize: "20px" } }, w.name || "Training plan", infoButton("plan")),
        h("div.sub", { style: { fontSize: "13px", marginTop: "2px" } }, w.in_block ? range : `Outside the block (${range})`, w.goal ? ` · ${w.goal}` : "")),
      h("div.card__aside",
        w.total ? h("span.pill", { class: w.completed >= w.total ? "pill--good" : "" }, `${w.completed} of ${w.total} done`) : null,
        refreshBtn,
        h("button.icon-btn", { type: "button", "aria-label": "Edit weekly template", title: "Edit weekly template", onclick: () => openPlanEditor(reload) }, icon("edit")))),
    (dropped.dropped || []).length ? h("div", { style: { marginBottom: "12px" } }, droppedBanner(dropped.dropped, reload)) : null,
    h("div.plan", w.days.map((d) => dayCell(d, w.focus_types || [], reload))),
    h("p.sub", { style: { fontSize: "12.5px", margin: "10px 2px 0" } }, "Tap a day to change it. Changes apply to that date only."),
    digest);
  loadDigest(digest, false);
}

function dayCell(d, focusTypes, reload) {
  const editable = !d.is_past;
  const cell = h(editable ? "button.pday" : "div.pday", {
    type: editable ? "button" : null,
    class: (d.is_today ? "is-today " : "") + (editable ? "is-editable" : ""),
    "aria-label": editable ? `Change ${fmtDate(d.date, { weekday: "long", month: "short", day: "numeric" })}` : null,
    onclick: editable ? () => openDayEditor(d, reload) : null,
  });
  cell.appendChild(h("div.pday__head",
    h("span.pday__dow", d.is_today ? "Today" : d.dow),
    h("span.pday__num", String(new Date(d.date + "T12:00").getDate())),
    h("span.pday__tags", d.changed ? h("span.tag", "Changed") : d.auto ? h("span.tag", { title: "Arranged around your Burn focus" }, "Auto") : null)));
  if (d.has_burn) {
    if (d.is_past) { if (d.focus_label) cell.appendChild(h("span.focus-chip", d.focus_label)); }
    else cell.appendChild(h("span.focus-chip", {
      role: "button", tabindex: "0", class: d.focus ? "" : "is-unset",
      onclick: (e) => { e.stopPropagation(); openFocusPicker(d, focusTypes, reload); },
      onkeydown: (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); e.stopPropagation(); openFocusPicker(d, focusTypes, reload); } },
    }, d.focus_label || "Set Burn focus"));
  }
  d.sessions.forEach((s) => cell.appendChild(psess(s)));
  (d.extras || []).forEach((x) => cell.appendChild(h("div.psess", { data: { status: "extra" }, vars: { "--c": (SPORT[x.sport] || SPORT.other).color } },
    h("span.psess__icon", icon((SPORT[x.sport] || SPORT.other).icon)),
    h("div", h("div.psess__title", x.name && x.name.length < 40 ? x.name : x.label), h("div.psess__meta", h("span.psess__check", "✓ "), `Extra · ${fmtMin(x.minutes)}${x.time ? " · " + fmtTime(x.time) : ""}`)))));
  if (!d.sessions.length && !(d.extras || []).length) cell.appendChild(h("span.pday__rest", "Rest"));
  return cell;
}

function psess(s) {
  const sp = SPORT[s.status === "swapped" && s.actual ? s.actual.sport : s.sport] || SPORT.other;
  let meta;
  if (s.status === "swapped" && s.actual) meta = `Swapped: ${(SPORT[s.actual.sport] || SPORT.other).label} ${fmtMin(s.actual.minutes)}`;
  else if (s.actual) meta = `Done · ${fmtMin(s.actual.minutes)}${s.actual.time ? " · " + fmtTime(s.actual.time) : ""}`;
  else meta = `${s.status === "missed" ? "Missed · " : ""}${fmtMin(s.minutes)}${s.optional ? " · optional" : ""}`;
  const pc = s.peloton && s.peloton.main;
  return h("div.psess", { data: { status: s.status }, vars: { "--c": sp.color } },
    h("span.psess__icon", icon(sp.icon)),
    h("div", { style: { minWidth: 0 } },
      h("div.psess__title", cleanTitle(s.title)),
      h("div.psess__meta", s.status === "done" || s.status === "swapped" ? h("span.psess__check", "✓ ") : null, meta,
        s.key ? " · " : null, s.key ? h("b", "key") : null, s.source === "runna" ? " · Runna" : null)),
    pc ? h("div.psess__note", "Try ", pc.url ? h("a", { href: pc.url, target: "_blank", rel: "noopener", onclick: (e) => e.stopPropagation() }, pc.title) : pc.title, ` · ${pc.instructor}`) : null,
    s.why ? h("div.psess__note", s.why) : null,
    s.flag ? h("div.psess__note.is-flag", s.flag) : null);
}

async function loadDigest(el, force) {
  clear(el, h("div", { style: { display: "flex", alignItems: "center", gap: "8px", marginBottom: "6px" } },
    h("span", { style: { color: "var(--ready)" } }, icon("sparkles", "ico ico--16")), h("b", { style: { whiteSpace: "nowrap" } }, "Weekly check-in")),
    h("p.sub", { style: { margin: 0 } }, "Writing this week's check-in…"));
  try {
    const b = await api(`/api/brief/week${force ? "?force=1" : ""}`, { fresh: force, ttl: 600000 });
    clear(el, h("div", { style: { display: "flex", alignItems: "center", gap: "8px", marginBottom: "6px" } },
      h("span", { style: { color: "var(--ready)" } }, icon("sparkles", "ico ico--16")), h("b", { style: { whiteSpace: "nowrap" } }, "Weekly check-in"),
      h("span.faint", { style: { fontSize: "12px" } }, b.source === "ai" ? "Claude" : "rules-based"),
      h("button.link-btn", { type: "button", style: { marginLeft: "auto" }, onclick: () => loadDigest(el, true) }, icon("refresh"), "Rewrite")),
      h("p", { style: { margin: 0, whiteSpace: "pre-line" } }, b.text));
  } catch (e) {
    clear(el, h("p.sub", { style: { margin: 0 } }, "Check-in unavailable right now."));
  }
}

// ── Load ─────────────────────────────────────────────────────────────────
function renderLoad(el, l) {
  const [label, pill, note] = LOAD[l.status] || LOAD.building;
  const box = h("div.chart");
  body(el,
    h("div.hero-row", { style: { marginBottom: "12px" } },
      h("div.big.num", l.ratio != null ? Math.round(l.ratio * 100) + "%" : "—", h("small", "of usual")),
      h("span.pill", { class: pill }, label)),
    h("div", { style: { display: "flex", gap: "24px", marginBottom: "8px" } },
      h("div.kv", h("span.kv__k", "Last 7 days"), h("span.kv__v", l.acute != null ? Math.round(l.acute) : "—")),
      h("div.kv", h("span.kv__k", "Usual week"), h("span.kv__v", l.chronic != null ? Math.round(l.chronic) : "—"))),
    box,
    h("ul.legend", { style: { marginTop: "10px" } },
      h("li", h("span.key.key--line", { vars: { "--c": "var(--strain)" } }), "7-day load"),
      h("li", h("span.key.key--band", { vars: { "--c": "var(--ready)" } }), "Steady zone")),
    h("p.chart-note", note));
  requestAnimationFrame(() => loadChart(box, l.days || []));
}

// ── Volume ───────────────────────────────────────────────────────────────
function renderVolume(el, v) {
  const weeks = v.weeks || [];
  const present = SPORTS.filter((s) => weeks.some((w) => w[s] > 0));
  if (!present.length) return body(el, emptyState("No training recorded yet."));
  const cur = weeks[weeks.length - 1] || {};
  const avg = weeks.slice(-5, -1).reduce((a, w) => a + w.total, 0) / Math.max(1, weeks.slice(-5, -1).length);
  const box = h("div.chart");
  const [tbtn, twrap] = tableToggle(["Week of", ...present.map((s) => SPORT[s].label), "Total"],
    weeks.slice().reverse().map((w) => [fmtDate(w.week_start), ...present.map((s) => (w[s] ? w[s] : "–")), w.total]));
  body(el,
    h("div.hero-row", { style: { marginBottom: "12px" } },
      h("div.big.num", fmtMin(cur.total || 0)),
      h("span.sub", { style: { fontSize: "13px" } }, `this week · ${fmtMin(Math.round(avg))} usual`)),
    box,
    h("ul.legend", { style: { marginTop: "10px" } },
      present.map((s) => h("li", h("span.key", { vars: { "--c": SPORT[s].color } }), SPORT[s].label + " ", h("b", fmtMin(cur[s] || 0)))),
      h("li", h("span.key.key--dash", { vars: { "--c": "var(--s-context)" } }), "4-week average")),
    h("div", { style: { display: "flex", justifyContent: "space-between", alignItems: "center", marginTop: "6px" } }, h("span.chart-note", { style: { margin: 0 } }, "Walking isn't counted."), tbtn),
    twrap);
  const avg4 = weeks.map((_, i) => { const p = weeks.slice(Math.max(0, i - 4), i); return p.length === 4 ? p.reduce((a, w) => a + w.total, 0) / 4 : null; });
  requestAnimationFrame(() => makeChart(box, () => {
    const o = chartOptions({ stacked: true, xMax: 12, yTicks: (x) => (x === 0 ? "0" : `${x / 60}h`) });
    o.scales.y.ticks.stepSize = 60;
    o.scales.y.ticks.maxTicksLimit = 8;
    o.plugins.tooltip.callbacks = {
      title: (it) => `Week of ${fmtDate(weeks[it[0].dataIndex].week_start)}`,
      label: (c) => (c.dataset.type === "line" ? (c.parsed.y ? ` ${fmtMin(c.parsed.y)} 4-week avg` : null) : c.parsed.y ? ` ${fmtMin(c.parsed.y)} ${c.dataset.label}` : null),
      footer: (it) => `Total ${fmtMin(weeks[it[0].dataIndex].total)}`,
    };
    o.plugins.tooltip.itemSort = (a, b) => b.datasetIndex - a.datasetIndex;
    const surface = col("var(--card)");
    const top = (i) => { for (let k = present.length - 1; k >= 0; k--) if (weeks[i][present[k]] > 0) return k; return -1; };
    return {
      type: "bar",
      data: {
        labels: weeks.map((w) => fmtDate(w.week_start)),
        datasets: [
          { type: "line", label: "4-week average", data: avg4, borderColor: col("var(--s-context)"), borderDash: [5, 4], borderWidth: 2, pointRadius: 0, tension: 0.3, stack: "avg", order: 0 },
          ...present.map((s, k) => ({
            label: SPORT[s].label, data: weeks.map((w) => w[s]), backgroundColor: col(SPORT[s].color), stack: "t", order: 1,
            borderColor: surface, borderSkipped: false,
            borderWidth: (c) => (k === top(c.dataIndex) ? 0 : { top: 2, right: 0, bottom: 0, left: 0 }),
            borderRadius: (c) => (k === top(c.dataIndex) ? { topLeft: 4, topRight: 4 } : 0),
            maxBarThickness: 26, categoryPercentage: 0.72, barPercentage: 1,
          })),
        ],
      },
      options: o,
    };
  }));
}

// ── Intensity ────────────────────────────────────────────────────────────
async function renderZones(el, weeks) {
  const picker = seg([["4", "4 wk"], ["8", "8 wk"], ["12", "12 wk"]], String(weeks), (v) => renderZones(el, +v), "Weeks");
  let z;
  try { z = await api(`/api/hr/zones?weeks=${weeks}`); } catch (e) { return body(el, errorState(e)); }
  const ok = z.easy_pct >= 75, mid = z.easy_pct >= 60;
  const verdict = z.easy_pct == null ? ["No HR data", ""]
    : ok ? ["On target", "pill--good"] : mid ? ["A bit hard", "pill--warn"] : ["Too hard", "pill--bad"];
  const total = z.zones.reduce((a, x) => a + x.minutes, 0) || 1;
  const bySport = Object.entries(z.by_sport || {}).filter(([, m]) => m.reduce((a, b) => a + b, 0) >= 15);
  body(el,
    h("div.hero-row", { style: { marginBottom: "14px" } },
      h("div.big.num", (z.easy_pct ?? "—") + "%", h("small", "easy")),
      h("span.pill", { class: verdict[1] }, verdict[0]),
      picker),
    h("div.stackbar", { style: { height: "14px" } }, z.zones.map((x, i) => x.minutes ? h("span", { vars: { "--c": `var(--${ZONES[i]})` }, style: { flex: x.minutes }, title: `${x.label}: ${x.minutes} min` }) : null)),
    h("div.list", { style: { marginTop: "10px" } }, z.zones.map((x, i) => h("div", { style: { display: "grid", gridTemplateColumns: "12px 1fr auto auto", gap: "10px", alignItems: "center", padding: "6px 0", fontSize: "13.5px", borderTop: i ? "1px solid var(--hair)" : "0" } },
      h("span.key", { vars: { "--c": `var(--${ZONES[i]})` } }), h("span", x.label, h("span.faint", { style: { marginLeft: "6px", fontSize: "12px" } }, x.range)),
      h("b.tnum", fmtMin(x.minutes)), h("span.sub.tnum", { style: { width: "36px", textAlign: "right" } }, Math.round((x.minutes / total) * 100) + "%")))),
    bySport.length ? h("div", { style: { marginTop: "12px", display: "grid", gap: "8px" } },
      h("div.sub", { style: { fontSize: "12px", fontWeight: 600 } }, "By sport"),
      bySport.map(([sp, mins]) => {
        const t = mins.reduce((a, b) => a + b, 0);
        return h("div", { style: { display: "grid", gridTemplateColumns: "70px 1fr 44px", gap: "10px", alignItems: "center", fontSize: "13px" } },
          h("span", (SPORT[sp] || SPORT.other).label),
          h("div.stackbar", { style: { height: "8px" } }, mins.map((m, i) => m ? h("span", { vars: { "--c": `var(--${ZONES[i]})` }, style: { flex: m } }) : null)),
          h("span.sub.tnum", { style: { textAlign: "right" } }, Math.round(((mins[0] + mins[1]) / t) * 100) + "%"));
      })) : null,
    h("p.chart-note", `${z.total_hours} h over ${z.weeks} weeks · zones from ${z.hr_source === "garmin" ? "Garmin" : "estimated max HR"} (max ${z.max_hr} bpm)`));
}

// ── Fitness / fatigue / form ─────────────────────────────────────────────
function renderFitness(el, p) {
  const fc = p.fitness_curve || {};
  if (!fc.labels || !fc.labels.length) return body(el, emptyState("Not enough history yet."));
  const tsb = p.current_tsb;
  const form = tsb > 5 ? ["Fresh", "pill--good"] : tsb < -25 ? ["Overreaching", "pill--bad"] : tsb < -10 ? ["Building", "pill--warn"] : ["Neutral", "pill--info"];
  const box = h("div.chart");
  body(el,
    h("div.stat-grid.stat-grid--3", { style: { marginBottom: "12px" } },
      statTile("Fitness", Math.round(p.current_ctl ?? 0), null, "42-day load"),
      statTile("Fatigue", Math.round(p.current_atl ?? 0), null, "7-day load"),
      statTile("Form", (tsb > 0 ? "+" : "") + Math.round(tsb ?? 0), null, h("span.pill", { class: form[1], style: { marginTop: "2px" } }, form[0]))),
    box,
    h("ul.legend", { style: { marginTop: "10px" } },
      h("li", h("span.key.key--line", { vars: { "--c": "var(--s-run)" } }), "Fitness"),
      h("li", h("span.key.key--line", { vars: { "--c": "var(--strain)" } }), "Fatigue"),
      h("li", h("span.key.key--band", { vars: { "--c": "var(--sleep)" } }), "Form")),
    h("p.chart-note", p.load_source === "garmin" ? "Garmin training load, all sports." : "Run load estimated from heart rate."));
  const n = fc.labels.length;
  requestAnimationFrame(() => makeChart(box, () => {
    const o = chartOptions({ beginAtZero: false, yTicks: (v) => Math.round(v) });
    o.plugins.tooltip.callbacks = { label: (c) => ` ${c.dataset.label} ${Math.round(c.parsed.y)}` };
    return {
      type: "line",
      data: {
        labels: fc.labels,
        datasets: [
          { label: "Fitness", data: fc.ctl, borderColor: col("var(--s-run)"), borderWidth: 2, pointRadius: 0, tension: 0.3 },
          { label: "Fatigue", data: fc.atl, borderColor: col("var(--strain)"), borderWidth: 2, pointRadius: 0, tension: 0.3 },
          { label: "Form", data: fc.tsb, borderColor: col("var(--sleep)"), borderWidth: 1.5, pointRadius: 0, tension: 0.3, fill: "origin", backgroundColor: alpha("var(--sleep)", 0.12) },
        ],
      },
      options: o, plugins: [crosshair],
    };
  }));
}
