/* Run detail sheet: map, key numbers, training effect, zones, pace/HR/elevation, splits. */
import { h, api, icon, openSheet, clear, skeleton, errorState, statTile, makeChart, chartOptions, crosshair, col, alpha, fmtPace, ZONES, cssVar, tableToggle } from "./core.js";

const TE_LABEL = ["No benefit", "Minor", "Maintaining", "Improving", "Highly improving", "Overreaching"];

export function openRun(id, hint) {
  const sheet = openSheet({ title: hint || "Run", wide: true, body: skeleton(6, 22) });
  load(id, sheet);
  return sheet;
}

async function load(id, sheet) {
  let d;
  try {
    d = await api(`/api/run/${id}`, { ttl: 600000 });
  } catch (e) {
    clear(sheet.body, errorState(e, () => { clear(sheet.body, skeleton(6, 22)); load(id, sheet); }));
    return;
  }
  const s = d.summary, st = d.streams || {}, tr = s.training || {};
  sheet.el.querySelector(".sheet__title").textContent = s.name;
  const body = sheet.body;
  clear(body);

  body.appendChild(h("div", { style: { display: "flex", gap: "8px", alignItems: "center", flexWrap: "wrap", marginTop: "-6px" } },
    h("span.sub", `${s.date} · ${s.time_start}`),
    tr.te_label ? h("span.pill.pill--info", tr.te_label) : null,
    h("a.link-btn", { href: s.strava_url, target: "_blank", rel: "noopener", style: { marginLeft: "auto" } }, "Open in Strava", icon("external"))));

  // Map
  const ll = (st.latlng || []).filter((p) => Array.isArray(p) && p.length === 2);
  if (ll.length > 1 && window.L) {
    const mapEl = h("div.map");
    body.appendChild(mapEl);
    // The sheet is already open, so the box has its size: build the map now
    try {
      // Start from a fixed view (works at any size), then fit the route once
      // the sheet has laid the box out; fitBounds on a 0×0 box throws.
      const map = L.map(mapEl, { zoomControl: false, attributionControl: true, scrollWheelZoom: false }).setView(ll[0], 14);
      L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", { maxZoom: 18, attribution: "© OpenStreetMap" }).addTo(map);
      const line = L.polyline(ll, { color: col("var(--strain)"), weight: 4, opacity: 0.95 }).addTo(map);
      L.circleMarker(ll[0], { radius: 6, color: "#fff", weight: 2, fillColor: col("var(--good)"), fillOpacity: 1 }).addTo(map);
      L.circleMarker(ll[ll.length - 1], { radius: 6, color: "#fff", weight: 2, fillColor: col("var(--bad)"), fillOpacity: 1 }).addTo(map);
      const fit = () => {
        if (!mapEl.clientWidth || !mapEl.clientHeight) return false;
        map.invalidateSize();
        map.fitBounds(line.getBounds(), { padding: [18, 18] });
        return true;
      };
      if (!fit() && window.ResizeObserver) {
        const ro = new ResizeObserver(() => { if (fit()) ro.disconnect(); });
        ro.observe(mapEl);
      }
      setTimeout(fit, 350); // after the sheet's open animation
    } catch (e) { console.error(e); }
  }

  // Key numbers
  const extra = s.cadence !== "—" ? ["Cadence", s.cadence, "spm"] : ["Calories", s.calories, ""];
  body.appendChild(h("div.stat-grid.stat-grid--4",
    statTile("Distance", s.miles, "mi"),
    statTile("Avg pace", s.avg_pace, "/mi"),
    statTile("Moving time", s.moving_time),
    statTile("Elevation", s.elev_gain, "ft"),
    statTile("Avg HR", s.avg_hr, s.avg_hr !== "—" ? "bpm" : ""),
    statTile("Max HR", s.max_hr, s.max_hr !== "—" ? "bpm" : ""),
    statTile(extra[0], extra[1], extra[2]),
    tr.stride_cm ? statTile("Stride", (tr.stride_cm / 100).toFixed(2), "m") : statTile("Elapsed", s.elapsed_time)));

  // Training effect + zones
  const te = h("div.inset", { style: { display: "grid", gap: "12px" } });
  const teRow = h("div", { style: { display: "flex", gap: "22px", flexWrap: "wrap" } },
    kv("Load", tr.training_load != null ? Math.round(tr.training_load) : "—", tr.load_source === "garmin" ? "Garmin" : "est. from HR"));
  if (tr.aerobic_te != null) {
    teRow.appendChild(kv("Aerobic effect", tr.aerobic_te.toFixed(1), TE_LABEL[Math.min(5, Math.floor(tr.aerobic_te))]));
    teRow.appendChild(kv("Anaerobic effect", (tr.anaerobic_te || 0).toFixed(1), TE_LABEL[Math.min(5, Math.floor(tr.anaerobic_te || 0))]));
  } else if (tr.suffer_score != null) {
    teRow.appendChild(kv("Relative effort", tr.suffer_score, "Strava"));
  }
  if (tr.body_battery_delta != null) teRow.appendChild(kv("Body Battery", (tr.body_battery_delta > 0 ? "+" : "") + tr.body_battery_delta, "during run"));
  te.appendChild(teRow);
  const zm = tr.zone_minutes;
  if (zm && zm.some((m) => m > 0)) {
    const total = zm.reduce((a, b) => a + b, 0);
    const easy = Math.round(((zm[0] + zm[1]) / total) * 100);
    te.appendChild(h("div",
      h("div", { style: { display: "flex", justifyContent: "space-between", fontSize: "13px", marginBottom: "6px" } },
        h("b", "Time in heart-rate zones"), h("span.sub", `${easy}% easy`)),
      h("div.stackbar", zm.map((m, i) => m > 0 ? h("span", { vars: { "--c": `var(--${ZONES[i]})` }, style: { flex: m }, title: `Z${i + 1}: ${Math.round(m)} min` }) : null)),
      h("ul.legend", { style: { marginTop: "8px" } }, zm.map((m, i) => h("li", h("span.key", { vars: { "--c": `var(--${ZONES[i]})` } }), `Z${i + 1} `, h("b", `${Math.round(m)}m`))))));
  }
  body.appendChild(te);

  // Streams: separate small charts (never dual-axis)
  const dist = st.distance || [];
  if (dist.length > 5) {
    const xs = dist.map((x) => x.toFixed(2));
    if ((st.pace || []).some((v) => v)) streamChart(body, "Pace", xs, st.pace, "var(--s-run)", { reverse: true, fmt: fmtPace, unit: "/mi", trim: true });
    if ((st.hr || []).some((v) => v)) streamChart(body, "Heart rate", xs, st.hr, "var(--heart)", { fmt: (v) => Math.round(v), unit: " bpm" });
    if ((st.elevation || []).length) streamChart(body, "Elevation", xs, st.elevation, "var(--s-context)", { fmt: (v) => Math.round(v), unit: " ft", fill: true });
  }

  // Splits
  if (s.splits && s.splits.length) {
    const paces = s.splits.map((sp) => toSec(sp.pace)).filter(Boolean);
    const lo = Math.min(...paces), hi = Math.max(...paces);
    const unit = s.split_unit === "km" ? "km" : "mi";
    body.appendChild(h("div",
      h("h3", { style: { margin: "4px 0 8px", fontSize: "15px" } }, "Splits"),
      h("div.table-wrap", h("table.data",
        h("thead", h("tr", h("th", unit === "km" ? "Km" : "Mile"), h("th", "Pace"), h("th", { style: { width: "40%" } }, ""), h("th", "HR"), h("th", "Elev"))),
        h("tbody", s.splits.map((sp) => {
          const sec = toSec(sp.pace);
          const w = sec && hi > lo ? 30 + 70 * (1 - (sec - lo) / (hi - lo)) : 60;
          const partial = sp.miles < (unit === "km" ? 0.55 : 0.9);
          return h("tr",
            h("td", partial ? `${sp.split} (${sp.miles})` : sp.split),
            h("td", h("b", sp.pace)),
            h("td", h("div", { style: { height: "8px", borderRadius: "4px", background: "var(--s-run)", width: w + "%", marginLeft: "auto", opacity: partial ? 0.45 : 1 } })),
            h("td", sp.hr), h("td", sp.elev > 0 ? `+${sp.elev}` : sp.elev));
        }))))));
  }
}

