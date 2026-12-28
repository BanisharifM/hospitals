import test from "node:test";
import assert from "node:assert/strict";
import { esc, webUrl, fmt, compact, sizeLabel, dateLabel, csvCell, toCsv } from "../../assets/js/format.js";

test("esc escapes the five HTML characters and tolerates null", () => {
  assert.equal(esc(`<a href="x" onclick='y'>&`), "&lt;a href=&quot;x&quot; onclick=&#39;y&#39;&gt;&amp;");
  assert.equal(esc(null), "");
  assert.equal(esc(undefined), "");
  assert.equal(esc(0), "0");
});

test("webUrl keeps only http(s) links that have a host", () => {
  assert.equal(webUrl("https://example.org/a b"), "https://example.org/a b");
  assert.equal(webUrl("  http://example.org  "), "http://example.org");
  for (const bad of ["javascript:alert(1)", "data:text/html,x", "ftp://example.org", "mailto:a@b.org", "//example.org/x", "/prices.csv", "www.example.org/x", "https://", "http:///x", "", null, undefined, "https:www.x.org", "https://:80", "https://[::", "https://exa mple.org"]) {
    assert.equal(webUrl(bad), "", String(bad));
  }
});

test("number and size labels", () => {
  assert.equal(fmt(1234567), "1,234,567");
  assert.equal(compact(4028009606), "4.0 billion");
  assert.equal(compact(2500000), "3 million");
  assert.equal(compact(999), "999");
  assert.equal(sizeLabel(0), "<0.1 MB");
  assert.equal(sizeLabel(0.04), "<0.1 MB");
  assert.equal(sizeLabel(0.05), "0.1 MB");
  assert.equal(sizeLabel(177.14), "177.1 MB");
  assert.equal(sizeLabel(2048), "2.0 GB");
  assert.equal(sizeLabel(NaN), "");
  assert.equal(sizeLabel(-1), "");
});

test("dateLabel formats ISO dates and leaves other text alone", () => {
  assert.equal(dateLabel("2026-05-28"), "May 28, 2026");
  assert.equal(dateLabel("2026-12-05T03:36:17+00:00"), "Dec 5, 2026");
  for (const invalid of ["2026-02-30", "2026-13-01", "2026-00-01", "2026-01-00T12:00Z"]) {
    assert.equal(dateLabel(invalid), invalid);
  }
  assert.equal(dateLabel("2024-02-29"), "Feb 29, 2024");
  assert.equal(dateLabel("last Tuesday"), "last Tuesday");
  assert.equal(dateLabel(""), "");
  assert.equal(dateLabel(null), "");
});

test("a CSV cell that could run as a formula gets a leading quote", () => {
  for (const v of ["=1+1", "+SUM(A1)", "-5", "@cmd", "\tx", "\rx", "  =2+2", " \t+1"]) {
    assert.ok(csvCell(v).replace(/^"/, "").startsWith("'"), JSON.stringify(v));
  }
});

test("other CSV cells are quoted only when needed", () => {
  const cases = [["plain", "plain"], ["12-3456789", "12-3456789"], ["Smith, Jr.", '"Smith, Jr."'], ['say "hi"', '"say ""hi"""'],
    ["a;b", '"a;b"'], ["line\nbreak", '"line\nbreak"'], ["", ""], [null, ""], [undefined, ""], [42, "42"]];
  for (const [v, want] of cases) assert.equal(csvCell(v), want, JSON.stringify(v));
});

test("toCsv starts with a byte order mark and ends lines with CRLF", () => {
  const out = toCsv([["a", "b"], ["1", "x,y"]]);
  assert.equal(out, '﻿a,b\r\n1,"x,y"');
});
