/* Stride core: DOM helpers, API, formatting, icons, rings, sheets, charts. */

// ── DOM ──────────────────────────────────────────────────────────────────
export const $ = (sel, root = document) => root.querySelector(sel);
export const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

/** h("div.card", {onclick, style:{}, data:{}, attrs}, ...children). Text is always escaped. */
export function h(spec, props, ...children) {
  if (props instanceof Node || typeof props === "string" || typeof props === "number" || Array.isArray(props) || props == null) {
    if (props != null) children.unshift(props);
    props = {};
  }
  const [tag, ...classes] = spec.split(".");
  const el = document.createElement(tag || "div");
  if (classes.length) el.className = classes.join(" ");
  for (const [k, v] of Object.entries(props)) {
    if (v == null || v === false) continue;
    if (k === "class") el.className += (el.className ? " " : "") + v;
    else if (k === "style" && typeof v === "object") Object.assign(el.style, v);
    else if (k === "vars") for (const [n, val] of Object.entries(v)) el.style.setProperty(n, val);
    else if (k === "data") Object.assign(el.dataset, v);
    else if (k.startsWith("on") && typeof v === "function") el.addEventListener(k.slice(2), v);
    else if (k === "html") el.innerHTML = v; // only for trusted, static markup (icons)
    else if (k in el && typeof v !== "string") el[k] = v;
    else el.setAttribute(k, v === true ? "" : v);
  }
  append(el, children);
  return el;
}
function append(el, kids) {
  for (const c of kids.flat(Infinity)) {
    if (c == null || c === false) continue;
    el.appendChild(c instanceof Node ? c : document.createTextNode(String(c)));
  }
}
export function clear(el, ...kids) { el.textContent = ""; append(el, kids); return el; }

// ── API ──────────────────────────────────────────────────────────────────
const memo = new Map();
/** When data last changed through the app (any write); views older than this re-render. */
export let dataChangedAt = 0;
/** GET (memoised for `ttl` ms so several cards can share one request) or other methods. */
export async function api(url, opts = {}) {
  const method = (opts.method || "GET").toUpperCase();
  const ttl = opts.ttl ?? 60000;
  if (method === "GET" && !opts.fresh) {
    const hit = memo.get(url);
    if (hit && Date.now() - hit.t < ttl) return hit.p;
  }
  const init = { method, credentials: "same-origin", headers: {} };
  if (opts.body !== undefined) {
    init.headers["Content-Type"] = "application/json";
    init.body = JSON.stringify(opts.body);
  }
  const p = fetch(url, init).then(async (r) => {
    let j = null;
    try { j = await r.json(); } catch (e) { /* not JSON */ }
    if (r.status === 401) { location.href = "/"; throw { error: "Signed out" }; }
    if (!r.ok) throw (j && j.error ? j : { error: `${r.status} ${r.statusText}` });
    return j;
  });
  if (method === "GET") {
    memo.set(url, { t: Date.now(), p });
    p.catch(() => memo.delete(url));
  } else {
    memo.clear(); // a write can change anything
    dataChangedAt = Date.now();
    p.then(() => { memo.clear(); dataChangedAt = Date.now(); }, () => {});
  }
  return p;
}
export function forget(prefix) { for (const k of memo.keys()) if (!prefix || k.startsWith(prefix)) memo.delete(k); }

