"""The price-count estimate must count every format the crawler reports, and the crawl's per-file columns must
reach the catalog (PR 37 added mrf_last_updated_on; nothing checked that it was carried and published)."""

import pandas as pd
import pytest

from hpthub import discover, site


def catalog(*files):
    return pd.DataFrame([{"ccn": f"{i:06d}", "mrf_url": f"https://h.org/{i}", "mrf_size_mb": str(mb), "mrf_format": fmt}
                         for i, (fmt, mb) in enumerate(files, 1)])


def test_a_gzip_file_counts_toward_the_totals():
    totals = site.price_totals(catalog(("gzip", 100)))
    assert totals["total_gb"] == 0.1
    assert totals["est_prices"] == int(100 * 1e6 / 22)


def test_every_format_the_crawler_can_report_is_either_estimated_or_deliberately_left_out():
    reported = {fmt for _, fmt in discover._FORMATS}
    assert reported - set(site.BYTES_PER_PRICE) == {"xls", "xml", "txt"}  # a new format forces a decision here


def test_mrf_last_updated_on_is_carried_forward_and_published():
    assert "mrf_last_updated_on" in discover.HEAD_COLS
    assert "mrf_last_updated_on" in site.CATALOG_COLUMNS
    assert "mrf_last_updated_on_iso" in site.CATALOG_COLUMNS


def test_carry_head_reuses_the_date_from_the_previous_crawl(tmp_path, monkeypatch):
    old = pd.DataFrame([{"ccn": "1", "mrf_url": "https://h.org/a.csv", "mrf_http_status": "200", "mrf_content_type": "text/csv",
                         "mrf_last_updated_on": "2026-07-01", "mrf_filename": "", "mrf_final_url": ""}])
    old.to_csv(tmp_path / "hospital_mrfs.csv", index=False)
    monkeypatch.setattr(discover, "DISC_DIR", tmp_path)
    new = pd.DataFrame([{"ccn": "1", "mrf_url": "https://h.org/a.csv"}, {"ccn": "2", "mrf_url": "https://h.org/b.csv"}])
    got = discover.carry_head(new).set_index("mrf_url")
    assert got.loc["https://h.org/a.csv", "mrf_last_updated_on"] == "2026-07-01"
    assert got.loc["https://h.org/a.csv", "mrf_format"] == "csv"
    assert pd.isna(got.loc["https://h.org/b.csv", "mrf_last_updated_on"])


def test_the_content_type_of_an_error_page_does_not_give_a_format():
    m = pd.DataFrame([{"mrf_url": "https://h.org/download?id=7", "mrf_content_type": "text/csv", "mrf_filename": "",
                       "mrf_final_url": "", "mrf_http_status": status} for status in ("404", "200")])
    assert list(discover._formats(m)["mrf_format"]) == ["", "csv"]


@pytest.mark.parametrize("status, expected", [(199, True), (200, False), (299, False), (300, True), (399, True), (404, True),
                                              ("403.0", True), ("200.0", False), ("", False), (None, False), (float("nan"), False)])
def test_what_counts_as_an_error_status(status, expected):
    assert discover._is_error(status) is expected


@pytest.mark.parametrize("date, expected", [("2026-07-01", "2026-07-01"), ("x" * 40, "x" * 40), ("x" * 41, "")])
def test_an_overlong_last_updated_on_is_dropped(date, expected):
    csv_head = f"hospital_name,last_updated_on,version\nA,{date},3.0.0\n".encode()
    json_head = f'{{"hospital_name": "A", "last_updated_on": "{date}"}}'.encode()
    assert discover.last_updated_on(csv_head) == expected
    assert discover.last_updated_on(json_head) == expected


# the values below are the formats found in data/catalog.csv, plus impossible dates and look-alikes that are not in it yet
@pytest.mark.parametrize("raw, iso", [
    ("2026-07-01", "2026-07-01"),
    ("5/23/2026", "2026-05-23"),     # month first: the CMS rule for CSV files
    ("01/08/2026", "2026-01-08"),    # not read as 1 August
    ("4/9/2026", "2026-04-09"),
    ("12/31/2025", "2025-12-31"),
    ("02/29/2024", "2024-02-29"),
    ("06-30-26", ""),                # CCNs 050226, 050854
    ("4/22/26", ""),                 # CCN 194103: two-digit year
    ("dba Rice Medical Center", ""), # CCN 451312: a hospital name
    ("13/5/2026", ""),               # no 13th month
    ("2026-02-30", ""),
    ("02/29/2025", ""),
    ("2026-13-01", ""),
    ("2026/07/01", ""),
    ("\uff12\uff10\uff12\uff16-07-01", ""),  # full-width digits
    ("", ""),
    (None, ""),
    (float("nan"), ""),
    (pd.NA, ""),
    (20260701, ""),
])
def test_the_iso_date_of_a_last_updated_on(raw, iso):
    assert site.iso_date(raw) == iso


