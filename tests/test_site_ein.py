import pandas as pd

from hpthub import site


def test_schedule_h_then_government_then_revenue(monkeypatch):
    master = pd.DataFrame({"ein": list("abcd"), "revenue_amt": [1, 1, 1, 0], "filing_req_cd": ["14", "14", "01", "01"]})
    monkeypatch.setattr(site, "_read", lambda p: master if p.name == "exempt_eins.csv" else pd.DataFrame({"ein": ["a"]}))
    assert site.exempt_eins() == {"a": "full", "b": "government", "c": "full", "d": "postcard"}


def catalog_with_locations(monkeypatch, rows, **kwargs):
    reg = pd.DataFrame(rows, columns=["ccn", "location_name", "mrf_url", "mrf_filename"]).assign(name="Pine", state="TX", beds="1")
    monkeypatch.setattr(site.registry, "load", lambda: reg.copy())
    monkeypatch.setattr(site, "_read", lambda p: pd.DataFrame())
    return site.catalog(**kwargs)


def test_location_ein_requires_assigned_prefix(monkeypatch):
    cat = catalog_with_locations(monkeypatch, [("1", "07-1234567 Pine", "", ""), ("2", "121234567 Oak", "", ""),
                                               ("3", "26\u20131214372 NEA Baptist", "", "")])
    assert list(cat.ein) == ["", "12-1234567", "26-1214372"]


def test_crosswalk_counts_files_not_rows_and_tracks_evidence(monkeypatch):
    url = "https://a.org/fees.csv"
    loc = "12-1234567 Pine"
    cat = catalog_with_locations(monkeypatch, [("1", loc, "", ""), ("1", loc, url, ""), ("1", loc, url, ""),
                                               ("2", loc, url, "121234567_pine.csv"), ("3", loc, "", "")], include_ein_source=True)
    rows = site.ein_crosswalk(cat)
    assert list(zip(rows.n_price_files, rows.example_price_file, rows.source)) == [
        (1, url, "location name"), (1, url, "price-file name"), (0, "", "location name")]


def test_catalog_returns_published_columns(monkeypatch):
    cat = catalog_with_locations(monkeypatch, [("1", "Pine", "", "")])
    assert list(cat.columns) == site.CATALOG_COLUMNS


def test_crosswalk_accepts_published_catalog(monkeypatch):
    cat = catalog_with_locations(monkeypatch, [("1", "Pine", "https://a.org/121234567_pine.csv", ""),
                                               ("2", "12-1234567 Oak", "", ""),
                                               ("3", "Ash", "", "121234567_ash.csv")])
    rows = site.ein_crosswalk(cat[site.CATALOG_COLUMNS])
    assert list(rows.source) == ["price-file name", "location name", "unknown"]