// ── Formatting ───────────────────────────────────────────────────────────
export const todayISO = () => isoDate(new Date());
export function isoDate(d) {
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}
export function parseISO(iso) { return new Date(iso.slice(0, 10) + "T12:00:00"); }
export function fmtDate(iso, opts = { month: "short", day: "numeric" }) {
  return parseISO(iso).toLocaleDateString(undefined, opts);
}
export function relDay(iso) {
  const d = parseISO(iso), t = parseISO(todayISO());
  const diff = Math.round((t - d) / 86400000);
  if (diff === 0) return "Today";
  if (diff === 1) return "Yesterday";
  if (diff > 1 && diff < 7) return d.toLocaleDateString(undefined, { weekday: "long" });
  return d.toLocaleDateString(undefined, { month: "short", day: "numeric", year: d.getFullYear() !== t.getFullYear() ? "numeric" : undefined });
}
export function fmtPace(s) {
  if (!s || !isFinite(s)) return "—";
  s = Math.round(s);
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
}
export function fmtDur(sec) {
  sec = Math.round(sec || 0);
  const hh = Math.floor(sec / 3600), mm = Math.floor((sec % 3600) / 60), ss = sec % 60;
  if (hh) return `${hh}h ${String(mm).padStart(2, "0")}m`;
  if (mm >= 10) return `${mm} min`;
  return `${mm}:${String(ss).padStart(2, "0")}`;
}
export function fmtMin(m) {
  m = Math.round(m || 0);
  return m >= 60 ? `${Math.floor(m / 60)}h ${String(m % 60).padStart(2, "0")}m` : `${m} min`;
}
export function fmtHM(sec) {
  const m = Math.round((sec || 0) / 60);
  return `${Math.floor(m / 60)}h ${String(m % 60).padStart(2, "0")}m`;
}
export function fmtMi(mi, d = 1) { return mi == null ? "—" : (+mi).toFixed(d); }
export function plural(n, one, many) { return `${n} ${n === 1 ? one : (many || one + "s")}`; }

/** Runna/Garmin titles: drop leading emoji and a repeated "• 3.5mi" suffix. */
export function cleanTitle(t) {
  if (!t) return "";
  let s = String(t).replace(/^[\p{Extended_Pictographic}️‍\s]+/u, "").trim();
  const m = s.match(/^(.*?)\s*[•·]\s*([\d.]+\s*mi)$/i);
  if (m && m[1].toLowerCase().includes(m[2].toLowerCase().replace(/\s+/g, ""))) s = m[1];
  return s;
}
/** Strava's default names ("Afternoon Run") say nothing; show the run type instead. */
export function runTitle(r, typeLabels) {
  const generic = /^(morning|lunch|afternoon|evening|night)\s+run$/i.test(r.name || "");
  if (!generic) return r.name;
  const t = (typeLabels && typeLabels[r.type]) || "Run";
  return r.indoor ? `${t === "Easy" ? "Easy" : t} · treadmill` : (t === "Easy" ? "Easy run" : t);
}

export const SPORT = {
  run:      { label: "Run",      color: "var(--s-run)",      icon: "run" },
  burn:     { label: "Burn",     color: "var(--s-burn)",     icon: "flame" },
  ride:     { label: "Ride",     color: "var(--s-ride)",     icon: "bike" },
  strength: { label: "Strength", color: "var(--s-strength)", icon: "dumbbell" },
  other:    { label: "Other",    color: "var(--s-other)",    icon: "spark" },
};
export const SPORTS = ["run", "burn", "ride", "strength", "other"];
export const RUN_TYPE = {
  easy:    { label: "Easy",     color: "var(--t-easy)" },
  workout: { label: "Workout",  color: "var(--t-workout)" },
  long:    { label: "Long run", color: "var(--t-long)" },
  race:    { label: "Race",     color: "var(--t-race)" },
};
export const ZONES = ["z1", "z2", "z3", "z4", "z5"];

