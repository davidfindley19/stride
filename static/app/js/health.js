/* Health: recovery trends (HRV, resting HR, sleep, Body Battery), what's
   changed, fitness age, weight, heart-rate zones. Data: /api/recovery/history,
   /api/profile, /api/weight/history (+ /api/fuel/weight so fuel targets follow). */
import {
  h, api, icon, card, clear, skeleton, errorState, emptyState, fmtDate, fmtHM, seg, statTile, delta, mean, rolling,
  makeChart, chartOptions, crosshair, col, alpha, ZONES, toast, todayISO, infoButton,
} from "./core.js";
import { patternsCard, reportCard } from "./health-report.js";

let rangeDays = 90;
let hist = [];

export async function mount(root) {
  const head = h("div.span-12", { style: { display: "flex", alignItems: "center", gap: "10px", flexWrap: "wrap" } });
  const tiles = h("div.span-12");
  const notes = card("What's changed", { icon: "sparkles", color: "var(--ready)", cls: "span-12" }, skeleton(2));
  const hrv = card("Heart-rate variability", { icon: "wave", color: "var(--ready)", info: "hrv", cls: "span-6" }, skeleton(5));
  const rhr = card("Resting heart rate", { icon: "heart", color: "var(--heart)", info: "rhr", cls: "span-6" }, skeleton(5));
  const sleep = card("Sleep", { icon: "moon", color: "var(--sleep)", info: "sleep", cls: "span-6" }, skeleton(5));
  const bb = card("Body Battery", { icon: "battery", color: "var(--fuel)", info: "bodybattery", cls: "span-6" }, skeleton(5));
  const weight = card("Weight", { icon: "scale", info: "weight", cls: "span-6" }, skeleton(4));
  const zones = card("Heart-rate zones", { icon: "heart", color: "var(--heart)", info: "zones", cls: "span-6" }, skeleton(5));
  clear(root, head, tiles, h("div.stack.span-5", notes, patternsCard()), reportCard("span-7"), hrv, rhr, sleep, bb, weight, zones);

  clear(head, h("span.sub", { style: { fontSize: "13px", fontWeight: 600 } }, "Show"),
    seg([["30", "30 days"], ["90", "90 days"]], String(rangeDays), (v) => { rangeDays = +v; draw(); }, "Range"));

  renderWeight(weight);
  let profile = null;
  try {
    const [hs, p] = await Promise.all([api("/api/recovery/history?days=120"), api("/api/profile").catch(() => null)]);
    hist = (hs || []).slice().sort((a, b) => (a.date < b.date ? -1 : 1));
    profile = p;
  } catch (e) {
    clear(tiles, h("div.card", errorState(e, () => mount(root))));
    return;
  }
  renderZones(zones, profile);
  if (!hist.length) { clear(tiles, h("div.card", emptyState("No Garmin recovery data yet. Connect Garmin to see trends here."))); return; }
  function draw() {
    const rows = hist.slice(-rangeDays);
    renderTiles(tiles, profile);
    renderNotes(notes);
    renderHrv(hrv, rows);
    renderRhr(rhr, rows);
    renderSleep(sleep, rows);
    renderBB(bb, rows);
  }
  draw();
}

function body(cardEl, ...kids) { clear(cardEl, cardEl.querySelector(".card__head"), ...kids); }
const lastN = (key, n, off = 0) => hist.slice(hist.length - n - off, hist.length - off).map((r) => r[key]).filter((v) => v != null);

