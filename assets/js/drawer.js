// The detail panel for one hospital. A native <dialog>, so the browser handles focus, Escape and the inert background.
import { ICONS } from "./icons.js";
import { esc, webUrl, dateLabel, sizeLabel } from "./format.js";
import { STATUS, einLink, confidenceLevel } from "./model.js";
import { badge, careCompareUrl, einHtml } from "./table.js";

const EXPLANATIONS = {
  pass: "A live cms-hpt.txt lists this hospital with a match confidence of at least 60 and a usable price file link.",
  amber: "We could not confirm either way: the website refused automated access, is not known yet, or the listing or price file link could not be confirmed.",
  fail: "The hospital website has no cms-hpt.txt, its listing omits the hospital, or every listed price file returns HTTP 404 or 410. API links alone and uncertain server responses do not establish that files are missing.",
  exempt: "Federal hospitals and hospitals run by an Indian Health Program (IHS or a tribe) are exempt from the rule.",
};
const FILES_SHOWN = 3;
const CONFIDENCE_COLORS = { high: "var(--ok)", medium: "var(--warn)", low: "var(--bad)" };

const kv = (pairs) => `<dl class="kv">${pairs.filter(([, v]) => v).map(([k, v]) => `<dt>${esc(k)}</dt><dd>${v}</dd>`).join("")}</dl>`;
const ext = (url, text, cls = "") => (url ? `<a class="${cls} ext" href="${esc(url)}" target="_blank" rel="noopener">${text}${ICONS.ext}</a>` : text);

function fileCard(f) {
  const status = f.httpCode ? `${esc(f.httpCode)}${f.viaGet ? " (first-byte GET, the server refused HEAD)" : " (HEAD)"}` : "";
  const places = f.locations.length
    ? esc(f.locations[0]) + (f.locations.length > 1 ? `<details class="more"><summary>+${f.locations.length - 1} more location${f.locations.length > 2 ? "s" : ""} in this file</summary>${f.locations.slice(1).map(esc).join("<br>")}</details>` : "")
    : "";
  const open = f.url
    ? `<a class="btn primary sm" href="${esc(f.url)}" target="_blank" rel="noopener">Open price file ${ICONS.ext}</a>`
    : `<span class="muted" title="${esc(f.rawUrl)}">The link in the hospital's file is not a web address</span>`;
  return `<div class="file-card"><div class="fc-top"><span class="tag">${esc((f.format || "file").toUpperCase())}</span>${open}</div>${kv([
    ["Size", Number.isNaN(f.sizeMb) ? "" : esc(sizeLabel(f.sizeMb))],
    ["Last modified", f.modified ? esc(dateLabel(f.modified)) : ""],
    ["HTTP status", status],
    ["Location name", places],
    ["Source page", f.sourceUrl ? ext(f.sourceUrl, "Hospital's price page") : ""],
    ["Match", esc(f.matchStatus)],
    ["Confidence", f.confidence == null ? "" : `${f.confidence}/100`],
  ])}</div>`;
}

function filesSection(h) {
  if (!h.files.length) return '<p class="muted flush">No price file is listed for this hospital.</p>';
  const rest = h.files.slice(FILES_SHOWN);
  return h.files.slice(0, FILES_SHOWN).map(fileCard).join("") +
    (rest.length ? `<details class="more"><summary>+${rest.length} more price file${rest.length > 1 ? "s" : ""}</summary>${rest.map(fileCard).join("")}</details>` : "");
}

function sourceNote(h) {
  if (/^(Internet Archive|Common Crawl)/.test(h.source)) return `<br>Read from a ${esc(h.source.replace(/^(Internet Archive|Common Crawl)/, "$1 copy of"))}.`;
  if (h.source === "saved copy") return "<br>Read from a saved copy.";
  return "";
}