def crawl_with_dates(tmp_path, monkeypatch, raw):
    disc = tmp_path / "data" / "discovery"
    disc.mkdir(parents=True)
    pd.DataFrame([{"ccn": f"{i:06d}", "hpt_txt_domain": "a.org", "match_status": "matched", "mrf_url": f"https://a.org/{i}.csv",
                   "mrf_last_updated_on": r} for i, r in enumerate(raw, 1)]).to_csv(disc / "hospital_mrfs.csv", index=False)
    n = len(raw)
    reg = pd.DataFrame({"ccn": [f"{i:06d}" for i in range(1, n + 1)], "name": ["H"] * n, "state": ["IL"] * n, "beds": ["1"] * n})
    monkeypatch.setattr(site, "ROOT", tmp_path)
    monkeypatch.setattr(site.registry, "load", lambda *a, **k: reg.copy())


def test_catalog_md_shows_the_iso_date_in_its_own_column(tmp_path, monkeypatch):
    crawl_with_dates(tmp_path, monkeypatch, ["2026-07-01", "5/23/2026", "06-30-26"])
    site.build()
    lines = [line for line in (tmp_path / "CATALOG.md").read_text().splitlines() if line.startswith("|")]
    header, separator, *body = [[c.strip() for c in line.strip("|").split("|")] for line in lines]
    assert body[0][header.index("cms-hpt.txt")] == "[a.org](<https://a.org/cms-hpt.txt>)"
    assert len(separator) == len(header)
    assert "Last updated on" in header
    assert [r[header.index("Last updated on")] for r in body] == ["2026-07-01", "2026-05-23", ""]


def test_the_catalog_keeps_the_raw_last_updated_on_and_adds_its_iso_date(tmp_path, monkeypatch):
    raw = ["2026-07-01", "5/23/2026", "06-30-26", "dba Rice Medical Center", ""]
    crawl_with_dates(tmp_path, monkeypatch, raw)
    cat = site.catalog()
    assert list(cat["mrf_last_updated_on"]) == raw
    assert list(cat["mrf_last_updated_on_iso"]) == ["2026-07-01", "2026-05-23", "", "", ""]


def test_catalog_uses_domain_checked_at_crawl_date(tmp_path, monkeypatch):
    crawl_with_dates(tmp_path, monkeypatch, ["2026-07-01"])
    pd.DataFrame([
        {
            "domain": "a.org",
            "url": "https://a.org/cms-hpt.txt",
            "source": "live",
            "checked_at": "2026-01-02T15:04:05Z",
        }
    ]).to_csv(tmp_path / "data" / "discovery" / "domains.csv", index=False)
    cat = site.catalog()
    assert list(cat["checked_at"]) == ["2026-01-02"]


def test_storage_is_independent_of_price_rates():
    totals = site.price_totals(catalog(('xls', 1000), ('csv', 100), ('csv', '')))
    assert totals['total_gb'] == 1.2
    assert totals['measured_gb'] == 1.1
    assert totals['imputed_gb'] == 0.1
    assert totals['est_prices'] == int(200e6 / 220)


def test_invalid_byte_counts_keep_rows_with_diagnostics(tmp_path, monkeypatch, capsys):
    sizes = ['unknown', 'inf', 'NaN', '-1', '2048']
    crawl_with_dates(tmp_path, monkeypatch, [''] * len(sizes))
    path = tmp_path / 'data/discovery/hospital_mrfs.csv'
    pd.read_csv(path, dtype=str).assign(mrf_bytes=sizes).to_csv(path, index=False)
    assert list(site.catalog()['mrf_size_mb']) == ['', '', '', '', '0.002048']
    messages = capsys.readouterr().err.splitlines()
    for i, value in enumerate(sizes[:-1], 1):
        assert any(f'{i:06d}' in msg and value in msg for msg in messages)


@pytest.mark.parametrize('source,url,final,cell', [
    ('Internet Archive', 'https://archive.org/dated', 'https://a.org/', '[a.org](<https://archive.org/dated>)'),
    ('saved copy', 'snapshot:a.org', '', 'a.org (saved copy)'),
    ('live', 'https://a.org/', 'http://a.org/file', '[a.org](<http://a.org/file>)'),
])
def test_markdown_identifies_actual_evidence(tmp_path, monkeypatch, source, url, final, cell):
    crawl_with_dates(tmp_path, monkeypatch, [''])
    pd.DataFrame([dict(domain='a.org', source=source, url=url, final_url=final)]).to_csv(
        tmp_path / 'data/discovery/domains.csv', index=False)
    site.build()
    assert f'| {cell} |' in (tmp_path / 'CATALOG.md').read_text()


def test_missing_format_does_not_supply_an_imputation_group():
    totals = site.price_totals(catalog(('', 1000), ('', '')))
    assert totals['imputed_gb'] == 0
    assert totals['total_gb'] == 1
