"""A failed download must leave the committed dataset alone (scripts irs990_schedule_h, fac_audits, exempt_eins)."""

import runpy
from types import SimpleNamespace
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
DATASET = "ein,a\n" + "".join(f"{i:09d},x\n" for i in range(20))


class Failing:
    """A response that says the server failed."""
    status_code = 503
    ok = False
    text = "RETURN_TYPE,XML_BATCH_ID,OBJECT_ID\n"
    headers = {}

    def raise_for_status(self):
        pass

    def json(self):
        return []


class Session:
    def __init__(self, *a, **k):
        self.headers = {}

    def get(self, *a, **k):
        return Failing()


@pytest.fixture(autouse=True)
def no_override(monkeypatch):
    monkeypatch.delenv("HPTHUB_ALLOW_SHRINK", raising=False)


@pytest.fixture
def existing(tmp_path):
    out = tmp_path / "dataset.csv"
    out.write_text(DATASET)
    return out


def load(monkeypatch, name, out):
    import requests
    monkeypatch.setattr(requests, "Session", Session)
    monkeypatch.setattr("time.sleep", lambda s: None)
    ns = runpy.run_path(str(SCRIPTS / name), run_name="loaded_for_test")
    # run_path returns a copy of the globals; the functions keep the originals, so patch those
    ns["main"].__globals__["OUT"] = out
    return ns


def test_exempt_eins_keeps_the_file_when_every_download_fails(monkeypatch, existing):
    ns = load(monkeypatch, "exempt_eins.py", existing)
    with pytest.raises(SystemExit):
        ns["main"]()
    assert existing.read_text() == DATASET


def test_fac_audits_keeps_the_file_when_every_request_fails(monkeypatch, existing):
    ns = load(monkeypatch, "fac_audits.py", existing)
    with pytest.raises(SystemExit):
        ns["main"]()
    assert existing.read_text() == DATASET


def test_irs990_keeps_the_file_when_the_index_has_no_returns(monkeypatch, existing):
    ns = load(monkeypatch, "irs990_schedule_h.py", existing)
    with pytest.raises(SystemExit):
        ns["main"](["2025"])
    assert existing.read_text() == DATASET


def test_a_script_still_writes_when_the_file_does_not_exist_yet(monkeypatch, tmp_path):
    ns = load(monkeypatch, "irs990_schedule_h.py", tmp_path / "new.csv")
    ns["main"](["2025"])
    assert (tmp_path / "new.csv").read_text().startswith("ein,filer_name")


CATALOG = "https://data.cms.gov/data.json"
ENROLLMENT_URL = "https://example.com/enrollment.csv"
OWNERS_URL = "https://example.com/owners.csv"
CATALOG_JSON = {
    "dataset": [
        {"title": "Hospital Enrollments", "distribution": [{"downloadURL": ENROLLMENT_URL}]},
        {"title": "Hospital All Owners", "distribution": [{"downloadURL": OWNERS_URL}]},
    ]
}
# an NPI starting with 0 matches no CCN (the script only keeps [12]\d{9}), and an
# individual owner (not "O") is skipped, so both outputs come back empty
ENROLLMENT_CSV = "CCN,NPI,ORGANIZATION NAME,ENROLLMENT ID\n000001,0000000000,Test Hospital,E1\n"
OWNERS_CSV = ("TYPE - OWNER,ENROLLMENT ID,ORGANIZATION NAME - OWNER,ROLE TEXT - OWNER,"
              "PERCENTAGE OWNERSHIP,FOR PROFIT - OWNER\nI,E1,Some Owner,Owner,100,N\n")

