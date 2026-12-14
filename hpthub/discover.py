"""Crawl ``https://<domain>/cms-hpt.txt`` for every registry domain and match
the listed locations back to registry hospitals (CCNs)."""

from __future__ import annotations

import codecs
import csv
import dataclasses
import datetime as dt
import io
import re
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from difflib import SequenceMatcher
from functools import lru_cache
from pathlib import Path

import pandas as pd
from . import progress
from . import http, hpttxt, registry

ROOT = registry.ROOT
DISC_DIR = ROOT / "data" / "discovery"
# Snapshots of cms-hpt.txt files fetched elsewhere (e.g. from a residential
# connection when a site blocks cloud IPs). Used when the live fetch fails.
SNAPSHOT_DIR = DISC_DIR / "hpt_txt_snapshots"

_STOP = {"the", "of", "and", "at", "inc", "llc", "hospital", "hospitals", "medical", "center",
         "centre", "health", "healthcare", "system", "campus", "regional", "memorial", "saint", "st",
         "mc", "ctr", "hosp", "general", "community", "a", "an", "for", "&"}


def _tokens(s: str) -> set[str]:
    s = re.sub(r"[^a-z0-9 ]", " ", (s or "").lower())
    return {t for t in s.split() if t}


_ABBREV = [
    (r"\buh\b", "university hospitals"), (r"\bo u\b", "ou"), (r"\bunc\b", "unc"),
    (r"\buofl\b", "uofl"), (r"\bu of\b", "university of"), (r"\buniv\.?\b", "university"),
    (r"\bmed ctr\b", "medical center"), (r"\bctr\b", "center"), (r"\bhosp\b", "hospital"),
    (r"\bst\.?\s", "saint "), (r"\bmt\.?\s", "mount "), (r"\bchildren'?s\b", "childrens"),
    (r",?\s*(the|inc\.?|llc)$", ""), (r"^the\s", ""),
]


def clean_location(name: str) -> str:
    """Drop parenthetical notes and 'a facility of ...' suffixes used in cms-hpt.txt names."""
    n = re.sub(r"\(.*?\)", " ", name or "")
    n = re.sub(r",?\s+a (facility|department|campus) of .*$", "", n, flags=re.I)
    return re.sub(r"\s+-\s*$", "", n).strip()


def _norm_name(n: str) -> str:
    n = (n or "").lower().strip()
    for rx, rep in _ABBREV:
        n = re.sub(rx, rep, n)
    return n


def name_score(a: str, b: str) -> float:
    """Best of the raw score and the score after cleaning/abbreviation expansion."""
    raw = _name_score(a, b)
    norm = _name_score(_norm_name(a), _norm_name(clean_location(b)))
    return max(raw, norm)


def _name_score(a: str, b: str) -> float:
    """0..1 similarity tuned for hospital names (distinctive tokens weigh most).

    Tokens are matched against the other name with spaces removed too, so
    "New York-Presbyterian" matches "NewYork-Presbyterian".
    """
    ta, tb = _tokens(a), _tokens(b)
    if not ta or not tb:
        return 0.0
    sa = re.sub(r"[^a-z0-9]", "", (a or "").lower())
    sb = re.sub(r"[^a-z0-9]", "", (b or "").lower())
    da, db = (ta - _STOP) or ta, (tb - _STOP) or tb
    hit_a = sum(1 for t in da if t in tb or (len(t) >= 3 and t in sb)) / len(da)
    hit_b = sum(1 for t in db if t in ta or (len(t) >= 3 and t in sa)) / len(db)
    overlap = (hit_a + hit_b) / 2
    seq = SequenceMatcher(None, " ".join(sorted(ta)), " ".join(sorted(tb))).ratio()
    return round(0.7 * overlap + 0.3 * seq, 3)


def access_issue(status, error: str, body: bytes = b"") -> str:
    """Why a live cms-hpt.txt could not be read, in plain words ('' if it could)."""
    e = error or ""
    if status is None and (m := re.search(r"too many (\d{3}) error responses", e)):
        status = int(m.group(1))  # the retries gave up, and the error text still says why
    if status == 200 and body and b"<html" not in body[:2000].lower():
        return ""
    if status == 403:
        return "refused automated access (HTTP 403)"
    if status == 202:  # AWS WAF and similar bot checks answer a challenge with 202
        return "refused automated access (HTTP 202)"
    if status == 429:
        return "rate-limited automated access (HTTP 429)"
    if status == 404:
        return "no cms-hpt.txt (HTTP 404)"
    if status == 200:
        return "returned a web page instead of a text file"
    if "SSL" in e:
        return "TLS certificate error"
    if "NameResolution" in e or "Name or service" in e:
        return "website address does not resolve"
    if "Timeout" in e or "timed out" in e:
        return "timed out"
    if status:
        return f"HTTP {status}"
    return "connection failed" if e else ""


@lru_cache(maxsize=None)  # a pure function of three strings; match() asks for the same pair many times
def hospital_score(name: str, city: str, loc: str) -> float:
    """name_score plus a bonus when the location name mentions the hospital's city
    (e.g. "Corewell Health Dearborn" for "Beaumont Hospital - Dearborn")."""
    sc = name_score(name, loc)
    c = re.sub(r"[^a-z0-9 ]", " ", (city or "").lower()).split()
    l = " " + " ".join(re.sub(r"[^a-z0-9 ]", " ", (loc or "").lower()).split()) + " "
    if c and f" {' '.join(c)} " in l:
        sc = min(1.0, sc + 0.15)
    return round(sc, 3)


