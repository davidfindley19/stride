/* Plan pieces shared by Today and Train: session rows, dropped-session banner,
   and the editors (one day, Burn focus, whole template). Bodies match
   garmin/routes.py: /api/plan/day {date, sessions|null}, /api/plan/focus
   {date, focus|null}, /api/plan/dropped {action:add,date,session | action:skip,week,title},
   /api/plan {week:{Mon:[...]}, goal, focus_types}. */
import { h, api, icon, openSheet, clear, fmtMin, fmtDate, cleanTitle, SPORT, SPORTS, toast } from "./core.js";

const STATUS = {
  done:     { icon: "checkCircle", label: "Done" },
  swapped:  { icon: "swap", label: "Swapped" },
  missed:   { icon: "xCircle", label: "Missed" },
  skipped:  { icon: "minus", label: "Skipped" },
  today:    { icon: "circle", label: "To do" },
  upcoming: { icon: "circle", label: "Planned" },
};

/** Card-style row for Today. */
export function sessionRow(s) {
  const sport = SPORT[s.status === "swapped" && s.actual ? s.actual.sport : s.sport] || SPORT.other;
  const st = STATUS[s.status] || STATUS.upcoming;
  let meta;
  if (s.status === "swapped" && s.actual) meta = `Did ${SPORT[s.actual.sport] ? SPORT[s.actual.sport].label : "something else"} · ${fmtMin(s.actual.minutes)}`;
  else if (s.actual) meta = `${fmtMin(s.actual.minutes)}${s.actual.time ? " at " + fmtTime(s.actual.time) : ""}${s.miles ? ` · ${(+s.miles).toFixed(2)} mi` : ""}`;
  else meta = `${fmtMin(s.minutes)}${s.optional ? " · optional" : ""}${s.focus_label ? " · " + s.focus_label : ""}`;
  const pc = s.peloton && s.peloton.main;
  return h("div.session", { data: { status: s.status }, vars: { "--c": sport.color } },
    h("div.session__icon", icon(sport.icon)),
    h("div", { style: { minWidth: 0 } },
      h("div.session__title", cleanTitle(s.title), s.key ? h("span.tag", "Key") : null, s.source === "runna" ? h("span.tag", "Runna") : null, s.extra ? h("span.tag", "Extra") : null),
      h("div.session__meta", meta)),
    h("span.session__status", icon(st.icon), st.label),
    pc ? h("div.session__extra", "Try: ", pc.url ? h("a", { href: pc.url, target: "_blank", rel: "noopener" }, pc.title) : pc.title, ` · ${pc.instructor} · ${pc.duration_min} min`) : null,
    s.flag ? h("div.session__flag", s.flag) : null);
}

export function fmtTime(t) {
  const m = /^(\d\d):(\d\d)/.exec(t || "");
  if (!m) return t || "";
  const d = new Date(); d.setHours(+m[1], +m[2]);
  return d.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
}

/** Banner for key sessions a day edit pushed off the plan. onChange re-renders the caller. */
export function droppedBanner(list, onChange) {
  const act = (body, btn) => {
    btn.disabled = true;
    api("/api/plan/dropped", { method: "POST", body })
      .then(() => { toast(body.action === "add" ? "Added to your plan" : "Skipped for this week"); onChange(); })
      .catch((e) => { btn.disabled = false; toast((e && e.error) || "Couldn't update the plan"); });
  };
  return h("div", { style: { display: "grid", gap: "8px" } }, list.map((item) => {
    const s = item.session;
    return h("div.banner",
      h("p", `${cleanTitle(s.title)} (${fmtMin(s.minutes || 0)}) is off the plan this week.`),
      h("div.banner__actions",
        item.slots.map((slot, i) => {
          const b = h("button.btn.btn--small", { type: "button", class: i ? "btn--quiet" : "" },
            `Add ${fmtDate(slot.date, { weekday: "short" })}${slot.note ? " · " + slot.note : ""}`);
          b.addEventListener("click", () => act({ action: "add", date: slot.date, session: s }, b));
          return b;
        }),
        (() => { const b = h("button.btn.btn--small.btn--quiet", { type: "button" }, "Skip this week"); b.addEventListener("click", () => act({ action: "skip", week: item.week, title: s.title }, b)); return b; })()));
  }));
}

