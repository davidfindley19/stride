/* The health picture over time: last 4 weeks vs the 4 before, your own recovery
   patterns, and a heads-up on Today when several of last night's readings are off
   together. Data: /api/health/report (health_report.py). */
import { h, api, icon, card, clear, skeleton, errorState, emptyState, sparkline } from "./core.js";

const URL = "/api/health/report";
const TTL = 600000;
const LOOK = {
  hrv_last_night: ["wave", "var(--ready)"], resting_hr: ["heart", "var(--heart)"], sleep_seconds: ["moon", "var(--sleep)"],
  sleep_score: ["moon", "var(--sleep)"], sleep_avg_stress: ["bolt", "var(--strain)"], bb_max: ["battery", "var(--fuel)"],
  stress_avg: ["gauge", "var(--strain)"], respiration_avg: ["lungs", "var(--s-run)"], train_hours: ["timer", "var(--s-burn)"], run_miles: ["run", "var(--s-run)"],
};
const VERDICT = { better: ["pill--good", "Better"], worse: ["pill--warn", "Worse"], steady: ["", "Steady"], changed: ["", ""] };

function body(el, ...kids) { clear(el, el.querySelector(".card__head"), ...kids); }

// ── Today: only when last night stands out ───────────────────────────────
export function signalsCard() {
  const el = card("Heads-up", { icon: "info", color: "var(--warn)", info: "signals", cls: "signals" });
  el.hidden = true;
  api(URL, { ttl: TTL }).then((r) => {
    const s = r.signals || {};
    if (!s.active) return;
    body(el,
      h("p", { style: { margin: "0 0 8px" } }, `${s.signals.length} of last night's readings are off your normal together:`),
      h("ul", { style: { margin: "0 0 10px", paddingLeft: "18px" } }, s.signals.map((x) => h("li", x.text))),
      h("p.sub", { style: { margin: 0, fontSize: "13.5px" } }, s.after_hard_day
        ? "Yesterday was one of your harder days, which often does this. Keep today easy and it should settle."
        : "Yesterday wasn't a hard day, so training doesn't explain it. It can mean you're run down or fighting something off. Keep it easy and see how tomorrow looks."));
    el.hidden = false;
  }).catch(() => {});
  return el;
}

// ── Health tab ───────────────────────────────────────────────────────────
export function reportCard(cls) {
  const el = card("Last 4 weeks", { icon: "layers", color: "var(--ready)", info: "healthreport", cls }, skeleton(6, 28));
  const load = () => api(URL, { ttl: TTL }).then((r) => renderReport(el, r)).catch((e) => body(el, errorState(e, load)));
  load();
  return el;
}

function renderReport(el, r) {
  if (!r.metrics || !r.metrics.length) return body(el, emptyState("Needs a few weeks of Garmin data."));
  body(el,
    h("div.hrep", r.metrics.map((m) => {
      const [ic, color] = LOOK[m.key] || ["spark", "var(--sub)"];
      const [cls, word] = VERDICT[m.verdict] || ["", ""];
      const sign = m.change > 0 ? "+" : "−";
      return h("div.hrep__row", { vars: { "--c": color } },
        h("span.vital__icon", icon(ic)),
        h("div", { style: { minWidth: 0 } }, h("div.hrep__label", m.label),
          h("div.sub", { style: { fontSize: "12px" } }, m.change == null ? "Not enough nights to compare" : m.verdict === "steady" || !m.change ? "About the same" : `${sign}${Math.abs(m.change)}${m.unit ? ` ${m.unit}` : ""} vs before`)),
        h("div.hrep__spark", { title: "Weekly average, last 12 weeks" }, sparkline(m.spark, { color, height: 28 })),
        h("div.hrep__now", h("b.num", m.now), m.unit ? h("small", ` ${m.unit}`) : null, word ? h("span.pill", { class: cls }, word) : null));
    })),
    h("p.chart-note", "Compared with the 4 weeks before. Better or worse only shows when the change is bigger than your usual night-to-night swings. The lines are weekly averages over 12 weeks."));
}

export function patternsCard(cls) {
  const el = card("Your patterns", { icon: "sparkles", color: "var(--sleep)", info: "patterns", cls }, skeleton(4));
  const load = () => api(URL, { ttl: TTL }).then((r) => {
    const ps = r.patterns || [];
    if (!ps.length) return body(el, emptyState("Nothing stands out from the noise yet. More nights will help."));
    body(el, h("div.patterns", ps.map((p) => h("div.pattern",
      h("span", { style: { color: p.good ? "var(--good)" : "var(--info)" } }, icon(p.good ? "checkCircle" : "info")),
      h("div", h("div", p.text), h("div.sub", { style: { fontSize: "12px", marginTop: "2px" } }, `${p.n[0]} nights compared with ${p.n[1]}`))))),
      h("p.chart-note", `From ${r.nights} nights of your own data. These go together; that doesn't prove one causes the other.`));
  }).catch((e) => body(el, errorState(e, load)));
  load();
  return el;
}
