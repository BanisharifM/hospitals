import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..", "..");
const homeSrc = fs.readFileSync(path.join(root, "assets", "js", "home.js"), "utf8");

test("search input updates view.query.q immediately before debounce timer", () => {
  const match = /\$\("#q"\)\.addEventListener\("input",\s*\(e\)\s*=>\s*\{([\s\S]*?)\}\);/.exec(homeSrc);
  assert.ok(match, "#q input listener not found");
  const body = match[1];
  const assignIdx = body.indexOf("view.query.q");
  const timeoutIdx = body.indexOf("setTimeout");
  assert.ok(assignIdx !== -1 && timeoutIdx !== -1 && assignIdx < timeoutIdx,
    "view.query.q must be assigned synchronously before setTimeout()");
});

test("pager arrows have stable focus targets distinct from numbered buttons", () => {
  const pager = homeSrc.match(/function renderPager\(pages\) \{[\s\S]*?\n\}/)[0];
  const focus = homeSrc.match(/function focusSelector\(el\) \{[\s\S]*?\n\}/)[0];
  const target = Function(`${focus}; return focusSelector`)();
  const restore = homeSrc.match(/function keepFocus\(render, fallback\) \{[\s\S]*?\n\}/)[0];
  const selectors = (page) => {
    const el = {};
    Function("$", "view", "current", "fmt", "PAGE_SIZES", "ICONS", `${pager}; renderPager(3)`)(() => el, { page, size: 1 }, [1, 2, 3], String, [1], {});
    return [...el.innerHTML.matchAll(/<button ([^>]+)/g)].map(([, attrs]) => {
      const a = Object.fromEntries([...attrs.matchAll(/([\w-]+)="([^"]*)"/g)].map(([, k, v]) => [k, v]));
      return target({ hasAttribute: (k) => Object.hasOwn(a, k), getAttribute: (k) => a[k] });
    });
  };
  const mid = selectors(2);
  assert.equal(mid[0], '[data-page="previous"]');
  assert.equal(mid.at(-1), '[data-page="next"]');
  assert.equal(selectors(1).at(-1), mid.at(-1));
  assert.equal(selectors(3)[0], mid[0]);
  assert.equal(new Set(mid).size, mid.length);
  for (const direction of ["next", "previous"]) {
    let focused;
    const doc = {
      activeElement: { hasAttribute: (k) => k === "data-page", getAttribute: () => direction },
      querySelector: (selector) => selector === `[data-page="${direction}"]`
        ? { disabled: true, focus() {} }
        : { focus: () => { focused = selector; } },
    };
    Function("document", `${focus}; ${restore}; keepFocus(() => {}, "#q")`)(doc);
    assert.match(focused, /aria-current="page"/);
    const query = doc.querySelector;
    doc.querySelector = (s) => s.includes("aria-current") ? null : query(s);
    focused = null;
    Function("document", `${focus}; ${restore}; keepFocus(() => {}, "#q")`)(doc);
    assert.equal(focused, "#q");
  }
});

test("pager clicks advance, retreat and jump to a numbered page", () => {
  const wire = homeSrc.match(/function wire\(\) \{[\s\S]*?\n\}/)[0];
  let click;
  const catalog = {
    addEventListener(type, handler) { if (type === "click") click = handler; },
    getBoundingClientRect: () => ({ top: 100 }),
  };
  const element = { addEventListener() {} };
  const doc = { ...element, querySelectorAll: () => [] };
  const view = { page: 2 };
  Function("$", "document", "view", "update", "scrollY", `${wire}; wire()`)(
    (s) => s === "#catalog" ? catalog : element, doc, view, () => {}, 0);
  for (const [page, expected] of [["next", 3], ["previous", 2], ["7", 7]]) {
    click({ target: { closest: (s) => s === "[data-page]" ? { dataset: { page } } : null } });
    assert.equal(view.page, expected);
  }
});
