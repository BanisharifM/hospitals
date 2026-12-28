"""Build the hospital registry.

The registry is one row per CMS Certification Number (CCN) with the hospital's
name, location, type, bed count and the website domain(s) where its
``cms-hpt.txt`` should live.

Sources (official CMS only):

1. CMS Provider of Services (POS) hospital file, latest quarter: every hospital
   with an active Medicare certification (PGM_TRMNTN_CD == "00"), with type and beds.
2. CMS Hospital General Information (data.cms.gov dataset ``xubh-q36u``):
   cleaner name, address, type and ownership for the CCNs it lists.

No official source lists hospital websites, so the domain where each
hospital's ``cms-hpt.txt`` lives is kept in ``data/registry/domains.csv``.
Every domain there is verified by fetching its ``cms-hpt.txt`` and matching the
listed location names back to the CMS hospital.
"""

from __future__ import annotations

import csv
import io
import re
from pathlib import Path
from urllib.parse import urlparse

import pandas as pd

from . import http

ROOT = Path(__file__).resolve().parent.parent
REG_DIR = ROOT / "data" / "registry"

HGI_METASTORE = "https://data.cms.gov/provider-data/api/1/metastore/schemas/dataset/items/xubh-q36u"
CMS_CATALOG = "https://data.cms.gov/data.json"
# The POS hospital file is titled "... Quality Improvement and Evaluation System : <quarter>"
# in the data.json catalog (files are named Hospital_and_other.DATA.Q<n>_<year>.csv).
POS_TITLES = ("Provider of Services File - Quality Improvement and Evaluation System",
              "Provider of Services File - Hospital & Non-Hospital Facilities")
CMS_DIR = ROOT / "data" / "cms"

# Hosting/CDN/vendor hosts that are not a hospital's own website, so they can't
# hold the hospital's cms-hpt.txt.
VENDOR_HOST_PATTERNS = [
    r"blob\.core\.windows\.net$", r"amazonaws\.com$", r"cloudfront\.net$", r"googleapis\.com$",
    r"azureedge\.net$", r"sharepoint\.com$", r"dropbox", r"box\.com$", r"github",
    r"hospitalpricedisclosure\.com$", r"panaceainc\.com$", r"pricetransparency", r"cdmpricing",
    r"hospitalprices", r"apps\.para-hcfs\.com$", r"claraprice", r"turquoise", r"healthsparq",
    r"mrf\.", r"standardcharges", r"chargemaster", r"craneware", r"pricelist", r"sgprt",
    r"carefinance\.", r"cms-hpt", r"patientrightsadvocate", r"acquiadam\.com$", r"widen\.net$",
    r"hubspotusercontent", r"akamaized\.net$", r"azurewebsites\.net$", r"digitaloceanspaces\.com$",
    r"elevatepfs\.com$", r"hospitalpricingfiles", r"cloudflare", r"salesforce", r"force\.com$",
    # price-file hosting and CMS/CDN hosts found as candidate "websites" (2026-11-14 review): they
    # serve price files or pages for many unrelated hospitals, never the hospital's own cms-hpt.txt
    r"ezcost\.info$", r"eskycity\.net$", r"hyvehealthcare\.com$", r"machine-readable-files\.com$",
    r"revenuemasters\.com$", r"slicedhealth\.io$", r"sitecorecloud\.io$", r"sitecorecontenthub\.cloud$",
    r"(^|\.)google\.com$", r"goredde\.com$", r"clariti-health\.com$", r"cdn-website\.com$", r"ctfassets\.net$",
    r"usrfiles\.com$", r"mimecastprotect\.com$", r"svdcdn\.com$", r"vercel-storage\.com$", r"sanity\.io$",
    r"hospitalpriceindex\.com$", r"hospitalpricetransparencyfiles\.com$",
]
_VENDOR_RE = re.compile("|".join(VENDOR_HOST_PATTERNS), re.I)

# Federal (VA / DoD) hospitals are deemed compliant under 45 CFR 180.30(b) and are excluded.
ACUTE_TYPES = {"short term", "acute care hospitals", "childrens hospitals", "childrens",
               "critical access hospitals", "transplant hospitals"}


