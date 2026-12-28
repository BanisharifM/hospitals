// Entry point of the main page: loads the data, then wires the map, filters, table and detail panel together.
import { buildHospitals, summarize, ownerLists, exportRows, STATUS } from "./model.js";
import { parseQuery, toSearch, filterHospitals, sortHospitals, initialSortDir, typeOptions, defaultQuery } from "./query.js";
import { esc, fmt, compact, dateLabel, toCsv, own } from "./format.js";
import { COLUMNS, defaultColumns, tableHtml, cardsHtml } from "./table.js";
import { initDrawer } from "./drawer.js";
import { createMap, legendHtml } from "./map.js";
import { ICONS } from "./icons.js";
import { readJson, writeJson } from "./storage.js";

const $ = (s) => document.querySelector(s);
const cardsLayout = matchMedia("(max-width: 760px)");
const PAGE_SIZES = [25, 50, 100, 250];
const SEARCH_DELAY_MS = 150;
const TOAST_MS = 1800;
// The 50 states are ranked by compliance; DC and the territories are not.
const STATES_50 = new Set("AL AK AZ AR CA CO CT DE FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM NY NC ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY".split(" "));
const RANK_EDGE = 5; // the ranking shows this many states at each end until it is expanded

const view = { query: parseQuery(location.search), page: 1, size: PAGE_SIZES[1], metric: "pct", density: readJson("hpt-density", "comfortable"), cols: new Set(), lists: null };
// A new key: the previous version of the site saved other column names under "hpt-cols".
const COLS_KEY = "hpt-table-cols";
const known = new Set(COLUMNS.map((c) => c.key));
const savedCols = readJson(COLS_KEY, null);
const validCols = Array.isArray(savedCols) ? savedCols.filter((k) => known.has(k)) : [];
view.cols = new Set(validCols.length ? validCols : defaultColumns());

let hospitals = [];
let summary;
let current = [];
let mappedStates = new Set();
let paintMap = () => {};
let openDrawer = () => {};

// Re-rendering replaces the buttons a keyboard user just pressed. Put focus back on the same control.
function focusSelector(el) {
  for (const a of ["data-sort", "data-page", "data-chip", "data-cols"]) if (el?.hasAttribute?.(a)) return `[${a}="${el.getAttribute(a)}"]`;
  return el?.id === "psize" ? "#psize" : "";
}
function keepFocus(render, fallback) {
  const selector = focusSelector(document.activeElement);
  render();
  if (selector) (document.querySelector(selector) || document.querySelector(fallback))?.focus();
}

function toast(message) {
  const t = $("#toast");
  t.textContent = message;
  t.classList.add("on");
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => t.classList.remove("on"), TOAST_MS);
}

// ---------- Totals ----------
function renderKpis(totals, generated) {
  const n = summary.nation;
  const share = (k) => (n.covered ? (n[k] / n.covered) * 100 : 0);
  $("#last-crawl").textContent = dateLabel(String(generated).slice(0, 10));
  $("#kpis").innerHTML = `
    <div class="kpi"><dt>Hospitals tracked</dt><dd>${fmt(n.total)}</dd><small>Active in the CMS Provider of Services</small></div>
    <div class="kpi"><dt>Covered by the rule</dt><dd>${fmt(n.covered)}</dd><small>${fmt(n.exempt)} exempt (federal, tribal) · ${fmt(n.mayBeExempt)} possibly exempt, not counted</small></div>
    <div class="kpi"><dt><i class="dot ok"></i>Compliant</dt><dd>${share("pass").toFixed(1)}%</dd>
      <div class="bar" role="img" aria-label="${fmt(n.pass)} compliant, ${fmt(n.amber)} not machine readable, ${fmt(n.fail)} not compliant"><i style="width:${share("pass")}%;background:var(--ok)"></i><i style="width:${share("amber")}%;background:var(--warn)"></i><i style="width:${share("fail")}%;background:var(--bad)"></i></div></div>
    <div class="kpi"><dt>Price files listed</dt><dd>${fmt(totals.price_files)}</dd><small>${totals.total_gb ? `${fmt(Math.round(totals.total_gb))} GB estimated` : "Distinct links"}${totals.broken_links != null ? ` · ${fmt(totals.broken_links)} broken links excluded from estimate` : ""}</small></div>
    <div class="kpi" title="Estimated from file sizes, assuming about 220 bytes per negotiated price in CSV, 300 in JSON and 22 in zipped files. Range: ${compact(totals.est_prices_low)} to ${compact(totals.est_prices_high)}."><dt>Negotiated prices</dt><dd>~${compact(totals.est_prices)}</dd><small>Estimate from file sizes · <a href="about.html#estimate">how</a></small></div>`;
}