def fetch_archive(sess, host: str):
    """Latest Internet Archive (Wayback Machine) copy of https://<host>/cms-hpt.txt.

    A public archive copy, used only when the live file cannot be read. Returns
    (body, archived_url, YYYY-MM-DD) or None."""
    try:
        r = sess.get("https://archive.org/wayback/available",
                     params={"url": f"{host}/cms-hpt.txt"}, timeout=20)
        snap = r.json().get("archived_snapshots", {}).get("closest") or {}
    except Exception:  # noqa: BLE001
        return None
    if not snap.get("available") or str(snap.get("status")) != "200":
        return None
    ts = snap["timestamp"]
    raw = f"https://web.archive.org/web/{ts}id_/https://{host}/cms-hpt.txt"
    f = http.fetch_head(sess, raw, max_bytes=5_000_000, timeout=30)
    if f.status != 200 or not f.body or b"<html" in f.body[:2000].lower():
        return None
    return f.body, f"https://web.archive.org/web/{ts}/https://{host}/cms-hpt.txt", f"{ts[:4]}-{ts[4:6]}-{ts[6:8]}"


_CC_INDEXES: list[str] = []


def fetch_commoncrawl(sess, host: str, n_indexes: int = 1):
    """Latest Common Crawl capture of https://<host>/cms-hpt.txt (public web archive).

    Looks the URL up in the newest crawl indexes and reads just that one WARC
    record with an HTTP Range request. Returns (body, record_url, YYYY-MM-DD) or None."""
    import gzip
    import json as _json
    try:
        if not _CC_INDEXES:
            _CC_INDEXES.extend(c["cdx-api"] for c in sess.get("https://index.commoncrawl.org/collinfo.json",
                                                              timeout=30).json())
        for api in _CC_INDEXES[:n_indexes]:
            r = sess.get(api, params={"url": f"{host}/cms-hpt.txt", "output": "json"}, timeout=30)
            if r.status_code != 200 or not r.text.strip():
                continue
            caps = [_json.loads(x) for x in r.text.strip().splitlines()]
            caps = [c for c in caps if str(c.get("status")) == "200"]
            if not caps:
                continue
            c = max(caps, key=lambda c: c["timestamp"])
            off, ln = int(c["offset"]), int(c["length"])
            w = sess.get(f"https://data.commoncrawl.org/{c['filename']}",
                         headers={"Range": f"bytes={off}-{off + ln - 1}"}, timeout=60)
            rec = gzip.decompress(w.content)
            # WARC headers, blank line, HTTP headers, blank line, body
            parts = rec.split(b"\r\n\r\n", 2)
            body = parts[2] if len(parts) == 3 else b""
            if not body or b"<html" in body[:2000].lower():
                continue
            ts = c["timestamp"]
            return body, f"{api}?url={host}/cms-hpt.txt", f"{ts[:4]}-{ts[4:6]}-{ts[6:8]}"
    except Exception:  # noqa: BLE001
        return None
    return None


def _hosts(domain: str) -> list[str]:
    return [domain] + ([f"www.{domain}"] if not domain.startswith("www.") else [domain[4:]])


def archived_copy(sess, domain: str):
    """(source, url, body) from the Internet Archive, else Common Crawl, else None."""
    for host in _hosts(domain):
        arc = fetch_archive(sess, host)
        if arc:
            return f"Internet Archive {arc[2]}", arc[1], arc[0]
    for host in _hosts(domain):
        arc = fetch_commoncrawl(sess, host)
        if arc:
            return f"Common Crawl {arc[2]}", arc[1], arc[0]
    return None


PARSER_ERROR = "fatal: parser error"
# what access_issue says when the file was fetched and our own parser failed on it
UNREADABLE = "cms-hpt.txt could not be read (error in our parser)"


def parse_safely(text: str) -> hpttxt.HptFile:
    """hpttxt.parse(), with an error inside the parser recorded as a fatal issue of this one file.

    fetch_domain() runs in crawl()'s worker threads and crawl() reads every result without a try,
    so an exception from the parser would stop the whole run. It now costs one website instead.

    Only the error's type is recorded. Its message can quote the file, the file can hold staff
    names and emails, and parse_issues is published in data/discovery/domains.csv."""
    try:
        return hpttxt.parse(text)
    except Exception as e:  # noqa: BLE001
        return hpttxt.HptFile([], [f"{PARSER_ERROR} ({type(e).__name__})"])


def parser_failed(parsed: hpttxt.HptFile) -> bool:
    return any(i.startswith(PARSER_ERROR) for i in parsed.issues)


DOMAIN_SECONDS = 60  # a website gets about this long in the main pass for both hosts together (plus one read timeout)
MIN_HOST_SECONDS = 10  # the second host is not started with less than this left
# which failed answer a website is recorded with when both hosts failed. A timeout stays ahead of a 404, a web page or a TLS
# error: the host that did not answer may still serve the file, so the website is tried again in the slow pass. A refused
# connection or a 5xx answer is just as inconclusive, so those rank ahead of a 404 too.
ANSWER_RANK = ("refused", "rate-limited", "timed out", "connection failed", "HTTP ", "no cms-hpt.txt", "returned a web page", "TLS")
SLOW_DOMAIN_SECONDS = 180


