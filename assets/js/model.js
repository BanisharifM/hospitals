// Turns data.json into hospital objects for the page, and computes counts from them. Pure: no DOM.
import { makeNameCase } from "./names.js";
import { webUrl, own } from "./format.js";

export const STATE_NAMES = {
  AL: "Alabama", AK: "Alaska", AS: "American Samoa", AZ: "Arizona", AR: "Arkansas", CA: "California", CO: "Colorado",
  CT: "Connecticut", DE: "Delaware", DC: "District of Columbia", FL: "Florida", GA: "Georgia", GU: "Guam", HI: "Hawaii",
  ID: "Idaho", IL: "Illinois", IN: "Indiana", IA: "Iowa", KS: "Kansas", KY: "Kentucky", LA: "Louisiana", ME: "Maine",
  MD: "Maryland", MA: "Massachusetts", MI: "Michigan", MN: "Minnesota", MS: "Mississippi", MO: "Missouri", MT: "Montana",
  NE: "Nebraska", NV: "Nevada", NH: "New Hampshire", NJ: "New Jersey", NM: "New Mexico", NY: "New York",
  NC: "North Carolina", ND: "North Dakota", MP: "Northern Mariana Islands", OH: "Ohio", OK: "Oklahoma", OR: "Oregon",
  PA: "Pennsylvania", PR: "Puerto Rico", RI: "Rhode Island", SC: "South Carolina", SD: "South Dakota", TN: "Tennessee",
  TX: "Texas", UT: "Utah", VT: "Vermont", VI: "U.S. Virgin Islands", VA: "Virginia", WA: "Washington", WV: "West Virginia",
  WI: "Wisconsin", WY: "Wyoming",
};

export const TYPE_LABELS = {
  "Acute Care Hospitals": "Acute care", "Critical Access Hospitals": "Critical access", Psychiatric: "Psychiatric",
  Rehabilitation: "Rehabilitation", "Long-term": "Long-term care", Childrens: "Children's",
  "Rural Emergency Hospital": "Rural emergency", "Acute Care - Veterans Administration": "VA",
  "Acute Care - Department of Defense": "Military",
};

// The four results a hospital can show. "amber" is the old "blocked" and "unknown" together.
export const STATUS = {
  pass: { label: "Compliant", cls: "ok" },
  amber: { label: "Not machine readable", cls: "warn" },
  fail: { label: "Not compliant", cls: "bad" },
  exempt: { label: "Exempt", cls: "exempt" },
};

export const WEB_SOURCES = [
  ["web_system_rule", "Health-system rule"], ["web_wikidata", "Wikidata"], ["web_tpafs", "TPAFS/DoltHub"],
  ["web_sutton", "nathansutton"], ["web_osm", "OpenStreetMap"], ["web_inferred", "Inferred"],
  ["web_llm", "LLM"], ["web_claude", "Claude"], ["web_manual", "Manual"],
];

const ADDRESS_LIKE = /^\d+\s+\S.*\b(rd|road|st|street|ave|avenue|hwy|highway|dr|drive|blvd|ln|lane|way|pkwy|parkway)\.?\b/i;
const HIGH_CONFIDENCE = 80;
const MEDIUM_CONFIDENCE = 60;

const words = (s) => String(s ?? "").split(/\s+/).filter(Boolean);
export const confidenceLevel = (n) => (n >= HIGH_CONFIDENCE ? "high" : n >= MEDIUM_CONFIDENCE ? "medium" : "low");

function statusOf(r) {
  if (r.hpt_exempt === "True") return "exempt";
  if (r.txt_check === "pass") return "pass";
  if (r.txt_check === "fail") return "fail";
  return "amber";
}

function parseConfidence(value) {
  const text = String(value ?? "").trim();
  const n = Number(text);
  return text && Number.isFinite(n) ? n : null;
}