// ── Icons (inline SVG, stroke = currentColor) ────────────────────────────
const P = {
  home: '<path d="M3 10.5 12 3l9 7.5V20a1 1 0 0 1-1 1h-5v-6H9v6H4a1 1 0 0 1-1-1z"/>',
  calendar: '<rect x="3" y="4.5" width="18" height="16.5" rx="3"/><path d="M3 9.5h18M8 2.5v4M16 2.5v4"/>',
  run: '<circle cx="14.5" cy="4.5" r="2"/><path d="m6 21 3.5-5.5L13 17v4M8.5 11l2.5-3.5 3.5 1.5 2.5 3.5 3 .5M11 7.5 9.5 13l3.5 4"/>',
  heart: '<path d="M12 20.5s-8-4.9-8-11A4.5 4.5 0 0 1 12 6.6a4.5 4.5 0 0 1 8 2.9c0 6.1-8 11-8 11z"/>',
  fuel: '<path d="M12 3c3 3.5 6 6.6 6 10.5a6 6 0 0 1-12 0C6 9.6 9 6.5 12 3z"/><path d="M12 17a2.5 2.5 0 0 1-2.5-2.5"/>',
  flame: '<path d="M12 21a7 7 0 0 0 7-7c0-3.8-2.5-6.4-4.5-9-.5 2.5-2 4-3.5 4.5C11 7 10 5 8.5 3.5 7 7 5 9.5 5 14a7 7 0 0 0 7 7z"/>',
  bike: '<circle cx="5.5" cy="16.5" r="3.5"/><circle cx="18.5" cy="16.5" r="3.5"/><path d="M5.5 16.5 9 9h6l3.5 7.5M9 9 12 16.5h-1M14 5.5h2.5L18 9"/>',
  dumbbell: '<path d="M6.5 6.5v11M17.5 6.5v11M3.5 9v6M20.5 9v6M6.5 12h11"/>',
  spark: '<path d="M12 3v4M12 17v4M3 12h4M17 12h4M5.6 5.6l2.8 2.8M15.6 15.6l2.8 2.8M5.6 18.4l2.8-2.8M15.6 8.4l2.8-2.8"/>',
  moon: '<path d="M20 14.5A8 8 0 1 1 9.5 4a6.5 6.5 0 0 0 10.5 10.5z"/>',
  bolt: '<path d="M13 2.5 4.5 13.5H12l-1 8 8.5-11H12z"/>',
  gauge: '<path d="M4.5 18a8.5 8.5 0 1 1 15 0"/><path d="m12 13.5 4-4.5"/>',
  battery: '<rect x="3" y="7" width="16" height="10" rx="2.5"/><path d="M21.5 10.5v3M6.5 10v4M9.5 10v4"/>',
  lungs: '<path d="M12 4v8M12 12c-1.5 0-2.5-1-3.5-2.5S5 6.5 4 9.5 3 17 4.5 19 9 19 9.5 16V12M12 12c1.5 0 2.5-1 3.5-2.5S19 6.5 20 9.5s1 7.5-.5 9.5-4.5 0-5-3V12"/>',
  drop: '<path d="M12 3c3 3.8 6 7 6 11a6 6 0 0 1-12 0c0-4 3-7.2 6-11z"/>',
  wave: '<path d="M2 12h3l2.5-6 4 12 3-9 2 3H22"/>',
  info: '<circle cx="12" cy="12" r="9"/><path d="M12 11v5.5M12 7.6v.1"/>',
  help: '<circle cx="12" cy="12" r="9"/><path d="M9.5 9.5a2.5 2.5 0 1 1 3.5 2.3c-.7.3-1 .9-1 1.6v.6M12 17v.1"/>',
  gear: '<circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.7 1.7 0 0 0 .3 1.8l.1.1a2 2 0 1 1-2.8 2.8l-.1-.1a1.7 1.7 0 0 0-1.8-.3 1.7 1.7 0 0 0-1 1.5V21a2 2 0 1 1-4 0v-.1a1.7 1.7 0 0 0-1.1-1.5 1.7 1.7 0 0 0-1.8.3l-.1.1a2 2 0 1 1-2.8-2.8l.1-.1a1.7 1.7 0 0 0 .3-1.8 1.7 1.7 0 0 0-1.5-1H3a2 2 0 1 1 0-4h.1a1.7 1.7 0 0 0 1.5-1.1 1.7 1.7 0 0 0-.3-1.8l-.1-.1a2 2 0 1 1 2.8-2.8l.1.1a1.7 1.7 0 0 0 1.8.3H9a1.7 1.7 0 0 0 1-1.5V3a2 2 0 1 1 4 0v.1a1.7 1.7 0 0 0 1 1.5 1.7 1.7 0 0 0 1.8-.3l.1-.1a2 2 0 1 1 2.8 2.8l-.1.1a1.7 1.7 0 0 0-.3 1.8V9a1.7 1.7 0 0 0 1.5 1H21a2 2 0 1 1 0 4h-.1a1.7 1.7 0 0 0-1.5 1z"/>',
  refresh: '<path d="M20 11a8 8 0 0 0-14.6-4.5M4 4v3.5h3.5M4 13a8 8 0 0 0 14.6 4.5M20 20v-3.5h-3.5"/>',
  edit: '<path d="M4 20h4L19 9a2.8 2.8 0 0 0-4-4L4 16z"/><path d="m13.5 6.5 4 4"/>',
  check: '<path d="m5 12.5 4.5 4.5L19 7.5"/>',
  checkCircle: '<circle cx="12" cy="12" r="9"/><path d="m8 12.5 3 3 5-6"/>',
  circle: '<circle cx="12" cy="12" r="8.5"/>',
  x: '<path d="M6 6l12 12M18 6 6 18"/>',
  xCircle: '<circle cx="12" cy="12" r="9"/><path d="m9 9 6 6M15 9l-6 6"/>',
  swap: '<path d="M4 8h13l-3.5-3.5M20 16H7l3.5 3.5"/>',
  minus: '<path d="M6 12h12"/>',
  plus: '<path d="M12 5v14M5 12h14"/>',
  chevron: '<path d="m9 5 7 7-7 7"/>',
  chevronDown: '<path d="m5 9 7 7 7-7"/>',
  external: '<path d="M14 4h6v6M20 4l-9 9M18 14v5a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V7a1 1 0 0 1 1-1h5"/>',
  sun: '<circle cx="12" cy="12" r="4"/><path d="M12 2.5v2M12 19.5v2M2.5 12h2M19.5 12h2M5.3 5.3l1.4 1.4M17.3 17.3l1.4 1.4M5.3 18.7l1.4-1.4M17.3 6.7l1.4-1.4"/>',
  ipad: '<rect x="4.5" y="2.5" width="15" height="19" rx="2.5"/><path d="M11 18.5h2"/>',
  link: '<path d="M10 14a4 4 0 0 0 5.7 0l3-3a4 4 0 0 0-5.7-5.7L11.5 7M14 10a4 4 0 0 0-5.7 0l-3 3a4 4 0 0 0 5.7 5.7l1.5-1.5"/>',
  logout: '<path d="M15 4h4a1 1 0 0 1 1 1v14a1 1 0 0 1-1 1h-4M10 16l4-4-4-4M14 12H3"/>',
  layers: '<path d="m12 3 9 5-9 5-9-5z"/><path d="m3 13 9 5 9-5"/>',
  trophy: '<path d="M7 4h10v5a5 5 0 0 1-10 0zM7 6H4a3 3 0 0 0 3 4M17 6h3a3 3 0 0 1-3 4M12 14v3M8.5 21h7M9.5 17h5l.5 4h-6z"/>',
  shoe: '<path d="M3 16.5V9l4 1 3-3.5 3.5 4.5c2.5 1 7.5 1.5 7.5 5v.5a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1zM3 13.5h18"/>',
  flag: '<path d="M5 21V4M5 4h11l-2 4 2 4H5"/>',
  scale: '<rect x="3.5" y="3.5" width="17" height="17" rx="4"/><path d="M8.5 9.5a5 5 0 0 1 7 0L12 12.5"/>',
  sparkles: '<path d="M12 3.5 13.8 9 19.5 10.5 13.8 12 12 17.5 10.2 12 4.5 10.5 10.2 9zM19 16l.8 2.2L22 19l-2.2.8L19 22l-.8-2.2L16 19l2.2-.8z"/>',
  timer: '<circle cx="12" cy="13.5" r="7.5"/><path d="M12 9.5v4l2.5 2M9.5 2.5h5"/>',
  map: '<path d="m9 4-6 2.5v14L9 18l6 2.5 6-2.5V3.5L15 6zM9 4v14M15 6v14.5"/>',
};
export function icon(name, cls = "ico") {
  const s = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  s.setAttribute("viewBox", "0 0 24 24");
  s.setAttribute("fill", "none");
  s.setAttribute("stroke", "currentColor");
  s.setAttribute("stroke-width", "1.9");
  s.setAttribute("stroke-linecap", "round");
  s.setAttribute("stroke-linejoin", "round");
  s.setAttribute("aria-hidden", "true");
  s.setAttribute("class", cls);
  s.innerHTML = P[name] || P.spark;
  return s;
}

