/* Desktop only (900px and up): sidebar, column placement, and motion.
   Phones never run any of this; every entry point checks isDesktop(). */
import { $, api, toast } from "./core.js";

const WIDE = window.matchMedia("(min-width: 900px)");
const THREE = window.matchMedia("(min-width: 1400px)");
const FOUR = window.matchMedia("(min-width: 2100px)");
const CALM = window.matchMedia("(prefers-reduced-motion: reduce)");
export const isDesktop = () => WIDE.matches;
export const calm = () => CALM.matches;
export const canAnimate = () => WIDE.matches && !CALM.matches;

/** "phone" (one list), or "two", "three" or "four" columns. */
export const layoutMode = () => (!WIDE.matches ? "phone" : FOUR.matches ? "four" : THREE.matches ? "three" : "two");
const onLayout = new Map();
/** One listener per tab; a re-mount replaces that tab's previous one. */
export function watchLayout(tab, fn) { onLayout.set(tab, fn); }
let lastMode = layoutMode();
for (const mq of [WIDE, THREE, FOUR]) mq.addEventListener("change", () => {
  const mode = layoutMode();
  if (mode === lastMode) return;
  lastMode = mode;
  onLayout.forEach((fn) => fn(mode));
  loadSync();
});

// ── Numbers count up the first time a card fills in ──────────────────────
const COUNTED = ".ring__value, .big, .stat__value, .vital__value";
export function countUp(root) {
  if (!canAnimate() || root.dataset.counted) return;
  root.dataset.counted = "1";
  for (const el of root.querySelectorAll(COUNTED)) {
    const node = el.firstChild;
    if (!node || node.nodeType !== Node.TEXT_NODE) continue;
    const m = /^([\d,]+(?:\.\d+)?)(%?)$/.exec(node.data.trim());
    if (!m) continue;   // "3h 04m", "1–3" and "—" stay as they are
    const final = node.data, to = parseFloat(m[1].replace(/,/g, ""));
    const dp = (m[1].split(".")[1] || "").length;
    let t0 = null;
    const step = (t) => {
      if (t0 == null) t0 = t;
      const p = Math.min(1, (t - t0) / 900);
      if (p === 1) { node.data = final; return; }
      const v = to * (1 - Math.pow(1 - p, 4));
      node.data = v.toLocaleString("en-US", { minimumFractionDigits: dp, maximumFractionDigits: dp, useGrouping: m[1].includes(",") }) + m[2];
      requestAnimationFrame(step);
    };
    requestAnimationFrame(step);
  }
}

/** The page's ambient light follows today's readiness call. */
export function setMood(call) { document.documentElement.dataset.mood = call || "none"; }

// ── Sidebar ──────────────────────────────────────────────────────────────
export function markNav(index) {
  const nav = $(".side__nav");
  if (nav) nav.style.setProperty("--at", index);
}

export function syncText(r) {
  const sync = (r && r.sync) || {};
  const at = sync.last_sync || (r && r.today && r.today.updated_at);
  if (sync.error) return /not set/i.test(sync.error) ? "Garmin isn't connected" : "Garmin sync failed";
  if (!at) return "Not synced yet";
  const d = new Date(at), same = d.toDateString() === new Date().toDateString();
  return "Synced " + (same ? d.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" }) : d.toLocaleDateString([], { month: "short", day: "numeric" }));
}

export function loadSync() {
  const label = $("#sideSync");
  if (!label || !isDesktop()) return;
  api("/api/recovery/today").then((r) => { label.textContent = syncText(r); setMood(r.readiness && r.readiness.call); }).catch(() => { label.textContent = "Garmin unavailable"; });
}

export function initDesktop({ openSettings, openGuide, refreshAll }) {
  $("#sideSettings").addEventListener("click", openSettings);
  $("#sideAsk").addEventListener("click", () => import("./ask.js").then((m) => m.openAsk()).catch(() => toast("Couldn't open Ask Stride")));
  $("#sideGuide").addEventListener("click", () => openGuide());
  const btn = $("#sideSyncBtn");
  btn.addEventListener("click", async () => {
    btn.disabled = true; btn.classList.add("is-spinning");
    try {
      const res = await api("/api/garmin/sync?days=3", { method: "POST" });
      if (res && res.error) throw res;   // the endpoint reports sync errors with a 200
      toast("Garmin synced");
      refreshAll();
    } catch (e) { toast("Sync failed"); }
    finally { btn.disabled = false; btn.classList.remove("is-spinning"); loadSync(); }
  });
  loadSync();

  // A soft light under the pointer, in the card's own colour
  if (window.matchMedia("(hover: hover)").matches) {
    document.addEventListener("pointermove", (e) => {
      if (!canAnimate()) return;
      const el = e.target.closest && e.target.closest(".card, .hero");
      if (!el) return;
      const box = (el.closest(".hero") || el), r = box.getBoundingClientRect();
      box.style.setProperty("--mx", `${e.clientX - r.left}px`);
      box.style.setProperty("--my", `${e.clientY - r.top}px`);
    }, { passive: true });
  }
}
