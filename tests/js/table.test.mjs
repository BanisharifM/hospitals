import test from "node:test";
import assert from "node:assert/strict";
import { buildHospitals, ownerLists } from "../../assets/js/model.js";
import { COLUMNS, tableHtml, cardsHtml, defaultColumns } from "../../assets/js/table.js";
import { drawerHtml } from "../../assets/js/drawer.js";
import fs from "node:fs";
import { defaultQuery, sortHospitals } from "../../assets/js/query.js";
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
  assert.ok(html.indexOf("11-1111111") < html.indexOf("990:"));
  assert.ok(html.includes("22-2222222"));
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

test("confidence follows the linked file in the table and each file in the drawer", () => {
  const hs = buildHospitals(dataOf([row({ mrf_url: "https://example.org/1", confidence: "35" }),
    row({ mrf_url: "https://example.org/2", confidence: "95" }),
    row({ ccn: "2", mrf_url: "https://example.org/3", confidence: "60" })]));
  const cell = COLUMNS.find((c) => c.key === "confidence");
  assert.match(cell.cell(hs[0]), />35</);
  assert.equal(sortHospitals(hs, { sortKey: "confidence", sortDir: -1 })[0].ccn, "2");
  const [, first, second] = drawerHtml(hs[0], ctx).split('class="file-card"');
  assert.match(first, /Confidence<\/dt><dd>35/);
  assert.match(second, /Confidence<\/dt><dd>95/);
  assert.match(second, /best.*confidence/i);
});

test("a missing listing does not mark the selected website as successfully read", () => {
  const [missing] = buildHospitals(dataOf([row({ web_manual: "example.org", hpt_txt_found: "False", hpt_txt_access_issue: "HTTP 404" })]));
  const html = drawerHtml(missing, ctx);
  assert.ok(html.includes('<li class="selected">Selected: Manual: example.org'));
  assert.ok(!html.includes('<li class="read">'));
});

test("compliance explanations distinguish a usable link from a confirmed missing file", () => {
  assert.match(drawerHtml({ ...h, status: "pass" }, ctx), /usable price file link/);
  assert.match(drawerHtml({ ...h, status: "fail" }, ctx), /every.*404 or 410/);
});

test("compact density does not hide the file identity warning", () => {
  const css = fs.readFileSync(new URL("../../assets/css/home.css", import.meta.url), "utf8");
  assert.doesNotMatch(css, /\.compact\s+\.h-note\s*\{[^}]*display:\s*none/);
});

test("a linked file scoring zero sorts ahead of rows without a linked score", () => {
  const hs = buildHospitals(dataOf([row({ ccn: "1", confidence: "90" }),
    row({ ccn: "2", mrf_url: "https://example.org/zero", confidence: "0" }),
    row({ ccn: "3", mrf_url: "https://example.org/unknown" })]));
  const cell = COLUMNS.find((c) => c.key === "confidence");
  assert.match(cell.cell(hs[1]), />0</);
  assert.ok(drawerHtml(hs[1], ctx).includes("<strong>0</strong>/100 best match confidence"));
  assert.ok(!drawerHtml(hs[2], ctx).includes("best match confidence"));
  assert.equal(cell.cell(hs[0]), cell.cell(hs[2]));
  assert.equal(sortHospitals(hs, { sortKey: "confidence", sortDir: -1 })[0].ccn, "2");
});
