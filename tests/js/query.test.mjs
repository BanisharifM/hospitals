import test from "node:test";
import assert from "node:assert/strict";
import { buildHospitals } from "../../assets/js/model.js";
import { parseQuery, toSearch, filterHospitals, sortHospitals, typeOptions, defaultQuery } from "../../assets/js/query.js";
import { row, dataOf } from "./fixture.mjs";

const hospitals = buildHospitals(dataOf([
  row({ ccn: "1", name: "ALPHA MEDICAL", state: "IL", txt_check: "pass", beds: "300", mrf_url: "https://a.org/1", mrf_size_mb: "5.0", ein: "11-1111111" }),
  row({ ccn: "2", name: "BETA HOSPITAL", state: "IL", txt_check: "fail", beds: "50", hpt_txt_domain: "" }),
  row({ ccn: "3", name: "GAMMA CENTER", state: "TX", txt_check: "blocked", beds: "", facility_type: "Psychiatric" }),
  row({ ccn: "4", name: "DELTA VA", state: "TX", hpt_exempt: "True", facility_type: "Acute Care - Veterans Administration", exempt_note: "exempt: federal (VA)" }),
]));
const view = (over) => ({ ...defaultQuery(), ...over });
const names = (list) => list.map((h) => h.name);

test("the address query round-trips and ignores values it does not know", () => {
  const q = parseQuery("?q=heart&state=tx&check=amber&web=known&sort=beds:desc");
  assert.deepEqual([q.q, q.state, q.check, q.web, q.sortKey, q.sortDir], ["heart", "TX", "amber", "known", "beds", -1]);
  assert.deepEqual(parseQuery(toSearch(q)), q);
  const bad = parseQuery("?state=Texas&check=bogus&web=maybe&sort=drop table:asc");
  assert.deepEqual([bad.state, bad.check, bad.web, bad.sortKey], ["", "", "", "name"]);
  assert.equal(toSearch(defaultQuery()), "");
});

test("check=exempt and exempt=1 show the exempt hospitals", () => {
  assert.equal(parseQuery("?check=exempt").exclExempt, false);
  assert.equal(parseQuery("?exempt=1").exclExempt, false);
  assert.equal(parseQuery("").exclExempt, true);
  assert.equal(toSearch(parseQuery("?check=exempt")), "?check=exempt");
});

test("exempt hospitals are hidden unless asked for, and compliance filters never include them", () => {
  assert.deepEqual(names(filterHospitals(hospitals, view())), ["Alpha Medical", "Beta Hospital", "Gamma Center"]);
  assert.equal(filterHospitals(hospitals, view({ exclExempt: false })).length, 4);
  assert.deepEqual(names(filterHospitals(hospitals, view({ check: "exempt", exclExempt: false }))), ["Delta VA"]);
  assert.deepEqual(names(filterHospitals(hospitals, view({ check: "pass", exclExempt: false }))), ["Alpha Medical"]);
  assert.deepEqual(names(filterHospitals(hospitals, view({ check: "amber" }))), ["Gamma Center"]);
});

test("state, type, website and search filters", () => {
  assert.deepEqual(names(filterHospitals(hospitals, view({ state: "TX" }))), ["Gamma Center"]);
  assert.deepEqual(names(filterHospitals(hospitals, view({ type: "Psychiatric" }))), ["Gamma Center"]);
  assert.deepEqual(names(filterHospitals(hospitals, view({ web: "unknown" }))), ["Beta Hospital"]);
  assert.deepEqual(names(filterHospitals(hospitals, view({ web: "known" }))), ["Alpha Medical", "Gamma Center"]);
  assert.deepEqual(names(filterHospitals(hospitals, view({ q: "11-1111111" }))), ["Alpha Medical"]);
  assert.deepEqual(names(filterHospitals(hospitals, view({ q: "BETA" }))), ["Beta Hospital"]);
});

test("the website filter does not hide exempt hospitals that are shown", () => {
  assert.ok(filterHospitals(hospitals, view({ web: "unknown", exclExempt: false })).some((h) => h.status === "exempt"));
});

test("sorting puts empty values last in both directions and breaks ties by state then name", () => {
  const asc = sortHospitals(hospitals, view({ sortKey: "beds", sortDir: 1 }));
  assert.equal(asc[0].name, "Beta Hospital");
  assert.equal(asc.at(-1).name, "Gamma Center");
  const desc = sortHospitals(hospitals, view({ sortKey: "beds", sortDir: -1 }));
  assert.equal(desc[0].name, "Alpha Medical");
  assert.equal(desc.at(-1).name, "Gamma Center");
  assert.deepEqual(names(sortHospitals(hospitals, view({ sortKey: "status", sortDir: 1 }))).slice(0, 2), ["Alpha Medical", "Gamma Center"]);
});

test("sorting does not change the input list", () => {
  const before = names(hospitals);
  sortHospitals(hospitals, view({ sortKey: "beds", sortDir: -1 }));
  assert.deepEqual(names(hospitals), before);
});

test("type options leave out types only exempt hospitals have, until they are shown", () => {
  assert.deepEqual(typeOptions(hospitals, true), ["Acute Care Hospitals", "Psychiatric"]);
  assert.ok(typeOptions(hospitals, false).includes("Acute Care - Veterans Administration"));
});

test("equal values are ordered by state, then by name", () => {
  const tied = buildHospitals(dataOf([
    row({ ccn: "1", name: "ZED HOSPITAL", state: "AL", beds: "100" }), row({ ccn: "2", name: "ABLE HOSPITAL", state: "TX", beds: "100" }),
    row({ ccn: "3", name: "BAKER HOSPITAL", state: "AL", beds: "100" }),
  ]));
  assert.deepEqual(names(sortHospitals(tied, view({ sortKey: "beds" }))), ["Baker Hospital", "Zed Hospital", "Able Hospital"]);
});

test("inherited object names are not sort keys", () => {
  for (const key of ["__proto__", "hasOwnProperty", "valueOf", "constructor"]) assert.equal(parseQuery(`?sort=${key}:asc`).sortKey, "name", key);
});