def host_of(url: str) -> str:
    if not isinstance(url, str) or not url.strip():
        return ""
    u = url.strip()
    if "://" not in u:
        u = "https://" + u
    try:
        h = (urlparse(u).hostname or "").lower()
    except ValueError:
        return ""
    return h


def base_domain(host: str) -> str:
    """Crude eTLD+1 that is right for nearly all US hospital domains."""
    parts = [p for p in host.split(".") if p]
    if len(parts) <= 2:
        return ".".join(parts)
    # keep three labels for things like foo.k12.ca.us / foo.state.us / x.co.uk
    if parts[-1] == "us" or (len(parts[-2]) <= 3 and parts[-2] in {"co", "com", "org", "net", "gov", "edu", "ac"}):
        return ".".join(parts[-3:])
    return ".".join(parts[-2:])


def is_vendor_host(host: str) -> bool:
    return bool(host) and bool(_VENDOR_RE.search(host))


def candidate_hosts(*urls: str) -> list[str]:
    """Return candidate website hosts (most specific first) for a set of URLs."""
    out: list[str] = []
    for u in urls:
        h = host_of(u)
        if not h or is_vendor_host(h):
            continue
        b = base_domain(h)
        for cand in (h, "www." + b, b):
            if cand and cand not in out:
                out.append(cand)
    return out


# ---------------------------------------------------------------- live CMS

def _download_csv(sess, url: str) -> pd.DataFrame:
    r = sess.get(url, timeout=300)
    r.raise_for_status()
    return pd.read_csv(io.StringIO(_decode(r.content)), dtype=str, keep_default_na=False, low_memory=False)


def _decode(raw: bytes) -> str:
    """CMS files are usually UTF-8, but some (e.g. the Q3 2026 POS file) are Windows-1252."""
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return raw.decode("cp1252", errors="replace")


def _period_key(dist: dict) -> str:
    """Sort key for a data.json distribution: the end of its period as YYYY-MM-DD.

    DCAT-US v3 catalogs give ``temporal`` as a list of PeriodOfTime objects
    (``[{"startDate": ..., "endDate": ...}]``); older ones give a string such as
    ``"2026-07-01/2026-09-30"``. Lists of dicts can't be sorted, so always return a string."""
    t = dist.get("temporal")
    if isinstance(t, list) and t and isinstance(t[0], dict):
        return str(t[0].get("endDate") or t[0].get("startDate") or "")
    return str(t or dist.get("modified") or "")


def download_cms(out_dir: Path = CMS_DIR, sess=None) -> None:
    """Download Hospital General Information + the latest POS hospital file to ``out_dir``."""
    sess = sess or http.session()
    out_dir.mkdir(parents=True, exist_ok=True)
    meta = sess.get(HGI_METASTORE, timeout=60).json()
    dl = next(d["downloadURL"] for d in meta["distribution"] if d.get("downloadURL", "").endswith(".csv"))
    _download_csv(sess, dl).to_csv(out_dir / "hospital_general_information.csv", index=False)

    cat = sess.get(CMS_CATALOG, timeout=180).json()
    dists = []
    for ds in cat["dataset"]:
        title = ds.get("title", "").strip()
        if title.startswith(POS_TITLES):
            for d in ds.get("distribution", []):
                url = str(d.get("downloadURL", ""))
                if url.endswith(".csv"):
                    dists.append((_period_key(d) or title, url, title))
    dists.sort(reverse=True)
    _, url, title = dists[0]
    pos = _download_csv(sess, url)
    pos.columns = [c.upper() for c in pos.columns]
    if "PRVDR_CTGRY_CD" in pos.columns:
        pos = pos[pos["PRVDR_CTGRY_CD"] == "01"]
    keep = [c for c in ("PRVDR_NUM", "FAC_NAME", "ST_ADR", "CITY_NAME", "STATE_CD", "ZIP_CD",
                        "PRVDR_CTGRY_SBTYP_CD", "BED_CNT", "CRTFD_BED_CNT", "GNRL_CNTL_TYPE_CD",
                        "PGM_TRMNTN_CD") if c in pos.columns]
    pos[keep].to_csv(out_dir / "pos_hospitals.csv", index=False)
    (out_dir / "pos_source.txt").write_text(f"Source: {title}\nURL: {url}\nFilter: PRVDR_CTGRY_CD == \"01\"\n")


