import csv
import io
import zipfile
from unittest.mock import MagicMock

import pytest

from scripts import irs990_schedule_h as schedule_h


@pytest.fixture
def read_row(monkeypatch, tmp_path):
    out = tmp_path / "facilities.csv"
    monkeypatch.setattr(schedule_h, "OUT", out)
    session = MagicMock()
    monkeypatch.setattr(schedule_h.requests, "Session", lambda: session)

    def run(filer):
        xml = f"""<Return xmlns="http://www.irs.gov/efile"><ReturnHeader>
          <PreparerFirmGrp><PreparerFirmName><BusinessNameLine1Txt>Tax Firm</BusinessNameLine1Txt>
          </PreparerFirmName></PreparerFirmGrp>
          <Filer><EIN>012345678</EIN><BusinessName>{filer}</BusinessName></Filer>
          </ReturnHeader><ReturnData><IRS990ScheduleH><HospitalFacilitiesGrp>
          <BusinessName><BusinessNameLine1Txt>Mercy &amp; Grace</BusinessNameLine1Txt></BusinessName>
          <AddressLine1Txt>1 St. Mary&apos;s &quot;A&quot;</AddressLine1Txt>
          </HospitalFacilitiesGrp></IRS990ScheduleH></ReturnData></Return>"""
        batch = io.BytesIO()
        with zipfile.ZipFile(batch, "w") as archive:
            archive.writestr("1_public.xml", xml)
        index = MagicMock(text="RETURN_TYPE,XML_BATCH_ID,OBJECT_ID\n990,B,1\n")
        response = MagicMock(status_code=200)
        response.__enter__.return_value = response
        response.iter_content.return_value = [batch.getvalue()]
        session.get.side_effect = [index, response]
        schedule_h.main(["2025"])
        with out.open(newline="") as f:
            row, = csv.DictReader(f)
        return row

    return run


@pytest.mark.parametrize("name_tag", ["BusinessNameLine1Txt", "BusinessNameLine1"])
def test_filer_is_the_filer_not_the_preparer(read_row, name_tag):
    row = read_row(f"<{name_tag}>Care &amp; Health</{name_tag}>")
    assert row["filer_name"] == "Care & Health"
    assert row["ein"] == "01-2345678"


def test_facility_fields_are_decoded(read_row):
    row = read_row("")
    assert row["facility_name"] == "Mercy & Grace"
    assert row["address"] == "1 St. Mary's \"A\""
    assert row["filer_name"] == ""