function fileOf(r, nameCase) {
  const size = parseFloat(r.mrf_size_mb);
  const locations = String(r.location_name ?? "").split(";").map((s) => s.trim()).filter(Boolean);
  return {
    locations, name: nameCase(locations.find((n) => !ADDRESS_LIKE.test(n))),
    sourceUrl: webUrl(r.source_page_url),
    rawUrl: r.mrf_url,
    url: webUrl(r.mrf_url),
    format: r.mrf_format || "",
    sizeMb: Number.isNaN(size) ? NaN : size,
    modified: r.mrf_last_modified || "",
    httpCode: String(r.mrf_http_status ?? "").split(".")[0],
    viaGet: /^GET/.test(r.mrf_check_method || ""),
    matchStatus: r.match_status || "",
    confidence: parseConfidence(r.confidence),
    raw: r,
  };
}

// One hospital per CCN. data.json has one row per price file, so the files of a hospital are its rows with a link.
export function buildHospitals(data) {
  const rows = data.rows.map((a) => Object.fromEntries(data.columns.map((c, i) => [c, a[i]])));
  const nameCase = makeNameCase(rows.map((r) => r.location_name));
  const byCcn = new Map();
  for (const r of rows) {
    if (!byCcn.has(r.ccn)) byCcn.set(r.ccn, { base: r, files: [] });
    if (r.mrf_url) byCcn.get(r.ccn).files.push(fileOf(r, nameCase));
  }
  return [...byCcn.values()].map(({ base: r, files }, id) => {
    const status = statusOf(r);
    const listed = files.find((f) => f.name)?.name || "";
    const eins = [...new Set((files.length ? files.map((f) => f.raw) : [r]).map((x) => x.ein).filter(Boolean))];
    const confidences = files.map((f) => f.confidence).filter((n) => n != null);
    const confidence = confidences.length ? Math.max(...confidences) : parseConfidence(r.confidence);
    const h = {
      id, ccn: r.ccn, name: nameCase(r.name), fileName: listed, posName: r.pos_name,
      state: r.state, city: r.city, address: r.address, zip: r.zip,
      type: r.facility_type, typeLabel: own(TYPE_LABELS, r.facility_type) || r.facility_type,
      ownership: r.ownership, beds: +r.beds || 0, campuses: +r.n_campuses || 0,
      system: r.system, owners: r.owners, publicParent: r.public_parent,
      status, reason: status === "exempt" ? r.exempt_note : r.txt_check_reason,
      // State psychiatric hospitals: exempt only if purely forensic (45 CFR 180.30(b)(3)), which public data does not show.
      // Their own result is kept; summarize() counts them on their own, outside the compliance share.
      mayBeExempt: r.hpt_exempt !== "True" && String(r.exempt_note).startsWith("possibly"),
      domain: r.hpt_txt_domain, accessIssue: r.hpt_txt_access_issue, source: r.hpt_txt_source, txtUrl: r.hpt_txt_url,
      matchStatus: r.match_status, confidence, eins, ein990: r.ein_990,
      npis: words(r.npis), npiSource: r.npi_source, careCompare: r.care_compare,
      osmId: /^(node|way|relation)\/\d+$/.test(r.osm_id) ? r.osm_id : "", wikidataId: /^Q\d+$/.test(r.wikidata_id) ? r.wikidata_id : "", files,
      webSources: WEB_SOURCES.map(([key, label]) => ({ label, domains: words(r[key]) })).filter((s) => s.domains.length),
      raw: r,
    };
    h.search = [h.name, h.fileName, h.posName, h.city, h.system, h.ccn, h.domain, ...h.eins, ...h.npis,
      ...files.flatMap((f) => f.locations)].join(" ").toLowerCase();
    return h;
  });
}

// EIN and FAC lists that data.json carries for choosing where an EIN links to.
export function ownerLists(data) {
  const e = data.exempt_eins;
  return { exempt: Array.isArray(e) ? Object.fromEntries(e.map((x) => [x, "full"])) : e || {}, fac: data.fac_audits || {} };
}