// ---------- Map and side summary ----------
const stackBar = (s) => {
  const t = s.total || 1;
  return `<div class="stack" aria-hidden="true">${["pass", "amber", "fail", "mayBeExempt", "exempt"].map((k) => `<i style="width:${(s[k] / t) * 100}%;background:var(--${{ pass: "ok", amber: "warn", fail: "bad", mayBeExempt: "exempt-soft", exempt: "exempt" }[k]})"></i>`).join("")}</div>`;
};
// Possibly exempt hospitals (#18) are a group of their own, not a status, so they are listed after the four statuses.
const GROUPS = { ...STATUS, mayBeExempt: { label: "Possibly exempt", cls: "maybe" } };
const breakdown = (s) => `<dl class="breakdown">${["pass", "amber", "fail", "mayBeExempt", "exempt"].map((k) => `<div><dt><i class="dot ${GROUPS[k].cls}"></i>${GROUPS[k].label}</dt><dd>${fmt(s[k])}</dd></div>`).join("")}</dl>`;
const rankItem = (s, i) => `<li><button type="button" data-st="${esc(s.abbr)}"><span class="pos">${i + 1}</span><span class="tag">${esc(s.abbr)}</span><span class="rank-name">${esc(s.name)}</span><span class="mini"><i style="width:${s.pct * 100}%"></i></span><b>${Math.round(s.pct * 100)}%</b></button></li>`;

function renderSummary() {
  const sel = view.query.state;
  // Highest compliance first; ties keep alphabetical order.
  const ranked = Object.values(summary.states).filter((s) => STATES_50.has(s.abbr) && s.covered > 0)
    .sort((a, b) => b.pct - a.pct || a.name.localeCompare(b.name));
  if (sel && summary.states[sel]) {
    const s = summary.states[sel];
    const rank = ranked.includes(s) ? `#${ranked.indexOf(s) + 1} of ${ranked.length}` : "Not ranked";
    $("#summary").innerHTML = `<div><span class="eyebrow">Selected · ${rank}</span><div class="sel-name">${esc(s.name)}</div></div>
      <div class="sel-pct">${Math.round(s.pct * 100)}%<small>of ${fmt(s.covered)} covered hospitals compliant</small></div>${stackBar(s)}${breakdown(s)}
      <div class="sum-actions"><a class="btn primary sm" href="#catalog">Show hospitals</a><button type="button" class="btn sm" data-clear-state>Clear selection</button></div>`;
  } else {
    const n = summary.nation;
    $("#summary").innerHTML = `<div><span class="eyebrow">United States</span><div class="sel-pct top-gap">${Math.round(n.pct * 1000) / 10}%<small>compliant</small></div></div>${stackBar(n)}${breakdown(n)}
      <div class="rank-wrap">${rankList(ranked)}</div>`;
  }
}

// Ranked 1 (highest) to 50: the top and bottom RANK_EDGE by default, every state once expanded.
function rankList(ranked) {
  const items = ranked.map((s, i) => rankItem(s, i));
  const hidden = ranked.length - 2 * RANK_EDGE;
  const body = view.rankAll || hidden <= 0
    ? items.join("")
    : `${items.slice(0, RANK_EDGE).join("")}<li class="rank-more"><button type="button" data-rank-all>Show all ${ranked.length} · ${hidden} more</button></li>${items.slice(-RANK_EDGE).join("")}`;
  const less = view.rankAll && hidden > 0 ? `<button type="button" class="rank-less" data-rank-less>Show top and bottom ${RANK_EDGE}</button>` : "";
  return `<div class="rank"><h3>States by compliance</h3><ol>${body}</ol>${less}</div>`;
}

function selectState(abbr) {
  view.query.state = view.query.state === abbr ? "" : abbr;
  view.page = 1;
  $("#f-state").value = $("#state-pick").value = view.query.state;
  paintMap(view.metric, summary.states, view.query.state);
  renderSummary();
  update();
}


// ---------- Filters ----------
function fillSelects() {
  const label = (a) => summary.states[a].name;
  const options = Object.keys(summary.states).sort((a, b) => label(a).localeCompare(label(b)))
    .map((a) => `<option value="${esc(a)}">${esc(label(a))}</option>`).join("");
  $("#f-state").innerHTML = '<option value="">All states</option>' + options;
  $("#state-pick").innerHTML = '<option value="">All states</option>' + options;
  fillTypes();
}

