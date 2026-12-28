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
    monkeypatch.setattr(requests, "get", lambda *a, **k: FakeSparqlResp())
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
    monkeypatch.setattr(requests, "post", lambda *a, **k: FakeOverpassResp())
    monkeypatch.setattr("hpthub.registry.load_cms", lambda: FAKE_CMS)

    with pytest.raises(SystemExit):
        ns["osm"]()
    assert existing.read_text() == "ccn,osm_id\n" + "".join(f"{i:06d},way/{i}\n" for i in range(EXISTING_ROWS))


@pytest.mark.parametrize("cms_zip,postcode,centroid,coordinates,expected", [
    ("12345", "", (64.99, 0.5), (65.01, 0), True),
    ("12345", None, (65.25, 0), (65.24, 0), True),
    ("12345", "", (65.01, 0.6), (65.01, 0), False),
    ("12345", "12345", (65.01, 0.5), (65.01, None), True),
    ("", "", None, (None, None), False), ("abc", "abc", None, (None, None), False),
    ("00000", "00000", None, (None, None), False),
    ("12345", "12345;12346", None, (None, None), True),
    ("12345", "12345 6789", None, (None, None), True),
    ("12345", "12345oops", None, (None, None), False), ("01234", "01234-5678", None, (None, None), True),
])
def test_osm_matches_by_exact_distance_or_valid_zip(monkeypatch, tmp_path, cms_zip, postcode, centroid, coordinates, expected):
    from scripts import import_domain_leads as leads
    hospital = FAKE_CMS.iloc[:1].assign(zip=cms_zip)
    monkeypatch.setattr("hpthub.registry.load_cms", lambda: hospital)
    monkeypatch.setattr(leads, "REG_DIR", tmp_path)
    monkeypatch.setattr(leads, "zip_centroids", lambda: {cms_zip: centroid})

    class Reply(FakeOverpassResp):
        def json(self):
            return {"elements": [{"id": 1, "type": "node", "lat": coordinates[0], "lon": coordinates[1],
                                  "tags": {"name": "Example Hospital", "website": "example.org", "addr:postcode": postcode}}]}

    monkeypatch.setattr("requests.post", lambda *a, **kw: Reply())
    assert leads.osm() == ({"000001": "example.org"} if expected else {})
