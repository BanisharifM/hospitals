import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { dataOf, row } from "./fixture.mjs";
import { createMap, legendHtml } from "../../assets/js/map.js";

function draw(pct, metric = "pct") {
  const node = { style: {}, dataset: { st: "UT", lbl: "UT" }, classList: { toggle() {}, add() {} },
    setAttribute(k, v) { this[k] = v; }, querySelector() { return this; }, closest() { return this; } };
  const svg = { querySelectorAll: (q) => q === "g.callout" ? [] : [node], querySelector: () => node,
    addEventListener(k, fn) { this[k] = fn; } };
  const tip = { style: {}, classList: node.classList };
  const paint = createMap({ svg, box: { classList: node.classList, getBoundingClientRect: () => ({}) }, tip, states: [] });
  paint(metric, { UT: { name: "Utah", pct, covered: pct === null ? 0 : 200, total: 200 } }, "");
  svg.focusin({ target: node });
  return { node, tip };
}

test("an exempt only state has counts but no compliance rate", () => {
  const { node, tip } = draw(null);
  assert.equal(node.style.fill, "var(--m-none)");
  assert.ok(legendHtml("pct").includes(`background:${node.style.fill}"></i><em>Not applicable</em>`));
  assert.doesNotMatch(legendHtml("count"), /Not applicable/);
  assert.equal(node.textContent, "Not applicable");
  assert.match(node["aria-label"], /Not applicable.*200 hospitals/);
  assert.doesNotMatch(node["aria-label"], /compliant|%/);
  assert.match(tip.innerHTML, /Not applicable/);
  assert.doesNotMatch(tip.innerHTML, /tip-unit/);
  assert.doesNotMatch(tip.innerHTML, /%/);
  assert.equal(draw(null, "count").node.textContent, "200");
  assert.equal(draw(0).node.textContent, "0%");
});

test("the percentage label selects its own legend band", () => {
  for (const [pct, label, bin] of [[179 / 200, "90%", 4], [0.894, "89%", 3]]) {
    const { node } = draw(pct);
    assert.equal(node.textContent, label);
    assert.equal(node.style.fill, `var(--m${bin})`);
  }
});

test("map descriptions apply to both metric selections", () => {
  const html = readFileSync(new URL("../../index.html", import.meta.url), "utf8");
  assert.doesNotMatch(html, /The number is the percent compliant|aria-label="Map[^"]*shaded by share/i);
});


test("summaries do not report a rate when no hospital is covered", async (t) => {
  for (const key of ["document", "history", "location", "fetch"]) {
    const original = Object.getOwnPropertyDescriptor(globalThis, key);
    t.after(() => {
      if (original) Object.defineProperty(globalThis, key, original);
      else delete globalThis[key];
    });
  }
  const nodes = new Map();
  function element(selector) {
    if (!nodes.has(selector)) nodes.set(selector, { querySelector: element, querySelectorAll: () => [],
      classList: { toggle() {} }, setAttribute() {}, addEventListener(k, fn) { this[k] = fn; } });
    return nodes.get(selector);
  }
  globalThis.document = element("document");
  globalThis.history = { replaceState() {} };
  globalThis.location = { search: "", pathname: "/" };
  const data = dataOf([row({ state: "UT", hpt_exempt: "True" })], { totals: {} });
  globalThis.fetch = async (url) => ({ ok: true, json: () => url === "data.json" ? data : [] });
  await import("../../assets/js/home.js");
  await new Promise(setImmediate);
  assert.match(element("#kpis").innerHTML, /Compliant<\/dt><dd>Not applicable/);
  assert.match(element("#summary").innerHTML, /United States.*Not applicable/s);
  element("#state-pick").change({ target: { value: "UT" } });
  assert.match(element("#summary").innerHTML, /Utah.*Not applicable/s);
  assert.doesNotMatch(element("#summary").innerHTML, />0%/);
});