// ── Editors ──────────────────────────────────────────────────────────────
export function editorRow(s) {
  const sel = h("select.input", { "aria-label": "Sport" }, SPORTS.map((k) => h("option", { value: k, selected: k === s.sport }, SPORT[k].label)));
  const title = h("input.input", { type: "text", value: s.title || "", placeholder: "Session", "aria-label": "Session title" });
  const mins = h("input.input", { type: "number", min: "5", max: "300", step: "5", value: String(s.minutes || 30), "aria-label": "Minutes" });
  const row = h("div.ed-row", sel, title, mins,
    h("button.icon-btn", { type: "button", "aria-label": "Remove session", onclick: () => row.remove() }, icon("x")),
    h("div.flags", [["key", "Key session"], ["optional", "Optional"]].map(([f, label]) =>
      h("label", h("input", { type: "checkbox", checked: !!s[f], data: { flag: f } }), label))));
  return row;
}
function readRows(container) {
  let bad = false;
  const out = Array.from(container.querySelectorAll(".ed-row")).map((r) => {
    const inputs = r.querySelectorAll("input.input");
    const s = { sport: r.querySelector("select").value, title: inputs[0].value.trim(), minutes: parseInt(inputs[1].value, 10) || 30 };
    r.querySelectorAll("input[type=checkbox]").forEach((cb) => { if (cb.checked) s[cb.dataset.flag] = true; });
    if (!s.title) bad = true;
    return s;
  });
  return bad ? null : out;
}

export function openDayEditor(d, onSaved) {
  const rows = h("div", { style: { display: "flex", flexDirection: "column", gap: "10px" } },
    d.sessions.filter((s) => s.source !== "runna").map((s) => editorRow(s)));
  const err = h("p.err", { role: "alert" });
  const adds = h("div.ed-adds", [["burn", "Burn Boot Camp", 45], ["ride", "Zwift ride", 50], ["run", "Easy run", 30], ["strength", "Peloton strength", 25], ["other", "", 30]]
    .map(([sport, title, minutes]) => h("button.link-btn", { type: "button", onclick: () => rows.appendChild(editorRow({ sport, title, minutes })) }, icon("plus"), title || "Other")));
  const save = (sessions) => api("/api/plan/day", { method: "POST", body: { date: d.date, sessions } })
    .then(() => { sheet.close(); toast(sessions === null ? "Back to the plan" : "Day updated"); onSaved(); })
    .catch((e) => { err.textContent = (e && e.error) || "Couldn't save the change."; });
  const actions = [];
  if (d.changed) actions.push({ label: "Reset to plan", kind: "quiet", onclick: () => save(null) });
  actions.push({ label: "Save", onclick: () => { const s = readRows(rows); if (!s) { err.textContent = "Every session needs a title."; return; } save(s); } });
  const sheet = openSheet({
    title: fmtDate(d.date, { weekday: "long", month: "short", day: "numeric" }),
    sub: "Changes apply to this date only.",
    body: [rows, adds,
      d.auto ? h("p.sub", { style: { margin: 0, fontSize: "13px" } }, "This day was arranged around your Burn focus. Saving makes it yours, and auto-arrange won't change it again.") : null,
      d.sessions.some((s) => s.source === "runna") ? h("p.sub", { style: { margin: 0, fontSize: "13px" } }, "Runna runs come from your calendar, so change those in Runna.") : null,
      err],
    actions,
  });
}