// ── Components ───────────────────────────────────────────────────────────
/** A card with a title row. opts: {icon, color, info, aside, cls, id} */
export function card(title, opts = {}, ...body) {
  const head = title ? h("div.card__head",
    h("h2.card__title", opts.icon ? h("span", { style: { color: opts.color || "var(--sub)" } }, icon(opts.icon)) : null, title,
      opts.info ? infoButton(opts.info) : null),
    opts.aside ? h("div.card__aside", opts.aside) : null) : null;
  return h("article.card", { class: opts.cls, id: opts.id, vars: opts.color ? { "--glow": opts.color } : null }, head, ...body);
}
export function infoButton(key) {
  return h("button.info-btn", { type: "button", "aria-label": "What is this?", onclick: (e) => { e.stopPropagation(); openGuide(key); } }, icon("info"));
}
let guideOpener = () => {};
export function setGuideOpener(fn) { guideOpener = fn; }
export function openGuide(key) { guideOpener(key); }

export function skeleton(lines = 3, height = 18) {
  return h("div", { style: { display: "grid", gap: "10px" } },
    Array.from({ length: lines }, (_, i) => h("div.skel", { style: { height: height + "px", width: i === lines - 1 ? "60%" : "100%" } })));
}
export function emptyState(text, action) { return h("div.empty", h("p", { style: { margin: 0 } }, text), action || null); }
export function errorState(e, retry) {
  return h("div.empty", h("p", { style: { margin: 0 } }, (e && e.error) || "Couldn't load this right now."),
    retry ? h("button.btn.btn--quiet.btn--small", { type: "button", onclick: retry }, "Try again") : null);
}