function fillTypes() {
  const types = typeOptions(hospitals, view.query.exclExempt);
  if (view.query.type && !types.includes(view.query.type)) view.query.type = "";
  $("#f-type").innerHTML = '<option value="">All types</option>' + types.map((t) => `<option value="${esc(t)}">${esc(t)}</option>`).join("");
}

function syncControls() {
  const q = view.query;
  $("#q").value = q.q;
  $("#f-state").value = $("#state-pick").value = q.state;
  $("#f-type").value = q.type;
  $("#f-web").value = q.web;
  $("#f-exempt").checked = q.exclExempt;
  for (const b of document.querySelectorAll("#f-check button")) b.setAttribute("aria-pressed", String(b.dataset.v === q.check));
}

function renderChips(count) {
  const q = view.query;
  const labels = {
    q: q.q && `"${q.q}"`, state: q.state && (own(summary.states, q.state)?.name || q.state), type: q.type,
    check: q.check && STATUS[q.check].label, web: q.web && (q.web === "known" ? "Website known" : "Website unknown"),
    exempt: !q.exclExempt && q.check !== "exempt" && "Including exempt",
  };
  const chips = Object.entries(labels).filter(([, l]) => l);
  const split = Object.keys(STATUS).filter((k) => current.some((h) => h.status === k))
    .map((k) => `<span><i class="dot ${STATUS[k].cls}"></i>${fmt(current.filter((h) => h.status === k).length)} ${STATUS[k].label.toLowerCase()}</span>`).join("");
  $("#active-row").innerHTML = `<span class="result-count"><strong>${fmt(count)}</strong> of ${fmt(hospitals.length)} hospitals</span>${split ? `<span class="split">${split}</span>` : ""}` +
    chips.map(([k, l]) => `<button type="button" class="chip" data-chip="${k}" aria-label="Remove filter ${esc(l)}">${esc(l)}${ICONS.x}</button>`).join("") +
    (chips.length > 1 ? '<button type="button" class="btn ghost sm" data-chip="all">Clear all</button>' : "");
  const n = chips.filter(([k]) => k !== "q").length;
  $("#filters-count").textContent = n ? ` (${n})` : "";
}

function clearFilter(key) {
  const q = view.query;
  const base = defaultQuery();
  const keys = key === "all" ? ["q", "state", "type", "check", "web", "exclExempt"] : key === "exempt" ? ["exclExempt"] : [key];
  for (const k of keys) q[k] = base[k];
  if (keys.includes("exclExempt") || key === "all") fillTypes();
  view.page = 1;
  syncControls();
  paintMap(view.metric, summary.states, q.state);
  renderSummary();
  update();
}

// ---------- Table ----------
function update() {
  current = sortHospitals(filterHospitals(hospitals, view.query), view.query);
  history.replaceState(null, "", location.pathname + toSearch(view.query));
  keepFocus(() => renderChips(current.length), "#q");
  renderPage();
}

function renderPage() {
  const pages = Math.max(1, Math.ceil(current.length / view.size));
  view.page = Math.min(view.page, pages);
  const slice = current.slice((view.page - 1) * view.size, view.page * view.size);
  const ctx = { q: view.query.q, lists: view.lists };
  const table = $("#tbl");
  table.classList.toggle("compact", view.density === "compact");
  keepFocus(() => {
    if (cardsLayout.matches) {
      $("#cards").innerHTML = cardsHtml(slice, ctx);
    } else {
      const columns = COLUMNS.filter((c) => c.fixed || view.cols.has(c.key));
      table.innerHTML = tableHtml(slice, columns, view.query, ctx);
    }
    renderPager(pages);
  }, "#q");
  syncMobileSort();
}

function syncMobileSort() {
  const sortable = COLUMNS.filter((c) => c.fixed || view.cols.has(c.key));
  $("#m-sort").innerHTML = sortable.map((c) => `<option value="${c.sort}"${c.sort === view.query.sortKey ? " selected" : ""}>${esc(c.label)}</option>`).join("");
  $("#m-dir").textContent = view.query.sortDir > 0 ? "A to Z" : "Z to A";
}