# POS hospital subtypes (PRVDR_CTGRY_SBTYP_CD) kept in the registry, with the label used for each.
POS_TYPES = {
    "01": "Acute Care Hospitals", "02": "Long-term", "04": "Psychiatric", "05": "Rehabilitation",
    "06": "Childrens", "11": "Critical Access Hospitals", "28": "Rural Emergency Hospital",
}
# POS GNRL_CNTL_TYPE_CD -> the ownership labels CMS Hospital General Information uses.
POS_OWNERSHIP = {
    "01": "Voluntary non-profit - Church", "02": "Voluntary non-profit - Private",
    "03": "Voluntary non-profit - Other", "04": "Proprietary", "05": "Government - Federal",
    "06": "Government - State", "07": "Government - Local",
    "08": "Government - Hospital District or Authority", "09": "Physician", "10": "Tribal",
}


def title_case(s: str) -> str:
    """str.title() without its apostrophe and Mc errors: "CHILDREN'S" gives "Children's", "MCMILLAN" gives "McMillan".

    str.title() starts a new word after every apostrophe (https://docs.python.org/3/library/stdtypes.html#str.title).
    A name needs three or more letters after "Mc", so an acronym such as MCH or MCG stays as it is."""
    s = s.strip().title()
    s = re.sub(r"(?<=[A-Za-z])(['\u2019])S\b", r"\1s", s)
    return re.sub(r"\bMc([a-z])(?=[a-z]{2,}\b)", lambda m: "Mc" + m.group(1).upper(), s)


def load_cms(cms_dir: Path = CMS_DIR) -> pd.DataFrame:
    """Every active hospital in the CMS Provider of Services file, named from Hospital General Information.

    Base list: POS hospitals with PGM_TRMNTN_CD == "00" (active Medicare certification) and a
    hospital subtype in POS_TYPES, plus the federal (VA / DoD) hospitals that CMS Hospital General
    Information also lists. Name, address, type and ownership come from Hospital General
    Information when it has the CCN, and from POS otherwise. Beds are POS BED_CNT.
    """
    hgi = pd.read_csv(cms_dir / "hospital_general_information.csv", dtype=str, keep_default_na=False)
    hgi = hgi.rename(columns={
        "Facility ID": "ccn", "Facility Name": "name", "Address": "address", "City/Town": "city",
        "State": "state", "ZIP Code": "zip", "Hospital Type": "facility_type",
        "Hospital Ownership": "ownership",
    })
    hgi["ccn"] = hgi["ccn"].str.strip().str.zfill(6)
    hgi = hgi.drop_duplicates("ccn").set_index("ccn")
    pos = pd.read_csv(cms_dir / "pos_hospitals.csv", dtype=str, keep_default_na=False)
    pos["ccn"] = pos["PRVDR_NUM"].str.strip().str.zfill(6)
    pos = pos[pos["PGM_TRMNTN_CD"] == "00"].drop_duplicates("ccn")
    sub = pos["PRVDR_CTGRY_SBTYP_CD"]
    federal = pos["ccn"].str.endswith("F") & pos["ccn"].isin(hgi.index)
    pos = pos[sub.isin(POS_TYPES) | federal].copy()
    rows = []
    for r in pos.itertuples(index=False):
        h = hgi.loc[r.ccn] if r.ccn in hgi.index else None
        if h is not None:
            rows.append({"ccn": r.ccn, "name": h["name"], "address": h["address"], "city": h["city"],
                         "state": h["state"], "zip": h["zip"], "facility_type": h["facility_type"],
                         "ownership": h["ownership"], "beds": r.BED_CNT, "pos_name": r.FAC_NAME, "source": "cms-pos+hgi"})
        else:
            rows.append({"ccn": r.ccn, "name": r.FAC_NAME, "address": r.ST_ADR, "city": r.CITY_NAME,
                         "state": r.STATE_CD, "zip": str(r.ZIP_CD)[:5],
                         "facility_type": POS_TYPES.get(r.PRVDR_CTGRY_SBTYP_CD, ""),
                         "ownership": POS_OWNERSHIP.get(r.GNRL_CNTL_TYPE_CD, ""),
                         "beds": r.BED_CNT, "pos_name": r.FAC_NAME, "source": "cms-pos"})
    df = pd.DataFrame(rows)
    for c in ("name", "address", "city", "pos_name"):
        df[c] = df[c].map(title_case)
    return df


