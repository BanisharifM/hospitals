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