// ── Tiles ────────────────────────────────────────────────────────────────
function renderTiles(el, profile) {
  const last = hist[hist.length - 1] || {};
  const hrv7 = mean(lastN("hrv_last_night", 7));
  const rhr7 = mean(lastN("resting_hr", 7)), rhrPrev = mean(lastN("resting_hr", 30, 7));
  const sl7 = mean(lastN("sleep_seconds", 7)), ss7 = mean(lastN("sleep_score", 7));
  const fa = profile && profile.fitness_age;
  const inBand = hrv7 != null && last.hrv_baseline_low != null ? (hrv7 < last.hrv_baseline_low ? "Below your baseline" : hrv7 > last.hrv_baseline_high ? "Above your baseline" : "Within your baseline") : "";
  clear(el, h("div.stat-grid.stat-grid--4",
    statTile("HRV · 7-night avg", hrv7 != null ? Math.round(hrv7) : "—", "ms", inBand),
    statTile("Resting HR · 7-day", rhr7 != null ? Math.round(rhr7) : "—", "bpm", rhrPrev != null ? h("span", delta(rhr7 - rhrPrev, { goodWhen: "down", fmt: (v) => v.toFixed(1), unit: " bpm" }), " vs prior month") : ""),
    statTile("Sleep · 7-night avg", sl7 ? fmtHM(sl7) : "—", null, ss7 ? `Score ${Math.round(ss7)}` : ""),
    fa ? h("div.stat", h("div.stat__label", "Fitness age ", infoButton("fitnessage")),
      h("div.stat__value", fa.fitness_age != null ? fa.fitness_age.toFixed(1) : "—", h("small", "yrs")),
      h("div.stat__note", fa.chronological_age && fa.fitness_age != null ? `${Math.abs(fa.chronological_age - fa.fitness_age).toFixed(1)} ${fa.fitness_age <= fa.chronological_age ? "younger" : "older"} than you are${fa.achievable ? ` · ${fa.achievable.toFixed(1)} achievable` : ""}` : ""))
      : statTile("Fitness age", "—", null, "Not available")));
}

// ── What's changed ───────────────────────────────────────────────────────
function renderNotes(el) {
  const out = [];
  const last = hist[hist.length - 1] || {};
  const hrv7 = mean(lastN("hrv_last_night", 7));
  if (hrv7 != null && last.hrv_baseline_low != null) {
    if (hrv7 < last.hrv_baseline_low) out.push(["warn", `HRV has averaged ${Math.round(hrv7)} ms this week, below your ${last.hrv_baseline_low}–${last.hrv_baseline_high} baseline. Prioritise sleep and keep sessions easy until it recovers.`]);
    else out.push(["good", `HRV is within your baseline (${Math.round(hrv7)} ms this week vs ${last.hrv_baseline_low}–${last.hrv_baseline_high}).`]);
  }
  const h30 = mean(lastN("hrv_last_night", 30)), h60 = mean(lastN("hrv_last_night", 60, 30));
  if (h30 && h60 && Math.abs(h30 - h60) / h60 >= 0.07) out.push([h30 > h60 ? "good" : "warn", `Your HRV over the last month is ${Math.round(Math.abs(h30 - h60) / h60 * 100)}% ${h30 > h60 ? "higher" : "lower"} than the two months before.`]);
  const r7 = mean(lastN("resting_hr", 7)), r30 = mean(lastN("resting_hr", 30, 7));
  if (r7 && r30 && Math.abs(r7 - r30) >= 2) out.push([r7 < r30 ? "good" : "warn", `Resting heart rate is ${Math.abs(r7 - r30).toFixed(1)} bpm ${r7 < r30 ? "lower" : "higher"} than last month${r7 < r30 ? ", a sign of improving fitness" : ", which can mean fatigue or an oncoming cold"}.`]);
  const s7 = mean(lastN("sleep_seconds", 7));
  if (s7) out.push([s7 < 7 * 3600 ? "warn" : "good", s7 < 7 * 3600 ? `You're averaging ${fmtHM(s7)} of sleep. Getting to 7 hours or more would help recovery more than anything else here.` : `Sleep is averaging ${fmtHM(s7)}. That's enough to recover well.`]);
  const b7 = mean(lastN("bb_max", 7));
  if (b7 && b7 < 60) out.push(["warn", `Body Battery has peaked around ${Math.round(b7)} this week, so you're starting days drained.`]);
  body(el, out.length ? h("div", { style: { display: "grid", gap: "8px" } }, out.map(([kind, text]) =>
    h("div.pattern",
      h("span", { style: { color: kind === "good" ? "var(--good)" : "var(--warn)" } }, icon(kind === "good" ? "checkCircle" : "info")),
      h("span", text)))) : emptyState("Nothing notable yet. Check back after a few more nights."));
}

