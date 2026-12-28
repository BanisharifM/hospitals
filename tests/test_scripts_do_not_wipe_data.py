"""A failed download must leave the committed dataset alone (scripts irs990_schedule_h, fac_audits, exempt_eins)."""

import io
import runpy
import zipfile
from pathlib import Path

import pytest
import requests

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
DATASET = "ein,a\n" + "".join(f"{i:09d},x\n" for i in range(100))


def response(body, status=200):
    result = requests.Response()
    result.status_code = status
    result._content = body.encode() if isinstance(body, str) else body
    result._content_consumed = True
    return result


INDEX = "RETURN_TYPE,XML_BATCH_ID,OBJECT_ID\n"


@pytest.fixture(autouse=True)
def no_override(monkeypatch):
    monkeypatch.delenv("HPTHUB_ALLOW_SHRINK", raising=False)


@pytest.fixture
def existing(tmp_path):
    out = tmp_path / "dataset.csv"
    out.write_text(DATASET)
    return out


def load(monkeypatch, name, out, get):
    monkeypatch.setattr(requests.Session, "get", get)
    monkeypatch.setattr("time.sleep", lambda s: None)
    ns = runpy.run_path(str(SCRIPTS / name), run_name="loaded_for_test")
    # run_path returns a copy of the globals; the functions keep the originals, so patch those
    ns["main"].__globals__["OUT"] = out
    return ns


@pytest.mark.parametrize("script", ["exempt_eins.py", "fac_audits.py"])
def test_failed_downloads_leave_the_file_alone(monkeypatch, existing, script):
    ns = load(monkeypatch, script, existing, lambda *a, **k: response("Unavailable", 503))
    with pytest.raises(SystemExit, match=r"dataset\.csv: this run found 0 rows but the committed file has 100\."):
        ns["main"]()
    assert existing.read_text() == DATASET


@pytest.mark.parametrize("script,body", [
    ("exempt_eins.py", "EIN,NAME\n123456789,Example\n"),
    ("fac_audits.py", '[{"auditee_ein":"123456789","audit_year":2025,"report_id":"1","auditee_name":"Example"}]'),
])
def test_one_ein_cannot_replace_the_file(monkeypatch, existing, script, body):
    ns = load(monkeypatch, script, existing, lambda *a, **k: response(body))
    root = existing.parent
    (root / "data").mkdir()
    crosswalk = root / "data/ccn_ein.csv"
    crosswalk.write_text("ein\n12-3456789\n")
    ns["main"].__globals__.update(ROOT=root, XW=crosswalk)
    with pytest.raises(SystemExit, match=r"dataset\.csv: this run found 1 rows but the committed file has 100\."):
        ns["main"]()
    assert existing.read_text() == DATASET


def test_one_schedule_h_facility_cannot_replace_the_file(monkeypatch, existing):
    batch = io.BytesIO()
    with zipfile.ZipFile(batch, "w") as archive:
        archive.writestr("1_return.xml", "<EIN>123456789</EIN><HospitalFacilitiesGrp>"
                         "<BusinessNameLine1Txt>Example</BusinessNameLine1Txt></HospitalFacilitiesGrp>")

    def get(session, url, **kwargs):
        return response(batch.getvalue() if url.endswith(".zip") else INDEX + "990,B,1\n")

    ns = load(monkeypatch, "irs990_schedule_h.py", existing, get)
    with pytest.raises(SystemExit, match=r"dataset\.csv: this run found 1 rows but the committed file has 100\."):
        ns["main"](["2025"])
    assert existing.read_text() == DATASET


def test_irs990_keeps_the_file_when_the_index_fails(monkeypatch, existing):
    ns = load(monkeypatch, "irs990_schedule_h.py", existing, lambda *a, **k: response("Unavailable", 503))
    with pytest.raises(requests.HTTPError, match="503"):
        ns["main"](["2025"])
    assert existing.read_text() == DATASET


def test_irs990_keeps_the_file_when_the_index_has_no_returns(monkeypatch, existing):
    ns = load(monkeypatch, "irs990_schedule_h.py", existing, lambda *a, **k: response(INDEX))
    with pytest.raises(SystemExit, match=r"dataset\.csv: this run found 0 rows but the committed file has 100\."):
        ns["main"](["2025"])
    assert existing.read_text() == DATASET


def test_a_script_still_writes_when_the_file_does_not_exist_yet(monkeypatch, tmp_path):
    ns = load(monkeypatch, "irs990_schedule_h.py", tmp_path / "new.csv", lambda *a, **k: response(INDEX))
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
ENROLLMENT_CSV = "CCN,NPI,ORGANIZATION NAME,ENROLLMENT ID\n000001,1000000000,Test Hospital,E1\n"
OWNERS_CSV = ("TYPE - OWNER,ENROLLMENT ID,ORGANIZATION NAME - OWNER,ROLE TEXT - OWNER,"
              "PERCENTAGE OWNERSHIP,FOR PROFIT - OWNER\nO,E1,Some Owner,Owner,100,N\n")

META = "https://data.cms.gov/provider-data/api/1/metastore/schemas/dataset/items"
META_ITEMS = [
    {"title": "Hospital General Information", "identifier": "id1",
     "distribution": [{"downloadURL": "https://example.com/hospital.csv"}]},
    {"title": "Inpatient Rehabilitation Facility - General Information", "identifier": "id2",
     "distribution": [{"downloadURL": "https://example.com/rehab.csv"}]},
    {"title": "Long-Term Care Hospital - General Information", "identifier": "id3",
     "distribution": [{"downloadURL": "https://example.com/ltch.csv"}]},
]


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
    """A session that answers every request, but with only one hospital CCN."""

    def __init__(self, *a, **k):
        self.headers = {}

    def get(self, url, timeout=None, **k):
        if url == META:
            return JsonResp(META_ITEMS)
        return CsvResp("facility id\n" + ("000001\n" if url.endswith("/hospital.csv") else ""))


@pytest.mark.parametrize("guarded", ["ccn_npi", "hospital_owners"])
def test_owners_keeps_both_files_when_one_result_shrinks(monkeypatch, tmp_path, guarded):
    monkeypatch.setattr(requests, "Session", OwnersSession)
    npi_out = tmp_path / "ccn_npi.csv"
    owners_out = tmp_path / "hospital_owners.csv"
    npi_before = (DATASET.encode() if guarded == "ccn_npi" else
                  b"ccn,npi,enrolled_name\r\n999999,1999999999,Existing Hospital\r\n")
    npi_out.write_bytes(npi_before)
    owners_out.write_text(DATASET)
    ns = runpy.run_path(str(SCRIPTS / "owners.py"), run_name="loaded_for_test")
    ns["main"].__globals__["NPI_OUT"] = npi_out
    ns["main"].__globals__["OUT"] = owners_out
    with pytest.raises(SystemExit, match=rf"{guarded}\.csv: this run found 1 rows but the committed file has 100\."):
        ns["main"]()
    assert npi_out.read_bytes() == npi_before
    assert owners_out.read_text() == DATASET


def test_care_compare_ccns_keeps_the_file_when_only_one_hospital_matches(monkeypatch, existing):
    monkeypatch.setattr(requests, "Session", CareCompareSession)
    ns = runpy.run_path(str(SCRIPTS / "care_compare_ccns.py"), run_name="loaded_for_test")
    ns["main"].__globals__["OUT"] = existing
    with pytest.raises(SystemExit, match=r"dataset\.csv: this run found 1 rows but the committed file has 100\."):
        ns["main"]()
    assert existing.read_text() == DATASET
