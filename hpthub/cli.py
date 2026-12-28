"""Command line interface: ``python -m hpthub <command>``."""

from __future__ import annotations

import argparse
import hashlib
import os
import sys
from pathlib import Path

import pandas as pd
import requests

from . import discover, registry

ROOT = registry.ROOT


def cmd_cms_download(a):
    registry.download_cms(Path(a.out))
    print(f"CMS files written to {a.out}")


def cmd_registry(a):
    df = registry.build(Path(a.cms_dir), min_beds=a.min_beds, acute_only=a.acute_only)
    p = registry.save(df)
    print(f"{len(df)} hospitals -> {p} ({(df['domains'] != '').sum()} with a candidate domain)")


def _targets(limit: int | None, include_exempt: bool) -> pd.DataFrame:
    reg = registry.load()
    if not include_exempt:
        reg = reg[reg["hpt_exempt"].astype(str).str.lower() != "true"]
    # alphabetical by hospital name
    reg = reg.assign(_n=reg["name"].str.upper()).sort_values(["_n", "ccn"]).drop(columns="_n")
    return reg.head(limit) if limit else reg


def cmd_discover(a):
    if a.stage == "prices":
        discover.run_head()
        return
    reg = _targets(a.limit, a.include_exempt)
    tmp = ROOT / "data" / "registry" / ".targets.csv"
    reg.to_csv(tmp, index=False)
    try:
        discover.run(tmp, workers=a.workers, head=a.stage == "all")
    finally:
        tmp.unlink(missing_ok=True)


def cmd_site(a):
    from . import site
    p = site.build()
    print(f"site data -> {p}")

def cmd_download(a):
    from .download import get_mrf_url_groups, download_mrf

    if os.getenv("GITHUB_ACTIONS") and not a.dry_run:
        sys.exit("MRF downloads must be run locally.")

    failed = False

    try:
        groups = get_mrf_url_groups(a.ccn, a.catalog)
    except FileNotFoundError as error:
        sys.exit(f"MRF catalog not found: {error.filename}. Supply its path with --catalog.")
    except (OSError, ValueError) as error:
        sys.exit(f"Cannot read MRF catalog: {error}. Supply a valid CSV with --catalog.")

    for ccn, urls in groups.items():
        if not urls:
            print(f"{ccn}: No matching MRF found")
            failed = True
            continue

        for url, fmt in urls.items():
            if a.dry_run:
                print(f"{ccn}: {url}")
                continue

            file_id = hashlib.sha256(url.encode()).hexdigest()[:16]
            extension = discover.mrf_format(url)

            if not extension:
                extension = fmt if fmt in {"csv", "json", "zip", "xlsx", "xls"} else "bin"

            filename = f"{ccn}_{file_id}.{extension}"

            try:
                path = download_mrf(ccn, url, filename, out=a.out, min_free_gb=a.min_free_gb)
                print(f"{ccn}: {path}")

            except (requests.RequestException, OSError, ValueError) as error:
                print(f"{ccn}: {error}")
                failed = True

    if failed:
        sys.exit(1)

def main(argv=None):
    p = argparse.ArgumentParser(prog="hpthub", description=__doc__)
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("cms-download", help="download CMS Hospital General Information + POS")
    s.add_argument("--out", default=str(registry.CMS_DIR))
    s.set_defaults(fn=cmd_cms_download)
    s = sub.add_parser(
        "download",
        help="Download hospital machine-readable files"
    )

    s.add_argument(
        "--ccn",
        nargs="+",
        required=True,
        help="One or more hospital CCNs"
    )

    s.add_argument(
        "--out",
        type=Path,
        default=None,
        help="Custom directory for downloaded files and manifest"
    )

    s.add_argument("--catalog", type=Path, help="Path to hospital_mrfs.csv (default: checkout catalog)")

    s.add_argument(
        "--min-free-gb",
        type=float,
        default=5,
        help="Free disk space (GB) to keep in reserve while downloading (default: 5)"
    )

    s.add_argument(
        "--dry-run",
        action="store_true",
        help="Preview downloads without retrieving files"
    )

    s.set_defaults(fn=cmd_download)

    s = sub.add_parser("registry", help="build data/registry/hospitals.csv from CMS files")
    s.add_argument("--cms-dir", default=str(registry.CMS_DIR))
    s.add_argument("--min-beds", type=int, default=0)
    s.add_argument("--acute-only", action="store_true")
    s.set_defaults(fn=cmd_registry)

    s = sub.add_parser("discover", help="fetch cms-hpt.txt for the first N hospitals, alphabetically")
    s.add_argument("--limit", type=int, default=100)
    s.add_argument("--workers", type=int, default=16)
    s.add_argument("--include-exempt", action="store_true", help="include VA/DoD hospitals")
    s.add_argument("--stage", choices=["all", "txt", "prices"], default="all",
                   help="txt: read cms-hpt.txt files only; prices: then check the price-file links")
    s.set_defaults(fn=cmd_discover)

    s = sub.add_parser("site", help="build data.json for the static browser")
    s.set_defaults(fn=cmd_site)

    a = p.parse_args(argv)
    a.fn(a)


if __name__ == "__main__":
    main()