def fetch_domain(sess, domain: str, archive: bool = False, slow: bool = False, hosts: list[str] | None = None,
                 earlier: list | None = None) -> dict:
    """Fetch cms-hpt.txt from the domain root, trying both the bare and www. host.

    The main pass gives a website DOMAIN_SECONDS in all (the second host gets what the first left; a read can run one
    read timeout past that) and does not wait on a slow server: the websites that timed out get one more try, with
    longer timeouts, in a pass of their own at the end (see crawl). A session that retries also waits out a Retry-After
    of up to http.MAX_RETRY_AFTER_SECONDS before each retry of a request.

    ``slow`` selects that second pass (longer read timeout, SLOW_DOMAIN_SECONDS). ``hosts`` limits the hosts asked
    (default: both). ``earlier`` is the ``tried`` list of the main pass without its timeouts: when every host fails
    again, the most informative answer of both passes is recorded (a file that was fetched beats any failure).

    If the live file can't be read, fall back to a committed saved copy, then to
    the Internet Archive's latest copy. The reason the live fetch failed is kept
    in ``access_issue`` either way. A live file that was fetched but that our parser
    failed on also gets a reason there, so it is not mistaken for a missing file.

    Returns ``domain`` (the record), ``entries``, ``slow_hosts`` (the hosts that timed out or were not asked for lack
    of time: only these get the slow pass) and ``tried`` (``(url, Fetched, access_issue)`` for each host asked)."""
    hosts = hosts or _hosts(domain)
    slow_hosts = []  # the hosts that timed out: only these are tried again in the slow pass
    tried = []  # (url, what came back, why it failed or ""), one per host
    started = time.monotonic()
    timeout = (http.CONNECT_TIMEOUT, http.SLOW_READ_TIMEOUT if slow else http.READ_TIMEOUT)
    budget = SLOW_DOMAIN_SECONDS if slow else DOMAIN_SECONDS
    for n, host in enumerate(hosts):
        left = budget - (time.monotonic() - started)  # the second host gets what the first left over
        if tried and left < MIN_HOST_SECONDS:
            slow_hosts.extend(hosts[n:])  # the time ran out: the hosts not asked yet get their turn in the slow pass
            break  # the first host used the time: keep its answer
        url = f"https://{host}/cms-hpt.txt"
        got = http.fetch_text(sess, url, max_bytes=5_000_000, timeout=(timeout[0], min(timeout[1], left)), max_seconds=left)
        tried.append((url, got, access_issue(got.status, got.error, got.body)))
        if tried[-1][2] == "timed out":
            slow_hosts.append(host)
        if not tried[-1][2]:
            break
    url, f, issue = tried[-1]
    if issue:  # every host failed: report the most informative answer, and describe that same answer in the record
        # a file that was fetched (no issue; only our parser can fail on it) beats every failed answer
        rank = lambda t: -1 if not t[2] else next((i for i, kind in enumerate(ANSWER_RANK) if t[2].startswith(kind)), len(ANSWER_RANK))
        url, f, issue = min((earlier or []) + tried, key=rank)  # min keeps the earlier host on a tie (answers of the first pass come first)
    rec = {
        "domain": domain, "url": url, "final_url": f.final_url, "http_status": f.status,
        "content_type": f.content_type, "bytes": len(f.body), "error": f.error,
        "access_issue": issue, "source": "live" if not issue else "",
        "n_entries": 0, "parse_issues": "", "found": False,
        "checked_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
    }
    if issue:
        snap = SNAPSHOT_DIR / f"{domain}.txt"
        alt = ("saved copy", f"snapshot:{snap.name}", snap.read_bytes()) if snap.exists() else \
            (archived_copy(sess, domain) if archive else None)
        if alt:
            rec.update(source=alt[0], url=alt[1])
            f = dataclasses.replace(f, body=alt[2], status=200)  # a copy: the answer in ``tried`` is reused by the slow pass
        rec["bytes"] = len(f.body)
    entries = []
    if f.status == 200 and f.body:
        parsed = parse_safely(http.decode_text(f.body))
        rec["parse_issues"] = "; ".join(parsed.issues)
        rec["n_entries"] = len(parsed.entries)
        rec["found"] = parsed.ok
        if parsed.ok:
            entries = [dict(domain=domain, **e.as_dict()) for e in parsed.entries]
        elif parser_failed(parsed) and not rec["access_issue"]:
            # The file is there and the failure is ours. Without a reason, match() would call
            # this "no-hpt-txt" and the hospital would be reported as having no cms-hpt.txt.
            rec["access_issue"] = UNREADABLE
    return {"domain": rec, "entries": entries, "slow_hosts": slow_hosts, "tried": tried}


def timed_out(res: dict) -> bool:
    """True when some host timed out or was never asked because the time ran out: the website gets a slow-pass try."""
    return bool(res["domain"]["access_issue"]) and bool(res["slow_hosts"])


def crawl(domains: list[str], workers: int = 16) -> tuple[pd.DataFrame, pd.DataFrame]:
    sess = http.session(retries=1)  # one retry: the websites that fail are tried again at the next crawl
    results: dict[str, dict] = {}
    with ThreadPoolExecutor(max_workers=workers) as ex:
        futs = {ex.submit(fetch_domain, sess, d): d for d in domains}
        for i, fut in enumerate(as_completed(futs), 1):
            results[futs[fut]] = fut.result()
            if i % 50 == 0 or i == len(domains):
                progress.report("step 1 of 2, websites (cms-hpt.txt) checked", i, len(domains),
                                force=i == len(domains))
    slow = [d for d in domains if timed_out(results[d])]
    if slow:  # one longer try each, without retries, now that the fast websites are done
        print(f"{len(slow)} websites timed out; trying them once more with longer timeouts", flush=True)
        slow_sess = http.session(retries=0)
        with ThreadPoolExecutor(max_workers=workers) as ex:
            for d, res in zip(slow, ex.map(lambda d: fetch_domain(slow_sess, d, slow=True, hosts=results[d]["slow_hosts"],
                                                                          earlier=[t for t in results[d]["tried"] if t[2] != "timed out"]), slow)):
                results[d] = res
    dom_rows = [results[d]["domain"] for d in domains]
    entry_rows = [e for d in domains for e in results[d]["entries"]]
    return pd.DataFrame(dom_rows), pd.DataFrame(entry_rows)


