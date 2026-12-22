/* Stride shell: routing, top bar, settings, guide. */
import { $, $$, h, api, icon, openSheet, setGuideOpener, setTheme, getTheme, seg, toast, forget, clear, dataChangedAt, fmtDate } from "./core.js";
import { GUIDE, GUIDE_ORDER } from "./guide.js";
import { initDesktop, loadSync, markNav } from "./desktop.js";

const VIEWS = {
  today:  { title: "Today",  load: () => import("./today.js") },
  train:  { title: "Train",  load: () => import("./train.js") },
  runs:   { title: "Runs",   load: () => import("./runs.js") },
  health: { title: "Health", load: () => import("./health.js") },
  fuel:   { title: "Fuel",   load: () => import("./fuel.js") },
};
// Old deep links (iPad display, bookmarks) → new sections
const ALIASES = { overview: "today", recovery: "health", performance: "runs", analytics: "train", meals: "fuel", info: "today" };
const mounted = new Map();
const mountedAt = new Map();
const STALE_MS = 5 * 60 * 1000;   // re-render a tab shown again after this long
let current = null;

function route() {
  let name = (location.hash || "#today").slice(1).split("/")[0] || "today";
  name = ALIASES[name] || name;
  if (!VIEWS[name]) name = "today";
  show(name);
  if (location.hash.slice(1) === "info") openGuide();
  // #runs/<id> opens that run (bookmarkable)
  const runId = name === "runs" && location.hash.slice(1).split("/")[1];
  if (runId && /^\d+$/.test(runId)) import("./run-detail.js").then((m) => m.openRun(runId));
}

async function show(name) {
  if (current === name) return;
  current = name;
  $$("[data-view]").forEach((v) => { v.hidden = v.dataset.view !== name; });
  $$("[data-tab]").forEach((a) => { if (a.dataset.tab === name) a.setAttribute("aria-current", "page"); else a.removeAttribute("aria-current"); });
  markNav(Object.keys(VIEWS).indexOf(name));
  $("#topTitle").textContent = VIEWS[name].title;
  document.title = name === "today" ? "Stride" : `${VIEWS[name].title} · Stride`;
  window.scrollTo({ top: 0 });
  const root = $(`#view-${name}`);
  refreshIfStale(name);
  if (!mounted.has(name)) {
    mounted.set(name, true);
    mountedAt.set(name, Date.now());
    try {
      const mod = await VIEWS[name].load();
      mounted.set(name, mod);
      await mod.mount(root);
    } catch (e) {
      console.error(e);
      mounted.delete(name);
      clear(root, h("div.card", h("div.empty", "Something went wrong loading this section. ", h("button.btn.btn--quiet.btn--small", { type: "button", onclick: () => { current = null; route(); } }, "Try again"))));
    }
  }
}

/** Re-render a mounted tab whose data changed elsewhere (a plan edit, a sync) or went stale. */
function refreshIfStale(name) {
  const mod = mounted.get(name);
  if (!mod || !mod.mount) return;
  const at = mountedAt.get(name) || 0;
  if (at >= dataChangedAt && Date.now() - at <= STALE_MS) return;
  if (Date.now() - at > STALE_MS) forget();
  mountedAt.set(name, Date.now());
  const root = $(`#view-${name}`); clear(root); mod.mount(root);
}

/** Re-render every mounted view (after a data refresh). */
export function refreshAll() {
  forget();
  for (const [name, mod] of mounted) {
    if (mod && mod.mount) { const root = $(`#view-${name}`); clear(root); mountedAt.set(name, Date.now()); mod.mount(root); }
  }
  loadSync();
}

// Coming back to the app after a while: re-check the visible tab
document.addEventListener("visibilitychange", () => {
  if (!document.hidden && current) refreshIfStale(current);
});

// ── Guide ────────────────────────────────────────────────────────────────
function openGuide(key) {
  if (key && GUIDE[key]) {
    const g = GUIDE[key];
    openSheet({
      title: g.title,
      body: [h("div.prose", g.body.map((p) => (Array.isArray(p) ? h("ul", p.map((li) => h("li", li))) : h("p", p)))),
        h("button.link-btn", { type: "button", onclick: (e) => { e.target.closest("dialog").querySelector(".icon-btn").click(); setTimeout(() => openGuide(), 50); } }, "All metrics", icon("chevron"))],
    });
    return;
  }
  openSheet({
    title: "How Stride works",
    sub: "What each number means and how it's worked out.",
    body: GUIDE_ORDER.map(([section, keys]) => h("section",
      h("h3.section-title", { style: { margin: "6px 0 4px" } }, section),
      keys.map((k) => h("div.guide-item",
        h("h3", GUIDE[k].title),
        GUIDE[k].body.map((p) => (Array.isArray(p) ? h("ul", { style: { margin: "0 0 6px", paddingLeft: "18px", color: "var(--sub)", fontSize: "14px" } }, p.map((li) => h("li", li))) : h("p", p))))))),
  });
}
setGuideOpener(openGuide);