function renderPager(pages) {
  const p = view.page;
  const from = current.length ? (p - 1) * view.size + 1 : 0;
  const to = Math.min(p * view.size, current.length);
  const nums = [1, p - 1, p, p + 1, pages].filter((n, i, a) => n >= 1 && n <= pages && a.indexOf(n) === i).sort((a, b) => a - b);
  const buttons = nums.map((n, i) => `${i && n - nums[i - 1] > 1 ? '<span class="muted">…</span>' : ""}<button type="button" data-page="${n}"${n === p ? ' aria-current="page"' : ""}>${n}</button>`).join("");
  $("#pager").innerHTML = `<span>${fmt(from)}–${fmt(to)} of ${fmt(current.length)}</span>
    <div class="pages"><button type="button" data-page="${p - 1}" aria-label="Previous page"${p <= 1 ? " disabled" : ""}>${ICONS.chevLeft}</button>${buttons}<button type="button" data-page="${p + 1}" aria-label="Next page"${p >= pages ? " disabled" : ""}>${ICONS.chevRight}</button></div>
    <label>Rows per page <select class="select" id="psize">${PAGE_SIZES.map((n) => `<option${n === view.size ? " selected" : ""}>${n}</option>`).join("")}</select></label>`;
}

function renderColumnsMenu() {
  $("#cols-panel").innerHTML = '<h4>Show columns</h4>' + COLUMNS.filter((c) => !c.fixed).map((c) =>
    `<label><input type="checkbox" value="${c.key}"${view.cols.has(c.key) ? " checked" : ""}>${esc(c.label)}</label>`).join("") +
    '<div class="pp-foot"><button type="button" class="btn ghost sm" data-cols="all">Show all</button><button type="button" class="btn ghost sm" data-cols="reset">Reset</button></div>';
}