def load_location_overrides() -> dict[str, list[str]]:
    """Hand-reviewed CCN -> exact cms-hpt.txt location names ('' = hospital not listed)."""
    import csv as _csv
    p = registry.REG_DIR / "location_overrides.csv"
    out: dict[str, list[str]] = {}
    if p.exists():
        with p.open(newline="", encoding="utf-8") as f:
            for r in _csv.DictReader(f):
                out.setdefault(r["ccn"].zfill(6), []).append(r["location_name"].strip())
    return out


ENTRY_FIELDS = ["location_name", "source_page_url", "mrf_url", "has_contact", "issues"]


@lru_cache(maxsize=None)
def loc_cover(name: str, city: str, loc: str, common: frozenset = frozenset()) -> int:
    """How many distinctive words of a cms-hpt.txt location name appear in a hospital's
    name or city (``common``: words such as a system brand shared by many entries)."""
    words = _tokens(_norm_name(name)) | _tokens(name) | _tokens(city)
    return sum(1 for t in _tokens(_norm_name(clean_location(loc))) - _STOP - common if t in words)


def common_words(locs) -> frozenset:
    """Words found in over 30% of a domain's location names (brand words like "ascension")."""
    locs = list(locs)
    if len(locs) < 3:
        return frozenset()
    cnt = Counter(t for l in locs for t in _tokens(_norm_name(clean_location(l))))
    return frozenset(t for t, n in cnt.items() if n >= 2 and n > 0.3 * len(locs))


