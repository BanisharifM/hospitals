import test from "node:test";
import assert from "node:assert/strict";
import { buildHospitals, ownerLists } from "../../assets/js/model.js";
import { COLUMNS, tableHtml, cardsHtml, defaultColumns } from "../../assets/js/table.js";
import { defaultQuery } from "../../assets/js/query.js";
import { row, dataOf } from "./fixture.mjs";

const lists = ownerLists({});
const hostile = '"><img src=x onerror=alert(1)>';
const [h] = buildHospitals(dataOf([row({
  name: hostile, city: hostile, ein: "11-1111111", ein_990: "22-2222222", mrf_url: "javascript:alert(1)", source_page_url: "https:www.x.org",
  location_name: hostile, hpt_txt_domain: "example.org", txt_check: "fail", txt_check_reason: hostile, hpt_txt_access_issue: hostile,
})]));
const ctx = { q: "", lists };

test("hospital-written text is escaped in every table cell and card", () => {
  const html = tableHtml([h], COLUMNS, defaultQuery(), ctx) + cardsHtml([h], ctx);
  assert.ok(!html.includes("<img"), "an element came through");
  assert.ok(!/href="javascript:/i.test(html));
  assert.ok(html.includes("&lt;img"));
});

test("the table keeps its caption, and a link that is not a web address is shown as unusable", () => {
  const html = tableHtml([h], COLUMNS, defaultQuery(), ctx);
  assert.ok(html.startsWith("<caption"));
  assert.ok(html.includes("link unusable"));
});

test("the EIN column lists the Form 990 filer after the hospital's own EINs", () => {
  const ein = COLUMNS.find((c) => c.key === "ein");
  const html = ein.cell(h, ctx);
  const hospital = html.indexOf("11-1111111");
  const filer = html.indexOf("22-2222222");
  assert.ok(hospital >= 0 && filer >= 0);
  assert.ok(hospital < html.indexOf("990:") && html.indexOf("990:") < filer);
  assert.ok(!ein.cell({ ...h, ein990: "11-1111111" }, ctx).includes("990:"));
});

test("the default columns are a subset the Columns menu can switch", () => {
  const keys = new Set(COLUMNS.map((c) => c.key));
  assert.ok(defaultColumns().every((k) => keys.has(k)));
  assert.equal(keys.size, COLUMNS.length);
});

test("search text is highlighted without letting markup through", () => {
  const [a] = buildHospitals(dataOf([row({ name: "ALPHA <B>HOSPITAL" })]));
  const html = tableHtml([a], COLUMNS, defaultQuery(), { q: "<b>", lists });
  assert.ok(html.includes("<mark>&lt;B&gt;</mark>"));
});