# ---------------------------------------------------------------- build

REGISTRY_COLUMNS = [
    "ccn", "name", "pos_name", "address", "city", "state", "zip", "facility_type", "ownership", "beds",
    "hpt_exempt", "exempt_note", "system", "domains", "domain_source",
    "web_claude", "web_manual", "web_system_rule", "web_wikidata", "wikidata_id", "web_tpafs", "web_sutton", "web_osm", "osm_id", "web_inferred", "web_llm", "source",
]

LEAD_SOURCE_NAMES = {
    "wikidata": "Wikidata",
    "tpafs": "TPAFS/DoltHub transparency-data",
    "sutton": "nathansutton/hospital-price-transparency",
    "osm": "OpenStreetMap",
    "inferred": "inferred and verified (scripts/find_websites.py)",
}


def load_lead_rows() -> dict[str, list[tuple[str, list[str]]]]:
    """ccn -> [(source, [domains])] for every lead source, kept separate."""
    p = REG_DIR / "domain_leads.csv"
    out: dict[str, list[tuple[str, list[str]]]] = {}
    if p.exists():
        with p.open(newline="") as f:
            for r in csv.DictReader(f):
                ds = [d for d in (r.get("domains") or "").split() if not is_vendor_host(d)]
                if ds:
                    out.setdefault(r["ccn"].zfill(6), []).append((r["source"], ds))
    return out


def load_wikidata_ids() -> dict[str, str]:
    p = REG_DIR / "wikidata_hospitals.csv"
    if not p.exists():
        return {}
    with p.open(newline="") as f:
        return {r["ccn"].zfill(6): r["wikidata_id"] for r in csv.DictReader(f) if r.get("wikidata_id")}


def load_osm_ids() -> dict[str, str]:
    p = REG_DIR / "osm_hospitals.csv"
    if not p.exists():
        return {}
    with p.open(newline="") as f:
        return {r["ccn"].zfill(6): r["osm_id"] for r in csv.DictReader(f) if r.get("osm_id")}


