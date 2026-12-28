// The US choropleth, drawn from assets/us-states.json (paths already projected, so no map library is needed).
import { esc, fmt } from "./format.js";

// Labels drawn off their state (Hawaii's islands are too small to hold one) always use dark text.
const OFF_SHAPE = new Set(["HI"]);
// States too small to hold a label get a numbered box on the right, joined to the state by a line.
const SMALL = ["VT", "NH", "MA", "RI", "CT", "NJ", "DE", "MD", "DC"];
const LABEL_NUDGE = { FL: [12, 8], LA: [-10, 0], MI: [12, 22], KY: [6, 3], ID: [0, 14], CA: [-8, 0], HI: [-52, -2], WV: [-3, 4], VA: [8, 4], NC: [6, 2], TN: [0, 2] };
const CALLOUT_X = 940;
const CALLOUT_TOP = 140;
const CALLOUT_STEP = 26;
const BINS = { pct: [60, 70, 80, 90], count: [40, 80, 130, 200] };
const BIN_NAMES = { pct: ["<60%", "60–70", "70–80", "80–90", "≥90%"], count: ["<40", "40–80", "80–130", "130–200", "≥200"] };
const DARK_FILL_FROM_BIN = 3;

const valueOf = (metric, s) => metric === "count" ? s.total : s.pct === null ? null : Math.round(s.pct * 100);
const binOf = (metric, s) => {
  const value = s && valueOf(metric, s);
  return value == null ? -1 : BINS[metric].filter((edge) => value >= edge).length;
};
const fillOf = (bin) => bin < 0 ? "var(--m-none)" : `var(--m${bin})`;
const labelOf = (metric, s) => metric === "count" ? String(s.total) : s.pct === null ? "Not applicable" : `${valueOf(metric, s)}%`;
const accessibleName = (s) => `${s.name}: ${labelOf("pct", s)}${s.pct === null ? "" : " compliant"}, ${s.total} hospitals`;

export function legendHtml(metric) {
  const swatch = (label, bin) => `<span><i style="background:${fillOf(bin)}"></i><em>${label}</em></span>`;
  const scale = BIN_NAMES[metric].map(swatch).join("") + (metric === "pct" ? swatch("Not applicable", -1) : "");
  const note = metric === "pct" ? "Share of covered hospitals with a compliant cms-hpt.txt" : "Hospitals per state (including exempt)";
  return `<div class="legend-scale">${scale}</div><span>${note}</span>`;
}

function tipHtml(s, selected) {
  return `<h4>${esc(s.name)}</h4><div class="big">${labelOf("pct", s)}${s.pct === null ? "" : ' <span class="muted tip-unit">compliant</span>'}</div>
    <dl><dt>Total hospitals</dt><dd>${fmt(s.total)}</dd><dt><i class="dot ok"></i>Compliant</dt><dd>${fmt(s.pass)}</dd><dt><i class="dot warn"></i>Not machine readable</dt><dd>${fmt(s.amber)}</dd>
    <dt><i class="dot bad"></i>Not compliant</dt><dd>${fmt(s.fail)}</dd><dt><i class="dot maybe"></i>Possibly exempt</dt><dd>${fmt(s.mayBeExempt)}</dd><dt><i class="dot exempt"></i>Exempt</dt><dd>${fmt(s.exempt)}</dd></dl>
    <div class="hint">${selected ? "Click to clear the filter" : "Click to filter the table"}</div>`;
}