def match(reg: pd.DataFrame, domains_df: pd.DataFrame, entries: pd.DataFrame,
          threshold: float = 0.55, universe: pd.DataFrame | None = None) -> pd.DataFrame:
    """One row per (hospital, cms-hpt.txt entry) that names this hospital.

    Every entry on the hospital's domains scoring >= ``threshold`` is kept (a
    hospital can publish several price files). If none passes, the single best
    entry is kept as ``low-confidence`` so a human can check it.
    """
    found = set(domains_df.loc[domains_df["found"].astype(str) == "True", "domain"]) if len(domains_df) else set()
    blocked = set()
    if len(domains_df):
        st = domains_df.get("http_status", pd.Series(dtype=str)).astype(str)
        err = domains_df.get("error", pd.Series(dtype=str)).fillna("").astype(str)
        iss = domains_df.get("access_issue", pd.Series("", index=domains_df.index)).fillna("").astype(str)
        unreachable = (st.str.startswith(("403", "429")) | (err != "")
                       | ((iss != "") & ~iss.str.startswith("no cms-hpt.txt")))
        bad = (domains_df["found"].astype(str) != "True") & unreachable
        blocked = set(domains_df.loc[bad, "domain"])
    by_domain = {d: g for d, g in entries.groupby("domain")} if len(entries) else {}
    common = {d: common_words(g["location_name"]) for d, g in by_domain.items()}
    # Other registry hospitals on the same domain compete for each entry, so a
    # system's file for "Hospital B" isn't attached to "Hospital A".
    universe = reg if universe is None else universe
    rivals: dict[str, list[tuple[str, str, str]]] = {}
    for _, u in universe.iterrows():
        for d in str(u["domains"]).split():
            rivals.setdefault(d, []).append((u["ccn"], u["name"], u.get("city", "")))
    best_owner: dict[tuple[str, str], float] = {}

    def owner_score(d: str, loc: str, ccn: str) -> tuple[float, int]:
        key = (d, loc, ccn)
        if key not in best_owner:
            best_owner[key] = max(((hospital_score(n, ci, loc), loc_cover(n, ci, loc, common.get(d, frozenset())))
                                   for c, n, ci in rivals.get(d, []) if c != ccn), default=(0.0, 0))
        return best_owner[key]

    raw_owner: dict[tuple[str, str, str], float] = {}

    def rival_raw(d: str, loc: str, ccn: str, rs: float) -> float:
        """Best name_score (no city bonus) among rivals whose hospital_score equals ``rs``."""
        key = (d, loc, ccn)
        if key not in raw_owner:
            raw_owner[key] = max((name_score(n, loc) for c, n, ci in rivals.get(d, [])
                                  if c != ccn and hospital_score(n, ci, loc) == rs), default=0.0)
        return raw_owner[key]

    def owns(sc: float, d: str, loc: str, h) -> bool:
        """This hospital keeps the entry unless a rival on the domain scores higher
        and names at least as many of the entry's distinctive words (so
        "Saint Thomas Rutherford" stays with the Rutherford hospital).

        On a tie, the name without the city bonus decides: two hospitals in the same
        city both get the bonus and can both reach 1.0, so "Houston Methodist West
        Hospital" would otherwise go to Houston Methodist Hospital as well (#19)."""
        rs, rc = owner_score(d, loc, h["ccn"])
        cover = loc_cover(h["name"], h.get("city", ""), loc, common.get(d, frozenset()))
        if sc == rs and cover <= rc and name_score(h["name"], loc) < rival_raw(d, loc, h["ccn"], rs):
            return False
        return sc >= rs or cover > rc

    # Entries that a registry hospital owns on one of its domains. The same file is
    # sometimes served on another domain where a different hospital is the only one
    # listed, and the sole-hospital fallback below must not hand it to that one (#19).
    # An entry counts as owned when a hospital would keep it: at or above the threshold
    # and within 0.12 of that hospital's best entry on the domain, as below.
    claimed: dict[tuple[str, str], set[str]] = {}
    for d, g in by_domain.items():
        locs = list(zip(g["location_name"], g["mrf_url"]))
        for c, n, ci in rivals.get(d, []):
            scores = [hospital_score(n, ci, loc) for loc, _ in locs]
            top = max(scores, default=0.0)
            for (loc, url), sc in zip(locs, scores):
                if sc >= threshold and sc >= top - 0.12:
                    claimed.setdefault((str(loc).strip().lower(), str(url)), set()).add(c)

    def owned_elsewhere(e, ccn: str) -> bool:
        return bool(claimed.get((str(e["location_name"]).strip().lower(), str(e["mrf_url"])), set()) - {ccn})

    overrides = load_location_overrides()
    out = []
    for _, h in reg.iterrows():
        doms = [d for d in str(h["domains"]).split() if d]
        base = {"ccn": h["ccn"], "hpt_txt_found": any(d in found for d in doms)}
        if h["ccn"] in overrides:
            wanted = {n.lower() for n in overrides[h["ccn"]] if n}
            hits = [(d, e) for d in doms for _, e in by_domain.get(d, pd.DataFrame()).iterrows()
                    if str(e["location_name"]).strip().lower() in wanted]
            if not wanted or hits:
                if not hits:
                    out.append({**base, "hpt_txt_domain": doms[0] if doms else "", "match_score": None,
                                "match_status": "not-listed", **{f: "" for f in ENTRY_FIELDS}})
                    continue
                by_url: dict[str, list] = {}
                for d, e in hits:
                    by_url.setdefault(e["mrf_url"], []).append((d, e))
                for url, group in by_url.items():
                    d, e = group[0]
                    row = {**base, "hpt_txt_domain": d, "match_score": 1.0, "match_status": "matched-manual",
                           **{f: e.get(f, "") for f in ENTRY_FIELDS}}
                    row["location_name"] = "; ".join(dict.fromkeys(g[1]["location_name"] for g in group))
                    out.append(row)
                continue
        scored = []
        for d in doms:
            g = by_domain.get(d)
            if g is None:
                continue
            for _, e in g.iterrows():
                scored.append((hospital_score(h["name"], h.get("city", ""), e["location_name"]), d, e))
        if not scored:
            tried = [d for d in doms if d in blocked] or doms
            out.append({**base, "hpt_txt_domain": tried[0] if tried else "", "match_score": None,
                        "match_status": ("no-domain" if not doms else
                                         "blocked" if any(d in blocked for d in doms) else "no-hpt-txt"),
                        **{f: "" for f in ENTRY_FIELDS}})
            continue
        scored.sort(key=lambda t: -t[0])
        good = [t for t in scored if t[0] >= threshold and owns(t[0], t[1], t[2]["location_name"], h)]
        if good:
            # keep entries close to the best one (or sharing its price file)
            top = good[0][0]
            good = [t for t in good if t[0] >= top - 0.12 or t[2]["mrf_url"] == good[0][2]["mrf_url"]]
        status = "matched"
        if not good:
            # If this CCN is the only registry hospital using the domain, every
            # entry on it that no other hospital claims belongs to it (e.g. a
            # system filing under one CCN, or a renamed hospital).
            sole = [t for t in scored if len(rivals.get(t[1], [])) <= 1 and not owned_elsewhere(t[2], h["ccn"])]
            if sole:
                good, status = sole, "matched-sole"
        if not good and h.get("city"):
            # The only entry on a domain naming this hospital's city, when no other
            # registry hospital on that domain is in the same city.
            def in_city(loc: str, city: str) -> bool:
                c = " ".join(re.sub(r"[^a-z0-9 ]", " ", city.lower()).split())
                return bool(c) and f" {c} " in " " + " ".join(re.sub(r"[^a-z0-9 ]", " ", str(loc).lower()).split()) + " "
            for d in doms:
                g = by_domain.get(d)
                if g is None:
                    continue
                hits = [e for _, e in g.iterrows() if in_city(e["location_name"], h["city"])]
                same_city = [c for c, _, ci in rivals.get(d, []) if c != h["ccn"]
                             and str(ci).strip().lower() == str(h["city"]).strip().lower()]
                if len({e["mrf_url"] for e in hits}) == 1 and not same_city:
                    good = [(hospital_score(h["name"], h["city"], e["location_name"]), d, e) for e in hits]
                    status = "matched-city"
                    break
        chosen = good or scored[:1]
        by_url: dict[str, list] = {}
        for sc, d, e in chosen:
            by_url.setdefault(e["mrf_url"], []).append((sc, d, e))
        for url, group in by_url.items():
            sc, d, e = group[0]
            row = {**base, "hpt_txt_domain": d, "match_score": sc,
                   "match_status": status if good else "low-confidence",
                   **{f: e.get(f, "") for f in ENTRY_FIELDS}}
            # several locations can share one price file; list them all
            row["location_name"] = "; ".join(dict.fromkeys(g[2]["location_name"] for g in group))
            out.append(row)
    return pd.DataFrame(out)