// ── HRV ──────────────────────────────────────────────────────────────────
function renderHrv(el, rows) {
  const box = h("div.chart");
  const vals = rows.map((r) => r.hrv_last_night);
  const avg7 = rolling(vals, 7);
  body(el, box,
    h("ul.legend", { style: { marginTop: "10px" } },
      h("li", h("span.key", { vars: { "--c": alpha("var(--ready)", 0.55) }, style: { borderRadius: "50%" } }), "Nightly"),
      h("li", h("span.key.key--line", { vars: { "--c": "var(--ready)" } }), "7-night average"),
      h("li", h("span.key.key--band", { vars: { "--c": "var(--ready)" } }), "Your baseline")));
  requestAnimationFrame(() => makeChart(box, () => {
    const o = chartOptions({ beginAtZero: false, yTicks: (v) => Math.round(v) });
    o.plugins.tooltip.filter = (i) => i.datasetIndex < 2;
    o.plugins.tooltip.callbacks = {
      title: (it) => fmtDate(rows[it[0].dataIndex].date, { weekday: "short", month: "short", day: "numeric" }),
      label: (c) => (c.parsed.y == null ? null : c.datasetIndex === 0 ? ` ${c.parsed.y} ms last night` : ` ${Math.round(c.parsed.y)} ms 7-night avg`),
      afterBody: (it) => { const r = rows[it[0].dataIndex]; return r.hrv_baseline_low ? `Baseline ${r.hrv_baseline_low}–${r.hrv_baseline_high} ms` : ""; },
    };
    const g = col("var(--ready)");
    return {
      type: "line",
      data: {
        labels: rows.map((r) => fmtDate(r.date)),
        datasets: [
          { data: vals, showLine: false, pointRadius: 3, pointHoverRadius: 5, pointBackgroundColor: alpha(g, 0.55), pointBorderWidth: 0 },
          { data: avg7, borderColor: g, borderWidth: 2, pointRadius: 0, tension: 0.35 },
          { data: rows.map((r) => r.hrv_baseline_high), borderWidth: 0, pointRadius: 0, fill: "+1", backgroundColor: alpha(g, 0.12), tension: 0.3 },
          { data: rows.map((r) => r.hrv_baseline_low), borderWidth: 0, pointRadius: 0, fill: false, tension: 0.3 },
        ],
      },
      options: o, plugins: [crosshair],
    };
  }));
}

// ── Resting HR ───────────────────────────────────────────────────────────
function renderRhr(el, rows) {
  const box = h("div.chart");
  const vals = rows.map((r) => r.resting_hr);
  body(el, box, h("ul.legend", { style: { marginTop: "10px" } },
    h("li", h("span.key", { vars: { "--c": alpha("var(--heart)", 0.55) }, style: { borderRadius: "50%" } }), "Daily"),
    h("li", h("span.key.key--line", { vars: { "--c": "var(--heart)" } }), "7-day average")),
  h("p.chart-note", "Lower over time means better aerobic fitness."));
  requestAnimationFrame(() => makeChart(box, () => {
    const o = chartOptions({ beginAtZero: false, yTicks: (v) => Math.round(v) });
    o.plugins.tooltip.callbacks = {
      title: (it) => fmtDate(rows[it[0].dataIndex].date, { weekday: "short", month: "short", day: "numeric" }),
      label: (c) => (c.parsed.y == null ? null : c.datasetIndex === 0 ? ` ${c.parsed.y} bpm` : ` ${c.parsed.y.toFixed(1)} bpm 7-day avg`),
    };
    const r = col("var(--heart)");
    return {
      type: "line",
      data: { labels: rows.map((x) => fmtDate(x.date)), datasets: [
        { data: vals, showLine: false, pointRadius: 3, pointHoverRadius: 5, pointBackgroundColor: alpha(r, 0.55), pointBorderWidth: 0 },
        { data: rolling(vals, 7), borderColor: r, borderWidth: 2, pointRadius: 0, tension: 0.35 },
      ] },
      options: o, plugins: [crosshair],
    };
  }));
}

