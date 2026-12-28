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


@pytest.mark.parametrize('conflict', ['domain', 'old_name'])
def test_osm_abstains_on_conflicting_identity(monkeypatch, tmp_path, conflict):
    from scripts import import_domain_leads as leads
    cms = FAKE_CMS.assign(name=['New General Medical Center', 'Memorial Hospital'], zip='62701')
    monkeypatch.setattr('hpthub.registry.load_cms', lambda: cms.copy())
    monkeypatch.setattr(leads, 'zip_centroids', lambda: {})
    monkeypatch.setattr(leads, 'REG_DIR', tmp_path)
    tags = {'name': 'New General', 'addr:postcode': '62701', 'website': 'newhospital.org'}
    els = [dict(type='way', id=1, tags=tags)]
    if conflict == 'domain':
        els.append(dict(type='way', id=2, tags=dict(tags, website='otherhospital.org')))
    else:
        tags['old_name'] = 'Memorial Hospital'
    reply = FakeOverpassResp()
    reply.json = lambda: {'elements': els}
    monkeypatch.setattr('requests.post', lambda *a, **k: reply)
    assert leads.osm() == {}
    els.reverse()
    assert leads.osm() == {}
    els[:] = [dict(type='way', id=1, tags=dict(tags, old_name='New General Medical Center'))]
    assert leads.osm() == {'000001': 'newhospital.org'}
    assert list(pd.read_csv(tmp_path / 'osm_hospitals.csv')['match_score']) == [1.0]


@pytest.mark.parametrize('source', ['osm', 'wikidata'])
def test_abstained_match_does_not_leave_a_published_lead(tmp_path, monkeypatch, source):
    from scripts import import_domain_leads as leads
    p = tmp_path / 'domain_leads.csv'
    p.write_text(f'ccn,source,domains\n000001,{source},old.org\n000001,manual,other.org\n')
    monkeypatch.setattr(leads, 'REG_DIR', tmp_path)
    monkeypatch.setattr(leads.sys, 'argv', ['import_domain_leads', source])
    monkeypatch.setattr(leads, source, lambda path: {})
    leads.main()
    assert list(pd.read_csv(p)['domains']) == ['other.org']