export function createMap({ svg, box, tip, states, onSelect }) {
  const shapes = Object.fromEntries(states.map((s) => [s.abbr, s]));
  const small = SMALL.filter((a) => shapes[a]).map((abbr, i) => ({ abbr, y: CALLOUT_TOP + i * CALLOUT_STEP }));
  const labelled = states.filter((s) => !SMALL.includes(s.abbr));

  svg.innerHTML =
    `<g>${states.map((s) => `<path class="st" data-st="${s.abbr}" d="${s.d}" tabindex="0" role="button"></path>`).join("")}</g>
     <path class="st-outline" d=""></path>
     <g class="labels">${labelled.map((s) => {
       const [dx, dy] = LABEL_NUDGE[s.abbr] || [0, 0];
       const x = s.cx + dx;
       return `<text class="lbl${OFF_SHAPE.has(s.abbr) ? " off" : ""}" data-lbl="${s.abbr}" x="${x}" y="${s.cy + dy}"><tspan class="ab" x="${x}" dy="-0.35em">${s.abbr}</tspan><tspan class="v" x="${x}" dy="1.15em"></tspan></text>`;
     }).join("")}</g>
     <g>${small.map((c) => `<path class="callout-line" d="M${shapes[c.abbr].cx},${shapes[c.abbr].cy} L${CALLOUT_X},${c.y}"></path>`).join("")}</g>
     <g>${small.map((c) => `<g class="callout" data-st="${c.abbr}" tabindex="0" role="button"><rect x="${CALLOUT_X + 2}" y="${c.y - 7.5}" width="15" height="15" rx="3"></rect><text x="${CALLOUT_X + 21}" y="${c.y + 4}"></text></g>`).join("")}</g>`;

  const hide = () => tip.classList.remove("on");
  let current = { metric: "pct", stats: {}, selected: "" };

  function show(e, abbr) {
    const s = current.stats[abbr];
    if (!s) return;
    tip.innerHTML = tipHtml(s, abbr === current.selected);
    tip.classList.add("on");
    const r = box.getBoundingClientRect();
    const at = e.clientX !== undefined && e.clientX !== 0 ? e : { clientX: r.left + r.width / 2, clientY: r.top + r.height / 3 };
    let x = at.clientX - r.left + 14;
    let y = at.clientY - r.top + 14;
    if (x + tip.offsetWidth > r.width) x = at.clientX - r.left - tip.offsetWidth - 14;
    if (y + tip.offsetHeight > r.height) y = Math.max(0, at.clientY - r.top - tip.offsetHeight - 14);
    tip.style.left = x + "px";
    tip.style.top = y + "px";
  }

  const stateOf = (e) => e.target.closest("[data-st]")?.dataset.st;
  svg.addEventListener("pointermove", (e) => { const a = stateOf(e); if (a && e.pointerType === "mouse") show(e, a); else hide(); });
  svg.addEventListener("pointerleave", hide);
  svg.addEventListener("focusin", (e) => { const a = stateOf(e); if (a) show(e, a); });
  svg.addEventListener("focusout", hide);
  svg.addEventListener("click", (e) => { const a = stateOf(e); if (a) { hide(); onSelect(a); } });
  svg.addEventListener("keydown", (e) => {
    const a = stateOf(e);
    if (a && (e.key === "Enter" || e.key === " ")) { e.preventDefault(); hide(); onSelect(a); }
  });

  return function paint(metric, stats, selected) {
    current = { metric, stats, selected };
    for (const p of svg.querySelectorAll("path.st")) {
      const s = stats[p.dataset.st];
      p.style.fill = fillOf(binOf(metric, s));
      p.classList.toggle("sel", p.dataset.st === selected);
      p.setAttribute("aria-pressed", String(p.dataset.st === selected));
      p.setAttribute("aria-label", s ? accessibleName(s) : p.dataset.st);
    }
    svg.querySelector(".st-outline").setAttribute("d", shapes[selected]?.d || "");
    for (const t of svg.querySelectorAll("[data-lbl]")) {
      const s = stats[t.dataset.lbl];
      t.classList.toggle("hi", Boolean(s) && !OFF_SHAPE.has(t.dataset.lbl) && binOf(metric, s) >= DARK_FILL_FROM_BIN);
      t.querySelector(".v").textContent = s ? labelOf(metric, s) : "";
    }
    for (const c of svg.querySelectorAll("g.callout")) {
      const s = stats[c.dataset.st];
      c.querySelector("text").textContent = s ? `${c.dataset.st} ${labelOf(metric, s)}` : c.dataset.st;
      const rect = c.querySelector("rect");
      rect.style.fill = fillOf(binOf(metric, s));
      rect.style.stroke = c.dataset.st === selected ? "var(--ink)" : "none";
      c.setAttribute("aria-pressed", String(c.dataset.st === selected));
      c.setAttribute("aria-label", s ? accessibleName(s) : c.dataset.st);
    }
    box.classList.toggle("has-sel", Boolean(selected));
  };
}
