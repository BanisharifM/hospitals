import test, { before } from "node:test";
import assert from "node:assert/strict";
import { dataOf, row } from "./fixture.mjs";

const elements = new Map();
function element(selector) {
  if (!elements.has(selector)) elements.set(selector, {
    innerHTML: "", dataset: {}, classList: { toggle() {} },
    querySelector: element, querySelectorAll: () => [], setAttribute() {},
    addEventListener(event, fn) { this[event] = fn; },
    getBoundingClientRect: () => ({ top: 100 }),
  });
  return elements.get(selector);
}
const media = element("media");
const density = element("compact");
const catalog = element("#catalog");
const clickTarget = (selector, dataset) => ({ target: { closest: (s) => s === selector ? { dataset } : null } });
let url;
const NativeCollator = Intl.Collator;
let comparisons = 0;
before(async () => {
  globalThis.document = { ...element("document"), querySelectorAll: (s) => s === "#density button" ? [density] : [] };
  globalThis.location = { pathname: "/", search: "" };
  globalThis.history = { replaceState(a, b, value) { url = value; } };
  globalThis.matchMedia = (q) => { assert.match(q, /max-width:\s*760px/); return media; };
  globalThis.scrollY = 0;
  globalThis.fetch = async (url) => ({ ok: true, json: () => url === "data.json"
    ? dataOf([row({ name: "Example Hospital 10", mrf_url: "https://example.org/a", mrf_size_mb: "2" }),
      row({ ccn: "000002", name: "Example Hospital 9", mrf_url: "https://example.org/b", mrf_size_mb: "20" }),
      ...Array.from({ length: 49 }, (_, i) => row({ ccn: String(100 + i), name: `West Hospital ${i}` }))], { totals: {}, generated_at: "2026-01-01" }) : [] });
  Intl.Collator = class {
    constructor(...args) {
      const collator = new NativeCollator(...args);
      this.compare = (a, b) => { comparisons++; return collator.compare(a, b); };
    }
  };
  try {
    await import("../../assets/js/home.js");
  } finally {
    Intl.Collator = NativeCollator;
  }
  await new Promise((resolve) => setImmediate(resolve));
});

const order = () => [...element("#tbl").innerHTML.matchAll(/<tr data-open="(\d+)"/g)].map((m) => Number(m[1]));

test("the comparison counter preserves numeric ordering and restores Intl", () => {
  assert.deepEqual(order().slice(0, 2), [1, 0]);
  assert.equal(Intl.Collator, NativeCollator);
});

test("size initially sorts largest first and toggles on a second click", () => {
  catalog.click(clickTarget("[data-sort]", { sort: "size" }));
  assert.match(url, /size%3Adesc/);
  assert.deepEqual(order().slice(0, 2), [1, 0]);
  catalog.click(clickTarget("[data-sort]", { sort: "size" }));
  assert.match(url, /size%3Aasc/);
  assert.deepEqual(order().slice(0, 2), [0, 1]);
});

test("selecting a mobile sort starts in the direction for its key", () => {
  element("#m-sort").change({ target: { value: "beds" } });
  assert.match(url, /beds%3Adesc/);
  element("#m-sort").change({ target: { value: "name" } });
  assert.equal(url, "/");
});

test("presentation changes reuse sorted results", () => {
  const before = comparisons;
  assert.ok(before > 0);
  catalog.click(clickTarget("[data-page]", { page: "1" }));
  catalog.change({ target: { id: "psize", value: "25" } });
  density.click();
  element("#cols-panel").change({ target: { matches: () => true, checked: true, value: "ein" } });
  element("#cols-panel").click(clickTarget("[data-cols]", { cols: "reset" }));
  assert.equal(comparisons, before);
});

test("the breakpoint switches layouts using the current matches", () => {
  assert.match(element("#tbl").innerHTML, /Example Hospital/);
  assert.equal(element("#cards").innerHTML, "");
  media.matches = true;
  media.change();
  assert.match(element("#cards").innerHTML, /Example Hospital/);
  element("#f-type").change({ target: { value: "Other" } });
  assert.match(element("#cards").innerHTML, /No hospitals/);
  assert.doesNotMatch(element("#tbl").innerHTML, /No hospitals/);
  media.matches = false;
  media.change();
  assert.match(element("#tbl").innerHTML, /No hospitals/);
});
