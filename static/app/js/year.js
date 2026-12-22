/* Year in review (Runs): a calendar year across every sport, vs the year
   before. Near the top in December and January (January shows last year),
   folded away at the bottom the rest of the year.
   Data: /api/review/year?year=YYYY (year_review.py). */
import { h, api, icon, clear, skeleton, errorState, emptyState, statTile, delta, fmtPace, fmtDate, plural, infoButton } from "./core.js";
import { openRun } from "./run-detail.js";

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const MONTH_NAMES = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"];

/** The card, and whether it's in season: near the top in Dec/Jan, else last and folded. */
export function yearCard() {
  const now = new Date(), season = now.getMonth() === 11 || now.getMonth() === 0;
  const year = now.getMonth() === 0 ? now.getFullYear() - 1 : now.getFullYear();
  const el = h("article.card.span-12");
  if (season) { load(el, year); return { el, season }; }
  clear(el, head(year, null),
    h("button.btn.btn--quiet.btn--small", { type: "button", onclick: () => load(el, year) }, `Show ${year} so far`));
  return { el, season };
}

function head(year, picker) {
  return h("div.card__head",
    h("h2.card__title", h("span", { style: { color: "var(--fuel)" } }, icon("trophy")), `${year} in review`, infoButton("yearreview")),
    picker ? h("div.card__aside", picker) : null);
}

const mi = (x) => (x >= 100 ? Math.round(x).toLocaleString() : x.toFixed(1));
const hrs = (x) => (x >= 10 ? Math.round(x).toLocaleString() : x.toFixed(1));

async function load(el, year) {
  clear(el, head(year, null), skeleton(4, 24));
  let y;
  try { y = await api(`/api/review/year?year=${year}`, { ttl: 600000 }); }
  catch (e) { clear(el, head(year, null), errorState(e, () => load(el, year))); return; }
  const picker = h("select.input", { "aria-label": "Year", style: { width: "auto", padding: "5px 10px", fontSize: "14px" }, onchange: (e) => load(el, +e.target.value) },
    (y.years || [year]).map((v) => h("option", { value: String(v), selected: v === y.year }, String(v))));
  const r = y.runs, t = y.total;
  if (!t.sessions) return clear(el, head(year, picker), emptyState(`Nothing recorded in ${year}.`));

  const prev = y.is_current ? y.prev.to_date : y.prev;
  const vs = y.is_current ? `vs this point in ${y.prev.year}` : `vs ${y.prev.year}`;
  const best = Math.max(...y.months.map((m) => m.miles), 0.1);
  const nowMonth = y.is_current ? new Date(y.through + "T12:00").getMonth() : 11;
  const fact = (label, value, run) => h(run ? "button.yfact" : "div.yfact", run ? { type: "button", title: run.name, onclick: () => openRun(run.id, run.name) } : {},
    h("span.sub", label), h("b.tnum", value));

  clear(el, head(year, picker),
    h("div.hero-row", { style: { marginBottom: "12px" } },
      h("div.big.num", mi(r.miles), h("small", "run mi")),
      h("div.sub", { style: { fontSize: "13px", textAlign: "right" } },
        plural(r.count, "run"), " · ", `${hrs(r.hours)} h`,
        prev.runs || prev.miles ? h("div", delta(r.miles - prev.miles, { fmt: (v) => mi(v), unit: " mi" }), ` ${vs}`) : null)),
    h("div.stat-grid.stat-grid--4",
      statTile("Rides", mi(y.rides.miles), "mi", `${plural(y.rides.count, "ride")} · ${hrs(y.rides.hours)} h${y.rides.zwift ? ` · ${y.rides.zwift} Zwift` : ""}`),
      statTile("Strength & Burn", y.strength.count, y.strength.count === 1 ? "session" : "sessions", `${hrs(y.strength.hours)} h`),
      statTile("Active days", t.active_days, null, y.longest_streak.days > 1 ? `Best streak ${y.longest_streak.days} days` : `${hrs(t.hours)} h training`),
      statTile("All training", hrs(t.hours), "h", `${plural(t.sessions, "session")}${y.other.count ? ` · ${y.other.count} other` : ""}`)),
    h("div", { style: { marginTop: "14px" }, role: "img", "aria-label": `Run miles by month in ${year}` },
      h("div.ybars", y.months.map((m, i) => h("span", {
        class: y.best_month && m.month === y.best_month.month ? "is-best" : i > nowMonth ? "is-future" : "",
        style: { height: `${Math.max(2, (m.miles / best) * 100)}%` }, title: `${MONTH_NAMES[i]}: ${m.miles.toFixed(1)} mi`,
      }))),
      h("div.ybars__labels", MONTHS.map((m) => h("span", m.slice(0, 1))))),
    h("div.yfacts", { style: { marginTop: "10px" } },
      r.longest ? fact("Longest run", `${r.longest.miles.toFixed(1)} mi · ${fmtDate(r.longest.date)}`, r.longest.id ? r.longest : null) : null,
      r.fastest ? fact("Fastest 5K or longer", `${fmtPace(r.fastest.pace_s)}/mi · ${r.fastest.miles.toFixed(1)} mi · ${fmtDate(r.fastest.date)}`, r.fastest.id ? r.fastest : null) : null,
      y.best_week ? fact("Best week", `${mi(y.best_week.miles)} mi · week of ${fmtDate(y.best_week.start)}`) : null,
      y.best_month ? fact("Best month", `${mi(y.best_month.miles)} mi · ${MONTH_NAMES[y.best_month.month - 1]}`) : null,
      y.longest_streak.days > 1 ? fact("Longest streak", `${y.longest_streak.days} days · ${fmtDate(y.longest_streak.start)} – ${fmtDate(y.longest_streak.end)}`) : null,
      y.fav_day ? fact("Favourite day", `${y.fav_day}s`) : null,
      r.elev_ft ? fact("Climbed running", `${r.elev_ft.toLocaleString()} ft`) : null,
      fact(`${y.prev.year} total`, `${mi(y.prev.miles)} mi · ${plural(y.prev.runs, "run")}`)),
    h("p.chart-note", `Strava, plus Garmin sessions that never reached it. Walks aren't counted.${y.is_current ? ` Through ${fmtDate(y.through)}.` : ""}`));
}
