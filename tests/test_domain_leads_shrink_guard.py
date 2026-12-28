"""A wikidata/osm lead-matching run that comes back with far fewer rows than the
committed registry file must not silently replace it, the same guard owners.py
and care_compare_ccns.py already have (#87)."""

import csv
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


@pytest.mark.parametrize("content", ["wrong,header\n", "ccn,domains,source\n1,example.org\n",
                                     'ccn,domains,source\n1,"broken"x,manual\n'])
def test_import_preserves_an_unreadable_aggregate(tmp_path, monkeypatch, content):
    from scripts import import_domain_leads as importer

    path = tmp_path / "domain_leads.csv"
    path.write_text(content)
    monkeypatch.setattr(importer, "REG_DIR", tmp_path)
    monkeypatch.setattr(importer.sys, "argv", ["importer", "tpafs"])
    monkeypatch.setattr(importer, "tpafs", lambda _: {"2": "other.org"})
    with pytest.raises((csv.Error, ValueError)):
        importer.main()
    assert path.read_text() == content


def test_lead_merge_initializes_an_empty_file(tmp_path):
    from hpthub.registry import merge_leads

    path = tmp_path / "domain_leads.csv"
    path.touch()
    merge_leads(path, "tpafs", {"1": "example.org"})
    assert path.read_text() == "ccn,domains,source\n1,example.org,tpafs\n"


def test_lead_merge_does_not_treat_a_denied_read_as_an_empty_file(tmp_path, monkeypatch):
    from hpthub.registry import merge_leads

    path = tmp_path / "domain_leads.csv"
    original = "ccn,domains,source\n1,example.org,manual\n"
    path.write_text(original)
    real_open = Path.open

    def deny_read(self, mode="r", **kwargs):
        if self == path and mode == "r":
            raise PermissionError(path)
        return real_open(self, mode, **kwargs)

    with monkeypatch.context() as m:
        m.setattr(Path, "open", deny_read)
        with pytest.raises(PermissionError):
            merge_leads(path, "inferred", {})
    assert path.read_text() == original