def build(cms_dir: Path = CMS_DIR, min_beds: int = 0, acute_only: bool = False) -> pd.DataFrame:
    """Registry = every active hospital in the CMS Provider of Services file (see load_cms).

    Sorted by state, then name. ``discover`` crawls hospitals alphabetically by name.
    """
    df = load_cms(cms_dir)
    for col in REGISTRY_COLUMNS:
        if col not in df.columns:
            df[col] = ""
    df["beds"] = pd.to_numeric(df["beds"], errors="coerce")
    ft = df["facility_type"].str.lower()
    # 45 CFR 180.30(b) deems three groups compliant: (1) federally owned or operated
    # hospitals (VA, DoD, Indian Health Service); (2) hospitals operated by an Indian
    # Health Program as defined in 25 U.S.C. 1603(12), which includes tribal health
    # programs; (3) state forensic hospitals that treat only people in the custody of
    # penal authorities. Other state-run hospitals are not exempt.
    own = df["ownership"].str.lower()
    nm = df["name"].str.lower()
    ihs = own.str.contains("federal") & nm.str.contains(
        r"\bindian\b|\bphs\b|p h s|\bihs\b|service unit|navajo|crownpoint|chinle|kayenta|zuni|huhu kam|alaska native",
        regex=True)
    df["hpt_exempt"] = ft.str.contains("veterans|defense", regex=True) | ihs
    df["exempt_note"] = ""
    df.loc[ft.str.contains("veterans"), "exempt_note"] = "exempt: federal (VA), 45 CFR 180.30(b)"
    df.loc[ft.str.contains("defense"), "exempt_note"] = "exempt: federal (DoD), 45 CFR 180.30(b)"
    df.loc[ihs, "exempt_note"] = "exempt: federal (Indian Health Service), 45 CFR 180.30(b)"
    # Hospitals run by a tribe, a tribal organization or IHS, each with a source in
    # indian_health_programs.csv. CMS ownership "Tribal" alone does not show who runs it.
    ihp = load_indian_health_programs()
    in_ihp = df["ccn"].isin(ihp)
    df.loc[in_ihp, "hpt_exempt"] = True
    df.loc[in_ihp, "exempt_note"] = df.loc[in_ihp, "ccn"].map(
        lambda c: f"exempt: operated by an Indian Health Program ({ihp[c]}), 45 CFR 180.30(b)(2)")
    state_psych = own.str.contains("state") & ft.str.contains("psych")
    df.loc[state_psych, "exempt_note"] = ("possibly exempt: state psychiatric hospital; exempt only if it is a "
                                          "forensic hospital treating solely people in penal custody, 45 CFR 180.30(b)")
    if acute_only:
        df = df[(ft.str.contains("acute|children", regex=True)) & ~df["hpt_exempt"]]
    if min_beds:
        df = df[df["beds"] >= min_beds]
    df = df.copy()
    overrides = load_overrides()
    rules = load_system_rules()
    leads = load_leads()

    def domains(row) -> tuple[str, str, str]:
        if row["ccn"] in overrides:
            return overrides[row["ccn"]], "", "override"
        key = f"{row['name']} {row['state']}"
        for rx, doms, system in rules:
            if rx.search(key):
                lead = leads.get(row["ccn"], ("", ""))[0].split()
                extra = [d for d in lead if d not in doms.split()]
                return " ".join(doms.split() + extra), system, "system-rule" + ("+lead" if extra else "")
        if row["ccn"] in leads:
            return leads[row["ccn"]][0], "", "lead:" + leads[row["ccn"]][1]
        return "", "", ""

    res = df.apply(domains, axis=1, result_type="expand")
    df["domains"], df["system"], df["domain_source"] = res[0], res[1], res[2]

    # One column per website source, keyed by CCN: the domain(s) each source gives.
    lead_rows, wd, osm = load_lead_rows(), load_wikidata_ids(), load_osm_ids()
    osrc = load_override_sources()

    def per_source(row) -> list[str]:
        ccn = row["ccn"]
        key = f"{row['name']} {row['state']}"
        rule = next((doms for rx, doms, _ in rules if rx.search(key)), "")
        leads_by = {src: " ".join(d) for src, d in lead_rows.get(ccn, [])}
        ov = overrides.get(ccn, "")
        source = osrc.get(ccn, "claude")
        return [ov if source not in ("llm", "manual") else "", ov if source == "manual" else "",
                rule, leads_by.get("wikidata", ""), wd.get(ccn, ""),
                leads_by.get("tpafs", ""), leads_by.get("sutton", ""), leads_by.get("osm", ""), osm.get(ccn, ""),
                leads_by.get("inferred", ""), ov if source == "llm" else ""]

    cols = ["web_claude", "web_manual", "web_system_rule", "web_wikidata", "wikidata_id", "web_tpafs", "web_sutton",
            "web_osm", "osm_id", "web_inferred", "web_llm"]
    df[cols] = df.apply(per_source, axis=1, result_type="expand")
    df["beds"] = df["beds"].astype("Int64")
    df = df[REGISTRY_COLUMNS]
    df = df.assign(_n=df["name"].str.upper()).sort_values(["state", "_n", "ccn"]).drop(columns="_n")
    return df.reset_index(drop=True)