/** Progress ring. value 0..1. */
export function ring(value, color, { size = 120, stroke = 11, label = "" } = {}) {
  const r = (size - stroke) / 2, c = 2 * Math.PI * r;
  const v = Math.max(0, Math.min(1, value || 0));
  const NS = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(NS, "svg");
  svg.setAttribute("viewBox", `0 0 ${size} ${size}`);
  svg.setAttribute("aria-hidden", "true");
  const mk = (cls, extra) => {
    const e = document.createElementNS(NS, "circle");
    e.setAttribute("cx", size / 2); e.setAttribute("cy", size / 2); e.setAttribute("r", r);
    e.setAttribute("fill", "none"); e.setAttribute("stroke-width", stroke); e.setAttribute("class", cls);
    if (extra) for (const [k, val] of Object.entries(extra)) e.setAttribute(k, val);
    return e;
  };
  svg.appendChild(mk("ring__track"));
  const bar = mk("ring__bar", { stroke: color, "stroke-linecap": "round", "stroke-dasharray": c, "stroke-dashoffset": c });
  svg.appendChild(bar);
  requestAnimationFrame(() => requestAnimationFrame(() => bar.setAttribute("stroke-dashoffset", c * (1 - v))));
  return svg;
}

/** SVG sparkline with optional dashed baseline; null values leave gaps. */
export function sparkline(values, { color = "var(--sub)", baseline = null, height = 36, dot = true } = {}) {
  const NS = "http://www.w3.org/2000/svg";
  const w = 120, pad = 3;
  const svg = document.createElementNS(NS, "svg");
  svg.setAttribute("viewBox", `0 0 ${w} ${height}`);
  svg.setAttribute("preserveAspectRatio", "none");
  svg.setAttribute("class", "spark");
  svg.setAttribute("aria-hidden", "true");
  const nums = values.filter((v) => v != null);
  if (nums.length < 2) return svg;
  let lo = Math.min(...nums, baseline ?? Infinity), hi = Math.max(...nums, baseline ?? -Infinity);
  if (hi === lo) { hi += 1; lo -= 1; }
  const x = (i) => pad + (i * (w - 2 * pad)) / (values.length - 1);
  const y = (v) => pad + (1 - (v - lo) / (hi - lo)) * (height - 2 * pad);
  if (baseline != null) {
    const b = document.createElementNS(NS, "line");
    b.setAttribute("x1", 0); b.setAttribute("x2", w); b.setAttribute("y1", y(baseline)); b.setAttribute("y2", y(baseline));
    b.setAttribute("stroke", "var(--axis)"); b.setAttribute("stroke-dasharray", "3 3"); b.setAttribute("vector-effect", "non-scaling-stroke");
    svg.appendChild(b);
  }
  let d = "", pen = false;
  values.forEach((v, i) => {
    if (v == null) { pen = false; return; }
    d += `${pen ? "L" : "M"}${x(i).toFixed(1)} ${y(v).toFixed(1)}`;
    pen = true;
  });
  const path = document.createElementNS(NS, "path");
  path.setAttribute("d", d); path.setAttribute("fill", "none"); path.setAttribute("stroke", color);
  path.setAttribute("stroke-width", "2"); path.setAttribute("stroke-linejoin", "round"); path.setAttribute("stroke-linecap", "round");
  path.setAttribute("vector-effect", "non-scaling-stroke");
  svg.appendChild(path);
  if (dot) {
    let li = values.length - 1;
    while (li >= 0 && values[li] == null) li--;
    if (li >= 0) {
      const c = document.createElementNS(NS, "circle");
      c.setAttribute("cx", x(li)); c.setAttribute("cy", y(values[li])); c.setAttribute("r", 3); c.setAttribute("fill", color);
      svg.appendChild(c);
    }
  }
  return svg;
}