def plausible_size(n, content_type: str = "") -> bool:
    """A HEAD Content-Length is trusted only if it looks like a real price file:
    some servers answer HEAD with an HTML page or a tiny placeholder length."""
    if n is None or n != n:  # None or NaN
        return False
    return int(n) >= 1024 and "html" not in (content_type or "").lower()


REFUSES_HEAD = (400, 403, 404, 405, 501)


HEADER_BYTES = 16_384
HEADER_SECONDS = 20  # in all, from the request to the last byte
HEADER_CONNECT_TIMEOUT = 10
HEADER_READ_TIMEOUT = 10  # the longest wait for the next bytes
HEADER_MAX_REDIRECTS = 5
NO_HEADER_FORMATS = ("zip", "xlsx", "xls", "gzip")  # last_updated_on can't be read from their first bytes


def read_header(sess, url: str, n: int = HEADER_BYTES, max_seconds: float = HEADER_SECONDS) -> bytes:
    """The first n bytes of a price file, from one Range request, within about max_seconds.

    Reading stops after n bytes even when a server ignores Range and starts sending the whole file. The
    deadline is checked after every network read (one read1 call), not after a full buffer, and a read that
    waits longer than HEADER_READ_TIMEOUT fails, so a server that sends a byte every few seconds cannot hold
    the worker for much longer than max_seconds plus one read timeout. Pass a session made with
    http.session(retries=0): this read is optional, so a failing server is not asked again, and the retry
    policy of the shared session (which sleeps on Retry-After) would otherwise add its own waits."""
    if max_seconds <= 0:
        return b""  # no time to read anything
    started = time.monotonic()  # max_seconds counts from here: connecting and waiting for the headers use it up too
    with http.get_within(sess, url, started=started, max_seconds=max_seconds, max_redirects=HEADER_MAX_REDIRECTS,
                         timeout=(HEADER_CONNECT_TIMEOUT, HEADER_READ_TIMEOUT), headers={"Range": f"bytes=0-{n - 1}"}) as g:
        if g.status_code >= 400:
            return b""
        head, _ = http.read_body(g, n, max_seconds - (time.monotonic() - started))  # a failure part way keeps what arrived
    return head


def last_updated_on(head: bytes) -> str:
    """The last_updated_on date a price file gives for itself (CMS template v2 and v3), as written:
    from the second row of a CSV file (blank rows skipped), or the last_updated_on field of a JSON
    file. Empty when it is not in these bytes: ZIP, Excel and gzip files, other layouts, or JSON
    with the field further down."""
    if not head or head[:2] in (b"PK", b"\x1f\x8b"):  # ZIP or Excel (xlsx), gzip
        return ""
    # drop a UTF-8 byte-order mark first: if the 16 KB cut splits a character, decode_text
    # falls back to cp1252, which would turn the mark into three stray letters
    text = http.decode_text(head.removeprefix(codecs.BOM_UTF8)).lstrip(" \t\r\n")
    if text[:1] in ("{", "["):
        m = re.search(r'"last_updated_on"\s*:\s*"([^"]{1,40})"', text)
        return m.group(1).strip() if m else ""
    try:
        # some files have an empty line between the header row and the values
        rows = (r for r in csv.reader(io.StringIO(text)) if any(c.strip() for c in r))
        names, values = next(rows), next(rows)
    except (StopIteration, csv.Error):
        return ""
    names = [c.strip().lower() for c in names]
    if "last_updated_on" not in names:
        return ""
    i = names.index("last_updated_on")
    value = values[i].strip() if i < len(values) else ""
    return value if len(value) <= 40 else ""


def head_mrf(sess, url: str, read_sess=None) -> dict:
    """Metadata for an MRF URL via HTTP HEAD. Where a server refuses HEAD, a GET for the first
    byte, closed after the headers, is used instead and marked in mrf_check_method. For links
    that work, the file's own last_updated_on is read from its first 16 KB (read_header, through
    read_sess, a session without retries); no prices are kept, and the file is never downloaded in full."""
    rec = {"mrf_url": url, "mrf_http_status": None, "mrf_content_type": "", "mrf_bytes": None,
           "mrf_last_modified": "", "mrf_last_updated_on": "", "mrf_final_url": "", "mrf_filename": "",
           "mrf_error": "", "mrf_check_method": "", "mrf_access_issue": ""}
    try:
        r = sess.head(url, allow_redirects=True, timeout=30)
        rec["mrf_check_method"] = "HEAD"
        if r.status_code in REFUSES_HEAD:
            # Some hosts (Box, API gateways, some CDNs) refuse HEAD but serve the file. Ask for the
            # first byte only and close the connection right after the headers (user-approved
            # 2026-11-15); the price data itself is not read. Marked in mrf_check_method.
            with sess.get(url, allow_redirects=True, timeout=30, stream=True,
                          headers={"Range": "bytes=0-0"}) as g:
                pass
            if g.status_code < 400:
                rec["mrf_check_method"] = "GET first byte (HEAD refused)"
                r = g
                total = re.search(r"/(\d+)\s*$", g.headers.get("Content-Range", ""))
                if total:
                    g.headers["Content-Length"] = total.group(1)
                elif g.status_code != 200:
                    g.headers.pop("Content-Length", None)
        cd = r.headers.get("Content-Disposition", "")
        mfn = re.search(r"filename\*?=(?:UTF-8'')?\"?([^\";]+)", cd, re.I)
        rec["mrf_filename"] = mfn.group(1).strip() if mfn else ""
        cl = r.headers.get("Content-Length")
        rec.update(mrf_http_status=r.status_code, mrf_content_type=r.headers.get("Content-Type", ""),
                   mrf_bytes=int(cl) if cl and cl.isdigit() else None,
                   mrf_last_modified=r.headers.get("Last-Modified", ""), mrf_final_url=r.url)
        if not plausible_size(rec["mrf_bytes"], rec["mrf_content_type"]):
            rec["mrf_bytes"] = None
    except Exception as e:  # noqa: BLE001
        rec["mrf_error"] = f"{type(e).__name__}: {str(e)[:150]}"
        rec["mrf_access_issue"] = access_issue(rec["mrf_http_status"], rec["mrf_error"])
        return rec
    fmt = mrf_format(url, rec["mrf_content_type"], rec["mrf_filename"], rec["mrf_final_url"])
    if rec["mrf_http_status"] is not None and rec["mrf_http_status"] < 400 and fmt not in NO_HEADER_FORMATS:
        try:
            rec["mrf_last_updated_on"] = last_updated_on(read_header(read_sess or sess, url))
        except Exception:  # noqa: BLE001
            pass  # the date is optional: keep the HEAD result
    return rec


