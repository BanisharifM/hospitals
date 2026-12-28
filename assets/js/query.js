// The table's search, filters and sort order: what they mean, how they filter hospitals, and how they
// are kept in the page address so a link reproduces the same view. Pure: no DOM.

const CHECKS = ["pass", "amber", "fail", "exempt"];
const WEBS = ["known", "unknown"];
const STATUS_ORDER = { pass: 0, amber: 1, fail: 2, exempt: 3 };

// What each sortable column sorts by. An empty value sorts last in both directions.
export const SORTERS = {
  name: (h) => h.name,
  status: (h) => STATUS_ORDER[h.status],
  ccn: (h) => h.ccn,
  ein: (h) => h.eins[0] || "",
  npi: (h) => h.npis[0] || "",
  type: (h) => h.typeLabel,
  ownership: (h) => h.ownership,
  beds: (h) => h.beds || "",
  campuses: (h) => h.campuses || "",
  system: (h) => h.system,
  owners: (h) => h.owners,
  parent: (h) => h.publicParent,
  web: (h) => h.domain,
  files: (h) => h.files.length || "",
  size: (h) => (Number.isNaN(h.files[0]?.sizeMb) ? "" : h.files[0]?.sizeMb ?? ""),
  modified: (h) => h.files[0]?.modified || "",
  confidence: (h) => h.confidence || "",
  match: (h) => h.matchStatus,
  pos: (h) => h.posName,
};
const NUMERIC = new Set(["beds", "campuses", "files", "size", "confidence"]);

export const initialSortDir = (key) => NUMERIC.has(key) ? -1 : 1;

export const defaultQuery = () => ({ q: "", state: "", type: "", check: "", web: "", exclExempt: true, sortKey: "name", sortDir: 1 });

export function parseQuery(search) {
  const p = new URLSearchParams(search);
  const query = defaultQuery();
  query.q = (p.get("q") || "").trim();
  const state = (p.get("state") || "").toUpperCase();
  if (/^[A-Z]{2}$/.test(state)) query.state = state;
  query.type = p.get("type") || "";
  if (CHECKS.includes(p.get("check"))) query.check = p.get("check");
  if (WEBS.includes(p.get("web"))) query.web = p.get("web");
  if (p.get("exempt") === "1" || query.check === "exempt") query.exclExempt = false;
  const [key, dir] = (p.get("sort") || "").split(":");
  if (Object.hasOwn(SORTERS, key)) { query.sortKey = key; query.sortDir = dir === "desc" ? -1 : 1; }
  return query;
}

export function toSearch(query) {
  const base = defaultQuery();
  const p = new URLSearchParams();
  for (const k of ["q", "state", "type", "check", "web"]) if (query[k]) p.set(k, query[k]);
  if (!query.exclExempt && query.check !== "exempt") p.set("exempt", "1");
  if (query.sortKey !== base.sortKey || query.sortDir !== base.sortDir) p.set("sort", `${query.sortKey}:${query.sortDir > 0 ? "asc" : "desc"}`);
  const s = p.toString();
  return s ? "?" + s : "";
}

export function filterHospitals(list, query) {
  const q = query.q.toLowerCase();
  return list.filter((h) => {
    if (query.state && h.state !== query.state) return false;
    if (query.type && h.type !== query.type) return false;
    const exempt = h.status === "exempt";
    if (exempt) {
      if (query.exclExempt || (query.check && query.check !== "exempt")) return false;
    } else if (query.check && h.status !== query.check) {
      return false;
    }
    if (query.web && !exempt && (query.web === "known") !== Boolean(h.domain)) return false;
    return !q || h.search.includes(q);
  });
}

const collator = new Intl.Collator("en", { sensitivity: "base", numeric: true });
const isEmpty = (v) => v === "" || v == null;

export function sortHospitals(list, { sortKey, sortDir }) {
  const get = SORTERS[sortKey];
  const numeric = NUMERIC.has(sortKey);
  const compare = (x, y) => (numeric && !isEmpty(x) && !isEmpty(y) ? x - y : collator.compare(String(x), String(y)));
  return [...list].sort((a, b) => {
    const x = get(a);
    const y = get(b);
    if (isEmpty(x) || isEmpty(y)) {
      if (isEmpty(x) !== isEmpty(y)) return isEmpty(x) ? 1 : -1;
    } else {
      const c = compare(x, y) * sortDir;
      if (c) return c;
    }
    return collator.compare(a.state, b.state) || collator.compare(a.name, b.name);
  });
}

// Hospital types to offer in the filter. With exempt hospitals hidden, leave out types only they have.
export const typeOptions = (list, exclExempt) =>
  [...new Set(list.filter((h) => !(exclExempt && h.status === "exempt")).map((h) => h.type))].filter(Boolean).sort();
