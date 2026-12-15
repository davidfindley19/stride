/* Easy-pace check: easy and long runs against the "no faster than" pace Runna
   set when they were planned. Adds a section to the Easy pace card.
   Data: /api/runs/easy-check (runna_targets.py). */
import { h, api, fmtPace, relDay, cleanTitle } from "./core.js";
import { openRun } from "./run-detail.js";

const CALENDAR_NOTE = {
  not_connected: "Connect your Runna calendar in Settings to check easy runs against Runna's limit.",
  auth_expired: "Reconnect your Runna calendar in Settings so new limits keep being saved.",
  no_calendar: "No Runna calendar found in Google Calendar.",
};

function runRow(r) {
  const fast = r.status === "too_fast";
  return h("button.row", { type: "button", style: { gridTemplateColumns: "minmax(0, 1fr) auto" }, onclick: () => openRun(r.strava_id, r.name),
    title: fast ? `Ran ${r.faster_by_s} s/mi faster than Runna's easy limit` : "At or slower than Runna's easy limit" },
    h("div", { style: { minWidth: 0 } },
      h("div.row__title", cleanTitle(r.title)),
      h("div.row__meta", [relDay(r.date), `${r.miles.toFixed(1)} mi`, `limit ${fmtPace(r.limit_s)}`, r.indoor ? "treadmill" : null].filter(Boolean).join(" · "))),
    h("div.row__right",
      h("div.row__big", fmtPace(r.pace_s), h("small.sub", { style: { fontSize: "12px" } }, "/mi")),
      h("div.row__small", { style: { color: fast ? "var(--warn)" : "var(--good)", fontWeight: 600 } },
        fast ? `${r.faster_by_s} s/mi too fast` : "Within limit")));
}

export async function renderEasyCheck(el) {
  let d;
  try { d = await api("/api/runs/easy-check", { ttl: 300000 }); } catch (e) { return; }   // the trend above still stands
  if (!el.isConnected) return;
  const checked = (d.runs || []).filter((r) => r.status !== "skipped");
  const [s4, s8] = d.summary || [];
  const pill = s4 && s4.runs ? h("span.pill", { class: s4.pct >= 80 ? "pill--good" : s4.pct < 50 ? "pill--warn" : "" },
    `${s4.within} of ${s4.runs} within it · 4 weeks`) : null;
  const calNote = CALENDAR_NOTE[d.runna_status];
  el.appendChild(h("div", { style: { marginTop: "14px", paddingTop: "12px", borderTop: "1px solid var(--hair)" } },
    h("div", { style: { display: "flex", alignItems: "center", gap: "8px", flexWrap: "wrap" } },
      h("div.sub", { style: { fontSize: "13px", fontWeight: 600, marginRight: "auto" } },
        "Runna's easy limit", d.limit_s ? ` · ${fmtPace(d.limit_s)}/mi` : ""),
      pill),
    checked.length ? h("div.list", { style: { marginTop: "4px" } }, checked.slice(0, 5).map(runRow)) : null,
    h("p.chart-note", { style: { marginTop: checked.length ? "6px" : "4px" } },
      !d.tracking_since ? "Tracking starts with your next Runna run."
        : !checked.length ? "No easy Runna runs to check yet."
        : s8 && s8.runs > (s4 ? s4.runs : 0) ? `${s8.within} of ${s8.runs} easy runs within the limit over 8 weeks.`
        : `More than ${d.grace_s} s/mi faster than the limit counts as too fast.`),
    calNote ? h("p.chart-note", { style: { marginTop: "4px" } }, calNote) : null));
}
