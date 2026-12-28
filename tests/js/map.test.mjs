import test from "node:test";
import assert from "node:assert/strict";
import { createMap } from "../../assets/js/map.js";

test("Hawaii keeps a dark label and its tooltip follows each paint", () => {
  const toggles = [];
  const value = {};
  const label = { dataset: { lbl: "HI" }, querySelector: () => value,
    classList: { toggle(key, enabled) { toggles.push([key, enabled]); } } };
  const svg = Object.assign(new EventTarget(), { closest: () => ({ dataset: { st: "HI" } }),
    querySelector: () => ({ setAttribute() {} }), querySelectorAll: (s) => s === "[data-lbl]" ? [label] : [] });
  const box = { getBoundingClientRect: () => ({}), classList: { toggle() {} } };
  const tip = { classList: { add() {} }, style: {} };
  const paint = createMap({ svg, box, tip, states: [{ abbr: "HI", cx: 1, cy: 1 }] });
  assert.match(svg.innerHTML, /class="lbl" data-lbl="HI"/);
  for (const [metric, total, selected] of [["pct", 200, ""], ["count", 210, "HI"]]) {
    paint(metric, { HI: { name: "Hawaii", pct: 1, total } }, selected);
    assert.equal(value.textContent, metric === "pct" ? "100%" : "210");
    svg.dispatchEvent(new Event("focusin"));
    assert.ok(tip.innerHTML.includes(`<dd>${total}</dd>`));
    assert.ok(tip.innerHTML.includes(selected ? "Click to clear" : "Click to filter"));
  }
  assert.deepEqual(toggles, [["hi", false], ["hi", false]]);
});