export function openFocusPicker(d, focusTypes, onSaved) {
  const err = h("p.err", { role: "alert" });
  const save = (key) => api("/api/plan/focus", { method: "POST", body: { date: d.date, focus: key } })
    .then(() => { sheet.close(); toast("Burn focus set; week rearranged"); onSaved(); })
    .catch((e) => { err.textContent = (e && e.error) || "Couldn't save the focus."; });
  const sheet = openSheet({
    title: `Burn focus · ${fmtDate(d.date, { weekday: "long" })}`,
    sub: "Stride rearranges the next 7 days around it. Runna runs stay put.",
    body: [h("div", { style: { display: "flex", flexWrap: "wrap", gap: "8px" } }, focusTypes.map((t) =>
      h("button.btn", { type: "button", class: t.key === d.focus ? "" : "btn--quiet", "aria-pressed": String(t.key === d.focus), onclick: () => save(t.key) }, t.label))), err],
    actions: d.focus ? [{ label: "Not posted yet", kind: "quiet", onclick: () => save(null) }] : [],
  });
}

const DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
const DAY_NAME = { Mon: "Monday", Tue: "Tuesday", Wed: "Wednesday", Thu: "Thursday", Fri: "Friday", Sat: "Saturday", Sun: "Sunday" };

export async function openPlanEditor(onSaved) {
  const err = h("p.err", { role: "alert" });
  const goal = h("input.input", { type: "text", placeholder: "What's this block for?", "aria-label": "Goal" });
  const days = h("div", { style: { display: "grid", gap: "10px" } }, "Loading…");
  const focusBox = h("div.ed-day");
  const sheet = openSheet({
    title: "Edit weekly template", wide: true,
    sub: "Your repeating week. One-off changes are made by tapping a day on the plan.",
    body: [h("label.field", "Goal", goal), days, focusBox, err],
    actions: [{ label: "Cancel", kind: "quiet", onclick: () => sheet.close() }, { label: "Save template", onclick: save }],
  });
  let p;
  try { p = await api("/api/plan", { fresh: true }); } catch (e) { clear(days, "Couldn't load the plan."); return; }
  goal.value = p.goal || "";
  clear(days, DAYS.map((dow) => {
    const rows = h("div", { style: { display: "flex", flexDirection: "column", gap: "10px" } }, (p.week[dow] || []).map((s) => editorRow(s)));
    return h("div.ed-day", { data: { dow } }, h("div.ed-day__name", DAY_NAME[dow]), rows,
      h("button.link-btn", { type: "button", onclick: () => rows.appendChild(editorRow({ sport: "burn", title: "", minutes: 30 })) }, icon("plus"), "Add session"));
  }));
  clear(focusBox, h("div.ed-day__name", "Burn focus names"), h("p.sub", { style: { margin: 0, fontSize: "13px" } }, "Rename these to match what Burn posts."),
    (p.focus_types || []).map((t) => h("input.input", { type: "text", value: t.label, maxlength: "30", data: { key: t.key, kind: t.kind }, "aria-label": `Name for ${t.label}` })));

  function save() {
    if (!p) { err.textContent = "The plan hasn't loaded yet."; return; }
    const week = {};
    for (const box of days.querySelectorAll(".ed-day")) {
      const s = readRows(box);
      if (!s) { err.textContent = "Every session needs a title."; return; }
      week[box.dataset.dow] = s;
    }
    const types = Array.from(focusBox.querySelectorAll("input")).map((i) => ({ key: i.dataset.key, kind: i.dataset.kind, label: i.value.trim() }));
    if (types.some((t) => !t.label)) { err.textContent = "Every Burn focus needs a name."; return; }
    const body = { week, goal: goal.value.trim() };
    if (types.length) body.focus_types = types;
    api("/api/plan", { method: "POST", body })
      .then(() => { sheet.close(); toast("Template saved"); onSaved(); })
      .catch((e) => { err.textContent = (e && e.error) || "Couldn't save the plan."; });
  }
}