function kv(k, v, note) {
  return h("div.kv", h("span.kv__k", k), h("span.kv__v", v), note ? h("span.sub", { style: { fontSize: "12px" } }, note) : null);
}
function toSec(p) { const m = /^(\d+):(\d\d)$/.exec(p || ""); return m ? +m[1] * 60 + +m[2] : null; }

function streamChart(parent, title, xs, ys, color, { reverse, fmt, unit, trim, fill }) {
  const box = h("div.chart.chart--sm");
  const wrap = h("div", h("h3", { style: { margin: "4px 0 6px", fontSize: "15px" } }, title), box);
  parent.appendChild(wrap);
  let yMin, yMax;
  if (trim) {
    // Ignore the slowest 3% (stops, walks) so the axis shows real pacing
    const v = ys.filter((x) => x != null).sort((a, b) => a - b);
    if (v.length > 10) { yMin = v[Math.floor(v.length * 0.01)] - 10; yMax = v[Math.floor(v.length * 0.97)] + 10; }
  }
  makeChart(box, () => {
    const o = chartOptions({ reverse, yMin, yMax, beginAtZero: false, yTicks: (v) => fmt(v) });
    o.animation = false;
    o.plugins.tooltip.callbacks = { title: (it) => `${it[0].label} mi`, label: (c) => ` ${fmt(c.parsed.y)}${unit}` };
    o.scales.x.ticks.callback = function (v) { return (+this.getLabelForValue(v)).toFixed(1); };
    return {
      type: "line",
      data: { labels: xs, datasets: [{ data: ys.map((v) => (v == null ? null : yMax && v > yMax ? yMax : v)), borderColor: col(color), borderWidth: 2, pointRadius: 0, pointHoverRadius: 4, tension: 0.3, spanGaps: true,
        fill: fill ? "start" : false, backgroundColor: fill ? alpha(color, 0.15) : undefined }] },
      options: o, plugins: [crosshair],
    };
  });
}
