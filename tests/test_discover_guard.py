import builtins
import csv
import errno
import io
import os
import re
import shutil
import subprocess
from pathlib import Path

import pandas as pd
import pytest

from hpthub import discover, guard


NAMES = ("domains.csv", "hpt_txt_entries.csv", "hospital_mrfs.csv")


def snapshot(directory):
    return {p.name: p.read_bytes() for p in directory.iterdir()}


@pytest.fixture
def crawl(tmp_path, monkeypatch):
    monkeypatch.setattr(discover, "DISC_DIR", tmp_path)
    monkeypatch.delenv("HPTHUB_ALLOW_SHRINK", raising=False)
    monkeypatch.setattr(discover.progress, "_api", lambda *a, **kw: None)
    ids = [f"{i:03}" for i in reversed(range(50))]
    reg = pd.DataFrame({"ccn": ids, "domains": [f"{i}.example" for i in ids]})
    domains = pd.DataFrame({"domain": reg.domains, "found": True})
    entries = pd.DataFrame({"domain": reg.domains, "location_name": ids})
    links = pd.DataFrame({"ccn": ids, "match_status": "matched",
                          "mrf_url": [f"https://{d}/price.csv" for d in reg.domains]})
    monkeypatch.setattr(discover.registry, "load", lambda path=None: reg)
    monkeypatch.setattr(discover, "crawl", lambda ds, workers: (
        domains[domains.domain.isin(ds)], entries[entries.domain.isin(ds)]))
    monkeypatch.setattr(discover, "archive_pass", lambda reg, d, e, workers: (d, e))
    monkeypatch.setattr(discover, "match", lambda reg, d, e, universe: links[links.ccn.isin(reg.ccn)])
    monkeypatch.setattr(discover, "head_all", lambda urls: pd.DataFrame({"mrf_url": urls, "mrf_http_status": 200}))
    for name, frame in zip(NAMES, (domains, entries, links.assign(mrf_http_status=302))):
        frame.assign(previous=True).to_csv(tmp_path / name, index=False)
    return domains, entries, links


@pytest.mark.parametrize("stage", ["combined", "txt", "prices"])
@pytest.mark.parametrize("override", [False, True])
def test_reads_each_guarded_file_once(crawl, tmp_path, monkeypatch, stage, override):
    reads = {tmp_path / name: 0 for name in NAMES}
    if override:
        monkeypatch.setenv("HPTHUB_ALLOW_SHRINK", "1")

    def monitor(opener):
        def counted(file, mode="r", *args, **kwargs):
            if isinstance(file, (str, Path)) and Path(file) in reads and "r" in mode:
                reads[Path(file)] += 1
            return opener(file, mode, *args, **kwargs)
        return counted

    monkeypatch.setattr(builtins, "open", monitor(builtins.open))
    monkeypatch.setattr(io, "open", monitor(io.open))
    if stage == "prices":
        discover.run_head()
        expected = [0, 0, 1]
    else:
        discover.run(head=stage == "combined")
        expected = [0 if override else 1] * 3
        if stage == "txt":
            expected[2] = 1
    assert list(reads.values()) == expected


def test_blank_lines_do_not_inflate_baseline(crawl, tmp_path):
    path = tmp_path / NAMES[0]
    with path.open("a") as previous:
        previous.write("\n" * 20)
    assert guard.count_rows(path) == guard.PreviousCSV(path).count_rows() == 50
    discover.run(head=True)


def test_domain_baseline_requires_strict_csv(crawl, tmp_path):
    with (tmp_path / NAMES[0]).open("a") as previous:
        previous.write('"field"junk\n')
    with pytest.raises(SystemExit, match="cannot parse committed CSV"):
        discover.run(head=True)


def test_limited_run_keeps_previous_files(crawl, tmp_path):
    before = snapshot(tmp_path)
    with pytest.raises(SystemExit, match=r"domains.csv: .*rows"):
        discover.run(limit=1, head=False)
    assert snapshot(tmp_path) == before


@pytest.mark.parametrize("index", [1, 2], ids=["entries", "hospital_mrfs"])
def test_only_one_table_shrinks(crawl, tmp_path, index):
    path = tmp_path / NAMES[index]
    old = pd.read_csv(path)
    pd.concat([old, old]).to_csv(path, index=False)
    before = snapshot(tmp_path)
    with pytest.raises(SystemExit, match=rf"{NAMES[index]}: .*rows"):
        discover.run(head=False)
    assert snapshot(tmp_path) == before


@pytest.mark.parametrize("lost", [50, 7], ids=["outage", "fourteen_percent"])
def test_found_domains_collapse_without_losing_rows(crawl, tmp_path, lost):
    before = snapshot(tmp_path)
    crawl[0].loc[:lost - 1, "found"] = False
    with pytest.raises(SystemExit, match=rf"domains.csv: .*{50 - lost}/50 .*found domain count, below 90%"):
        discover.run(head=False)
    assert snapshot(tmp_path) == before


