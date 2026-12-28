// The hospital table (wide screens) and the card list (phones): column definitions and HTML for both.
import { ICONS } from "./icons.js";
import { esc, webUrl, dateLabel, sizeLabel } from "./format.js";
import { STATUS, einLink, confidenceLevel } from "./model.js";
import { sharedWords, NAME_MISMATCH_BELOW } from "./names.js";

const CONFIDENCE_COLORS = { high: "var(--ok)", medium: "var(--warn)", low: "var(--bad)" };
const dash = '<span class="muted">&mdash;</span>';
const ext = (url, text, title = "") =>
  url ? `<a class="ext" href="${esc(url)}" target="_blank" rel="noopener"${title ? ` title="${esc(title)}"` : ""}>${text}${ICONS.ext}</a>` : text;

export const badge = (status) => `<span class="badge ${STATUS[status].cls}">${ICONS[status]}${STATUS[status].label}</span>`;

// Wraps the first match of the search text in <mark>.
function highlight(text, q) {
  const i = q ? text.toLowerCase().indexOf(q.toLowerCase()) : -1;
  if (i < 0) return esc(text);
  return `${esc(text.slice(0, i))}<mark>${esc(text.slice(i, i + q.length))}</mark>${esc(text.slice(i + q.length))}`;
}

function nameCell(h, { q }) {
  const note = h.files.length && h.fileName && sharedWords(h.name, h.fileName) < NAME_MISMATCH_BELOW
    ? `<div class="h-note" title="The name in this hospital's own cms-hpt.txt shares few words with the CMS name. Check that the price file belongs to this hospital.">file lists: ${esc(h.fileName)}</div>` : "";
  return `<button type="button" class="row-open" data-open="${h.id}">${highlight(h.name, q)}</button>
    <div class="h-sub">${esc(h.city)}, ${esc(h.state)}</div>${note}`;
}

const statusCell = (h) => badge(h.status) + (h.status !== "pass" && h.reason ? `<span class="reason">${esc(h.reason)}</span>` : "")
  + (h.mayBeExempt ? `<span class="reason">Possibly exempt (state psychiatric)</span>` : "");

function webCell(h) {
  if (!h.domain) return '<span class="muted">Unknown</span>';
  const text = esc(h.domain);
  const site = webUrl(`https://${h.domain}`);
  return ext(site, text) + (h.accessIssue ? `<span class="reason">${esc(h.accessIssue)}</span>` : "");
}

function filesCell(h) {
  const f = h.files[0];
  if (!f) return dash;
  const label = f.format ? f.format.toUpperCase() : "file";
  const link = f.url ? ext(f.url, esc(Number.isNaN(f.sizeMb) ? "Open" : sizeLabel(f.sizeMb))) : '<span class="muted" title="The link in the hospital\'s file is not a web address">link unusable</span>';
  const more = h.files.length > 1 ? `<span class="muted">+${h.files.length - 1} more</span>` : "";
  return `<div class="file"><span class="tag">${esc(label)}</span>${link}${more}</div>`;
}

function confidenceCell(h) {
  const score = h.files[0]?.confidence;
  if (score == null) return dash;
  const level = confidenceLevel(score);
  return `<span class="meter" title="${level} confidence"><i><b style="width:${score}%;background:${CONFIDENCE_COLORS[level]}"></b></i>${score}</span>`;
}

export function einHtml(e, h, lists) {
  const l = einLink(e, h, lists);
  return l.url ? `<a class="mono${l.dim ? " dim" : ""}" href="${esc(l.url)}" target="_blank" rel="noopener" title="${esc(l.title)}">${esc(e)}</a>` : `<span class="mono" title="${esc(l.title)}">${esc(e)}</span>`;
}

// The hospital's own EINs, then the Form 990 filer that reports its finances when that is another organization.
export function einCell(h, { lists }) {
  const lines = h.eins.map((e) => einHtml(e, h, lists));
  if (h.ein990 && !h.eins.includes(h.ein990)) lines.push(`<span class="muted" title="Form 990 filer that lists this hospital on Schedule H">990:</span> ${einHtml(h.ein990, h, lists)}`);
  return lines.length ? lines.join("<br>") : dash;
}

const npiCell = (h) => h.npis.length
  ? h.npis.map((n) => `<a class="mono" href="https://npiregistry.cms.hhs.gov/provider-view/${encodeURIComponent(n)}" target="_blank" rel="noopener">${esc(n)}</a>`).join("<br>") : dash;

