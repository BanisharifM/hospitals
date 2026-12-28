// Small pure helpers shared by the page scripts. They never touch the DOM, so node can test them.

const HTML_ESCAPES = { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" };
export const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => HTML_ESCAPES[c]);

// Links from cms-hpt.txt are typed by hospitals. Only a full http(s):// link with a host may become an href.
// "https:www.x.org" and "http:///x" parse as URLs but a browser reads them as paths on this site, so they are refused.
export function webUrl(v) {
  const s = String(v ?? "").trim();
  if (!/^https?:\/\/[^/?#\s]/i.test(s)) return "";
  try {
    new URL(s);
    return s;
  } catch {
    return "";
  }
}

// Reads a property only if the object itself has it, so words like "constructor" in data never reach Object.prototype.
export const own = (o, k) => (Object.hasOwn(o, k) ? o[k] : undefined);

export const fmt = (n) => Number(n).toLocaleString("en-US");

export function compact(n) {
  if (n >= 1e9) return (n / 1e9).toFixed(1) + " billion";
  if (n >= 1e6) return Math.round(n / 1e6) + " million";
  return fmt(n);
}

const KB_PER_MB = 1024;
export function sizeLabel(mb) {
  if (!Number.isFinite(mb) || mb < 0) return "";
  if (mb >= KB_PER_MB) return (mb / KB_PER_MB).toFixed(1) + " GB";
  if (mb >= 0.05) return mb.toFixed(1) + " MB";
  return "<0.1 MB";
}

// "2026-05-28" -> "May 28, 2026". Anything else is returned unchanged.
export function dateLabel(iso) {
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(String(iso ?? ""));
  if (!m) return String(iso ?? "");
  const date = new Date(`${m[0]}T00:00:00Z`);
  if (date.getUTCFullYear() !== +m[1] || date.getUTCMonth() !== +m[2] - 1 || date.getUTCDate() !== +m[3]) return String(iso);
  return date.toLocaleDateString("en-US", {
    month: "short", day: "numeric", year: "numeric", timeZone: "UTC",
  });
}

// One CSV cell. A cell that starts like a formula gets a leading ' so spreadsheets read it as text
// (OWASP: CSV injection). A cell with a semicolon is quoted because Excel in many locales splits on it.
export function csvCell(v) {
  let s = String(v ?? "");
  if (/^[\t\r]|^\s*[=+\-@]/.test(s)) s = "'" + s;
  return /[",;\n\r]/.test(s) ? '"' + s.replace(/"/g, '""') + '"' : s;
}

// A leading byte order mark makes Excel read the file as UTF-8.
export const toCsv = (rows) => "﻿" + rows.map((r) => r.map(csvCell).join(",")).join("\r\n");