/** Horizontal range: a normal band [lo, hi] and today's value, on a [min, max] scale. */
export function rangeBar(value, lo, hi, min, max, color) {
  const pct = (v) => Math.max(0, Math.min(100, ((v - min) / (max - min)) * 100));
  return h("div.range", { vars: { "--c": color }, "aria-hidden": "true" },
    lo != null && hi != null ? h("span.range__band", { style: { left: pct(lo) + "%", width: Math.max(2, pct(hi) - pct(lo)) + "%" } }) : null,
    value != null ? h("span.range__dot", { style: { left: pct(value) + "%" } }) : null);
}

export function statTile(label, value, unit, note, opts = {}) {
  return h("div.stat", { class: opts.cls, title: opts.title },
    h("div.stat__label", label),
    h("div.stat__value", value, unit ? h("small", unit) : null),
    note ? h("div.stat__note", note) : null);
}

export function delta(diff, { goodWhen = "up", fmt = (v) => v, unit = "" } = {}) {
  if (diff == null || !isFinite(diff) || Math.abs(diff) < 1e-9) return h("span.delta", "no change");
  const up = diff > 0;
  const good = goodWhen === "up" ? up : goodWhen === "down" ? !up : null;
  return h("span.delta", { class: good == null ? "" : good ? "delta--good" : "delta--bad" },
    up ? "▲" : "▼", " ", fmt(Math.abs(diff)), unit);
}

export function seg(options, value, onChange, label) {
  const el = h("div.seg", { role: "group", "aria-label": label || "" });
  options.forEach(([v, text]) => {
    el.appendChild(h("button", { type: "button", "aria-pressed": String(v === value), onclick: () => {
      $$("button", el).forEach((b) => b.setAttribute("aria-pressed", "false"));
      el.querySelector(`[data-v="${v}"]`).setAttribute("aria-pressed", "true");
      onChange(v);
    }, data: { v } }, text));
  });
  return el;
}

export function toast(msg, ms = 2600) {
  const t = $("#toast");
  t.textContent = msg;
  t.hidden = false;
  clearTimeout(toast._t);
  toast._t = setTimeout(() => { t.hidden = true; }, ms);
}

// ── Sheets ───────────────────────────────────────────────────────────────
/** openSheet({title, sub, body, actions:[{label, kind, onclick}], wide}) → {el, close, body} */
// Open sheets, innermost last. One popstate listener closes only the top one,
// so closing a sheet opened from another sheet doesn't close both.
const sheetStack = [];
let skipPops = 0;
window.addEventListener("popstate", () => {
  if (skipPops) { skipPops--; return; }
  const top = sheetStack[sheetStack.length - 1];
  if (top) top.dismiss();
});