_FORMATS = (("json", "json"), ("csv", "csv"), ("zip", "zip"), ("xlsx", "xlsx"), ("xls", "xls"),
            ("xml", "xml"), ("txt", "txt"), ("gz", "gzip"))


def _is_error(status) -> bool:
    """True for a known HTTP status outside 2xx; False when there is none (e.g. "" or NaN)."""
    try:
        code = int(float(status))
    except (TypeError, ValueError):
        return False
    return not 200 <= code < 300


def _query_format(u: str) -> str:
    """The format a link declares in its query string (?fileType=CSV, ?format=json), matched
    exactly and case-insensitively. Values like CSVKENTIFIELD or CSV__;!!... are not formats."""
    from urllib.parse import parse_qsl, urlparse
    for key, value in parse_qsl(urlparse(u).query, keep_blank_values=True):
        if key.lower() in ("filetype", "format"):
            for ext, fmt in _FORMATS:
                if value.strip().lower() == ext:
                    return fmt
    return ""


def mrf_format(url: str, content_type: str = "", filename: str = "", final_url: str = "",
               status=None) -> str:
    """Best guess of the price file's format: the file name the server gives
    (Content-Disposition), the URL's extension (also after redirects), else the Content-Type.
    The Content-Type is not used for an error answer (e.g. 403, 404): it describes the
    server's error page, not a price file."""
    from urllib.parse import unquote, urlparse
    names = [(filename or "").lower()] + [unquote(urlparse(u).path).lower() for u in (url, final_url) if u]
    for path in names:
        for ext, fmt in _FORMATS:
            if path.endswith("." + ext) or path.endswith(f".{ext}.gz"):
                return fmt
    for u in (url, final_url):  # API-style links declare the format: ...Reports.aspx?fileType=CSV
        fmt = _query_format(u) if u else ""
        if fmt:
            return fmt
    if _is_error(status):
        return ""
    ct = (content_type or "").lower()
    for key, fmt in (("json", "json"), ("csv", "csv"), ("zip", "zip"), ("spreadsheet", "xlsx"),
                     ("excel", "xls"), ("xml", "xml"), ("html", "html"), ("text/plain", "txt")):
        if key in ct:
            return fmt
    return ""


HEAD_COLS = ("mrf_http_status", "mrf_content_type", "mrf_bytes", "mrf_last_modified",
             "mrf_last_updated_on", "mrf_final_url", "mrf_filename", "mrf_error", "mrf_check_method",
             "mrf_access_issue")


def _formats(m: pd.DataFrame) -> pd.DataFrame:
    m["mrf_format"] = [mrf_format(u, ct, fn, fu, st) if isinstance(u, str) and u else ""
                       for u, ct, fn, fu, st in zip(m["mrf_url"], m["mrf_content_type"].fillna(""),
                                                    m["mrf_filename"].fillna(""), m["mrf_final_url"].fillna(""),
                                                    m["mrf_http_status"])]
    return m


def add_head(m: pd.DataFrame) -> pd.DataFrame:
    """Step 2: HTTP HEAD every price-file link, plus its first 16 KB for last_updated_on."""
    m = m.drop(columns=[c for c in (*HEAD_COLS, "mrf_format") if c in m.columns])
    urls = sorted({u for u in m["mrf_url"] if isinstance(u, str) and u.startswith("http")})
    if urls:
        m = m.merge(head_all(urls), on="mrf_url", how="left")
    for c in HEAD_COLS:
        if c not in m.columns:
            m[c] = None
    return _formats(m)


def carry_head(m: pd.DataFrame) -> pd.DataFrame:
    """Reuse HEAD results from the previous crawl for links it already checked."""
    p = DISC_DIR / "hospital_mrfs.csv"
    old = pd.read_csv(p, dtype=str, keep_default_na=False) if p.exists() else pd.DataFrame()
    cols = [c for c in HEAD_COLS if c in old.columns]
    if "mrf_url" in old.columns and cols:
        m = m.merge(old[["mrf_url", *cols]].drop_duplicates("mrf_url"), on="mrf_url", how="left")
    for c in HEAD_COLS:
        if c not in m.columns:
            m[c] = None
    return _formats(m)