def merge_leads(path: Path, source: str, leads: dict[str, str]) -> None:
    fields = ["ccn", "domains", "source"]
    rows = {}
    try:
        existing = path.open(newline="")
    except FileNotFoundError:
        pass
    else:
        with existing:
            reader = csv.DictReader(existing, strict=True)
            if reader.fieldnames is not None and sorted(reader.fieldnames) != sorted(fields):
                raise ValueError(f"Unexpected columns in {path}: {reader.fieldnames}")
            for row in reader:
                if None in row or None in row.values():
                    raise ValueError(f"Unexpected column count in {path} at line {reader.line_num}")
                rows[row["ccn"], row["source"]] = row
    for ccn, domains in leads.items():
        rows[ccn, source] = {"ccn": ccn, "domains": domains, "source": source}
    with path.open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows[key] for key in sorted(rows))


def load_leads() -> dict[str, tuple[str, str]]:
    """Candidate domains from existing open datasets (see scripts/import_domain_leads.py)."""
    p = REG_DIR / "domain_leads.csv"
    if not p.exists():
        return {}
    out: dict[str, tuple[str, str]] = {}
    with p.open(newline="") as f:
        for r in csv.DictReader(f):
            ds = [d for d in (r.get("domains") or "").split() if not is_vendor_host(d)]
            if not ds:
                continue
            ccn = r["ccn"].zfill(6)
            doms, srcs = out.get(ccn, ("", ""))
            merged = doms.split() + [d for d in ds if d not in doms.split()]
            out[ccn] = (" ".join(merged), "+".join(x for x in (srcs, r["source"]) if x))
    return out


# A rule can single out a state code inside a word boundary, e.g. \b(RI|TX)\b
# or \bOH\b, to tell apart same-named hospitals in different systems. Keep just
# those two letters case-sensitive so they only match the actual state code; the
# rest of the pattern (the hospital name) still matches case-insensitively as
# before. The second lookbehind branch is needed because the literal "b" of a
# preceding \b escape is itself a letter, so a code written right after \b (the
# far more common form) would otherwise be skipped.
_STATE_CODE = re.compile(r"(?:(?<![A-Za-z])|(?<=\\b))[A-Z]{2}(?![A-Za-z])")


def load_system_rules() -> list[tuple[re.Pattern, str, str]]:
    """Ordered (regex, domains, system) rules matched against "<name> <STATE>"."""
    p = REG_DIR / "system_domains.csv"
    if not p.exists():
        return []
    out = []
    with p.open(newline="") as f:
        for r in csv.DictReader(f):
            pattern = _STATE_CODE.sub(lambda m: f"(?-i:{m.group()})", r["pattern"])
            out.append((re.compile(pattern, re.I), r["domains"].strip(), r["system"].strip()))
    return out


def load_overrides() -> dict[str, str]:
    p = REG_DIR / "domains.csv"
    if not p.exists():
        return {}
    with p.open(newline="") as f:
        out = {r["ccn"].zfill(6): " ".join(d for d in r["domains"].split() if not is_vendor_host(d))
               for r in csv.DictReader(f) if r.get("domains")}
    return {k: v for k, v in out.items() if v}


def load_indian_health_programs() -> dict[str, str]:
    """ccn -> operator, for hospitals run by an Indian Health Program (IHS, a tribe or a tribal
    organization), from data/registry/indian_health_programs.csv. Each row cites a source."""
    p = REG_DIR / "indian_health_programs.csv"
    if not p.exists():
        return {}
    with p.open(newline="") as f:
        return {r["ccn"].zfill(6): r["operator"].strip() for r in csv.DictReader(f) if r.get("operator")}


def load_override_sources() -> dict[str, str]:
    """ccn -> who found the override website: "claude" (default), "llm", or "manual"."""
    p = REG_DIR / "domains.csv"
    if not p.exists():
        return {}
    with p.open(newline="") as f:
        return {r["ccn"].zfill(6): (r.get("source") or "claude").strip().lower() for r in csv.DictReader(f)}


def save(df: pd.DataFrame, path: Path | None = None) -> Path:
    path = path or REG_DIR / "hospitals.csv"
    path.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(path, index=False)
    return path


def load(path: Path | None = None) -> pd.DataFrame:
    path = path or REG_DIR / "hospitals.csv"
    return pd.read_csv(path, dtype=str, keep_default_na=False)
