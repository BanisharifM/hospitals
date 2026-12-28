"""Hospital facilities listed on IRS Form 990 Schedule H, Part V Section A, with the filer's EIN.

Nonprofit hospital organizations list each licensed hospital facility they operate (name and
address) on Schedule H. This script reads the IRS e-file XML releases (public, from
https://apps.irs.gov/pub/epostcard/990/xml/), keeps the latest return per EIN, and writes
data/registry/irs990_hospital_facilities.csv. The hub matches those facilities to CCNs by state,
ZIP and name or street address, to fill EINs that price-file names don't give.

Usage: python scripts/irs990_schedule_h.py 2025 2024
"""

from __future__ import annotations

import datetime as dt
import xml.etree.ElementTree as ET
import csv
import io
import re
import sys
import tempfile
try:  # IRS batches use Deflate64, which the standard library cannot read
    import zipfile_deflate64 as zipfile
except ImportError:  # pragma: no cover
    import zipfile
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from hpthub.guard import check_not_smaller  # noqa: E402

OUT = ROOT / "data" / "registry" / "irs990_hospital_facilities.csv"
BASE = "https://apps.irs.gov/pub/epostcard/990/xml"
UA = {"User-Agent": "hpt-hub/0.1 (open hospital price transparency research registry; "
                    "+https://github.com/Moqri-Lab/hospitals)"}


def read_return(data):
    root = ET.fromstring(data)
    header = root.find("{*}ReturnHeader")
    form = root.find("{*}ReturnData/{*}IRS990")
    if header is None or form is None:
        raise ValueError("missing Form 990 or header")
    ein = header.findtext("{*}Filer/{*}EIN", "").strip()
    period = dt.date.fromisoformat(header.findtext("{*}TaxPeriodEndDt", "").strip())
    if not re.fullmatch(r"[0-9]{9}", ein):
        raise ValueError("invalid filer EIN")
    filer = header.findtext("{*}Filer//{*}BusinessNameLine1Txt", "").strip()
    amended = form.findtext("{*}AmendedReturnInd", "").strip().lower() in {"true", "1", "x"}
    facilities = []
    for group in root.findall("{*}ReturnData/{*}IRS990ScheduleH//{*}HospitalFacilitiesGrp"):
        def field(name):
            return group.findtext(".//{*}" + name, "").strip()
        facilities.append(dict(ein=f"{ein[:2]}-{ein[2:]}", filer_name=filer, tax_period_end=period.isoformat(),
                               facility_name=field("BusinessNameLine1Txt") or field("BusinessNameLine1"),
                               facility_name2=field("BusinessNameLine2Txt"), address=field("AddressLine1Txt"),
                               city=field("CityNm"), state=field("StateAbbreviationCd"), zip=field("ZIPCd")[:5]))
    return ein, (period, amended), facilities


def submission_date(raw):
    for fmt in ("%m/%d/%Y", "%Y-%m-%d"):
        try:
            return dt.datetime.strptime(raw, fmt).date()
        except ValueError:
            continue
    return None


def main(years: list[str]) -> None:
    sess = requests.Session()
    sess.headers.update(UA)
    returns = {}
    for year in years:
        idx = sess.get(f"{BASE}/{year}/index_{year}.csv", timeout=300)
        idx.raise_for_status()
        want = {}
        for r in csv.DictReader(io.StringIO(idx.text)):
            if r.get("RETURN_TYPE", "").strip() == "990" and r.get("XML_BATCH_ID"):
                want.setdefault(r["XML_BATCH_ID"].strip(), {})[r["OBJECT_ID"].strip()] = r.get("SUB_DATE", "").strip()
        print(f"{year}: {sum(map(len, want.values()))} Form 990 returns in {len(want)} batches", flush=True)
        for batch, ids in sorted(want.items()):
            url = f"{BASE}/{year}/{batch}.zip"
            with tempfile.NamedTemporaryFile(suffix=".zip") as tmp:
                with sess.get(url, stream=True, timeout=600) as resp:
                    if resp.status_code != 200:
                        print(f"  {batch}: HTTP {resp.status_code}", flush=True)
                        continue
                    for chunk in resp.iter_content(1 << 20):
                        tmp.write(chunk)
                tmp.flush()
                n = 0
                with zipfile.ZipFile(tmp.name) as z:
                    for name in z.namelist():
                        oid = Path(name).name.split("_")[0]
                        if oid not in ids:
                            continue
                        try:
                            ein, rank, facilities = read_return(z.read(name))
                        except (ET.ParseError, ValueError) as error:
                            print(f"{name}: unreadable return: {error}", file=sys.stderr)
                            continue
                        if ein not in returns or rank > returns[ein][0]:
                            returns[ein] = (rank, {})
                        if rank == returns[ein][0]:
                            candidates = returns[ein][1]
                            date = submission_date(ids[oid])
                            if date in candidates and candidates[date] != facilities:
                                candidates[date] = None
                            else:
                                candidates[date] = facilities
                        n += 1
                print(f"  {batch}: {n} valid returns ({len(returns)} EINs so far)", flush=True)
    rows = {}
    for ein, (_, candidates) in returns.items():
        latest = max((date for date in candidates if date is not None), default=None)
        selected = candidates[latest]
        if selected is None or candidates.get(None, selected) != selected:
            print(f"{ein}: unresolved return tie", file=sys.stderr)
        elif selected:
            rows[ein] = selected
    count = sum(map(len, rows.values()))
    check_not_smaller(OUT, count)
    cols = ["ein", "filer_name", "tax_period_end", "facility_name", "facility_name2", "address", "city", "state", "zip"]
    OUT.parent.mkdir(parents=True, exist_ok=True)
    with OUT.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        for ein in sorted(rows):
            for r in rows[ein]:
                w.writerow({k: r.get(k, "") for k in cols})
    print(f"{count} facilities from {len(rows)} EINs -> {OUT}")


if __name__ == "__main__":
    main(sys.argv[1:] or ["2025", "2024"])
