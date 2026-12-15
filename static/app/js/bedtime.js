/* Bedtime card for Today (from mid-afternoon): when to be in bed tonight, from
   your usual wake time and Garmin's sleep need. Data: GET /api/bedtime (bedtime.py). */
import { h, api, card, clear, fmtMin } from "./core.js";

const BASIS = { weekdays: "on weekdays", weekends: "on weekends", "recent nights": "lately" };

/** The card stays hidden until the server says to show it (evenings, 3+ nights of history). */
export function bedtimeCard(cls) {
  const el = card("Bedtime", { icon: "moon", color: "var(--sleep)", info: "bedtime", cls });
  el.hidden = true;
  api("/api/bedtime", { ttl: 300000 }).then((b) => render(el, b)).catch(() => {});
  return el;
}

function clock(hhmm, suffix = true) {
  const [hr, mi] = hhmm.split(":").map(Number);
  return `${hr % 12 || 12}:${String(mi).padStart(2, "0")}${suffix ? (hr < 12 ? " am" : " pm") : ""}`;
}

function render(el, b) {
  if (!b || !b.show || !b.bedtime) return;
  const need = b.need_source === "default" ? `assumed need ${fmtMin(b.need_min)}` : `Garmin sleep need ${fmtMin(b.need_min)}`;
  clear(el, el.querySelector(".card__head"),
    h("div.hero-row", { style: { alignItems: "center", marginBottom: "8px" } },
      h("div.big.num", clock(b.bedtime, false), h("small", +b.bedtime.slice(0, 2) < 12 ? "am" : "pm")),
      b.late ? h("span.pill.pill--warn", "Past target") : b.extra_min ? h("span.pill.pill--info", `+${b.extra_min} min`) : null),
    h("p", { style: { margin: 0, fontWeight: 600, fontSize: "14px" } }, b.line),
    h("p.sub", { style: { margin: "6px 0 0", fontSize: "12.5px" } },
      `You wake around ${clock(b.wake)} ${BASIS[b.wake_basis] || "on " + b.wake_basis} · ${need}`));
  el.hidden = false;
}