def test_second_write_runs_out_of_space(crawl, tmp_path, monkeypatch):
    before = snapshot(tmp_path)
    write = pd.DataFrame.to_csv
    writes = []

    def fail_second(frame, dest, **kwargs):
        write(frame, dest, **kwargs)
        writes.append(dest)
        if len(writes) == 2:
            raise OSError(errno.ENOSPC, "disk full")

    monkeypatch.setattr(pd.DataFrame, "to_csv", fail_second)
    with pytest.raises(OSError) as exc:
        discover.run(head=False)
    assert exc.value.errno == errno.ENOSPC
    assert snapshot(tmp_path) == before


def test_second_replace_fails(crawl, tmp_path, monkeypatch):
    """The first rename stays published if the second fails; only each file is atomic."""
    before = snapshot(tmp_path)
    replace = os.replace
    calls = []

    def fail_second(src, dst):
        calls.append(Path(dst).name)
        if len(calls) == 2:
            raise PermissionError("rename refused")
        replace(src, dst)

    monkeypatch.setattr(os, "replace", fail_second)
    with pytest.raises(PermissionError, match="rename refused"):
        discover.run(head=False)
    assert calls == list(NAMES[:2])
    before[NAMES[0]] = crawl[0].sort_values("domain").to_csv(index=False).encode()
    assert snapshot(tmp_path) == before


@pytest.mark.parametrize("previous", ["present", "missing", "empty", "legacy", "override"])
def test_publish_complete_csvs_in_order(crawl, tmp_path, monkeypatch, previous):
    domains, entries, links = crawl
    limit = None
    if previous == "override":
        monkeypatch.setenv("HPTHUB_ALLOW_SHRINK", "1")
        limit = 1
        domains, entries, links = (f.head(1) for f in crawl)
    elif previous != "present":
        for path in tmp_path.iterdir():
            if previous == "missing":
                path.unlink()
            else:
                path.write_text("old\n1\n" if previous == "legacy" else "")
    replace = os.replace
    published = []

    def publish(src, dst):
        assert Path(src).parent == Path(dst).parent == tmp_path
        assert Path(src).suffix != ".csv"
        replace(src, dst)
        published.append(Path(dst).name)

    monkeypatch.setattr(os, "replace", publish)
    discover.run(limit=limit, head=True)
    head = {col: 200 if col == "mrf_http_status" else None for col in discover.HEAD_COLS}
    expected = (domains.sort_values("domain"), entries.sort_values(["domain", "location_name"]),
                links.assign(**head, mrf_format="csv"))
    assert snapshot(tmp_path) == {name: f.to_csv(index=False).encode() for name, f in zip(NAMES, expected)}
    assert published == list(NAMES)