META = "https://data.cms.gov/provider-data/api/1/metastore/schemas/dataset/items"
META_ITEMS = [
    {"title": "Hospital General Information", "identifier": "id1",
     "distribution": [{"downloadURL": "https://example.com/hospital.csv"}]},
    {"title": "Inpatient Rehabilitation Facility - General Information", "identifier": "id2",
     "distribution": [{"downloadURL": "https://example.com/rehab.csv"}]},
    {"title": "Long-Term Care Hospital - General Information", "identifier": "id3",
     "distribution": [{"downloadURL": "https://example.com/ltch.csv"}]},
]
EMPTY_CARE_COMPARE_CSV = "facility id\n"


class JsonResp:
    def __init__(self, data):
        self._data = data

    def json(self):
        return self._data


class CsvResp:
    def __init__(self, text):
        self.content = text.encode("utf-8")

    def raise_for_status(self):
        pass


class OwnersSession:
    """A session that answers every request, but with results too small to keep."""

    def __init__(self, *a, **k):
        self.headers = {}

    def get(self, url, timeout=None, **k):
        if url == CATALOG:
            return JsonResp(CATALOG_JSON)
        if url == ENROLLMENT_URL:
            return CsvResp(ENROLLMENT_CSV)
        if url == OWNERS_URL:
            return CsvResp(OWNERS_CSV)
        raise AssertionError(f"unexpected url {url}")


class CareCompareSession:
    """A session that answers every request, but with no CCNs in any profile."""

    def __init__(self, *a, **k):
        self.headers = {}

    def get(self, url, timeout=None, **k):
        if url == META:
            return JsonResp(META_ITEMS)
        return CsvResp(EMPTY_CARE_COMPARE_CSV)


def test_owners_keeps_both_files_when_the_result_is_empty(monkeypatch, tmp_path):
    import requests
    monkeypatch.setattr(requests, "Session", OwnersSession)
    npi_out = tmp_path / "ccn_npi.csv"
    owners_out = tmp_path / "hospital_owners.csv"
    npi_out.write_text(DATASET)
    owners_out.write_text(DATASET)
    ns = runpy.run_path(str(SCRIPTS / "owners.py"), run_name="loaded_for_test")
    ns["main"].__globals__["NPI_OUT"] = npi_out
    ns["main"].__globals__["OUT"] = owners_out
    with pytest.raises(SystemExit):
        ns["main"]()
    assert npi_out.read_text() == DATASET
    assert owners_out.read_text() == DATASET


def test_care_compare_ccns_keeps_the_file_when_every_profile_is_empty(monkeypatch, existing):
    import requests
    monkeypatch.setattr(requests, "Session", CareCompareSession)
    ns = runpy.run_path(str(SCRIPTS / "care_compare_ccns.py"), run_name="loaded_for_test")
    ns["main"].__globals__["OUT"] = existing
    with pytest.raises(SystemExit):
        ns["main"]()
    assert existing.read_text() == DATASET


def test_fac_audits_prefers_latest_revision(monkeypatch, tmp_path):
    out = tmp_path / "result.csv"
    ns = load(monkeypatch, "fac_audits.py", out)
    ns["main"].__globals__["ROOT"] = tmp_path
    (tmp_path / "data").mkdir()
    (tmp_path / "data/ccn_ein.csv").write_text("ein\n11-1111111\n")
    order = []
    audits = [dict(auditee_ein="111111111", auditee_name="A", report_id=id_, audit_year=y, fac_accepted_date=d)
              for id_, y, d in [("D", 2024, None), ("C", 2024, "2025-01-15"), ("A", 2024, "2025-06-01"),
                                ("B", 2024, "2025-06-01"), ("Z", 2023, "2026-01-01")]]

    def get(self, url, params, timeout):
        order.append(params["order"])
        return SimpleNamespace(status_code=200, ok=True, headers={}, json=lambda: audits)

    monkeypatch.setattr(Session, "get", get)
    for _ in range(2):
        ns["main"]()
        assert out.read_text().splitlines()[1] == "11-1111111,B,2024,A"
        audits.reverse()
    assert order == ["audit_year.desc.nullslast,fac_accepted_date.desc.nullslast,report_id.desc"] * 2