export function openSheet({ title, sub, body, actions, wide, onClose }) {
  const bodyEl = h("div.sheet__body", body);
  const closeBtn = h("button.icon-btn", { type: "button", "aria-label": "Close" }, icon("x"));
  const dlg = h("dialog.sheet", { class: wide ? "sheet--wide" : "", "aria-label": title },
    h("div.sheet__head", h("h2.sheet__title", title), closeBtn),
    sub ? h("p.sheet__sub", sub) : null,
    bodyEl,
    actions && actions.length ? h("div.sheet__actions", actions.map((a) =>
      h("button.btn", { type: "button", class: a.kind === "quiet" ? "btn--quiet" : a.kind === "danger" ? "btn--danger" : "", onclick: a.onclick, id: a.id }, a.label))) : null);
  document.body.appendChild(dlg);
  let closed = false;
  const entry = {};
  // Close without touching history (the back button already popped our entry)
  entry.dismiss = () => {
    if (closed) return;
    closed = true;
    const i = sheetStack.indexOf(entry);
    if (i >= 0) sheetStack.splice(i, 1);
    const gone = () => { try { dlg.close(); } catch (e) { /* already closed */ } dlg.remove(); };
    // On a desktop the sheet is a side panel: let it slide out first
    if (window.matchMedia("(min-width: 900px) and (prefers-reduced-motion: no-preference)").matches) {
      dlg.classList.add("is-leaving");
      setTimeout(gone, 180);
    } else gone();
    if (onClose) onClose();
  };
  const close = () => {
    if (closed) return;
    entry.dismiss();
    // Drop the history entry this sheet pushed, without the resulting
    // popstate closing the sheet underneath
    if (history.state && history.state.sheet) { skipPops++; history.back(); }
  };
  closeBtn.addEventListener("click", close);
  dlg.addEventListener("cancel", (e) => { e.preventDefault(); close(); });
  dlg.addEventListener("click", (e) => { if (e.target === dlg) close(); });
  // Back button / swipe-back closes the sheet instead of leaving the tab
  history.pushState({ sheet: true }, "");
  sheetStack.push(entry);
  dlg.showModal();
  return { el: dlg, body: bodyEl, close };
}

// ── Theme & charts ───────────────────────────────────────────────────────
export function cssVar(name) { return getComputedStyle(document.documentElement).getPropertyValue(name).trim(); }
/** Resolve "var(--x)" strings for canvas use. */
export function col(c) { const m = /^var\((--[^)]+)\)$/.exec(c); return m ? cssVar(m[1]) : c; }
export function alpha(c, a) {
  c = col(c);
  if (c.startsWith("#")) {
    const n = c.length === 4 ? c.slice(1).split("").map((x) => x + x).join("") : c.slice(1);
    const [r, g, b] = [0, 2, 4].map((i) => parseInt(n.slice(i, i + 2), 16));
    return `rgba(${r},${g},${b},${a})`;
  }
  return c;
}

const themeListeners = new Set();
export function onTheme(fn) { themeListeners.add(fn); return () => themeListeners.delete(fn); }
function fireTheme() { themeListeners.forEach((fn) => { try { fn(); } catch (e) { console.error(e); } }); }
export function setTheme(t) {
  if (t === "light" || t === "dark") document.documentElement.dataset.theme = t;
  else delete document.documentElement.dataset.theme;
  try { localStorage.setItem("stride.theme", t); } catch (e) { /* private mode */ }
  fireTheme();
}
export function getTheme() { try { return localStorage.getItem("stride.theme") || "system"; } catch (e) { return "system"; } }
if (window.matchMedia) {
  const mq = window.matchMedia("(prefers-color-scheme: dark)");
  if (mq.addEventListener) mq.addEventListener("change", fireTheme);
}

