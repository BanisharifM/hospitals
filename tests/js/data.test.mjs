import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { buildHospitals, summarize, STATE_NAMES } from "../../assets/js/model.js";
import { filterHospitals, defaultQuery } from "../../assets/js/query.js";

const data = JSON.parse(readFileSync(new URL("../../data.json", import.meta.url), "utf8"));
const hospitals = buildHospitals(data);

test("the real data.json builds one hospital per CCN", () => {
  assert.equal(new Set(hospitals.map((h) => h.ccn)).size, hospitals.length);
  assert.ok(hospitals.length > 5000);
  assert.ok(hospitals.every((h) => h.ccn && h.name && h.state));
});

test("every state in the data has a name, and the statuses add up", () => {
  const { nation, states } = summarize(hospitals);
  for (const abbr of Object.keys(states)) assert.ok(STATE_NAMES[abbr], abbr);
  assert.equal(nation.pass + nation.amber + nation.fail + nation.exempt + nation.mayBeExempt, nation.total);
  // The default table hides exempt hospitals but shows possibly exempt ones with their own result (#18).
  assert.equal(filterHospitals(hospitals, defaultQuery()).length, nation.covered + nation.mayBeExempt);
});

function assertFullWebUrl(url) {
  assert.match(url, /^https?:\/\/[^/\\?#\s]/i);
  assert.ok(new URL(url).hostname);
}

test("price file validation requires an explicit web address but permits spaces in paths", () => {
  for (const url of ["https://?", "https:///example.org", "https:example.org", "ftp://example.org", "https://example.org:bad"]) {
    assert.throws(() => assertFullWebUrl(url), url);
  }
  assertFullWebUrl("http://example.org/a b.csv");
});

test("no price-file link reaches the page unless it is a full http(s) link", () => {
  for (const f of hospitals.flatMap((h) => h.files)) if (f.url !== "") assertFullWebUrl(f.url);
});
