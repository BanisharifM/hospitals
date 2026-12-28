// Builds a small data.json-shaped object for the tests.
export const COLUMNS = ["ccn", "name", "pos_name", "address", "city", "state", "zip", "facility_type", "ownership", "beds", "n_campuses", "system", "hpt_exempt", "exempt_note", "web_claude", "web_manual", "web_system_rule", "web_wikidata", "wikidata_id", "web_tpafs", "web_sutton", "web_osm", "osm_id", "web_inferred", "web_llm", "hpt_txt_domain", "hpt_txt_found", "hpt_txt_source", "hpt_txt_access_issue", "location_name", "source_page_url", "mrf_url", "hpt_txt_url", "mrf_format", "mrf_size_mb", "mrf_last_modified", "mrf_last_updated_on", "mrf_last_updated_on_iso", "mrf_http_status", "mrf_check_method", "mrf_access_issue", "has_contact", "ein", "npi", "match_status", "match_score", "confidence", "confidence_level", "txt_check", "txt_check_reason", "checked_at", "ein_990", "owners", "public_parent", "npis", "npi_source", "care_compare"];

const DEFAULTS = { ccn: "010001", name: "Example Hospital", city: "Springfield", state: "IL", zip: "62701", facility_type: "Acute Care Hospitals", ownership: "Voluntary non-profit - Private", beds: "100", n_campuses: "1", hpt_exempt: "False", txt_check: "pass", txt_check_reason: "listed in example.org/cms-hpt.txt", hpt_txt_domain: "example.org" };

export function row(over = {}) {
  for (const key of Object.keys(over)) {
    if (!COLUMNS.includes(key)) throw new Error(`Unknown fixture column: ${key}`);
  }
  return Object.assign({}, Object.fromEntries(COLUMNS.map((c) => [c, ""])), DEFAULTS, over);
}
export const dataOf = (rows, extra = {}) => ({ columns: COLUMNS, rows: rows.map((r) => COLUMNS.map((c) => r[c])), exempt_eins: {}, fac_audits: {}, ...extra });
