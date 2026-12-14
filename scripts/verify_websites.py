"""Confirm websites that only one source gives, by checking that the home page shows the hospital.

The compliance check blames a missing cms-hpt.txt on a hospital only when we are sure the website is
theirs (two sources agree, or its cms-hpt.txt names the hospital). For hospitals whose website comes
from one source only, this reads the website's home page (only the home page, no price data) and
keeps it as confirmed when the page shows the hospital's street address and ZIP, its city and ZIP,
or every distinctive word of its name. Writes data/registry/verified_websites.csv (ccn, domain,
evidence), which the site treats as a second source.

Usage: python scripts/verify_websites.py
"""

from __future__ import annotations

import csv
import sys
from concurrent.futures import ThreadPoolExecutor, TimeoutError, as_completed
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import pandas as pd  # noqa: E402

from find_websites import address_shown, name_shown, page_text, run_then_exit  # noqa: E402
from hpthub import http  # noqa: E402
from hpthub.registry import REG_DIR, ROOT  # noqa: E402

OUT = REG_DIR / "verified_websites.csv"
WORKERS = 32
TIME_LIMIT_SECONDS = 20 * 60
ERRORS_SHOWN = 3


def check(sess, h) -> dict | None:
    d = h["hpt_txt_domain"]
    text = page_text(sess, d)
    if not text:
        return None
    ev = address_shown(text, h)
    if not ev:
        for n in dict.fromkeys([h["name"], h.get("pos_name", "")]):
            if n and name_shown(text, n):
                ev = f"home page shows the name '{n}'"
                break
    return {"ccn": h["ccn"], "domain": d, "evidence": ev} if ev else None


def collect(ex: ThreadPoolExecutor, futs: list, seconds: float) -> tuple[list[dict], list[str], bool]:
    """The confirmed websites, the errors of the checks that failed, and whether time ran out.

    When time runs out the checks still queued are cancelled. The ones already running cannot be stopped; the
    process ends them with run_then_exit."""
    found: list[dict] = []
    errors: list[str] = []
    timed_out = False
    try:
        for fut in as_completed(futs, timeout=seconds):
            try:
                r = fut.result()
            except Exception as e:  # noqa: BLE001 - one bad website must not stop the run, but it is counted
                errors.append(f"{type(e).__name__}: {e}")
                continue
            if r:
                found.append(r)
    except TimeoutError:
        timed_out = True
    ex.shutdown(wait=False, cancel_futures=True)
    return found, errors, timed_out


def main() -> None:
    cat = pd.read_csv(ROOT / "data" / "catalog.csv", dtype=str).fillna("").drop_duplicates("ccn")
    todo = cat[cat["txt_check_reason"].str.contains("not sure this is the hospital", regex=False)]
    print(f"{len(todo)} hospitals whose website only one source gives")
    sess = http.session(retries=1)
    ex = ThreadPoolExecutor(max_workers=WORKERS)
    futs = [ex.submit(check, sess, h) for _, h in todo.iterrows()]
    found, errors, timed_out = collect(ex, futs, TIME_LIMIT_SECONDS)
    if timed_out:
        print("time limit reached")
    if errors:
        print(f"{len(errors)} checks failed, for example: {'; '.join(errors[:ERRORS_SHOWN])}")
    old = {}
    if OUT.exists():
        with OUT.open(newline="") as f:
            old = {(r["ccn"], r["domain"]): r for r in csv.DictReader(f)}
    for r in found:
        old[(r["ccn"], r["domain"])] = r
    with OUT.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["ccn", "domain", "evidence"])
        w.writeheader()
        for k in sorted(old):
            w.writerow(old[k])
    print(f"{len(found)} of {len(todo)} confirmed -> {OUT}", flush=True)


if __name__ == "__main__":
    run_then_exit(main)