// ── Sleep stages ─────────────────────────────────────────────────────────
function renderSleep(el, rows) {
  const nights = rows.filter((r) => r.sleep_seconds).slice(-45);
  if (!nights.length) return body(el, emptyState("No sleep data yet."));
  const stages = [["Deep", "deep_seconds", "var(--sleep)"], ["REM", "rem_seconds", "var(--s-run)"], ["Light", "light_seconds", "var(--s-ride)"]];
  const last7 = nights.slice(-7);
  const box = h("div.chart");
  body(el,
    h("div.hero-row", { style: { marginBottom: "10px" } },
      h("div.big.num", fmtHM(mean(last7.map((n) => n.sleep_seconds)))),
      h("span.sub", { style: { fontSize: "13px" } }, "7-night average")),
    box,
    h("ul.legend", { style: { marginTop: "10px" } }, stages.map(([k, key, c]) => h("li", h("span.key", { vars: { "--c": c } }), k + " ", h("b", fmtHM(mean(last7.map((n) => n[key] || 0))))))),
    h("p.chart-note", "Stage averages are for the last 7 nights. The dashed line is 7 hours."));
  requestAnimationFrame(() => makeChart(box, () => {
    const o = chartOptions({ stacked: true, yTicks: (v) => v + "h" });
    o.plugins.tooltip.callbacks = {
      title: (it) => fmtDate(nights[it[0].dataIndex].date, { weekday: "short", month: "short", day: "numeric" }),
      label: (c) => (c.dataset.label ? ` ${c.dataset.label} ${fmtHM(c.parsed.y * 3600)}` : null),
      footer: (it) => { const n = nights[it[0].dataIndex]; return `Total ${fmtHM(n.sleep_seconds)} · awake ${fmtHM(n.awake_seconds || 0)} · score ${n.sleep_score ?? "—"}`; },
    };
    o.plugins.tooltip.itemSort = (a, b) => b.datasetIndex - a.datasetIndex;
    const surface = col("var(--card)");
    return {
      type: "bar",
      data: { labels: nights.map((n) => fmtDate(n.date)), datasets: [
        ...stages.map(([k, key, c], i) => ({ label: k, data: nights.map((n) => +((n[key] || 0) / 3600).toFixed(2)), backgroundColor: col(c), stack: "s",
          borderColor: surface, borderWidth: i === stages.length - 1 ? 0 : { top: 2 }, borderSkipped: false,
          borderRadius: i === stages.length - 1 ? { topLeft: 3, topRight: 3 } : 0, maxBarThickness: 14, categoryPercentage: 0.8, barPercentage: 1 })),
        { type: "line", label: "", data: nights.map(() => 7), borderColor: col("var(--axis)"), borderDash: [4, 4], borderWidth: 1.5, pointRadius: 0, stack: "ref" },
      ] },
      options: o,
    };
  }));
}

// ── Body Battery ─────────────────────────────────────────────────────────
function renderBB(el, rows) {
  const days = rows.filter((r) => r.bb_max != null).slice(-45);
  if (!days.length) return body(el, emptyState("No Body Battery data yet."));
  const box = h("div.chart");
  body(el,
    h("div.hero-row", { style: { marginBottom: "10px" } },
      h("div.big.num", Math.round(mean(days.slice(-7).map((d) => d.bb_max)))),
      h("span.sub", { style: { fontSize: "13px" } }, "average daily peak, last 7 days")),
    box,
    h("p.chart-note", "Each bar runs from the day's low to its high. Aim to recharge above 75 most nights."));
  requestAnimationFrame(() => makeChart(box, () => {
    const o = chartOptions({ yMin: 0, yMax: 100 });
    o.plugins.tooltip.callbacks = {
      title: (it) => fmtDate(days[it[0].dataIndex].date, { weekday: "short", month: "short", day: "numeric" }),
      label: (c) => { const d = days[c.dataIndex]; return [` High ${d.bb_max} · low ${d.bb_min ?? "—"}`, d.bb_charged ? ` Charged +${d.bb_charged}` : ""].filter(Boolean); },
    };
    return {
      type: "bar",
      data: { labels: days.map((d) => fmtDate(d.date)), datasets: [{ data: days.map((d) => [d.bb_min ?? 0, d.bb_max]), backgroundColor: col("var(--fuel)"), borderRadius: 4, borderSkipped: false, maxBarThickness: 12 }] },
      options: o,
    };
  }));
}