/** Vertical crosshair on hover for line charts. */
export const crosshair = {
  id: "strideCrosshair",
  afterDatasetsDraw(chart) {
    const a = chart.tooltip && chart.tooltip.getActiveElements();
    if (!a || !a.length) return;
    const x = a[0].element.x, { top, bottom } = chart.chartArea, ctx = chart.ctx;
    ctx.save(); ctx.strokeStyle = cssVar("--axis"); ctx.lineWidth = 1;
    ctx.beginPath(); ctx.moveTo(x, top); ctx.lineTo(x, bottom); ctx.stroke(); ctx.restore();
  },
};

export function chartOptions({ yTicks, reverse, stacked, yMin, yMax, beginAtZero = true, xMax = 6 } = {}) {
  const sub = cssVar("--sub"), grid = cssVar("--grid"), axis = cssVar("--axis");
  return {
    responsive: true, maintainAspectRatio: false, animation: { duration: 350 },
    interaction: { mode: "index", intersect: false },
    layout: { padding: { top: 4 } },
    plugins: {
      legend: { display: false },
      tooltip: {
        backgroundColor: cssVar("--card"), titleColor: cssVar("--text"), bodyColor: cssVar("--text"), footerColor: sub,
        borderColor: cssVar("--hair"), borderWidth: 1, padding: 10, cornerRadius: 12, boxPadding: 4,
        usePointStyle: true, titleFont: { weight: "600" }, footerFont: { weight: "500" },
      },
    },
    scales: {
      x: { stacked, grid: { display: false }, border: { color: axis }, ticks: { color: sub, maxRotation: 0, autoSkip: true, maxTicksLimit: xMax, font: { size: 11 } } },
      y: { stacked, reverse, beginAtZero: beginAtZero && !reverse, min: yMin, max: yMax, grid: { color: grid }, border: { display: false },
        ticks: { color: sub, maxTicksLimit: 5, font: { size: 11 }, callback: yTicks } },
    },
  };
}

/** Make a Chart.js chart inside a .chart box; it re-renders itself on theme change. */
export function makeChart(box, build) {
  if (!window.Chart) { box.appendChild(h("p.chart-note", "Charts unavailable.")); return null; }
  Chart.defaults.font.family = cssVar("--font") || "system-ui";
  let chart = null;
  const draw = () => {
    if (!box.isConnected) { off(); if (chart) chart.destroy(); return; }
    if (chart) chart.destroy();
    let canvas = box.querySelector("canvas");
    if (!canvas) { canvas = document.createElement("canvas"); box.appendChild(canvas); }
    chart = new Chart(canvas, build());
  };
  const off = onTheme(draw);
  draw();
  return { get chart() { return chart; }, redraw: draw };
}

/** Accessible "Show table" toggle under a chart. rows: [[...cells]] */
export function tableToggle(headers, rows, { onRow } = {}) {
  const wrap = h("div.table-wrap", { hidden: true });
  const btn = h("button.link-btn", { type: "button", "aria-expanded": "false", onclick: () => {
    const open = wrap.hidden;
    if (open && !wrap.firstChild) {
      wrap.appendChild(h("table.data",
        h("thead", h("tr", headers.map((x) => h("th", x)))),
        h("tbody", rows.map((r, i) => h("tr", { class: onRow ? "is-link" : "", onclick: onRow ? () => onRow(i) : null },
          r.map((c) => h("td", c ?? "—")))))));
    }
    wrap.hidden = !open;
    btn.setAttribute("aria-expanded", String(open));
    btn.firstChild.textContent = open ? "Hide table" : "Show table";
  } }, "Show table");
  return [btn, wrap];
}

/** Rolling mean over `n` points, ignoring nulls. */
export function rolling(vals, n) {
  return vals.map((_, i) => {
    const w = vals.slice(Math.max(0, i - n + 1), i + 1).filter((v) => v != null);
    return w.length ? w.reduce((a, b) => a + b, 0) / w.length : null;
  });
}
export function mean(a) { const v = a.filter((x) => x != null); return v.length ? v.reduce((s, x) => s + x, 0) / v.length : null; }
export function sd(a) {
  const v = a.filter((x) => x != null), m = mean(v);
  return v.length > 1 ? Math.sqrt(v.reduce((s, x) => s + (x - m) ** 2, 0) / (v.length - 1)) : null;
}