def run_head(path: Path | None = None) -> Path:
    """Step 2 on its own: HEAD the price-file links in an existing hospital_mrfs.csv."""
    p = path or DISC_DIR / "hospital_mrfs.csv"
    m = add_head(pd.read_csv(p, dtype=str, keep_default_na=False))
    m.to_csv(p, index=False)
    progress.finish(f"crawl done: {m['ccn'].nunique():,} hospitals, "
                    f"{m['mrf_url'].replace('', pd.NA).dropna().nunique():,} price-file links")
    return p


def head_all(urls: list[str], workers: int = 8) -> pd.DataFrame:
    sess = http.session()
    read_sess = http.session(retries=0, max_redirects=HEADER_MAX_REDIRECTS)
    out = []
    with ThreadPoolExecutor(max_workers=workers) as ex:
        for i, rec in enumerate(ex.map(lambda u: head_mrf(sess, u, read_sess), urls), 1):
            out.append(rec)
            if i % 100 == 0 or i == len(urls):
                progress.report("step 2 of 2, price-file links checked", i, len(urls), force=i == len(urls))
    return pd.DataFrame(out)


ARCHIVE_MINUTES = 15


def archive_pass(reg: pd.DataFrame, dom_df: pd.DataFrame, ent_df: pd.DataFrame,
                 workers: int = 16) -> tuple[pd.DataFrame, pd.DataFrame]:
    """For hospitals where no live cms-hpt.txt could be read, try public archive
    copies (Internet Archive, then Common Crawl) of their unreadable domains."""
    found = set(dom_df.loc[dom_df["found"] == True, "domain"])  # noqa: E712
    issue = dom_df.set_index("domain")["access_issue"].to_dict()
    todo = []
    for ds in reg["domains"]:
        doms = ds.split()
        if doms and not any(d in found for d in doms):
            todo += [d for d in doms if d not in todo and issue.get(d)
                     and issue[d] != "website address does not resolve"]
    if not todo:
        return dom_df, ent_df
    print(f"trying archive copies for {len(todo)} unreadable domains", flush=True)
    sess = http.session(retries=1)
    new_entries = []
    res = {}
    ex = ThreadPoolExecutor(max_workers=min(workers, 16))
    futs = {ex.submit(archived_copy, sess, d): d for d in todo}
    try:  # archives can be very slow: stop after ARCHIVE_MINUTES and keep what came back
        for i, fut in enumerate(as_completed(futs, timeout=ARCHIVE_MINUTES * 60), 1):
            try:
                res[futs[fut]] = fut.result()
            except Exception:  # noqa: BLE001
                res[futs[fut]] = None
            progress.report("step 1 of 2, archived copies (Internet Archive, Common Crawl) tried "
                            "for unreadable websites", i, len(todo), force=i == len(todo))
    except TimeoutError:
        print(f"  archive pass stopped after {ARCHIVE_MINUTES} min: {len(res)} of {len(todo)} tried", flush=True)
    ex.shutdown(wait=False, cancel_futures=True)
    for d, alt in res.items():
        if not alt:
            continue
        parsed = parse_safely(http.decode_text(alt[2]))
        i = dom_df.index[dom_df["domain"] == d][0]
        dom_df.loc[i, ["source", "url", "bytes", "n_entries", "parse_issues", "found"]] = [
            alt[0], alt[1], len(alt[2]), len(parsed.entries), "; ".join(parsed.issues), parsed.ok]
        if parsed.ok:
            new_entries += [dict(domain=d, **e.as_dict()) for e in parsed.entries]
    print(f"  {sum(1 for a in res.values() if a)} read from archives", flush=True)
    if new_entries:
        ent_df = pd.concat([ent_df, pd.DataFrame(new_entries)], ignore_index=True)
    return dom_df, ent_df


def run(reg_path: Path | None = None, limit: int | None = None, workers: int = 16,
        head: bool = True) -> dict[str, Path]:
    reg = registry.load(reg_path)
    if limit:
        reg = reg.head(limit)
    domains: list[str] = []
    for ds in reg["domains"]:
        for d in ds.split():
            if d not in domains:
                domains.append(d)
    print(f"checking {len(domains)} domains for {len(reg)} hospitals", flush=True)
    dom_df, ent_df = crawl(domains, workers=workers)
    dom_df, ent_df = archive_pass(reg, dom_df, ent_df, workers=workers)
    if ent_df.empty:
        ent_df = pd.DataFrame(columns=["domain", "location_name", "source_page_url", "mrf_url",
                                       "has_contact", "issues"])
    m = match(reg, dom_df, ent_df, universe=registry.load())
    if head:
        m = add_head(m)
    else:  # step 1 only: keep the last crawl's HEAD results for links seen before
        m = carry_head(m)
    DISC_DIR.mkdir(parents=True, exist_ok=True)
    paths = {
        "domains": DISC_DIR / "domains.csv",
        "entries": DISC_DIR / "hpt_txt_entries.csv",
        "hospital_mrfs": DISC_DIR / "hospital_mrfs.csv",
    }
    dom_df.sort_values("domain").to_csv(paths["domains"], index=False)
    ent_df.sort_values(["domain", "location_name"]).to_csv(paths["entries"], index=False)
    m.to_csv(paths["hospital_mrfs"], index=False)
    print(m["match_status"].value_counts().to_string())
    if not head:
        progress.report("step 1 of 2 done; cms-hpt.txt results saved", 1, 1, force=True)
        return paths
    progress.finish(f"crawl done: {m['ccn'].nunique():,} hospitals, {m['mrf_url'].replace('', pd.NA).dropna().nunique():,} price-file links")
    return paths
