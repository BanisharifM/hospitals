"""A wikidata/osm lead-matching run that comes back with far fewer rows than the
committed registry file must not silently replace it, the same guard owners.py
and care_compare_ccns.py already have (#87)."""

import runpy
from pathlib import Path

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
        return {"results": {"bindings": [{
            "h": {"value": "http://www.wikidata.org/entity/Q1"}, "hLabel": {"value": "Example Hospital"},
            "site": {"value": "https://example.org"}, "zip": {"value": "62701"},
        }]}}


class FakeOverpassResp:
    def raise_for_status(self):
        pass

    def json(self):
        return {"elements": [{"type": "way", "id": 1, "tags": {
            "name": "Example Hospital", "website": "https://example.org", "addr:postcode": "62701",
        }}]}


@pytest.fixture(autouse=True)
def no_override(monkeypatch):
    monkeypatch.delenv("HPTHUB_ALLOW_SHRINK", raising=False)


def test_wikidata_keeps_the_file_when_the_new_match_is_much_smaller(monkeypatch, tmp_path):
    import requests
    existing = tmp_path / "wikidata_hospitals.csv"
    existing.write_text("ccn,wikidata_id\n" + "".join(f"{i:06d},Q{i}\n" for i in range(EXISTING_ROWS)))

    ns = runpy.run_path(str(SCRIPT), run_name="loaded_for_test")
    ns["wikidata"].__globals__["REG_DIR"] = tmp_path
    monkeypatch.setattr(requests, "get", lambda *a, **k: FakeSparqlResp())
    monkeypatch.setattr("hpthub.registry.load_cms", lambda: FAKE_CMS.copy())

    with pytest.raises(SystemExit, match=r"wikidata_hospitals\.csv: this run found 1 rows but the committed file has 100\."):
        ns["wikidata"]()
    assert existing.read_text() == "ccn,wikidata_id\n" + "".join(f"{i:06d},Q{i}\n" for i in range(EXISTING_ROWS))


def test_osm_keeps_the_file_when_the_new_match_is_much_smaller(monkeypatch, tmp_path):
    import requests
    existing = tmp_path / "osm_hospitals.csv"
    existing.write_text("ccn,osm_id\n" + "".join(f"{i:06d},way/{i}\n" for i in range(EXISTING_ROWS)))

    ns = runpy.run_path(str(SCRIPT), run_name="loaded_for_test")
    ns["osm"].__globals__["REG_DIR"] = tmp_path
    ns["osm"].__globals__["zip_centroids"] = lambda: {}
    monkeypatch.setattr(requests, "post", lambda *a, **k: FakeOverpassResp())
    monkeypatch.setattr("hpthub.registry.load_cms", lambda: FAKE_CMS.copy())

    with pytest.raises(SystemExit, match=r"osm_hospitals\.csv: this run found 1 rows but the committed file has 100\."):
        ns["osm"]()
    assert existing.read_text() == "ccn,osm_id\n" + "".join(f"{i:06d},way/{i}\n" for i in range(EXISTING_ROWS))
