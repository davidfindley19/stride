/* Race predictions: the Runs-tab card and the predicted finish on the Race
   card. Data: /api/race/predictions (predict.py). */
import { h, api, clear, emptyState, errorState, statTile, fmtPace, fmtDate, tableToggle } from "./core.js";

const URL = "/api/race/predictions";
const CONF_COLOR = { high: "var(--good)", medium: "var(--sub)", low: "var(--warn)" };

/** Race clock: 24:10 or 1:52:30. */
export function fmtRace(sec) {
  sec = Math.round(sec || 0);
  const hh = Math.floor(sec / 3600), mm = Math.floor((sec % 3600) / 60), ss = String(sec % 60).padStart(2, "0");
  return hh ? `${hh}:${String(mm).padStart(2, "0")}:${ss}` : `${mm}:${ss}`;
}

function body(cardEl, ...kids) { clear(cardEl, cardEl.querySelector(".card__head"), ...kids); }

function vo2Note(vo2, five) {
  if (!vo2 || !five || !five.vo2_time_s || five.vo2_check === "only") return null;
  const said = `Garmin VO2 max ${vo2.value} points to ${fmtRace(five.vo2_time_s)} for 5K`;
  if (five.vo2_check === "faster") return `${said}. Your runs say faster, so confidence is lower.`;
  if (five.vo2_check === "slower") return `${said}. Watch estimates usually run fast.`;
  return `${said}, close to this.`;
}

export async function renderPredictions(el) {
  let p;
  try { p = await api(URL, { ttl: 300000 }); } catch (e) { return body(el, errorState(e, () => renderPredictions(el))); }
  const preds = p.predictions || [];
  if (!preds.length) return body(el, emptyState("No outdoor runs in the last 12 weeks to predict from."));
  const ev = p.evidence || [];
  const [tbtn, twrap] = tableToggle(["Date", "Effort", "Time", "Pace"],
    ev.map((e) => [fmtDate(e.date), e.label, fmtRace(e.time_s), `${fmtPace(e.pace_s)}/mi`]));
  const note = vo2Note(p.vo2max, preds.find((x) => x.key === "5k"));
  body(el,
    h("div.stat-grid.stat-grid--4", preds.map((x) => statTile(x.label, fmtRace(x.time_s), null,
      [`${fmtPace(x.pace_s)}/mi · `, h("span", { style: { color: CONF_COLOR[x.confidence] } }, x.confidence)],
      { title: `${x.source}. ${x.confidence[0].toUpperCase() + x.confidence.slice(1)} confidence.` }))),
    h("div", { style: { display: "flex", justifyContent: "space-between", alignItems: "center", gap: "12px", marginTop: "10px" } },
      h("span.chart-note", { style: { margin: 0 } }, p.source ? `${p.source}.` : ""), ev.length ? tbtn : null),
    note ? h("p.chart-note", { style: { marginTop: "4px" } }, note) : null,
    twrap);
}

/** Predicted finish and goal pace under the Race card's header (current race only). */
export async function addRacePrediction(el, plan) {
  if (!plan || !plan.race || plan.days_out < 0) return;
  const hero = el.querySelector(".hero-row");
  let p;
  try { p = await api(URL, { ttl: 300000 }); } catch (e) { return; }   // the card works without it
  const r = p && p.race;
  if (!hero || !hero.isConnected || !r) return;
  if (!r.time_s) {
    if (r.note) hero.after(h("p.chart-note", { style: { margin: "0 0 12px" } }, r.note));
    return;
  }
  const label = (t) => h("div.sub", { style: { fontSize: "12px", fontWeight: 600 } }, t);
  const big = (...kids) => h("div.num", { style: { fontWeight: 700, fontSize: "24px" } }, ...kids);
  const weeks = Math.round(r.days_out / 7);
  hero.after(h("div.inset", { style: { marginBottom: "12px" } },
    h("div", { style: { display: "flex", justifyContent: "space-between", alignItems: "flex-end", gap: "12px", flexWrap: "wrap" } },
      h("div", label(r.current_fitness ? "Finish on today's fitness" : "Predicted finish"), big(fmtRace(r.time_s))),
      h("div", { style: { textAlign: "right" } }, label("Goal pace"),
        big(fmtPace(r.pace_s), h("small.sub", { style: { fontSize: "13px", fontWeight: 600 } }, "/mi")))),
    h("div.sub", { style: { fontSize: "12px", marginTop: "6px" } },
      r.current_fitness ? `Current fitness, ${weeks} weeks out: training should bring it down. ` : "",
      `${r.source}. ${r.confidence[0].toUpperCase() + r.confidence.slice(1)} confidence.`)));
}