export function drawerHtml(h, ctx) {
  const care = careCompareUrl(h);
  const site = h.domain ? webUrl(`https://${h.domain}`) : "";
  const txt = webUrl(h.txtUrl) || (h.domain ? webUrl(`https://${h.domain}/cms-hpt.txt`) : "");
  const einRows = h.eins.map((e) => `<div>${einHtml(e, h, ctx.lists)}<span class="muted note"> ${esc(einLink(e, h, ctx.lists).title)}</span></div>`).join("");
  const filer = h.ein990 && !h.eins.includes(h.ein990) ? `<div>${einHtml(h.ein990, h, ctx.lists)}<span class="muted note"> Reports this hospital on its Form 990, Schedule H</span></div>` : "";
  const records = [h.osmId && ext(`https://www.openstreetmap.org/${h.osmId}`, "OpenStreetMap record"), h.wikidataId && ext(`https://www.wikidata.org/wiki/${h.wikidataId}`, `Wikidata ${esc(h.wikidataId)}`)].filter(Boolean).join(" · ");
  const level = confidenceLevel(h.confidence);
  return `<div class="dr-head">
    <div class="top"><div class="dr-title">${badge(h.status)}<h2 id="dr-title">${esc(h.name)}</h2></div>
      <button type="button" class="icon-btn" data-close aria-label="Close details">${ICONS.x}</button></div>
    <div class="sub">${esc([h.address, h.city, `${h.state} ${h.zip}`].filter(Boolean).join(", "))} · ${esc(h.typeLabel)}</div>
    <div class="dr-links">${site ? ext(site, "Website", "btn sm") : ""}${care ? ext(care, "Care Compare", "btn sm") : ""}</div>
  </div>
  <div class="dr-body">
    <section class="dr-sec"><h3>Compliance check</h3>
      <div class="status-box ${STATUS[h.status].cls}"><span class="dot ${STATUS[h.status].cls}"></span><div><strong>${STATUS[h.status].label}</strong>
        <p>${EXPLANATIONS[h.status]}${h.reason ? `<br><strong>Reason:</strong> ${esc(h.reason)}` : ""}${h.accessIssue ? `<br><strong>Access:</strong> ${esc(h.accessIssue)}` : ""}${h.mayBeExempt ? `<br><strong>Possibly exempt:</strong> a state psychiatric hospital is exempt only if it is a forensic hospital that treats solely people in penal custody (45 CFR 180.30(b)(3)). Public data does not say which are, so its result is shown here but left out of the compliance share until its status is known.` : ""}${sourceNote(h)}</p></div></div>
      <p class="muted small-print">An automated check of one requirement (45 CFR 180.50(d)(6)). It is not a legal determination and does not read the price data. <a href="about.html#compliance">How the check works</a></p>
    </section>
    <section class="dr-sec"><h3>Price files</h3>${filesSection(h)}</section>
    <section class="dr-sec"><h3>Identifiers</h3>${kv([
      ["CCN", `<span class="mono">${esc(h.ccn)}</span> <button type="button" class="copy-btn" data-copy="${esc(h.ccn)}" aria-label="Copy CCN">${ICONS.copy}</button>`],
      ["NPI", h.npis.map((n) => ext(`https://npiregistry.cms.hhs.gov/provider-view/${encodeURIComponent(n)}`, esc(n), "mono")).join("<br>")],
      ["EIN", einRows],
      ["Form 990 filer", filer],
    ])}</section>
    <section class="dr-sec"><h3>Hospital</h3>${kv([
      ["Name in CMS", esc(h.name)], ["Name in its file", h.fileName && h.fileName !== h.name ? esc(h.fileName) : ""],
      ["Type", esc(h.typeLabel)], ["Ownership", esc(h.ownership)], ["Beds", h.beds ? esc(h.beds) : ""], ["Campuses", h.campuses ? esc(h.campuses) : ""],
      ["System", esc(h.system)], ["Owners (CMS)", esc(h.owners)], ["Public parent", esc(h.publicParent)],
    ])}</section>
    <section class="dr-sec"><h3>Website sources</h3>
      ${h.webSources.length ? `<ul class="src-list">${h.webSources.map((s) => {
        const selected = s.domains.includes(h.domain);
        return `<li class="${selected ? "selected" : ""}">${selected ? "Selected: " : ""}${esc(s.label)}: ${esc(s.domains.join(" "))}</li>`;
      }).join("")}</ul><p class="muted small-print">Selected identifies the website used for this check${txt ? ` (${ext(txt, "open cms-hpt.txt")})` : ""}.</p>` : '<p class="muted flush">No source gave a website for this hospital.</p>'}
      ${records ? `<p class="small-print">${records}</p>` : ""}
      ${h.confidence != null ? `<div class="conf-row"><span class="meter"><i style="width:120px"><b style="width:${h.confidence}%;background:${CONFIDENCE_COLORS[level]}"></b></i></span><span><strong>${h.confidence}</strong>/100 best match confidence · ${level}</span></div>` : ""}
    </section>
    <p class="muted small-print">Wrong website or flag? <a href="https://github.com/Moqri-Lab/hospitals/issues" target="_blank" rel="noopener">Report it on GitHub</a> with the CCN.</p>
  </div>`;
}

export function initDrawer(dialog, ctx, toast) {
  dialog.addEventListener("click", (e) => {
    if (e.target === dialog || e.target.closest("[data-close]")) dialog.close();
    const copy = e.target.closest("[data-copy]");
    if (copy) navigator.clipboard?.writeText(copy.dataset.copy).then(() => toast(`Copied ${copy.dataset.copy}`), () => toast("Could not copy"));
  });
  return (h) => {
    dialog.innerHTML = drawerHtml(h, ctx);
    dialog.showModal();
    dialog.querySelector(".dr-body").scrollTop = 0;
  };
}