// ── Weight ───────────────────────────────────────────────────────────────
async function renderWeight(el) {
  let w, fuel;
  try { [w, fuel] = await Promise.all([api("/api/weight/history", { fresh: true }), api("/api/fuel/plan", { ttl: 300000 }).catch(() => null)]); }
  catch (e) { return body(el, errorState(e)); }
  const entries = (w.entries || []).slice().sort((a, b) => (a.date < b.date ? -1 : 1));
  const current = entries.length ? entries[entries.length - 1].weight : fuel && fuel.weight_lbs;
  const input = h("input.input", { type: "number", min: "100", max: "400", step: "0.1", placeholder: current ? String(current) : "lbs", "aria-label": "Weight in pounds", style: { maxWidth: "140px" } });
  const err = h("p.err", { role: "alert" });
  const log = async () => {
    const v = parseFloat(input.value);
    if (!(v >= 100 && v <= 400)) { err.textContent = "Enter a weight between 100 and 400 lbs."; return; }
    try {
      await api("/api/weight/history", { method: "POST", body: { weight_lbs: v, date: todayISO() } });
      await api("/api/fuel/weight", { method: "POST", body: { weight_lbs: v } }).catch(() => {});
      toast("Weight logged; fuel targets updated");
      renderWeight(el);
    } catch (e) { err.textContent = (e && e.error) || "Couldn't save."; }
  };
  input.addEventListener("keydown", (e) => { if (e.key === "Enter") log(); });
  const box = h("div.chart.chart--sm");
  const first = entries.length ? entries[0] : null;
  body(el,
    h("div.hero-row", { style: { marginBottom: "12px" } },
      h("div.big.num", current ? (+current).toFixed(1) : "—", h("small", "lbs")),
      first && entries.length > 1 ? h("span.sub", { style: { fontSize: "13px" } }, delta(current - first.weight, { goodWhen: null, fmt: (v) => v.toFixed(1), unit: " lbs" }), ` since ${fmtDate(first.date)}`) : null),
    entries.length > 1 ? box : h("p.sub", { style: { margin: "0 0 10px", fontSize: "13.5px" } }, "Log your weight a few times to see a trend."),
    h("div.form-row", input, h("button.btn", { type: "button", onclick: log }, "Log today")),
    err);
  if (entries.length > 1) requestAnimationFrame(() => makeChart(box, () => {
    const o = chartOptions({ beginAtZero: false, yTicks: (v) => Math.round(v) });
    o.plugins.tooltip.callbacks = { title: (it) => fmtDate(entries[it[0].dataIndex].date, { weekday: "short", month: "short", day: "numeric", year: "numeric" }), label: (c) => ` ${c.parsed.y.toFixed(1)} lbs` };
    return { type: "line", data: { labels: entries.map((e) => fmtDate(e.date)), datasets: [{ data: entries.map((e) => e.weight), borderColor: col("var(--text)"), borderWidth: 2, pointRadius: 3, pointBackgroundColor: col("var(--text)"), tension: 0.3 }] }, options: o, plugins: [crosshair] };
  }));
}

// ── Zones ────────────────────────────────────────────────────────────────
function renderZones(el, p) {
  const hr = p && p.hr;
  if (!hr || !hr.floors) return body(el, emptyState("Zones unavailable."));
  const names = ["Warm-up", "Easy", "Aerobic", "Threshold", "Maximum"];
  const f = hr.floors;
  body(el,
    h("div.list", f.map((lo, i) => {
      const hi = i < 4 ? f[i + 1] - 1 : hr.max_hr;
      return h("div", { style: { display: "grid", gridTemplateColumns: "34px 1fr auto", gap: "12px", alignItems: "center", padding: "9px 0", borderTop: i ? "1px solid var(--hair)" : "0" } },
        h("span", { style: { width: "34px", height: "24px", borderRadius: "7px", display: "grid", placeItems: "center", fontSize: "12px", fontWeight: 800, background: `var(--${ZONES[i]})`, color: "#fff" } }, `Z${i + 1}`),
        h("span", { style: { fontWeight: 600 } }, names[i]),
        h("span.num", { style: { fontWeight: 700 } }, `${lo}–${hi}`, h("small.sub", { style: { fontSize: "12px", marginLeft: "3px" } }, "bpm")));
    })),
    h("p.chart-note", `Max HR ${hr.max_hr}${hr.lthr ? ` · threshold ${hr.lthr}` : ""}${hr.resting_hr ? ` · resting ${hr.resting_hr}` : ""} · ${hr.source === "garmin" ? "from Garmin" : hr.source === "observed" ? "estimated from your runs" : "default estimate"}`));
}