@pytest.mark.parametrize("combined", [False, True], ids=["prices", "combined"])
def test_head_outage_keeps_previous_files(crawl, tmp_path, monkeypatch, combined):
    before = snapshot(tmp_path)
    monkeypatch.setattr(discover, "head_all", lambda urls: pd.DataFrame({
        "mrf_url": urls, "mrf_http_status": [400, None] * (len(urls) // 2)}))
    with pytest.raises(SystemExit, match=r"hospital_mrfs.csv: .*HPTHUB_ALLOW_SHRINK=1"):
        if combined:
            discover.run(head=True)
        else:
            discover.run_head()
    assert snapshot(tmp_path) == before


def test_add_head_checks_uppercase_scheme_with_host(crawl, tmp_path):
    urls = ["HTTPS://example.org/price.csv"]
    checked = discover.add_head(pd.DataFrame({"mrf_url": urls}))
    assert checked.mrf_http_status.iloc[0] == 200
    guard.check_price_floors(tmp_path / NAMES[2], pd.DataFrame(), checked, head=True)


def test_add_head_records_hostless_error_without_counting_it(tmp_path, monkeypatch):
    monkeypatch.setattr(discover.progress, "_api", lambda *a, **kw: None)
    checked = discover.add_head(pd.DataFrame({"mrf_url": ["https:///x"]}))
    assert "No host supplied" in str(checked.mrf_error.iloc[0])
    assert isinstance(checked.mrf_access_issue.iloc[0], str) and checked.mrf_access_issue.iloc[0]
    guard.check_price_floors(tmp_path / NAMES[2], pd.DataFrame(), checked, head=True)


def test_more_healthy_rows_can_still_mean_a_worse_rate(crawl, tmp_path, monkeypatch):
    path = tmp_path / NAMES[2]
    old = pd.read_csv(path)
    old.loc[:24, ["mrf_url", "mrf_http_status"]] = ["", None]
    old.to_csv(path, index=False)
    before = snapshot(tmp_path)
    monkeypatch.setattr(discover, "head_all", lambda urls: pd.DataFrame({
        "mrf_url": urls, "mrf_http_status": [400] * 24 + [200] * 26}))
    with pytest.raises(SystemExit, match="hospital_mrfs.csv"):
        discover.run(head=True)
    assert snapshot(tmp_path) == before


def test_txt_override_carries_previous_head_results(crawl, tmp_path, monkeypatch):
    path = tmp_path / NAMES[2]
    previous = crawl[2].assign(mrf_http_status="503", mrf_error="unavailable", mrf_bytes="42")
    previous.to_csv(path, index=False)
    monkeypatch.setenv("HPTHUB_ALLOW_SHRINK", "1")
    discover.run(head=False)
    published = pd.read_csv(path, dtype=str, keep_default_na=False)
    columns = ["mrf_url", "mrf_http_status", "mrf_error", "mrf_bytes"]
    pd.testing.assert_frame_equal(published[columns], previous[columns])


def test_txt_stage_with_empty_previous_price_file(crawl, tmp_path):
    path = tmp_path / NAMES[2]
    path.write_bytes(b"")
    discover.run(head=False)
    assert pd.read_csv(path).mrf_http_status.isna().all()


def test_head_row_guard_on_custom_path(crawl, tmp_path, monkeypatch):
    path = (tmp_path / NAMES[2]).rename(tmp_path / "prices.csv")
    before = snapshot(tmp_path)
    monkeypatch.setattr(discover, "add_head", lambda m: m.head(1))
    with pytest.raises(SystemExit, match=r"prices.csv: .*rows"):
        discover.run_head(path)
    assert snapshot(tmp_path) == before


def test_normal_txt_then_prices(crawl, tmp_path, monkeypatch):
    domains, _, links = crawl
    domains.loc[0, "found"] = False
    links.loc[:4, "mrf_url"] = ""
    links.loc[10:19, "mrf_url"] += "?new"
    discover.run(head=False)
    path = tmp_path / NAMES[2]
    carried = pd.read_csv(path)
    # 45 rows keep a URL; the 10 rows whose URL changed have no status yet
    assert carried.mrf_url.count() == 45 and carried.mrf_http_status.count() == 35
    failed = set(links.loc[[5, 6, 7, 10], "mrf_url"])
    monkeypatch.setattr(discover, "head_all", lambda urls: pd.DataFrame({
        "mrf_url": urls, "mrf_http_status": [503 if u in failed else 399 for u in urls]}))
    discover.run_head()
    # 4 of the 45 links fail (rows 5, 6, 7 and 10)
    assert pd.read_csv(path).mrf_http_status.lt(400).sum() == 41


def test_manual_limit_covers_every_hospital():
    workflow = Path(__file__).resolve().parents[1] / ".github/workflows/discover.yml"
    text = workflow.read_text()
    default = re.search(r'(?m)^      limit:\n(?:        [^\n]*\n)*?        default: "(\d+)"$', text)
    assert default is not None, "missing numeric workflow limit default"
    step = text.split("      - name: Step 1 of 2,", 1)[1].split("\n      - ", 1)[0]
    fallback = re.search(r"(?m)^          LIMIT: \$\{\{ inputs\.limit \|\| '(\d+)' \}\}$", step)
    assert fallback is not None, "missing scheduled limit fallback"
    hospitals = len(discover.registry.load())
    assert int(default[1]) >= hospitals, "manual limit omits hospitals"
    assert int(fallback[1]) >= hospitals, "scheduled limit omits hospitals"


@pytest.mark.parametrize("changed", [40, 50])
def test_txt_url_turnover_does_not_hide_head_outage(crawl, tmp_path, monkeypatch, changed):
    crawl[2].loc[:changed - 1, "mrf_url"] += "?new"
    discover.run(head=False)
    before = snapshot(tmp_path)
    monkeypatch.setattr(discover, "head_all", lambda urls: pd.DataFrame({
        "mrf_url": urls, "mrf_http_status": [503] * changed + [200] * (50 - changed)}))
    with pytest.raises(SystemExit, match=r"hospital_mrfs.csv: .*healthy link"):
        discover.run_head()
    assert snapshot(tmp_path) == before


def test_shared_url_cannot_mask_failed_distinct_url(crawl, tmp_path, monkeypatch):
    path = tmp_path / NAMES[2]
    old = pd.read_csv(path, dtype=str)
    old.loc[:48, "mrf_url"] = "https://shared.example/price.csv"
    old.to_csv(path, index=False)
    before = snapshot(tmp_path)
    monkeypatch.setattr(discover, "head_all", lambda urls: pd.DataFrame({
        "mrf_url": urls, "mrf_http_status": [200 if "shared" in url else 503 for url in urls]}))
    with pytest.raises(SystemExit, match=r"hospital_mrfs.csv: .*healthy link"):
        discover.run_head()
    assert snapshot(tmp_path) == before


@pytest.mark.parametrize("head", [False, True])
def test_losing_price_urls_without_losing_hospitals(crawl, tmp_path, head):
    before = snapshot(tmp_path)
    crawl[2]["mrf_url"] = "/price.csv"
    with pytest.raises(SystemExit, match=r"hospital_mrfs.csv: .*price URL"):
        discover.run(head=head)
    assert snapshot(tmp_path) == before


def test_linked_floor_counts_only_http_rows_on_both_sides(tmp_path):
    old = pd.DataFrame({"mrf_url": ["HtTp://host/A"] * 10 + ["ftp://host/B"] * 40})
    new = pd.DataFrame({"mrf_url": ["hTtPs://host/C"] * 9})
    guard.check_price_floors(tmp_path / NAMES[2], old, new, head=False)
    with pytest.raises(SystemExit, match=r"8/10 .*price URL, below 90%"):
        guard.check_price_floors(tmp_path / NAMES[2], old, new.iloc[1:], head=False)


def test_count_rows_accepts_large_multiline_fields(tmp_path):
    path = tmp_path / "large.CsV"
    path.write_text('name\n"line one\n' + 'x' * (csv.field_size_limit() + 1) + '"\n')
    assert guard.count_rows(path) == 1


@pytest.mark.parametrize("name", ["prices.gz", "prices.xz", "prices.bz2", "prices.zst", "prices.zip",
                                  "prices.tar", "prices.txt", "prices"])
@pytest.mark.parametrize("operation", ["count", "prices", "discovery"])
def test_non_csv_target_is_refused(crawl, tmp_path, monkeypatch, name, operation):
    path = tmp_path / name
    if operation == "discovery":
        output = tmp_path / NAMES[2]
        output.rename(path)
        output.symlink_to(path.name)
    before = snapshot(tmp_path)
    monkeypatch.setenv("HPTHUB_ALLOW_SHRINK", "1")
    with pytest.raises(SystemExit, match=r"pass an uncompressed \.csv path"):
        if operation == "count":
            guard.count_rows(path)
        elif operation == "prices":
            discover.run_head(path)
        else:
            discover.run(head=False)
    assert snapshot(tmp_path) == before


def test_non_csv_alias_to_csv_is_refused(tmp_path):
    path = tmp_path / "prices.txt"
    path.symlink_to("prices.csv")
    with pytest.raises(SystemExit, match=r"pass an uncompressed \.csv path"):
        guard.count_rows(path)


@pytest.mark.parametrize("override", ["0", "1"])
def test_previous_csv_propagates_read_error(tmp_path, monkeypatch, override):
    path = tmp_path / "prices.csv"
    path.mkdir()
    monkeypatch.setenv("HPTHUB_ALLOW_SHRINK", override)
    with pytest.raises(IsADirectoryError):
        guard.PreviousCSV(path).frame


def test_previous_csv_rejects_compressed_target_at_construction(tmp_path):
    path = tmp_path / "prices.csv"
    path.symlink_to("prices.csv.gz")
    with pytest.raises(SystemExit, match=r"pass an uncompressed \.csv path"):
        guard.PreviousCSV(path)


def test_override_does_not_require_a_readable_baseline(tmp_path, monkeypatch):
    path = tmp_path / "large.csv"
    path.write_bytes(b"\xff")
    monkeypatch.setenv("HPTHUB_ALLOW_SHRINK", "1")
    guard.check_not_smaller(path, 0)


@pytest.mark.parametrize("old_value,new_value", [(True, "True"), ("TRUE", "true")])
def test_found_count_accepts_csv_or_boolean_frames(tmp_path, old_value, new_value):
    previous = pd.DataFrame({"found": [old_value]})
    current = pd.DataFrame({"found": [new_value]})
    current.loc[1, "found"] = "false"
    guard.check_found_floor(tmp_path / NAMES[0], previous, current)
    with pytest.raises(SystemExit, match="found domain count"):
        guard.check_found_floor(tmp_path / NAMES[0], previous, current.iloc[1:])


@pytest.mark.parametrize("combined", [True, False])
def test_one_healthy_replacement_among_fifty_refuses(crawl, tmp_path, monkeypatch, combined):
    crawl[2]["mrf_url"] += "?new"
    if not combined:
        discover.run(head=False)
    before = snapshot(tmp_path)
    monkeypatch.setattr(discover, "head_all", lambda urls: pd.DataFrame({
        "mrf_url": urls, "mrf_http_status": [200] + [503] * 49}))
    with pytest.raises(SystemExit, match="healthy link"):
        if combined:
            discover.run(head=True)
        else:
            discover.run_head()
    assert snapshot(tmp_path) == before


def test_partial_turnover_preserves_overall_health(crawl, tmp_path, monkeypatch):
    path = tmp_path / NAMES[2]
    old = pd.read_csv(path)
    old.loc[:9, "mrf_http_status"] = 503
    old.to_csv(path, index=False)
    crawl[2].loc[:9, "mrf_url"] += "?new"
    discover.run(head=False)
    monkeypatch.setattr(discover, "head_all", lambda urls: pd.DataFrame({
        "mrf_url": urls, "mrf_http_status": [503 if u.endswith("?new") else 200 for u in urls]}))
    discover.run_head()
    assert pd.read_csv(path).mrf_http_status.eq(200).sum() == 40


def test_small_common_set_does_not_set_relative_floor(crawl, tmp_path, monkeypatch):
    crawl[2].loc[:29, "mrf_url"] += "?new"
    discover.run(head=False)
    monkeypatch.setattr(discover, "head_all", lambda urls: pd.DataFrame({
        "mrf_url": urls, "mrf_http_status": [200 if u.endswith("?new") else 503 for u in urls]}))
    discover.run_head()
    assert pd.read_csv(tmp_path / NAMES[2]).mrf_http_status.eq(200).sum() == 30


def test_non_http_links_do_not_lower_health(crawl, tmp_path, monkeypatch):
    path = tmp_path / NAMES[2]
    old = pd.read_csv(path)
    old.loc[:10, "mrf_url"] = [u.replace("https://", "ftp://" if i % 2 else "")
                                for i, u in enumerate(old.loc[:10, "mrf_url"])]
    old.loc[:10, "mrf_http_status"] = None
    old.loc[11:29, "mrf_http_status"] = 503
    old.to_csv(path, index=False)
    failed = set(old.loc[11:29, "mrf_url"])
    monkeypatch.setattr(discover, "head_all", lambda urls: pd.DataFrame({
        "mrf_url": urls, "mrf_http_status": [503 if u in failed else 200 for u in urls]}))
    discover.run_head()
    assert pd.read_csv(path).mrf_http_status.eq(200).sum() == 20


def test_only_previously_checked_surviving_urls_set_relative_floor(tmp_path):
    urls = [f"https://example.org/{i}" for i in range(50)]
    old = pd.DataFrame({"mrf_url": urls, "mrf_http_status": [200] * 50})
    new = old.copy()
    new.loc[:24, "mrf_url"] += "?new"
    new.loc[:24, "mrf_http_status"] = 503
    # Exactly half healthy overall. The 25 common URLs are still all healthy.
    guard.check_price_floors(tmp_path / NAMES[2], old, new, head=True)
    new.loc[:24, "mrf_http_status"] = 200
    new.loc[25:27, "mrf_http_status"] = 503
    with pytest.raises(SystemExit, match="healthy link"):
        guard.check_price_floors(tmp_path / NAMES[2], old, new, head=True)


def test_recorded_errors_count_toward_common_set(tmp_path):
    old = pd.DataFrame({"mrf_url": [f"https://example.org/{i}" for i in range(10)],
                        "mrf_http_status": [200] * 4 + [None] * 6,
                        "mrf_error": [""] * 4 + ["timeout"] + [""] * 5})
    new = old.assign(mrf_http_status=[503] * 4 + [200] * 6)
    with pytest.raises(SystemExit, match="healthy link"):
        guard.check_price_floors(tmp_path / NAMES[2], old, new, head=True)


def test_absolute_floor_without_a_baseline(tmp_path):
    current = pd.DataFrame({"mrf_url": ["HtTp://example.org/a", "hTtPs://example.org/b"],
                            "mrf_http_status": [503, None]})
    with pytest.raises(SystemExit, match=r"healthy link share is 0/2 .*below 50%"):
        guard.check_price_floors(tmp_path / NAMES[2], pd.DataFrame(), current, head=True)


def test_prices_with_low_previous_health(crawl, tmp_path, monkeypatch):
    path = tmp_path / NAMES[2]
    urls = [f"https://example.org/{i:02}" for i in range(100)]
    statuses = [200] * 40 + [503] * 60
    pd.DataFrame({"ccn": range(100), "mrf_url": urls, "mrf_http_status": statuses}).to_csv(path, index=False)
    monkeypatch.setattr(discover, "head_all", lambda urls: pd.DataFrame({"mrf_url": urls, "mrf_http_status": statuses}))
    before = path.read_bytes()
    with pytest.raises(SystemExit, match=r"40/100 .*below 50%.*HPTHUB_ALLOW_SHRINK=1 once"):
        discover.run_head(path)
    assert path.read_bytes() == before

    monkeypatch.setenv("HPTHUB_ALLOW_SHRINK", "1")
    discover.run_head(path)
    published = pd.read_csv(path)
    assert "mrf_format" in published
    assert published.mrf_http_status.tolist() == statuses


@pytest.mark.parametrize("statuses", [[200] * 4 + [503] * 6 + [None] * 90, [503] * 100],
                         ids=["partially_checked", "zero_healthy"])
def test_outage_with_unhealthy_baseline(tmp_path, statuses):
    urls = [f"https://example.org/{i}" for i in range(100)]
    previous = pd.DataFrame({"mrf_url": urls, "mrf_http_status": statuses})
    with pytest.raises(SystemExit, match=r"healthy link share is 0/100 .*below 50%"):
        guard.check_price_floors(tmp_path / NAMES[2], previous, previous.assign(mrf_http_status=503), head=True)


def test_exact_relative_health_floor_passes(tmp_path):
    previous = pd.DataFrame({"mrf_url": [f"http://example.org/{i}" for i in range(100)],
                             "mrf_http_status": [200] * 80 + [503] * 20})
    current = previous.assign(mrf_http_status=[200] * 72 + [503] * 28)
    guard.check_price_floors(tmp_path / NAMES[2], previous, current, head=True)
    current.loc[71, "mrf_http_status"] = 503
    with pytest.raises(SystemExit, match="healthy link"):
        guard.check_price_floors(tmp_path / NAMES[2], previous, current, head=True)


@pytest.mark.parametrize("head", [False, True])
def test_override_skips_corrupt_guard_baselines(crawl, tmp_path, monkeypatch, head):
    for name in NAMES:
        (tmp_path / name).write_bytes(b"\xff")
    monkeypatch.setenv("HPTHUB_ALLOW_SHRINK", "1")
    discover.run(head=head)
    assert pd.read_csv(tmp_path / NAMES[0]).found.all()
    statuses = pd.read_csv(tmp_path / NAMES[2]).mrf_http_status
    assert (statuses.eq(200) if head else statuses.isna()).all()


@pytest.mark.parametrize("name", ["domains.csv", "hospital_mrfs.csv"])
@pytest.mark.parametrize("data", [b"\xff", b"a,b\n1,2\n1,2,3\n"], ids=["encoding", "fields"])
def test_corrupt_baseline_stops_before_crawl(crawl, tmp_path, monkeypatch, name, data):
    (tmp_path / name).write_bytes(data)
    monkeypatch.setattr(discover, "crawl", lambda *a, **kw: pytest.fail("crawl called"))
    with pytest.raises(SystemExit, match=rf"(?s){name}: cannot parse committed CSV.*HPTHUB_ALLOW_SHRINK=1"):
        discover.run(head=True)


@pytest.mark.parametrize("data", [b"\xff", b'domain,location_name\n"a"b,c\n'], ids=["encoding", "quotes"])
def test_corrupt_entries_stop_before_crawl(crawl, tmp_path, monkeypatch, data):
    path = tmp_path / "hpt_txt_entries.csv"
    path.write_bytes(data)
    monkeypatch.setattr(discover, "crawl", lambda *a, **kw: pytest.fail("crawl called"))
    monkeypatch.setattr(discover, "head_all", lambda urls: pytest.fail("head_all called"))
    with pytest.raises(SystemExit, match=r"hpt_txt_entries\.csv: cannot parse committed CSV"):
        discover.run(head=True)


def test_corrupt_carried_statuses_refuse_without_override(crawl, tmp_path):
    (tmp_path / NAMES[2]).write_bytes(b"\xff")
    before = snapshot(tmp_path)
    with pytest.raises(SystemExit, match=r"hospital_mrfs.csv: cannot parse committed CSV.*HPTHUB_ALLOW_SHRINK=1"):
        discover.run(head=False)
    assert snapshot(tmp_path) == before


@pytest.mark.parametrize("override", [False, True])
def test_run_head_requires_readable_input(crawl, tmp_path, monkeypatch, override):
    path = tmp_path / NAMES[2]
    path.write_bytes(b"\xff")
    if override:
        monkeypatch.setenv("HPTHUB_ALLOW_SHRINK", "1")
    with pytest.raises(SystemExit) as error:
        discover.run_head(path)
    message = str(error.value)
    assert f"{path.name}: cannot parse committed CSV" in message
    assert "Fix or restore it" in message and "even with HPTHUB_ALLOW_SHRINK=1" in message
    assert path.read_bytes() == b"\xff"


@pytest.mark.parametrize("override", [False, True])
def test_run_head_strict_input_before_head(crawl, tmp_path, monkeypatch, override):
    path = tmp_path / NAMES[2]
    path.write_text('ccn,mrf_url\n"001"x,https://example.org/price.csv\n')
    if override:
        monkeypatch.setenv("HPTHUB_ALLOW_SHRINK", "1")
        discover.run_head(path)
        assert pd.read_csv(path).mrf_http_status.tolist() == [200]
    else:
        monkeypatch.setattr(discover, "head_all", lambda urls: pytest.fail("head_all called"))
        with pytest.raises(SystemExit, match=r"hospital_mrfs\.csv: cannot parse committed CSV"):
            discover.run_head(path)


def test_prices_override_publishes_smaller_unhealthy_result(crawl, tmp_path, monkeypatch):
    path = tmp_path / NAMES[2]
    monkeypatch.setenv("HPTHUB_ALLOW_SHRINK", "1")
    monkeypatch.setattr(discover, "add_head", lambda m: m.head(1).assign(mrf_http_status=503))
    discover.run_head(path)
    assert pd.read_csv(path).mrf_http_status.tolist() == [503]


def test_symlinked_price_output_updates_target(crawl, tmp_path):
    path = tmp_path / NAMES[2]
    target = tmp_path / "source" / "prices.CSV"
    target.parent.mkdir()
    path.rename(target)
    path.symlink_to(target.relative_to(tmp_path))
    discover.run_head(path)
    assert path.is_symlink()
    assert pd.read_csv(target).mrf_http_status.eq(200).all()


def test_count_rows_works_with_a_c_long_limit(tmp_path, monkeypatch):
    original = csv.field_size_limit
    initial = original()

    def windows_limit(value):
        if value > 2**31 - 1:
            raise OverflowError("value does not fit a Windows C long")
        return original(value)

    path = tmp_path / "large.csv"
    path.write_text("name\n" + "x" * (initial + 1) + "\n")
    monkeypatch.setattr(csv, "field_size_limit", windows_limit)
    assert guard.count_rows(path) == 1
    assert original() == initial


def test_leftover_staging_file_is_ignored_by_git():
    root = Path(__file__).resolve().parent.parent
    if shutil.which("git") is None:
        pytest.skip("git is not installed")
    if not (root / ".git").exists():
        pytest.skip("source tree is not a git checkout")
    result = subprocess.run(["git", "check-ignore", "-q", "exports/.prices.csv.0123456789abcdef0123456789abcdef.tmp"], cwd=root)
    assert result.returncode == 0


@pytest.mark.parametrize("statuses", [[200, 503], [503, 200], [200, None], [None, 200]])
def test_every_observation_must_be_healthy(tmp_path, statuses):
    current = pd.DataFrame({"mrf_url": ["https://HOST/a", "https://host/a"], "mrf_http_status": statuses})
    with pytest.raises(SystemExit, match="healthy link share is 0/1"):
        guard.check_price_floors(tmp_path / NAMES[2], pd.DataFrame(), current, head=True)


def test_health_counts_case_variants_once(tmp_path):
    urls = ["https://HOST/a", "HTTPS://host/a", "https://host/A", "https://host/b"]
    new = pd.DataFrame({"mrf_url": urls, "mrf_http_status": [200, 200, 503, 503]})
    with pytest.raises(SystemExit, match="healthy link share is 1/3"):
        guard.check_price_floors(tmp_path / NAMES[2], pd.DataFrame(), new, head=True)


@pytest.mark.parametrize("authority", ["EXAMPLE.ORG", "exam\tple.org", "exam\rple.org", "exam\nple.org"])
def test_relative_health_matches_case_variants(tmp_path, authority):
    old = pd.DataFrame({"mrf_url": [f"HTTPS://{authority}/price.csv", f"HTTPS://{authority}/b"], "mrf_http_status": 200})
    new = pd.DataFrame({"mrf_url": ["https://example.org/price.csv", "https://example.org/b"], "mrf_http_status": [200, 503]})
    with pytest.raises(SystemExit, match="1/2 .*previously checked URLs"):
        guard.check_price_floors(tmp_path / NAMES[2], old, new, head=True)


@pytest.mark.parametrize("scheme,default,other", [("https", "443", "80"), ("http", "80", "443")])
@pytest.mark.parametrize("explicit_first", [True, False])
def test_health_groups_default_ports_only(tmp_path, scheme, default, other, explicit_first):
    base = f"{scheme}://user:pass@[::1]"
    urls = [f"{base}/a", f"{base}:{default}/a"]
    if explicit_first:
        urls.reverse()
    current = pd.DataFrame({"mrf_url": [*urls, f"{base}:{other}/a", f"{base}/b"],
                            "mrf_http_status": [503, 200, 200, 503]})
    with pytest.raises(SystemExit, match="healthy link share is 1/3"):
        guard.check_price_floors(tmp_path / NAMES[2], pd.DataFrame(), current, head=True)


@pytest.mark.parametrize("port", ["abc", "99999"])
def test_invalid_port_keeps_url_opaque(port):
    for host in ("host", "HOST"):
        url = f"https://{host}:{port}/a"
        assert guard.price_url_key(url) == url


@pytest.mark.parametrize("port,suffix", [("08080", ":8080"), ("443", "")])
def test_price_url_key_normalizes_numeric_ports(port, suffix):
    canonical = f"https://host{suffix}/a"
    assert guard.price_url_key(f"https://HOST:{port}/a") == guard.price_url_key(canonical) == canonical


def test_empty_port_has_same_key_as_absent_port():
    assert guard.price_url_key("https://host:/a") == guard.price_url_key("https://host/a") == "https://host/a"


def test_url_keys_preserve_empty_query_and_fragment(tmp_path):
    urls = ["https://HOST/a", "https://host/a?", "https://host/a#"]
    current = pd.DataFrame({"mrf_url": urls, "mrf_http_status": [200, 503, 503]})
    with pytest.raises(SystemExit, match="healthy link share is 1/3"):
        guard.check_price_floors(tmp_path / NAMES[2], pd.DataFrame(), current, head=True)


def test_hostless_urls_do_not_count(tmp_path):
    old = pd.DataFrame({"mrf_url": ["https://host/x", "https:///x", "https://"]})
    new = pd.DataFrame({"mrf_url": ["https:///x", "https://", "https://[broken"]})
    with pytest.raises(SystemExit, match="0/1 .*price URL"):
        guard.check_price_floors(tmp_path / NAMES[2], old, new, head=False)


def test_all_staged_csvs_are_synced_before_replace(tmp_path, monkeypatch):
    frame = pd.DataFrame({"value": [1]})
    targets = [(tmp_path / name, frame) for name in NAMES]
    synced = {}
    replace = os.replace

    def record_sync(fd):
        stat = os.fstat(fd)
        synced[stat.st_ino] = stat.st_size

    def checked_replace(src, dst):
        assert len(synced) == len(targets)
        assert synced[src.stat().st_ino] == len(frame.to_csv(index=False).encode())
        replace(src, dst)

    monkeypatch.setattr(os, "fsync", record_sync)
    monkeypatch.setattr(os, "replace", checked_replace)
    guard.replace_all(targets)
    assert all(path.exists() for path, _ in targets)


def test_duplicate_output_refused_before_staging(tmp_path, monkeypatch):
    path = tmp_path / "domains.csv"
    path.write_text("previous")
    alias = tmp_path / "prices.csv"
    alias.symlink_to(path.name)
    frame = pd.DataFrame({"new": [1]})
    monkeypatch.setattr(frame, "to_csv", lambda *a, **kw: pytest.fail("staged before checking paths"))
    with pytest.raises(SystemExit, match="same.*domains.csv"):
        guard.replace_all([(path, frame), (alias, frame)])
    assert path.read_text() == "previous" and alias.is_symlink()


def test_unparseable_baseline_refuses_unless_overridden(tmp_path, monkeypatch):
    path = tmp_path / "prices.csv"
    path.write_text('name\n"unterminated\nrow2\nrow3\n')
    with pytest.raises(SystemExit, match="prices.csv.*[Ff]ix or restore.*HPTHUB_ALLOW_SHRINK=1"):
        guard.check_not_smaller(path, 1)
    monkeypatch.setenv("HPTHUB_ALLOW_SHRINK", "1")
    guard.check_not_smaller(path, 1)


@pytest.mark.parametrize("status", [0, 99])
def test_invalid_status_is_not_healthy(tmp_path, status):
    new = pd.DataFrame({"mrf_url": ["https://host/a", "https://host/b"], "mrf_http_status": [status, 503]})
    with pytest.raises(SystemExit, match="healthy link share is 0/2"):
        guard.check_price_floors(tmp_path / NAMES[2], pd.DataFrame(), new, head=True)
    new.loc[0, "mrf_http_status"] = 100
    guard.check_price_floors(tmp_path / NAMES[2], pd.DataFrame(), new, head=True)


def test_missing_found_column_reports_lost_domains(tmp_path):
    with pytest.raises(SystemExit, match="0/1 .*found domain count, below 90%"):
        guard.check_found_floor(tmp_path / NAMES[0], pd.DataFrame({"found": [True]}), pd.DataFrame())


def test_missing_url_column_reports_lost_links(tmp_path):
    old = pd.DataFrame({"mrf_url": ["https://host/a"]})
    with pytest.raises(SystemExit, match="0/1 .*price URL"):
        guard.check_price_floors(tmp_path / NAMES[2], old, pd.DataFrame({"ccn": ["001"]}), head=False)


def test_absent_health_columns_are_unchecked(tmp_path):
    new = pd.DataFrame({"mrf_url": ["https://host/a"]})
    with pytest.raises(SystemExit, match="healthy link share is 0/1"):
        guard.check_price_floors(tmp_path / NAMES[2], pd.DataFrame(), new, head=True)
