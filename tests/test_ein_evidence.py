import pandas as pd
import pytest

from hpthub import ein


@pytest.mark.parametrize("zipcode", ["", "1234", "xxxxx"])
def test_zip_matches_require_observed_geography(zipcode):
    reg = pd.DataFrame([dict(ccn="1", name="Pine Hospital", city="Pine", address="10 Oak",
                             state="TX", zip=zipcode, ownership="Nonprofit")])
    fac = pd.DataFrame([dict(ein="12-3456789", filer_name="Pine", facility_name="Pine Hospital",
                             facility_name2="", city="Oak", address="20 Ash", state="TX", zip=zipcode,
                             tax_period_end="2026")])
    assert not ein.match_990(reg, fac)
    fac["city"] = "PINE"
    assert ein.match_990(reg, fac)[0]["method"] == "name+city"
    reg["city"] = fac["city"] = ""
    assert not ein.match_990(reg, fac)
    reg["zip"], fac["zip"] = "01234", "01234-9999"
    assert ein.match_990(reg, fac)[0]["method"] == "zip+name"


def test_query_ein_needs_filename_evidence():
    prefix = "https://x.org/prices.csv?"
    for query in ("request=123456789_batch", "123456789_standardcharges.csv=x", "123456789_standardcharges.csv=",
                  "request=batch%26filename%3D123456789_batch"):
        assert ein.from_url(prefix + query) == ("", "")
    for query in ("FileName=dir%5C123456789_batch.csv", "object=dir%2F123456789_standard-charges.csv",
                  "123456789_hospital_standardcharges.csv"):
        assert ein.from_url(prefix + query) == ("12-3456789", "")