// Where an EIN should link: the best public source for that organization's finances.
export function einLink(ein, h, { exempt, fac }) {
  const type = own(exempt, ein);
  const audit = own(fac, ein);
  const propublica = `https://projects.propublica.org/nonprofits/organizations/${+ein.replace(/-/g, "")}`;
  const facUrl = audit && `https://app.fac.gov/dissemination/summary/${encodeURIComponent(audit[0])}`;
  const government = /^Government/.test(h.ownership || "") && !/Federal/.test(h.ownership || "");
  if (type === "full") return { url: propublica, title: `ProPublica Nonprofit Explorer: Form 990 filings for EIN ${ein}` };
  if (type === "government" || (!type && government)) {
    if (audit) return { url: facUrl, title: `Government entity (no Form 990 required). Federal Audit Clearinghouse: single audit with financial statements, ${audit[1]}` };
    if (type) return { url: propublica, dim: true, title: "Government entity: the IRS does not require a Form 990, so Nonprofit Explorer has no finances" };
    return { title: "Government entity: no Form 990 required, and no Federal single audit found for this EIN" };
  }
  if (type) {
    if (audit) return { url: facUrl, title: `EIN ${ein} files no full Form 990 (postcard or group return). Federal Audit Clearinghouse: single audit, ${audit[1]}` };
    return { url: propublica, dim: true, title: `EIN ${ein} files no full Form 990 (postcard or group return), so its Nonprofit Explorer page has no finances` };
  }
  if (h.publicParent) {
    const company = h.publicParent.replace(/,? (Inc|Corp|Corporation|Company, Inc)\.?$/i, "");
    return { url: `https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&type=10-K&company=${encodeURIComponent(company)}`, title: `Owned by ${h.publicParent}, a public company: its SEC filings (10-K) report this hospital's finances` };
  }
  if (audit) return { url: facUrl, title: `Federal Audit Clearinghouse: single audit, ${audit[1]}` };
  return { title: `Not a tax-exempt organization${h.owners ? `. Owners (CMS): ${h.owners}` : ""}` };
}

const emptyCounts = () => ({ total: 0, pass: 0, amber: 0, fail: 0, exempt: 0, mayBeExempt: 0 });
const withShare = (c) => {
  const covered = c.total - c.exempt - c.mayBeExempt;
  return { ...c, covered, pct: covered ? c.pass / covered : 0 };
};

// Counts for the nation and for each state. Exempt and possibly exempt hospitals are counted but are not part of the share.
export function summarize(hospitals) {
  const nation = emptyCounts();
  const states = {};
  for (const h of hospitals) {
    const s = (states[h.state] ??= emptyCounts());
    for (const c of [nation, s]) { c.total++; c[h.mayBeExempt ? "mayBeExempt" : h.status]++; }
  }
  return {
    nation: withShare(nation),
    states: Object.fromEntries(Object.entries(states).map(([abbr, c]) => [abbr, { abbr, name: own(STATE_NAMES, abbr) || abbr, ...withShare(c) }])),
  };
}

// The CSV download: one row per price file (one row for a hospital without any), with the fields below.
const EXPORT_COLUMNS = ["ccn", "name", "cms_name", "pos_name", "facility_type", "exempt_note", "address", "city", "state", "zip", "beds", "system", "txt_check", "txt_check_reason", "hpt_txt_domain", "hpt_txt_url", "hpt_txt_access_issue", "confidence", "match_status", "location_name", "source_page_url", "mrf_url", "mrf_format", "mrf_size_mb", "mrf_last_modified", "mrf_http_status", "mrf_check_method", "mrf_access_issue", "has_contact", "ein", "ein_990", "npi", "npis", "npi_source", "owners", "public_parent"];
const PER_FILE = new Set(["hpt_txt_domain", "hpt_txt_url", "hpt_txt_access_issue", "location_name", "source_page_url", "mrf_url", "mrf_format", "mrf_size_mb", "mrf_last_modified", "mrf_http_status", "mrf_check_method", "mrf_access_issue", "has_contact", "match_status", "confidence", "ein", "npi"]);

export function exportRows(hospitals) {
  const rows = [EXPORT_COLUMNS];
  for (const h of hospitals) {
    const shared = { ...h.raw, cms_name: h.raw.name, ein: h.eins.join(" "), npis: h.npis.join(" "), confidence: h.confidence ?? "" };
    for (const f of h.files.length ? h.files : [null]) {
      shared.name = f?.name || h.name;
      rows.push(EXPORT_COLUMNS.map((k) => (f && PER_FILE.has(k) ? f.raw[k] : shared[k])));
    }
  }
  return rows;
}