export function careCompareUrl(h) {
  return h.careCompare ? `https://www.medicare.gov/care-compare/details/${encodeURIComponent(h.careCompare)}/${encodeURIComponent(h.ccn)}/` : "";
}
const ccnCell = (h) => {
  const url = careCompareUrl(h);
  return url ? `<a class="mono" href="${esc(url)}" target="_blank" rel="noopener" title="Medicare Care Compare profile">${esc(h.ccn)}</a>` : `<span class="mono">${esc(h.ccn)}</span>`;
};

const text = (get) => (h) => esc(get(h)) || dash;

// sort: key into SORTERS. hidden: not shown until chosen in the Columns menu.
export const COLUMNS = [
  { key: "name", label: "Hospital", sort: "name", fixed: true, cell: nameCell },
  { key: "status", label: "Compliance", sort: "status", cell: statusCell },
  { key: "ccn", label: "CCN", sort: "ccn", cell: ccnCell },
  { key: "type", label: "Type", sort: "type", cell: text((h) => h.typeLabel) },
  { key: "beds", label: "Beds", sort: "beds", num: true, cell: (h) => (h.beds ? h.beds.toLocaleString("en-US") : dash) },
  { key: "web", label: "cms-hpt.txt website", sort: "web", cell: webCell },
  { key: "files", label: "Price file", sort: "size", cell: filesCell },
  { key: "modified", label: "Last modified", sort: "modified", cell: (h) => (h.files[0]?.modified ? esc(dateLabel(h.files[0].modified)) : dash) },
  { key: "confidence", label: "Confidence", sort: "confidence", num: true, cell: confidenceCell },
  { key: "ein", label: "EIN", sort: "ein", hidden: true, cell: einCell },
  { key: "npi", label: "NPI", sort: "npi", hidden: true, cell: npiCell },
  { key: "ownership", label: "Ownership", sort: "ownership", hidden: true, cell: text((h) => h.ownership) },
  { key: "system", label: "System", sort: "system", hidden: true, cell: text((h) => h.system) },
  { key: "campuses", label: "Campuses", sort: "campuses", num: true, hidden: true, cell: (h) => h.campuses || dash },
  { key: "owners", label: "Owners (CMS)", sort: "owners", hidden: true, cell: text((h) => h.owners) },
  { key: "parent", label: "Public parent", sort: "parent", hidden: true, cell: text((h) => h.publicParent) },
  { key: "pos", label: "POS name", sort: "pos", hidden: true, cell: text((h) => h.posName) },
  { key: "match", label: "Match", sort: "match", hidden: true, cell: text((h) => h.matchStatus) },
];

export const defaultColumns = () => COLUMNS.filter((c) => !c.hidden).map((c) => c.key);

export function tableHtml(rows, columns, query, ctx) {
  const head = columns.map((c) => {
    const sorted = query.sortKey === c.sort;
    const aria = sorted ? ` aria-sort="${query.sortDir > 0 ? "ascending" : "descending"}"` : "";
    return `<th scope="col" class="${c.num ? "num" : ""}"${aria}><button type="button" data-sort="${c.sort}">${esc(c.label)}${ICONS.arrow}</button></th>`;
  }).join("");
  const body = rows.length
    ? rows.map((h) => `<tr data-open="${h.id}">${columns.map((c) => `<td class="${c.num ? "num" : ""}">${c.cell(h, ctx)}</td>`).join("")}</tr>`).join("")
    : `<tr><td colspan="${columns.length}" class="empty-cell"><div class="empty"><h3>No hospitals match these filters</h3>Try removing a filter, or search by CCN.</div></td></tr>`;
  return `<caption class="sr-only">Hospitals and their price transparency files</caption><thead><tr>${head}</tr></thead><tbody>${body}</tbody>`;
}

export function cardsHtml(rows, ctx) {
  if (!rows.length) return '<div class="empty"><h3>No hospitals match these filters</h3>Try removing a filter.</div>';
  return rows.map((h) => {
    const f = h.files[0];
    return `<article class="hcard" data-open="${h.id}">
      <div class="hcard-top"><div>${nameCell(h, ctx)}</div>${badge(h.status)}</div>
      <dl><div><dt>CCN</dt><dd class="mono">${esc(h.ccn)}</dd></div>
      <div><dt>Price file</dt><dd>${f ? esc(`${(f.format || "file").toUpperCase()}${Number.isNaN(f.sizeMb) ? "" : " · " + sizeLabel(f.sizeMb)}`) : "&mdash;"}</dd></div>
      <div><dt>Modified</dt><dd>${f?.modified ? esc(dateLabel(f.modified)) : "&mdash;"}</dd></div></dl></article>`;
  }).join("");
}