// ── Settings ─────────────────────────────────────────────────────────────
async function refreshData(btn) {
  if (btn) btn.disabled = true;
  toast("Refreshing from Strava, Garmin and Runna…", 6000);
  try {
    const results = await Promise.allSettled([
      api("/api/cache/clear", { method: "POST" }),
      api("/api/garmin/sync?days=3", { method: "POST" }),
    ]);
    await api("/api/plan/refresh", { method: "POST" }).catch(() => {});
    refreshAll();
    const failed = results.find((r) => r.status === "rejected" || (r.value && r.value.error));
    if (failed) throw (failed.reason || failed.value);
    toast("Up to date");
  } catch (e) {
    toast("Refresh failed: " + ((e && e.error) || "try again"));
  } finally {
    if (btn) btn.disabled = false;
  }
}

function settingsRow(ic, label, value, attrs = {}) {
  const tag = attrs.href ? "a.settings-row" : "button.settings-row";
  return h(tag, Object.assign({ type: attrs.href ? null : "button" }, attrs), icon(ic), h("span.settings-row__label", label), value != null ? h("span.settings-row__value", value) : null);
}

async function openSettings() {
  const runna = h("span.settings-row__value", "…");
  const runnaRow = settingsRow("calendar", "Runna calendar", null, { href: "/google/login" });
  runnaRow.appendChild(runna);
  const info = h("dl", { style: { display: "grid", gridTemplateColumns: "auto 1fr", gap: "4px 14px", margin: 0, fontSize: "13px" } });
  const backup = h("p.sub", { style: { margin: 0, fontSize: "13px" }, hidden: true });
  api("/api/backups").then((b) => {
    backup.textContent = b.last ? `Backed up ${fmtDate(b.last)}. Stride keeps the last ${b.keep} days on the Mac Pro.` : "No backup yet. Stride makes one each day.";
    backup.hidden = false;
  }).catch(() => {});
  const sheet = openSheet({
    title: "Settings",
    body: [
      h("div.field", "Appearance",
        seg([["system", "System"], ["light", "Light"], ["dark", "Dark"]], getTheme(), setTheme, "Appearance")),
      h("div.settings-list",
        settingsRow("refresh", "Refresh all data", null, { onclick: (e) => { sheet.close(); refreshData(e.currentTarget); } }),
        runnaRow,
        settingsRow("ipad", "iPad display", null, { href: "/display" }),
        settingsRow("layers", "Classic dashboard", null, { href: "/classic" }),
        settingsRow("wave", "Siri & Shortcuts", null, { onclick: () => openGuide("siri") })),
      h("div.settings-list", settingsRow("info", "About Stride", null, { onclick: () => { info.hidden = !info.hidden; } })),
      info,
      backup,
      h("div.settings-list", settingsRow("logout", "Sign out of Strava", null, { href: "/logout", class: "settings-row--danger" })),
    ],
  });
  info.hidden = true;
  api("/api/version").then((v) => {
    clear(info, ...[["Version", v.version], ["Build", v.build], ["Python", v.python], ["Flask", v.flask], ["Uses", v.stack], ["Made by", `${v.built_by} · ${v.year}`]]
      .flatMap(([k, val]) => [h("dt.sub", k), h("dd", { style: { margin: 0 } }, val)]));
  }).catch(() => {});
  api("/api/fuel/plan", { ttl: 300000 }).then((f) => {
    const st = f.runna_status;
    if (f.google_connected && st === "ok") {
      runnaRow.href = "/google/disconnect";
      runnaRow.title = "Disconnect the Runna calendar";
      runna.textContent = "Connected · Disconnect";
      runnaRow.addEventListener("click", (e) => {
        if (!confirm("Disconnect the Runna calendar? Planned runs will stop showing until you connect again.")) e.preventDefault();
      });
    } else {
      runna.textContent = st === "auth_expired" ? "Reconnect" : st === "no_calendar" ? "Calendar not found" : "Connect";
    }
  }).catch(() => { runna.textContent = ""; });
}

// ── Boot ─────────────────────────────────────────────────────────────────
function boot() {
  $$("[data-icon]").forEach((el) => el.appendChild(icon(el.dataset.icon)));
  $("#btnSettings").appendChild(icon("gear"));
  $("#btnGuide").appendChild(icon("help"));
  $("#btnSettings").addEventListener("click", openSettings);
  $("#btnGuide").addEventListener("click", () => openGuide());
  initDesktop({ openSettings, openGuide, refreshAll });
  $("#topDate").textContent = new Date().toLocaleDateString(undefined, { weekday: "long", month: "long", day: "numeric" });
  const bar = $(".topbar");
  window.addEventListener("scroll", () => bar.classList.toggle("is-scrolled", window.scrollY > 8), { passive: true });
  window.addEventListener("hashchange", route);
  route();

  // A new day while the app is open (e.g. home-screen app left running): start fresh
  const day = new Date().toDateString();
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible" && new Date().toDateString() !== day) location.reload();
  });
}
boot();
