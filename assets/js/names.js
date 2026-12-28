import { own } from "./format.js";

// Hospital name handling: consistent capitalization, and a check for whether two names fit together.

const LOWER_WORDS = new Set(["of", "and", "the", "at", "for", "in", "on", "by", "a", "an", "de", "del", "la", "las", "los", "y"]);
const ACRONYMS = new Set(["llc", "lp", "llp", "pc", "er", "icu", "nicu", "va", "dc", "us", "usa", "ii", "iii", "iv", "ltac", "ltach", "irf", "snf", "md", "phs", "ihs", "hca", "chi", "ssm", "osf", "uab", "ucsf", "ucla", "uc", "ut", "unc", "upmc", "nyu", "musc", "hshs", "amc", "ach", "rmc", "mc", "cmc", "hmc", "nw", "ne", "sw", "se", "sbh", "afb", "ucf", "usf", "uf", "osu", "ou", "ku", "uva", "vcu", "ecu", "uams", "utmb", "uci", "ucsd", "ucd", "uw", "uvm", "ohsu", "luhs", "mgh", "nyc", "er&", "ama"]);
const SHORT_BRAND_LIMIT = 5;
const BRAND_SHARE = 0.2;
const NAME_TOKEN = /[\p{L}\p{M}0-9'.]+/gu;

// Brand and acronym spellings (AdventHealth, UCSF, McAllen) are learned from the mixed-case location
// names hospitals write in their own cms-hpt.txt files. Returns nameCase() bound to what it learned.
export function makeNameCase(locationNames = []) {
  const counts = Object.create(null);
  for (const t of locationNames.map(String)) {
    if (!/\p{Ll}/u.test(t) || !/\p{Lu}/u.test(t)) continue;
    for (const w of t.match(NAME_TOKEN) || []) {
      const k = w.toLowerCase();
      if (!/\p{L}/u.test(k)) continue;
      (counts[k] ??= Object.create(null))[w] = (counts[k][w] || 0) + 1;
    }
  }
  const brand = Object.create(null);
  for (const [k, spellings] of Object.entries(counts)) {
    const ranked = Object.entries(spellings).sort((a, b) => b[1] - a[1]);
    const total = ranked.reduce((t, e) => t + e[1], 0);
    const camel = ranked.find(([w, c]) => /\p{Ll}\p{M}*\p{Lu}/u.test(w) && c >= BRAND_SHARE * total);
    const best = camel ? camel[0] : ranked[0][0];
    if (best !== best.toLowerCase() && (best !== best.toUpperCase() || best.length <= SHORT_BRAND_LIMIT)) brand[k] = best;
  }

  return function nameCase(s) {
    s = String(s ?? "").replace(/\s+/g, " ").trim().replace(/^\d[\d-]{4,}\s*[-_:,]?\s*(?=\D)/, "");
    if (!s) return s;
    let i = 0;
    return s.replace(NAME_TOKEN, (w) => {
      const k = w.toLowerCase();
      const first = i++ === 0;
      if (LOWER_WORDS.has(k) && !first) return k;
      const bare = k.replace(/\./g, "");
      if (ACRONYMS.has(bare)) return bare === k ? k.toUpperCase() : w.toUpperCase();
      if (brand[k] && !LOWER_WORDS.has(k)) return brand[k];
      if (!/[aeiouy]/.test(k) && /^[a-z]{2,4}$/.test(k) && !["st", "mt", "ft", "dr"].includes(k)) return k.toUpperCase();
      if (/^mc[a-z]{3,}$/.test(k)) return "Mc" + k.charAt(2).toUpperCase() + k.slice(3);
      return k.charAt(0).toUpperCase() + k.slice(1);
    });
  };
}

// Words most hospital names share, and the CMS abbreviations, so "Smith Mem Hosp" and
// "Smith Memorial Hospital" compare as equal.
const COMMON_WORDS = new Set(["hospital", "medical", "center", "the", "of", "and", "health", "healthcare", "system", "inc", "llc", "campus", "regional", "memorial", "community"]);
const ABBREVIATIONS = { hosp: "hospital", hlth: "health", mem: "memorial", med: "medical", ctr: "center", centre: "center", st: "saint", mt: "mount", univ: "university", reg: "regional", comm: "community" };
const distinctiveWords = (s) =>
  new Set(String(s ?? "").toLowerCase().replace(/['’]/g, "").replace(/[^a-z0-9]+/g, " ").split(" ")
    .map((w) => own(ABBREVIATIONS, w) || w).filter((w) => w && !COMMON_WORDS.has(w)));

// Share of the shorter name's words that the other name also has (1 when a name has no distinctive words).
export function sharedWords(a, b) {
  const A = distinctiveWords(a);
  const B = distinctiveWords(b);
  const shorter = Math.min(A.size, B.size);
  if (!shorter) return 1;
  let hits = 0;
  for (const w of A) if (B.has(w)) hits++;
  return hits / shorter;
}

// Below this share of common words, the table notes that the hospital's own file lists a different name.
export const NAME_MISMATCH_BELOW = 0.5;
