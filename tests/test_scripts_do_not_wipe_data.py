"""A failed download must leave the committed dataset alone (scripts irs990_schedule_h, fac_audits, exempt_eins)."""

import runpy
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


@pytest.mark.parametrize("prefix,namespace", [("", ""), ("", ' xmlns="http://www.irs.gov/efile"'),
                                         ("i:", ' xmlns:i="http://www.irs.gov/efile"')])
def test_facilities_selects_irs_elements_with_attributes(prefix, namespace):
    from scripts.irs990_schedule_h import facilities
    xml = (f'<{prefix}Return{namespace} xmlns:o="urn:other"><o:HospitalFacilitiesGrp/>'
           f'<{prefix}HospitalFacilitiesGrp id="x"><{prefix}BusinessName><{prefix}BusinessNameLine1Txt>'
           f'Alpha</{prefix}BusinessNameLine1Txt></{prefix}BusinessName></{prefix}HospitalFacilitiesGrp></{prefix}Return>')
    assert [r["facility_name"] for r in facilities(xml)] == ["Alpha"]


def test_irs_batch_skips_bad_xml_and_keeps_next_return(monkeypatch, tmp_path, capsys):
    from io import BytesIO
    from zipfile import ZipFile
    from requests import Response
    from scripts import irs990_schedule_h as irs

    archive = BytesIO()
    with ZipFile(archive, "w") as batch:
        batch.writestr("1_return.xml", b"<Return><HospitalFacilitiesGrp>")
        batch.writestr("2_return.xml", b"<Return><Filer><EIN>123456789</EIN></Filer><HospitalFacilitiesGrp/></Return>")

    def get(self, url, **kwargs):
        response = Response()
        response.status_code = 200
        response._content = (archive.getvalue() if url.endswith(".zip") else
                             b"RETURN_TYPE,XML_BATCH_ID,OBJECT_ID\n990,b,1\n990,b,2\n")
        response._content_consumed = True
        return response

    monkeypatch.setattr(irs.requests.Session, "get", get)
    monkeypatch.setattr(irs, "OUT", tmp_path / "out.csv")
    irs.main(["2025"])
    assert "12-3456789" in irs.OUT.read_text()
    assert "1_return.xml" in capsys.readouterr().err
