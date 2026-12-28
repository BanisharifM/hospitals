"""A wikidata/osm lead-matching run that comes back with far fewer rows than the
committed registry file must not silently replace it, the same guard owners.py
and care_compare_ccns.py already have (#87)."""

import csv
import runpy
import sys
from pathlib import Path
from unittest.mock import Mock

import pandas as pd
import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "import_domain_leads.py"
EXISTING_ROWS = 100

FAKE_CMS = pd.DataFrame({
    "ccn": ["000001", "000002"],
    "name": ["Example Hospital", "Other Hospital"],
    "city": ["Springfield", "Shelbyville"],
    "state": ["IL", "IL"],
    "zip": ["62701", "62702"],
})


class FakeSparqlResp:
    def raise_for_status(self):
        pass

    def json(self):
        return {"results": {"bindings": []}}


class FakeOverpassResp:
    def raise_for_status(self):
        pass

    def json(self):
        return {"elements": []}


@pytest.fixture(autouse=True)
def no_override(monkeypatch):
    monkeypatch.delenv("HPTHUB_ALLOW_SHRINK", raising=False)


def test_wikidata_keeps_the_file_when_the_new_match_is_much_smaller(monkeypatch, tmp_path):
    import requests
    existing = tmp_path / "wikidata_hospitals.csv"
    existing.write_text("ccn,wikidata_id\n" + "".join(f"{i:06d},Q{i}\n" for i in range(EXISTING_ROWS)))

    ns = runpy.run_path(str(SCRIPT), run_name="loaded_for_test")
    ns["wikidata"].__globals__["REG_DIR"] = tmp_path
    ns["wikidata"].__globals__["match_wikidata"] = lambda *a, **k: {}
    monkeypatch.setattr(requests.Session, "get", lambda *a, **k: FakeSparqlResp())
    monkeypatch.setattr("hpthub.registry.load_cms", lambda: FAKE_CMS)

    with pytest.raises(SystemExit):
        ns["wikidata"]()
    assert existing.read_text() == "ccn,wikidata_id\n" + "".join(f"{i:06d},Q{i}\n" for i in range(EXISTING_ROWS))


def test_osm_keeps_the_file_when_the_new_match_is_much_smaller(monkeypatch, tmp_path):
    import requests
    existing = tmp_path / "osm_hospitals.csv"
    existing.write_text("ccn,osm_id\n" + "".join(f"{i:06d},way/{i}\n" for i in range(EXISTING_ROWS)))

    ns = runpy.run_path(str(SCRIPT), run_name="loaded_for_test")
    ns["osm"].__globals__["REG_DIR"] = tmp_path
    ns["osm"].__globals__["zip_centroids"] = lambda: {}
    monkeypatch.setattr(requests.Session, "post", lambda *a, **k: FakeOverpassResp())
    monkeypatch.setattr("hpthub.registry.load_cms", lambda: FAKE_CMS)

    with pytest.raises(SystemExit):
        ns["osm"]()
    assert existing.read_text() == "ccn,osm_id\n" + "".join(f"{i:06d},way/{i}\n" for i in range(EXISTING_ROWS))


@pytest.mark.parametrize(("src", "other"), [("osm", "wikidata"), ("wikidata", "osm")])
def test_refresh_replaces_only_leads_for_the_matched_source(monkeypatch, tmp_path, src, other):
    from scripts import import_domain_leads as importer

    leads = tmp_path / "domain_leads.csv"
    leads.write_text(f"ccn,domains,source\n000002,old.org,{src}\n000002,keep.org,{other}\n")
    evidence = tmp_path / f"{src}_hospitals.csv"
    evidence.write_text(f"ccn,{src}_id\n000002,old\n")
    monkeypatch.setattr(importer, "REG_DIR", tmp_path)
    monkeypatch.setattr(sys, "argv", [str(SCRIPT), src])
    monkeypatch.setattr("hpthub.registry.load_cms", lambda: FAKE_CMS.copy())
    monkeypatch.setattr(importer, "zip_centroids", lambda: {})
    website = "https://example.org"
    if src == "osm":
        tags = {"name": "Example Hospital", "addr:postcode": "62701", "website": website}
        element = {"id": 1, "type": "way", "tags": tags}
        monkeypatch.setattr("requests.Session.post", lambda *a, **kw: Mock(json=lambda: {"elements": [element]}))
    else:
        binding = {"h": {"value": "Q1"}, "hLabel": {"value": "Example Hospital"},
                   "zip": {"value": "62701"}, "site": {"value": website}}
        monkeypatch.setattr("requests.Session.get", lambda *a, **kw: Mock(json=lambda: {"results": {"bindings": [binding]}}))

    importer.main()

    with leads.open() as f:
        rows = list(csv.DictReader(f))
    with evidence.open() as f:
        assert {r["ccn"] for r in rows if r["source"] == src} == {r["ccn"] for r in csv.DictReader(f)}
    assert rows == [{"ccn": "000001", "domains": "example.org", "source": src},
                    {"ccn": "000002", "domains": "keep.org", "source": other}]


def test_tpafs_import_preserves_leads_missing_from_input(monkeypatch, tmp_path):
    from scripts import import_domain_leads as importer

    leads = tmp_path / "domain_leads.csv"
    leads.write_text("ccn,domains,source\n000001,keep.org,tpafs\n")
    source = tmp_path / "input.csv"
    source.write_text("ccn,machine_readable_page\n000002,https://new.org\n")
    monkeypatch.setattr(importer, "REG_DIR", tmp_path)
    monkeypatch.setattr(sys, "argv", [str(SCRIPT), "tpafs", str(source)])

    importer.main()

    with leads.open() as f:
        assert list(csv.reader(f))[1:] == [["000001", "keep.org", "tpafs"], ["000002", "new.org", "tpafs"]]