// ---------- Wiring ----------
function wire() {
  cardsLayout.addEventListener("change", renderPage);
  let timer;
  $("#q").addEventListener("input", (e) => {
    view.query.q = e.target.value.trim();
    view.page = 1;
    clearTimeout(timer);
    timer = setTimeout(() => { update(); }, SEARCH_DELAY_MS);
  });
  for (const id of ["#f-state", "#state-pick"]) $(id).addEventListener("change", (e) => { if (e.target.value !== view.query.state) selectState(e.target.value || view.query.state); });
  $("#f-type").addEventListener("change", (e) => { view.query.type = e.target.value; view.page = 1; update(); });
  $("#f-web").addEventListener("change", (e) => { view.query.web = e.target.value; view.page = 1; update(); });
  $("#f-exempt").addEventListener("change", (e) => {
    view.query.exclExempt = e.target.checked;
    if (e.target.checked && view.query.check === "exempt") view.query.check = "";
    fillTypes(); syncControls(); view.page = 1; update();
  });
  $("#f-check").addEventListener("click", (e) => {
    const b = e.target.closest("button");
    if (!b) return;
    view.query.check = b.dataset.v;
    if (b.dataset.v === "exempt") view.query.exclExempt = false;
    fillTypes(); syncControls(); view.page = 1; update();
  });
  $("#filters-toggle").addEventListener("click", () => {
    $("#filters-toggle").setAttribute("aria-expanded", String($("#filters").classList.toggle("open")));
  });
  $("#active-row").addEventListener("click", (e) => { const b = e.target.closest("[data-chip]"); if (b) clearFilter(b.dataset.chip); });

  $("#metric").addEventListener("click", (e) => {
    const b = e.target.closest("button");
    if (!b) return;
    view.metric = b.dataset.m;
    for (const x of document.querySelectorAll("#metric button")) x.setAttribute("aria-pressed", String(x === b));
    paintMap(view.metric, summary.states, view.query.state);
    $("#legend").innerHTML = legendHtml(view.metric);
  });
  $("#summary").addEventListener("click", (e) => {
    const b = e.target.closest("[data-st]");
    if (b) selectState(b.dataset.st);
    if (e.target.closest("[data-clear-state]")) selectState(view.query.state);
    if (e.target.closest("[data-rank-all]")) { view.rankAll = true; renderSummary(); }
    if (e.target.closest("[data-rank-less]")) { view.rankAll = false; renderSummary(); }
  });

  const catalog = $("#catalog");
  catalog.addEventListener("click", (e) => {
    const sort = e.target.closest("[data-sort]");
    if (sort) {
      const key = sort.dataset.sort;
      view.query.sortDir = view.query.sortKey === key ? -view.query.sortDir : initialSortDir(key);
      view.query.sortKey = key;
      update();
      return;
    }
    const pageButton = e.target.closest("[data-page]");
    if (pageButton && !pageButton.disabled) {
      view.page = +pageButton.dataset.page;
      renderPage();
      $("#tbl-wrap").scrollTop = 0;
      const top = catalog.getBoundingClientRect().top + scrollY - 70;
      if (scrollY > top) scrollTo({ top, behavior: "smooth" });
      return;
    }
    const row = e.target.closest("[data-open]");
    if (row && (e.target.closest(".row-open") || !e.target.closest("a, button, summary"))) openDrawer(hospitals[+row.dataset.open]);
  });
  catalog.addEventListener("change", (e) => { if (e.target.id === "psize") { view.size = +e.target.value; view.page = 1; renderPage(); } });
  $("#tbl-wrap").addEventListener("scroll", (e) => e.target.classList.toggle("scrolled", e.target.scrollLeft > 2), { passive: true });

  for (const b of document.querySelectorAll("#density button")) {
    b.addEventListener("click", () => { view.density = b.dataset.d; writeJson("hpt-density", view.density); syncDensity(); renderPage(); });
  }
  const colsMenu = $("#cols");
  colsMenu.addEventListener("toggle", () => { if (colsMenu.open) renderColumnsMenu(); });
  const saveCols = () => writeJson(COLS_KEY, [...view.cols]);
  $("#cols-panel").addEventListener("change", (e) => {
    if (e.target.matches("input")) { e.target.checked ? view.cols.add(e.target.value) : view.cols.delete(e.target.value); saveCols(); renderPage(); }
  });
  $("#cols-panel").addEventListener("click", (e) => {
    const b = e.target.closest("[data-cols]");
    if (!b) return;
    view.cols = new Set(b.dataset.cols === "all" ? COLUMNS.map((c) => c.key) : defaultColumns());
    saveCols(); keepFocus(renderColumnsMenu, "#cols summary"); renderPage();
  });
  document.addEventListener("click", (e) => { if (colsMenu.open && !colsMenu.contains(e.target)) colsMenu.open = false; });
  document.addEventListener("keydown", (e) => {
    if (e.key === "/" && !/INPUT|SELECT|TEXTAREA/.test(document.activeElement.tagName)) { e.preventDefault(); $("#q").focus(); }
    if (e.key === "Escape" && colsMenu.open) {
      if (colsMenu.contains(document.activeElement)) colsMenu.querySelector("summary").focus();
      colsMenu.open = false;
    }
  });

  $("#m-sort").addEventListener("change", (e) => { view.query.sortKey = e.target.value; view.query.sortDir = initialSortDir(view.query.sortKey); update(); });
  $("#m-dir").addEventListener("click", () => { view.query.sortDir *= -1; update(); });

  $("#export").addEventListener("click", () => {
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([toCsv(exportRows(current))], { type: "text/csv" }));
    a.download = `hospital-price-files-${new Date().toISOString().slice(0, 10)}.csv`;
    document.body.append(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(a.href), 5000);
    toast(`Exported ${fmt(current.length)} hospitals`);
  });
}

function syncDensity() {
  for (const b of document.querySelectorAll("#density button")) b.setAttribute("aria-pressed", String(b.dataset.d === view.density));
}

// ---------- Start ----------
async function load(url) {
  const r = await fetch(url);
  if (!r.ok) throw new Error(`${url}: HTTP ${r.status}`);
  return r.json();
}

async function start() {
  const [data, shapes] = await Promise.all([load("data.json"), load("assets/us-states.json")]);
  hospitals = buildHospitals(data);
  view.lists = ownerLists(data);
  summary = summarize(hospitals);
  if (!own(summary.states, view.query.state)) view.query.state = "";
  renderKpis(data.totals, data.generated_at);
  fillSelects();
  syncControls();
  syncDensity();
  $("#legend").innerHTML = legendHtml(view.metric);
  paintMap = createMap({ svg: $("#map"), box: $("#map-box"), tip: $("#tip"), states: shapes, onSelect: selectState });
  paintMap(view.metric, summary.states, view.query.state);
  mappedStates = new Set(shapes.map((s) => s.abbr));
  renderSummary();
  openDrawer = initDrawer($("#drawer"), view, toast);
  wire();
  update();
  $("#catalog").setAttribute("aria-busy", "false");
}

start().catch((err) => {
  console.error(err);
  $("#load-error").hidden = false;
  $("#catalog").setAttribute("aria-busy", "false");
});
