"""A failed download must leave the committed dataset alone (scripts irs990_schedule_h, fac_audits, exempt_eins)."""

import csv
import gzip
import http.client
import io
import runpy
from pathlib import Path
from unittest.mock import Mock

import requests
from urllib3.response import HTTPResponse
import pytest

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
DATASET = "ein,a\n" + "".join(f"{i:09d},x\n" for i in range(20))


class Failing:
    """A response that says the server failed."""
    status_code = 503
    ok = False
    text = "RETURN_TYPE,XML_BATCH_ID,OBJECT_ID\n"
    headers = {}

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        pass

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


class CsvResp(requests.Response):
    def __init__(self, text):
        super().__init__()
        self.raw = HTTPResponse(body=io.BytesIO(text.encode()), preload_content=False)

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


def test_owner_join_uses_the_first_populated_ccn_per_row(monkeypatch, tmp_path):
    from scripts import owners

    class Joined(OwnersSession):
        def get(self, url, **kwargs):
            if url == ENROLLMENT_URL:
                return CsvResp(" ccn ,Provider CCN,NPI,Enrollment ID\n ,12345,1234567890,A\n000099,8,,A\n,,1234567890,A\n")
            if url == OWNERS_URL:
                return CsvResp("Type - Owner,Enrollment ID,Organization Name - Owner\nO,A,Acme\n")
            return super().get(url, **kwargs)

    monkeypatch.setattr(owners.requests, "Session", Joined)
    monkeypatch.setattr(owners, "NPI_OUT", tmp_path / "npi")
    monkeypatch.setattr(owners, "OUT", tmp_path / "owners")
    owners.main()
    with owners.OUT.open() as f:
        assert [row["ccn"] for row in csv.DictReader(f)] == ["000099", "012345"]
    with owners.NPI_OUT.open() as f:
        assert [row["ccn"] for row in csv.DictReader(f)] == ["012345"]


@pytest.mark.parametrize("source", ["cms", "irs"])
def test_registry_reads_compressed_csv_as_a_stream(source, monkeypatch, tmp_path):
    from scripts import owners, exempt_eins

    payload = ('CCN,NPI,ENROLLMENT ID,ORGANIZATION NAME\r\n000001,1234567890,A,"Valley\r\nClinic"\r\n'
               if source == "cms" else 'EIN,NAME\r\n123456789,"Café\r\nClinic"\r\n')

    class Compressed(OwnersSession):
        def get(self, url, **kwargs):
            if url == CATALOG:
                return super().get(url, **kwargs)
            assert kwargs.get("stream"), "request must stream the response"
            data = OWNERS_CSV if url == OWNERS_URL else payload
            response = requests.Response()
            response.status_code = 200
            body = gzip.compress(data.encode("latin1"))
            wire = b"HTTP/1.1 200 OK\r\nContent-Length: %d\r\nContent-Encoding: gzip\r\n\r\n" % len(body) + body
            message = http.client.HTTPResponse(Mock(makefile=lambda *args: io.BytesIO(wire)))
            message.begin()
            response.raw = HTTPResponse(body=message, headers=dict(message.headers), preload_content=False)
            return response

    monkeypatch.setattr(requests, "Session", Compressed)
    if source == "cms":
        monkeypatch.setattr(owners, "OUT", tmp_path / "owners")
        monkeypatch.setattr(owners, "NPI_OUT", tmp_path / "npi")
        owners.main()
        with owners.NPI_OUT.open(newline="") as f:
            assert next(csv.DictReader(f))["enrolled_name"] == "Valley\r\nClinic"
    else:
        monkeypatch.setattr(exempt_eins, "ROOT", tmp_path)
        monkeypatch.setattr(exempt_eins, "FILES", ["fixture"])
        monkeypatch.setattr(exempt_eins, "OUT", tmp_path / "irs")
        monkeypatch.setattr(exempt_eins, "XW", tmp_path / "eins")
        exempt_eins.XW.write_text("ein\n12-3456789\n")
        exempt_eins.main()
        with exempt_eins.OUT.open(newline="") as f:
            assert next(csv.DictReader(f))["irs_name"] == "Café\r\nClinic"
