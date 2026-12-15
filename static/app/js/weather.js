/* Run weather card for Today: the best window to run outside, an hourly strip,
   what to wear and ice/storm warnings. Data: GET /api/weather/today (weather.py). */
import { h, api, card, clear, skeleton, cleanTitle } from "./core.js";

const RATING = {
  good: { label: "Good", pill: "pill--good" },
  fair: { label: "Fair", pill: "pill--warn" },
  poor: { label: "Poor", pill: "pill--bad" },
};

/** The card; it fills itself in, and removes itself when there's no location yet. */
export function weatherCard(cls) {
  const el = card("Run weather", { icon: "sun", color: "var(--fuel)", info: "weather", cls }, skeleton(3));
  api("/api/weather/today", { ttl: 600000 })
    .then((w) => render(el, w))
    .catch(() => replaceBody(el, unavailable()));
  return el;
}

function replaceBody(el, ...kids) {
  clear(el, el.querySelector(".card__head"), ...kids);
}
function unavailable() {
  return h("p.sub", { style: { margin: 0, fontSize: "13.5px" } }, "Weather unavailable right now.");
}
const hourLabel = (hr) => `${hr % 12 || 12} ${hr < 12 ? "am" : "pm"}`;

function render(el, w) {
  // No outdoor Garmin activity with GPS yet (and no STRIDE_LAT/LON): nothing to show
  if (w && w.reason === "no location") return el.remove();
  const win = w && w.available && w.window;
  if (!win) return replaceBody(el, unavailable());
  const r = RATING[win.rating] || RATING.fair;
  if (w.now) el.querySelector(".card__head").appendChild(h("div.card__aside", h("b.num", `${w.now.temp}°`), w.now.condition));

  const lead = win.day === "tomorrow" ? "Best time tomorrow morning"
    : w.run ? `Best time for ${cleanTitle(w.run.title)}` : "Best time to get outside";
  const m = /^(.*?)\s*(am|pm)$/.exec(win.label) || [null, win.label, ""];
  const meta = [`${win.temp}°, feels ${win.feels}°`, `wind ${win.wind} mph${win.gust >= win.wind + 10 ? `, gusts ${win.gust}` : ""}`,
    win.pop >= 10 ? `${win.pop}% chance of rain or snow` : win.condition].join(" · ");
  const hours = w.hours || [];

  replaceBody(el,
    h("div.hero-row", { style: { alignItems: "center", marginBottom: "6px" } },
      h("div", { style: { minWidth: 0, marginRight: "auto" } },
        h("div.kv__k", lead),
        h("div.big.num", { style: { fontSize: "34px", marginTop: "4px" } }, m[1], m[2] ? h("small", m[2]) : null)),
      h("span.pill", { class: w.indoor ? "pill--bad" : r.pill }, w.indoor ? "Go indoors" : r.label)),
    h("p.sub", { style: { margin: 0, fontSize: "13px" } }, meta),
    hours.length ? h("div.week", { style: { gridTemplateColumns: `repeat(${hours.length}, minmax(0, 1fr))`, margin: "12px 0" } },
      hours.map((x) => {
        const desc = `${hourLabel(x.hour)}: ${x.temp}°, feels ${x.feels}°, ${x.condition}${x.pop ? `, ${x.pop}% chance of rain or snow` : ""}, wind ${x.wind} mph`;
        return h("div.wday", { class: x.best ? "is-today" : "", style: { minHeight: 0 }, title: desc, "aria-label": desc },
          h("span.wday__dow", hourLabel(x.hour)),
          h("span.wday__num", `${x.temp}°`),
          h("span", { style: { fontSize: "11px", opacity: 0.8 } }, x.pop >= 30 ? `${x.pop}%` : x.short));
      })) : null,
    w.wear ? h("p", { style: { margin: hours.length ? 0 : "10px 0 0", fontSize: "13.5px" } }, h("b", "Wear: "), w.wear) : null,
    w.alert ? h("p", { style: { margin: "8px 0 0", fontSize: "13.5px", fontWeight: 600, color: w.indoor ? "var(--bad)" : "var(--warn)" } }, w.alert) : null);
}
