import test from "node:test";
import assert from "node:assert/strict";
import { createMap } from "../../assets/js/map.js";

test("the tooltip moves without rebuilding unchanged content", () => {
  const svg = { addEventListener(type, fn) { this[type] = fn; }, querySelectorAll: () => [],
    querySelector: () => ({ setAttribute() {} }) };
  const box = { getBoundingClientRect: () => ({ left: 0, top: 0, width: 500, height: 500 }), classList: { toggle() {} } };
  const html = [];
  const tip = { set innerHTML(value) { html.push(value); }, style: {}, classList: { add() {}, remove() {} } };
  const paint = createMap({ svg, box, tip, states: [] });
  const move = (st, x) => svg.pointermove({ target: { closest: () => ({ dataset: { st } }) },
    pointerType: "mouse", clientX: x, clientY: 10 });
  const state = { name: "Alabama", pct: 0.5, total: 2 };
  const stats = { AL: state, FL: { ...state, name: "Florida" } };
  paint("pct", stats, "");
  move("AL", 10);
  move("AL", 20);
  assert.equal(tip.style.left, "34px");
  assert.equal(html.length, 1);
  move("FL", 20);
  assert.match(html.at(-1), /Florida/);
  paint("pct", stats, "FL");
  move("FL", 20);
  assert.match(html.at(-1), /clear the filter/);
  paint("pct", { ...stats, FL: { ...stats.FL, pct: 1 } }, "FL");
  move("FL", 20);
  assert.match(html.at(-1), /100%/);
});
