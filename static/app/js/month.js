/* Month calendar (Train): done sessions as filled sport marks, planned ones as
   rings (red when missed), today outlined. Tap a day to see its sessions;
   today and later days open the day editor from there.
   Data: /api/calendar/month?month=YYYY-MM (month_calendar.py). */
import { h, api, icon, card, clear, skeleton, errorState, openSheet, fmtMin, fmtDate, cleanTitle, plural, infoButton, SPORT, SPORTS } from "./core.js";
import { sessionRow, openDayEditor } from "./plan-ui.js";
import { openRun } from "./run-detail.js";

const DOW = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
const sport = (k) => SPORT[k] || SPORT.other;

/** The calendar card. onPlanChange runs after a day edit (Train re-renders its plan strip). */
export function monthCard(onPlanChange) {
  const el = card(null, { cls: "span-12" }, skeleton(5, 40));
  render(el, null, onPlanChange, false);
  return el;
}

async function render(el, month, onPlanChange, fresh) {
  let m;
  try {
    m = await api(`/api/calendar/month${month ? `?month=${month}` : ""}`, { fresh, ttl: 120000 });
  } catch (e) { clear(el, errorState(e, () => render(el, month, onPlanChange, true))); return; }
  const go = (mm) => render(el, mm, onPlanChange, false);
  const reload = () => { render(el, m.month, onPlanChange, true); if (onPlanChange) onPlanChange(); };
  const back = icon("chevron"); back.style.transform = "scaleX(-1)";
  const s = m.summary;
  const used = SPORTS.filter((k) => m.days.some((d) => d.in_month && (d.done.some((a) => a.sport === k) || d.sessions.some((x) => x.sport === k))));
  clear(el,
    h("div.card__head",
      h("h2.card__title", h("span", { style: { color: "var(--sub)" } }, icon("calendar")), m.label, infoButton("calendar")),
      h("div.card__aside",
        m.is_current ? null : h("button.link-btn", { type: "button", onclick: () => go(null) }, "Today"),
        h("button.icon-btn", { type: "button", "aria-label": "Previous month", onclick: () => go(m.prev) }, back),
        h("button.icon-btn", { type: "button", "aria-label": "Next month", onclick: () => go(m.next) }, icon("chevron")))),
    h("div.sub", { style: { fontSize: "13px", margin: "-6px 0 12px" } },
      s.sessions ? `${plural(s.sessions, "session")} · ${fmtMin(s.hours * 60)}${s.run_miles ? ` · ${s.run_miles.toFixed(1)} run mi` : ""}` : "Nothing logged yet",
      s.planned ? ` · plan ${s.completed} of ${s.planned} done` : ""),
    h("div.mcal", DOW.map((d) => h("span.mcal__dow", { "aria-hidden": "true" }, d)), m.days.map((d) => dayCell(d, reload))),
    h("ul.legend", { style: { marginTop: "10px" } },
      h("li", h("span.mark", { vars: { "--c": "var(--s-context)" } }), "Done"),
      h("li", h("span.mark.is-planned", { vars: { "--c": "var(--s-context)" } }), "Planned"),
      h("li", h("span.mark.is-missed"), "Missed"),
      used.map((k) => h("li", h("span.key", { vars: { "--c": sport(k).color } }), sport(k).label))));
}

/** Rings for planned sessions still open; done and swapped show as the activity itself. */
function openSessions(d) { return d.sessions.filter((x) => x.status !== "done" && x.status !== "swapped" && x.status !== "skipped"); }

function dayCell(d, reload) {
  const open = openSessions(d);
  const marks = [
    ...d.done.map((a) => h("span.mark", { vars: { "--c": sport(a.sport).color } })),
    ...open.map((x) => h("span.mark", { class: x.status === "missed" ? "is-missed" : "is-planned", vars: { "--c": sport(x.sport).color } })),
  ];
  const items = [
    ...d.done.map((a) => h("span.mitem", h("span.mark", { vars: { "--c": sport(a.sport).color } }),
      h("span", a.miles ? `${sport(a.sport).label} ${a.miles.toFixed(1)} mi` : `${sport(a.sport).label} ${fmtMin(a.minutes)}`))),
    ...open.map((x) => h("span.mitem", h("span.mark", { class: x.status === "missed" ? "is-missed" : "is-planned", vars: { "--c": sport(x.sport).color } }),
      h("span", cleanTitle(x.title)))),
  ];
  const label = [fmtDate(d.date, { weekday: "long", month: "long", day: "numeric" }),
    d.done.length ? `${d.done.length} done` : null, open.length ? `${open.length} ${d.is_past ? "missed" : "planned"}` : null].filter(Boolean).join(", ");
  return h("button.mday", {
    type: "button", "aria-label": label,
    class: `${d.in_month ? "" : "is-out"} ${d.is_today ? "is-today" : ""}`.trim(),
    onclick: () => openDay(d, reload),
  }, h("span.mday__num", String(d.day)), h("span.mday__marks", marks), h("span.mday__items", items));
}

function openDay(d, reload) {
  const rows = d.sessions.map((x) => linkRun(sessionRow(x), x.actual));
  d.done.filter((a) => !a.planned).forEach((a) => rows.push(linkRun(
    sessionRow({ sport: a.sport, title: a.name || a.label, status: "done", actual: a, miles: a.miles, extra: d.sessions.length > 0 }), a)));
  const editable = !d.is_past;
  const sheet = openSheet({
    title: fmtDate(d.date, { weekday: "long", month: "long", day: "numeric" }),
    sub: d.focus_label ? `Burn focus: ${d.focus_label}` : null,
    body: [rows.length ? h("div.sessions", rows) : h("p.sub", { style: { margin: 0 } }, d.is_past ? "Nothing logged." : "Nothing planned."),
      d.is_past && d.sessions.length ? h("p.sub", { style: { margin: 0, fontSize: "13px" } }, "Past days can't be changed.") : null],
    // Close first, then open the editor: two sheets changing history at once confuse the back button
    actions: editable ? [{ label: "Change this day", onclick: () => { sheet.close(); setTimeout(() => openDayEditor(d, reload), 50); } }] : [],
  });
}

/** Strava runs open their detail sheet. */
function linkRun(row, a) {
  if (!a || a.source !== "strava" || a.sport !== "run" || !a.id) return row;
  row.classList.add("card--tap");
  row.setAttribute("role", "button");
  row.setAttribute("tabindex", "0");
  row.setAttribute("aria-label", `Open ${a.name || "run"}`);
  row.addEventListener("click", () => openRun(a.id, a.name));
  row.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); openRun(a.id, a.name); } });
  return row;
}
