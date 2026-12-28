import test from "node:test";
import assert from "node:assert/strict";
import { row, dataOf } from "./fixture.mjs";

class Element extends EventTarget {
  classList = { toggle() {} };
  querySelectorAll() { return []; }
  querySelector() { return new Element(); }
  setAttribute() {}
  getBoundingClientRect() { return { top: 100 }; }
}

test("search state survives control synchronization before the delayed render", async (t) => {
  const elements = new Map();
  const $ = (id) => {
    if (!elements.has(id)) elements.set(id, new Element());
    return elements.get(id);
  };
  const data = dataOf([...Array.from({ length: 51 }, (_, i) => row({ ccn: String(i), name: "Target hospital" })), row({ ccn: "51", name: "Other" }),
    row({ ccn: "52", facility_type: "VA", hpt_exempt: "True" })], { totals: {} });
  globalThis.document = Object.assign(new Element(), { querySelector: $ });
  globalThis.location = { search: "?exempt=1&type=VA", pathname: "/" };
  globalThis.scrollY = 0;
  let renders = 0;
  globalThis.history = { replaceState() { renders++; } };
  t.mock.method(globalThis, "fetch", async (url) => ({ ok: true, json: () => url === "data.json" ? data : [] }));
  await import("../../assets/js/home.js");
  await new Promise(setImmediate);
  assert.match($("#f-type").innerHTML, />VA</);
  $("#active-row").closest = () => ({ dataset: { chip: "all" } });
  $("#active-row").dispatchEvent(new Event("click"));
  assert.doesNotMatch($("#f-type").innerHTML, />VA</);

  $("#catalog").closest = (selector) => selector === "[data-page]" && { dataset: { page: "2" } };
  $("#catalog").dispatchEvent(new Event("click"));
  assert.match($("#pager").innerHTML, /51–52 of 52/);
  t.mock.timers.enable({ apis: ["setTimeout"] });
  const before = renders;
  $("#q").value = "Target";
  $("#q").dispatchEvent(new Event("input"));
  assert.equal(renders, before);
  // Sorting redraws the current page without resetting it.
  $("#m-dir").dispatchEvent(new Event("click"));
  assert.match($("#pager").innerHTML, /1–50 of 51/);
  $("#f-exempt").dispatchEvent(new Event("change"));
  assert.equal($("#q").value, "Target");
  $("#tbl").innerHTML = "";
  const synchronized = renders;
  t.mock.timers.runAll();
  assert.equal(renders, synchronized + 1);
  assert.match($("#tbl").innerHTML, /<mark>Target<\/mark> Hospital/i);
  assert.match($("#pager").innerHTML, /1–50 of 51/);
});
