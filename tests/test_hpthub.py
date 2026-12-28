import csv
import re

import pandas as pd

from hpthub import hpttxt, registry
from hpthub.discover import access_issue, match, mrf_format, name_score


def test_parse_hpt_txt():
    txt = """location-name: West Mercy Hospital
source-page-url: https://westmercy.org/prices
mrf-url: https://westmercy.org/12-3456789_west-mercy_standardcharges.csv
contact-name: Jane Doe
contact-email: jane@westmercy.org

location-name: West Mercy Surgical Center
source-page-url: https://westmercy.org/prices
mrf-url: https://westmercy.org/12-3456789_west-mercy-surgical_standardcharges.json
contact-name: Jane Doe
contact-email: jane@westmercy.org
"""
    f = hpttxt.parse(txt)
    assert f.ok and len(f.entries) == 2
    assert f.entries[1].mrf_url.endswith(".json")
    assert not f.entries[0].issues


def test_parse_hpt_txt_lenient():
    txt = "Location_Name = A Hospital\r\nMRF-URL: https://a.org/x.zip\r\nlocation-name: B Hospital\r\nmrf-url: https://a.org/y.csv"
    f = hpttxt.parse(txt)
    assert [e.location_name for e in f.entries] == ["A Hospital", "B Hospital"]
    assert "missing contact-name" in f.entries[0].issues


def test_parse_hpt_txt_rejects_html():
    assert not hpttxt.parse("<!DOCTYPE html><html>404</html>").ok


def test_mrf_format():
    assert mrf_format("https://a.org/12_x_standardcharges.json") == "json"
    assert mrf_format("https://a.org/files/x%20standardcharges.CSV?sv=1") == "csv"
    assert mrf_format("https://a.org/download?id=7", "application/zip") == "zip"


def test_name_score():
    assert name_score("Barnes Jewish Hospital", "Barnes-Jewish Hospital") > 0.8
    assert name_score("Barnes Jewish Hospital", "Christian Hospital") < 0.5


def test_match_picks_best_location():
    reg = pd.DataFrame([{"ccn": "260032", "name": "Barnes Jewish Hospital", "state": "MO", "beds": "1737",
                         "domains": "bjc.org"}])
    doms = pd.DataFrame([{"domain": "bjc.org", "found": True}])
    ent = pd.DataFrame([
        {"domain": "bjc.org", "location_name": "Christian Hospital", "mrf_url": "u1", "source_page_url": ""},
        {"domain": "bjc.org", "location_name": "Barnes-Jewish Hospital", "mrf_url": "u2", "source_page_url": ""},
    ])
    m = match(reg, doms, ent)
    assert list(m["mrf_url"]) == ["u2"] and m.loc[0, "match_status"] == "matched"


def test_match_respects_other_hospitals_on_domain():
    reg = pd.DataFrame([
        {"ccn": "330101", "name": "New York-Presbyterian Hospital", "state": "NY", "beds": "2262", "domains": "nyp.org"},
        {"ccn": "330055", "name": "New York-Presbyterian/Queens", "state": "NY", "beds": "535", "domains": "nyp.org"},
    ])
    doms = pd.DataFrame([{"domain": "nyp.org", "found": True}])
    ent = pd.DataFrame([
        {"domain": "nyp.org", "location_name": "NewYork-Presbyterian Weill Cornell Medical Center", "mrf_url": "main", "source_page_url": ""},
        {"domain": "nyp.org", "location_name": "NewYork-Presbyterian Queens", "mrf_url": "queens", "source_page_url": ""},
    ])
    m = match(reg.head(1), doms, ent, universe=reg)
    assert list(m["mrf_url"]) == ["main"]


def test_nonleading_rival_can_disqualify_owner():
    domain = "encompasshealth.com"
    reg = pd.DataFrame([
        ("223029", "Fairlawn Rehab Hosp, An Affiliate Of Encompass Hlt", "Worcester"),
        ("043029", "Encompass Health Rehabilitation Hospital", "Jonesboro"),
        ("103044", "Encompass Health Rehab Hospital An Affiliate Of Ma", "Stuart"),
    ], columns=["ccn", "name", "city"]).assign(domains=domain)
    doms = pd.DataFrame([{"domain": domain, "found": True}])
    brand = "Encompass Health Rehabilitation Hospital"
    ent = pd.DataFrame([
        (brand + ", an affiliate of Martin Health", "martin"),
        (brand + " of Dallas", "dallas"),
        (brand + " of Austin", "austin"),
    ], columns=["location_name", "mrf_url"]).assign(domain=domain)

    def matched_urls(universe):
        result = match(reg.head(1), doms, ent, universe=universe)
        return set(result.loc[result.match_status == "matched", "mrf_url"])

    # Martin Health: Fairlawn (0.613, 1) covers more than Jonesboro (0.758, 0),
    # but Stuart (0.703, 1) beats Fairlawn while covering its distinctive word.
    assert "martin" in matched_urls(reg.head(2))
    tied = reg.head(1).assign(ccn="999999")
    assert "martin" in matched_urls(pd.concat([reg.head(2), tied]))
    assert "martin" not in matched_urls(reg)


def _owners_of_west_entry(brand, hospitals):
    domain = "example.org"
    reg = pd.DataFrame(hospitals, columns=["ccn", "name", "city"]).assign(domains=domain)
    doms = pd.DataFrame([{"domain": domain, "found": True}])
    entries = pd.DataFrame([{"domain": domain, "location_name": f"{brand} {campus}", "mrf_url": campus}
                            for campus in ("west", "east", "main")])
    result = match(reg, doms, entries)
    return set(result.loc[(result.match_status == "matched") & (result.mrf_url == "west"), "ccn"])


def test_higher_score_with_less_coverage_does_not_mask_tie():
    brand = "pine springfield summerbridge"
    owners = _owners_of_west_entry(brand, [("000001", "pine", "west"), ("000002", brand, ""),
                                          ("000003", "pine west", "")])
    assert owners == {"000002", "000003"}


def test_same_tied_rival_must_have_coverage_and_better_name():
    brand = "pine vale northumberlandsouth"
    owners = _owners_of_west_entry(brand, [("000001", "pine", "west"), ("000002", "pine", "west"),
                                          ("000003", "pine vale", "")])
    assert owners == {"000001", "000002", "000003"}


def test_name_cleaning_and_abbreviations():
    assert name_score("Uh Cleveland Medical Center", "University Hospitals Cleveland Medical Center") >= 0.8
    assert name_score("Ochsner Medical Center Acute",
                      "Ochsner Medical Center - (This file encompasses multiple facilities, including OMC – Jeff Hwy)") >= 0.7


def test_sole_hospital_on_domain_gets_unclaimed_entries():
    reg = pd.DataFrame([{"ccn": "999999", "name": "Kaleida Health", "state": "NY", "beds": "1", "domains": "kaleidahealth.org"}])
    doms = pd.DataFrame([{"domain": "kaleidahealth.org", "found": True}])
    ent = pd.DataFrame([{"domain": "kaleidahealth.org", "location_name": "Buffalo General Medical Center",
                         "mrf_url": "u", "source_page_url": ""}])
    m = match(reg, doms, ent)
    assert m.loc[0, "match_status"] == "matched-sole"


def test_same_city_siblings_each_keep_only_their_own_entry():
    """#19: both Houston hospitals get the city bonus and reach 1.0 on both entries; the
    name without the bonus decides, so neither takes the other's price file."""
    reg = pd.DataFrame([
        {"ccn": "450358", "name": "Houston Methodist Hospital", "city": "Houston", "state": "TX", "beds": "1",
         "domains": "houstonmethodist.org"},
        {"ccn": "670077", "name": "Houston Methodist West Hospital", "city": "Houston", "state": "TX", "beds": "1",
         "domains": "houstonmethodist.org"},
    ])
    doms = pd.DataFrame([{"domain": "houstonmethodist.org", "found": True}])
    ent = pd.DataFrame([
        {"domain": "houstonmethodist.org", "location_name": "Houston Methodist Hospital", "mrf_url": "main", "source_page_url": ""},
        {"domain": "houstonmethodist.org", "location_name": "Houston Methodist West Hospital", "mrf_url": "west", "source_page_url": ""},
    ])
    m = match(reg, doms, ent)
    assert m.groupby("ccn")["mrf_url"].apply(list).to_dict() == {"450358": ["main"], "670077": ["west"]}


def test_sole_hospital_does_not_get_entries_another_hospital_owns_elsewhere():
    """#19: mercycares.com serves the same cms-hpt.txt as trinityhealthofne.org. Mercy Medical
    Center (220066) is the only registry hospital on mercycares.com, but the Connecticut
    hospitals on it are owned on trinityhealthofne.org, so Mercy must not get them."""
    reg = pd.DataFrame([
        {"ccn": "220066", "name": "Mercy Medical Ctr", "city": "Springfield", "state": "MA", "beds": "1",
         "domains": "mercycares.com"},
        {"ccn": "070002", "name": "St Francis Hospital & Medical Center", "city": "Hartford", "state": "CT", "beds": "1",
         "domains": "trinityhealthofne.org"},
        {"ccn": "073025", "name": "Mount Sinai Rehabilitation Hospital Inc", "city": "Hartford", "state": "CT", "beds": "1",
         "domains": "trinityhealthofne.org"},
    ])
    doms = pd.DataFrame([{"domain": d, "found": True} for d in ("mercycares.com", "trinityhealthofne.org")])
    ent = pd.DataFrame([
        {"domain": d, "location_name": loc, "mrf_url": url, "source_page_url": ""}
        for d in ("mercycares.com", "trinityhealthofne.org")
        for loc, url in (("Saint Francis Hospital and Medical Center", "sf"), ("Mount Sinai Rehabilitation Hospital", "ms"))
    ])
    m = match(reg, doms, ent)
    mercy = m[m["ccn"] == "220066"]
    assert "matched-sole" not in set(mercy["match_status"])
    assert set(m.loc[m["ccn"] == "070002", "mrf_url"]) == {"sf"}
    assert set(m.loc[m["ccn"] == "073025", "mrf_url"]) == {"ms"}


def test_hospital_score_city_bonus():
    from hpthub.discover import hospital_score, name_score
    base = name_score("Beaumont Hospital - Dearborn", "Corewell Health Dearborn")
    assert hospital_score("Beaumont Hospital - Dearborn", "Dearborn", "Corewell Health Dearborn") > base


def test_plausible_size():
    from hpthub.discover import plausible_size
    assert not plausible_size(20, "application/octet-stream")
    assert not plausible_size(50_000, "text/html")
    assert plausible_size(5_000_000, "text/csv")
    assert not plausible_size(None)


def test_mrf_format_uses_server_filename():
    from hpthub.discover import mrf_format
    assert mrf_format("https://x.org/MRFDownload/abc", "application/octet-stream", "123_x_standardcharges.json") == "json"
    assert mrf_format("https://x.org/f.ashx", "", "", "https://cdn.x.org/a/b.csv") == "csv"


def test_last_updated_on_from_first_bytes():
    import codecs

    from hpthub.discover import last_updated_on

    attest = ('"To the best of its knowledge and belief, this hospital has included all applicable '
              'standard charge information in accordance with the requirements of 45 CFR 180.50, '
              'and the information encoded is true, accurate, and complete as of the date in the file."')
    csv_v3 = ("hospital_name,last_updated_on,version,location_name,hospital_address,"
              f"license_number|NY,type_2_npi,{attest},attester_name\n"
              "Highland Hospital,2026-07-01,3.0.0,Highland Hospital,\"1000 South Ave, Rochester, NY\","
              "12345,1234567890,true,Jane Doe\n"
              "description,code|1,code|1|type,setting,standard_charge|gross\n"
              "MRI brain,70551,CPT,outpatient,2500.00\n")
    assert last_updated_on(csv_v3.encode()) == "2026-07-01"
    # byte-order mark, Windows line ends, padded header names, US-style date kept as written
    assert last_updated_on(codecs.BOM_UTF8 + b"hospital_name, Last_Updated_On ,version\r\n"
                           b"A,01/15/2026,2.0.0\r\n") == "01/15/2026"
    # an empty line between the header row and the values (seen in a real file)
    assert last_updated_on(b"hospital_name,last_updated_on,version,,,\r\n\r\nA,4/20/2026,3.0.0,,,\r\n") == "4/20/2026"
    js = '{"hospital_name": "A", "last_updated_on" : "2026-06-30", "version": "3.0.0", "standard_charge_information": ['
    assert last_updated_on(js.encode()) == "2026-06-30"
    # byte-order mark, and the 16 KB cut falls in the middle of a two-byte character
    assert last_updated_on(codecs.BOM_UTF8 + js.encode() + "Café".encode("utf-8")[:-1]) == "2026-06-30"
    assert last_updated_on(b'{"hospital_name": "A", "standard_charge_information": [{"description": "x"') == ""
    assert last_updated_on(b"PK\x03\x04" + b"\x00" * 50) == ""  # ZIP or xlsx
    assert last_updated_on(b"\x1f\x8b\x08" + b"\x00" * 50) == ""  # gzip
    assert last_updated_on(b"<!DOCTYPE html><html><body>Not found</body></html>") == ""
    assert last_updated_on(b"description,code|1,setting\nMRI,70551,outpatient\n") == ""  # no date column
    assert last_updated_on(b"hospital_name,last_updated_on,version") == ""  # header row only
    assert last_updated_on(b"") == ""


def test_head_mrf_reads_date_from_first_16_kb_only():
    from hpthub import discover

    head_row = b"hospital_name,last_updated_on,version\nA Hospital,2026-07-01,3.0.0\n"
    body = head_row + b"x" * 1_000_000

    class Resp:
        def __init__(self, status, headers):
            self.status_code, self.headers, self.url = status, headers, "https://h.org/a.csv"
            self.sent = 0

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def iter_content(self, chunk_size=1):
            # a server that ignores Range and starts sending the whole file
            for i in range(0, len(body), chunk_size):
                self.sent += chunk_size
                yield body[i:i + chunk_size]

    class Session:
        def __init__(self, head_status=200):
            self.head_status, self.gets = head_status, []

        def head(self, url, allow_redirects=True, timeout=None):
            return Resp(self.head_status, {"Content-Type": "text/csv", "Content-Length": "1000070",
                                           "Last-Modified": "Mon, 30 Nov 2026 10:00:00 GMT"})

        def get(self, url, allow_redirects=True, timeout=None, stream=False, headers=None):
            r = Resp(200, {})  # ignores Range: answers 200 and starts sending the whole file
            self.gets.append((headers, r))
            return r

    s = Session()
    rec = discover.head_mrf(s, "https://h.org/a.csv")
    assert rec["mrf_last_updated_on"] == "2026-07-01"
    assert rec["mrf_last_modified"] == "Mon, 30 Nov 2026 10:00:00 GMT"  # the server's date is kept
    (headers, r), = s.gets
    assert headers == {"Range": "bytes=0-16383"}
    assert r.sent <= discover.HEADER_BYTES + 4096  # stopped reading after 16 KB

    s = Session(head_status=405)  # HEAD refused (Box, some API gateways): first-byte check, then the date
    rec = discover.head_mrf(s, "https://h.org/a.csv")
    assert [h for h, _ in s.gets] == [{"Range": "bytes=0-0"}, {"Range": "bytes=0-16383"}]
    assert rec["mrf_last_updated_on"] == "2026-07-01"

    s = Session()  # HEAD works but the GET for the first 16 KB fails: keep the HEAD result
    s.get = lambda *a, **k: Resp(403, {})
    rec = discover.head_mrf(s, "https://h.org/a.csv")
    assert rec["mrf_http_status"] == 200 and rec["mrf_last_updated_on"] == "" and rec["mrf_error"] == ""

    s = Session(head_status=404)  # a broken link: no read beyond the existing first-byte check
    calls = []
    s.get = lambda *a, **k: calls.append(k.get("headers")) or Resp(404, {})
    rec = discover.head_mrf(s, "https://h.org/a.csv")
    assert calls == [{"Range": "bytes=0-0"}]
    assert rec["mrf_last_updated_on"] == ""

    s = Session()  # a ZIP file: its first bytes can't give the date, so it gets no extra read
    rec = discover.head_mrf(s, "https://h.org/prices.zip")
    assert s.gets == [] and rec["mrf_http_status"] == 200 and rec["mrf_last_updated_on"] == ""

    import requests

    s = Session()  # the 16 KB read times out: keep the HEAD result, with no error recorded
    s.get = lambda *a, **k: (_ for _ in ()).throw(requests.ReadTimeout("slow"))
    rec = discover.head_mrf(s, "https://h.org/a.csv")
    assert rec["mrf_http_status"] == 200 and rec["mrf_last_updated_on"] == "" and rec["mrf_error"] == ""

    s = Session()  # a slow server: reading stops at the time limit even before 16 KB
    assert len(discover.read_header(s, "https://h.org/a.csv", max_seconds=-1)) == 4096

    s = Session()  # an unverifiable certificate: record why, instead of leaving every field blank
    s.head = lambda *a, **k: (_ for _ in ()).throw(requests.exceptions.SSLError("certificate verify failed"))
    rec = discover.head_mrf(s, "https://h.org/a.csv")
    assert rec["mrf_access_issue"] == "TLS certificate error"
    assert rec["mrf_http_status"] is None and rec["mrf_check_method"] == ""


def _row(**kw):
    base = dict(ccn="1", match_status="matched", match_score="0.9", hpt_txt_domain="h.org", hpt_txt_source="live",
                hpt_txt_access_issue="", mrf_url="https://h.org/a.csv", mrf_http_status="200.0",
                web_system_rule="h.org", web_wikidata="h.org", web_tpafs="", web_sutton="", web_claude="")
    base.update(kw)
    return base


def test_manual_source_counts_same_as_claude():
    from hpthub.site import confidence
    manual = confidence(_row(web_wikidata="", web_manual="h.org"))
    claude = confidence(_row(web_wikidata="", web_claude="h.org"))
    assert manual == claude


def test_manual_override_rows_land_in_web_manual_not_web_claude():
    """Every source=manual override in domains.csv (#56) must come back through
    registry.build() in web_manual, not web_claude: per_source() in registry.py
    has to route it there instead of into web_claude's default bucket."""
    osrc = registry.load_override_sources()
    manual_ccns = {ccn for ccn, src in osrc.items() if src == "manual"}
    assert manual_ccns
    built = registry.build()
    rows = built[built["ccn"].isin(manual_ccns)]
    assert len(rows) == len(manual_ccns)
    for _, row in rows.iterrows():
        assert row["web_manual"], row["ccn"]
        assert not row["web_claude"], row["ccn"]


def test_confidence_levels():
    from hpthub.site import confidence
    v, lvl = confidence(_row())
    assert lvl == "high" and int(v) == 95  # 90 + 5 for a second agreeing source
    v, lvl = confidence(_row(match_status="low-confidence", match_score="0.3"))
    assert lvl == "low"
    v, _ = confidence(_row(hpt_txt_source="Internet Archive 2026-01-01"))
    assert int(v) == 85


def test_txt_check():
    import pandas as pd
    from hpthub.site import confidence, txt_check

    def run(**kw):
        g = pd.DataFrame([_row(**kw)])
        g["confidence"] = [confidence(r)[0] for _, r in g.iterrows()]
        return txt_check(g)[0]

    assert run() == "pass"
    assert run(mrf_http_status="404.0") == "fail"
    assert run(match_status="blocked", mrf_url="", hpt_txt_access_issue="refused automated access (HTTP 403)") == "blocked"
    assert run(match_status="blocked", mrf_url="", hpt_txt_access_issue="refused automated access (HTTP 202)") == "blocked"
    assert run(match_status="no-hpt-txt", mrf_url="", hpt_txt_access_issue="no cms-hpt.txt (HTTP 404)") == "fail"
    # a single source for the website is not enough to blame the hospital
    assert run(match_status="no-hpt-txt", mrf_url="", web_wikidata="", hpt_txt_access_issue="no cms-hpt.txt (HTTP 404)") == "unknown"
    assert run(match_status="no-domain", mrf_url="", hpt_txt_domain="") == "unknown"


def test_pass_needs_a_price_file_link():
    from hpthub.site import confidence, txt_check

    def check(*rows):
        g = pd.DataFrame(rows)
        g["confidence"] = [confidence(r)[0] for _, r in g.iterrows()]
        return txt_check(g)

    # An entry that names the hospital but gives no price-file link is not a pass. The link may
    # have been lost when reading the file, so the result is "unknown", not "fail".
    result, reason = check(_row(mrf_url="", mrf_http_status=""))
    assert result == "unknown" and "price-file link" in reason
    # One row with a link is enough
    assert check(_row(mrf_url="", mrf_http_status=""), _row(mrf_url="https://h.org/b.csv"))[0] == "pass"


def test_utf16_cms_hpt_txt():
    from hpthub import http, hpttxt
    t = "location-name: A\r\nsource-page-url: https://a\r\nmrf-url: https://a/x.csv\r\ncontact-name: B\r\ncontact-email: b@a\r\n"
    for body in (t.encode("utf-16"), t.encode("utf-16-le")):
        assert len(hpttxt.parse(http.decode_text(body)).entries) == 1


def test_rival_tiebreak_by_distinctive_words():
    from hpthub.discover import loc_cover, common_words
    common = common_words(["Ascension Saint Thomas Rutherford", "Ascension Saint Thomas Midtown", "Ascension Via Christi"])
    loc = "Ascension Saint Thomas Rutherford"
    assert loc_cover("Saint Thomas Rutherford Hospital", "Murfreesboro", loc, common) > \
        loc_cover("Ascension Saint Thomas Hospital", "Nashville", loc, common)


def test_dead_hosts():
    import pandas as pd
    from hpthub.site import dead_hosts
    df = pd.DataFrame({"mrf_url": [f"https://x.org/{i}.csv" for i in range(5)] + ["https://y.org/a.csv", "https://y.org/b.csv"],
                       "mrf_http_status": ["404.0"] * 5 + ["404.0", "200.0"]})
    assert dead_hosts(df) == {"x.org"}


def test_ein_from_price_file_name():
    from hpthub import ein
    assert ein.from_url("https://x.org/files/300427437-1184868879_st-lukes_standardcharges.json") == ("30-0427437", "1184868879")
    assert ein.from_url("https://x.org/74-1234567_Hospital_standardcharges.csv") == ("74-1234567", "")
    assert ein.from_url("https://x.org/751912147-united-regional-standardcharges-in.csv") == ("75-1912147", "")
    assert ein.from_url("https://x.org/1144487372_reedsburg_standardcharges_0.csv") == ("", "1144487372")
    assert ein.from_url("https://x.org/download.aspx?pi=abc") == ("", "")
    assert ein.from_url("https://x.org/8112%5C350593390-Deaconess_standardcharges.json") == ("35-0593390", "")


def test_ein_drops_npi_with_bad_check_digit():
    from hpthub import ein
    assert ein.npi_ok("1234567893")  # the example NPI CMS publishes
    assert not ein.npi_ok("1234567890")
    # mistyped NPI after an EIN: keep the EIN, drop the NPI
    assert ein.from_url("https://x.org/311439334-1982784535_mount-carmel-east_standardcharges.zip") == ("31-1439334", "")
    assert ein.from_url("https://x.org/311439334-1982784534_mount-carmel-east_standardcharges.zip") == ("31-1439334", "1982784534")
    # placeholder NPI on its own
    assert ein.from_url("https://x.org/1060000015_LakeHuronMedicalCenter_standardcharges.json") == ("", "")


def test_ein_from_server_filename():
    from hpthub import ein
    assert ein.from_parts("https://p.com/Reports.aspx?id=1", "581588823_TheMosesHCone_standardcharges.csv") == ("58-1588823", "")
    assert ein.from_parts("https://p.com/d.aspx", "746000949%5fUTMB%5fstandardcharges%2ecsv") == ("74-6000949", "")
    assert ein.from_parts("https://p.com/d.aspx", "", "https://cdn.com/23-1689692_x_standardcharges.json") == ("23-1689692", "")


def test_mrf_format_reads_query_string():
    # API-style price-file links declare the format as a query parameter (issue #41)
    base = "https://apps.para-hcfs.com/PTT/FinalLinks/Reports.aspx?dbName=x"
    assert mrf_format(base + "&fileType=CSV") == "csv"
    assert mrf_format(base + "&type=CDMWithoutLabel&FileType=json") == "json"
    assert mrf_format("https://a.org/download.aspx?format=CSV") == "csv"
    assert mrf_format(base + "&fileType=CSVKENTIFIELD") == ""  # not an exact format value
    assert mrf_format(base + "&fileType=CSV__;!!abc") == ""  # email-security junk
    assert mrf_format(base + "&fileType=") == ""
    assert mrf_format(base + "&fileType=CSV", status=404) == "csv"  # like a path extension, not a server answer


def test_mrf_format_ignores_error_page():
    # A broken link (403/404) sends back an HTML error page, not a price file (issue #3)
    url = "https://a.org/price-transparency/json/x_standardcharges.ashx"
    assert mrf_format(url, "text/html; charset=utf-8", status=404) == ""
    assert mrf_format(url, "text/html", status="403.0") == ""  # as stored in hospital_mrfs.csv
    assert mrf_format(url, "text/html", status=200) == "html"
    assert mrf_format(url, "application/json", status="") == "json"  # no status known
    assert mrf_format("https://a.org/x_standardcharges.json", "text/html", status=403) == "json"


def test_http_202_is_refused():
    # AWS WAF answers a bot challenge with HTTP 202 and no file (issue #2)
    assert access_issue(202, "") == "refused automated access (HTTP 202)"
    
    
def test_period_key_reads_dcat_v3_and_older_temporal():
    from hpthub.registry import _period_key

    assert _period_key({"temporal": [{"@type": "PeriodOfTime", "startDate": "2026-07-01",
                                      "endDate": "2026-09-30"}]}) == "2026-09-30"
    assert _period_key({"temporal": "2026-04-01/2026-06-30"}) == "2026-04-01/2026-06-30"
    assert _period_key({"modified": "2026-01-15"}) == "2026-01-15"
    assert _period_key({}) == ""


def test_download_cms_picks_latest_pos_file_from_dcat_v3_catalog(tmp_path):
    from hpthub import registry

    title = "Provider of Services File - Quality Improvement and Evaluation System"

    def dist(url, start, end):
        return {"downloadURL": url,
                "temporal": [{"@type": "PeriodOfTime", "startDate": start, "endDate": end}]}

    catalog = {"dataset": [
        {"title": f"{title} : 2026-04-01",
         "distribution": [dist("https://cms.test/pos_q2.csv", "2026-04-01", "2026-06-30")]},
        {"title": f"{title} : 2026-07-01",
         "distribution": [dist("https://cms.test/pos_q3.csv", "2026-07-01", "2026-09-30")]},
    ]}
    hgi = {"distribution": [{"downloadURL": "https://cms.test/hgi.csv"}]}
    files = {
        "https://cms.test/hgi.csv": b"Facility ID,Facility Name\n010001,A Hospital\n",
        "https://cms.test/pos_q2.csv": b"PRVDR_NUM,PRVDR_CTGRY_CD\n010001,01\n",
        "https://cms.test/pos_q3.csv": b"PRVDR_NUM,PRVDR_CTGRY_CD\n010001,01\n",
    }

    class Resp:
        def __init__(self, url):
            self.url, self.content = url, files.get(url, b"")

        def json(self):
            return {registry.HGI_METASTORE: hgi, registry.CMS_CATALOG: catalog}[self.url]

        def raise_for_status(self):
            pass

    class Session:
        def get(self, url, timeout=None):
            return Resp(url)

    registry.download_cms(tmp_path, sess=Session())
    assert "pos_q3.csv" in (tmp_path / "pos_source.txt").read_text()


def test_decode_falls_back_to_windows_1252():
    # the Q3 2026 POS file has a cp1252 en dash (byte 0x96) and is not valid UTF-8
    from hpthub.registry import _decode

    assert _decode("Sainte–Marie,01\n".encode("cp1252")) == "Sainte–Marie,01\n"
    assert _decode("Café\n".encode("utf-8")) == "Café\n"
    assert _decode("\ufeffPRVDR_NUM\n".encode("utf-8")) == "PRVDR_NUM\n"


def test_system_rules_do_not_cross_states():
    """Name-only system rules must not send a same-name hospital in another state to that
    system's website (e.g. Highland Hospital, Rochester NY -> Alameda Health System, CA)."""
    rules = registry.load_system_rules()

    def rule_domains(name, state):
        return next((d for rx, d, _ in rules if rx.search(f"{name} {state}")), "")

    home = [("Highland Hospital", "CA", "alamedahealthsystem.org"),
            ("Highland Hospital", "NY", "urmc.rochester.edu"),
            ("Marion General Hospital", "OH", "ohiohealth.com"),
            ("Bellevue Hospital Center", "NY", "nychealthandhospitals.org"),
            ("Lincoln Medical & Mental Health Center", "NY", "nychealthandhospitals.org"),
            ("Fairview Hospital", "OH", "my.clevelandclinic.org"),
            ("Jackson Hospital & Clinic Inc", "AL", "jackson.org"),
            ("Wilson Medical Center", "NC", "wilsonmedical.com"),
            ("M Health Fairview Southdale Hospital", "MN", "mhealthfairview.org")]
    for name, state, dom in home:
        assert dom in rule_domains(name, state).split(), (name, state)
    away = [("Highland Hospital", "NY", "alamedahealthsystem.org"),
            ("Highland Hospital", "WV", "alamedahealthsystem.org"),
            ("Marion General Hospital", "IN", "ohiohealth.com"),
            ("Marion General Hospital", "MS", "ohiohealth.com"),
            ("Bellevue Hospital", "OH", "nychealthandhospitals.org"),
            ("Lincoln Medical Center", "TN", "nychealthandhospitals.org"),
            ("Honor Health John C. Lincoln Medical Center", "AZ", "nychealthandhospitals.org"),
            ("Fairview Hospital", "MA", "my.clevelandclinic.org"),
            ("Fairview Hospital", "MA", "mhealthfairview.org"),
            ("Redington Fairview General Hospital", "ME", "mhealthfairview.org"),
            ("Jackson Hospital", "FL", "jackson.org"),
            ("Wilson Medical Center", "KS", "wilsonmedical.com")]
    for name, state, dom in away:
        assert dom not in rule_domains(name, state).split(), (name, state)


def test_no_rule_is_permanently_shadowed():
    """A rule written for one hospital must not sit after a broader rule that
    always matches that hospital first, or it can never apply (#43): the
    broad rule wins every time and the specific one is dead weight."""
    rules = registry.load_system_rules()
    overrides = registry.load_overrides()
    hospitals = pd.read_csv(registry.REG_DIR / "hospitals.csv", dtype=str, keep_default_na=False)
    hospitals = hospitals[~hospitals["ccn"].isin(overrides)]

    # \bmaryview\b|\bsouthside medical center\b (Bon Secours) is allowed to
    # stay shadowed: it exists for a hospital that drops the "Bon Secours"
    # name, and is only shadowed because the current CMS name still has it.
    allowed_dead = {r"\bmaryview\b|\bsouthside medical center\b"}

    wins = [False] * len(rules)
    shadowed = set()
    for _, row in hospitals.iterrows():
        key = f"{row['name']} {row['state']}"
        hits = [i for i, (rx, _, _) in enumerate(rules) if rx.search(key)]
        if hits:
            wins[hits[0]] = True
            shadowed.update(hits[1:])

    never_applies = [i for i in shadowed if not wins[i]]
    unexpected = [i for i in never_applies if rules[i][0].pattern not in allowed_dead]
    assert not unexpected, [(rules[i][0].pattern, rules[i][2]) for i in unexpected]


def test_the_shadowed_rule_check_does_not_depend_on_the_working_folder(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    test_no_rule_is_permanently_shadowed()


def test_mb_preserves_small_file_sizes():
    from hpthub.site import _mb

    assert _mb("8786") == "0.008786"
    assert _mb("49200") == "0.049200"
    assert _mb("125000") == "0.125000"
    assert _mb("1000000") == "1.000000"
    assert _mb("1") == "0.000001"


def test_mb_handles_missing_and_invalid_sizes():
    from hpthub.site import _mb

    assert _mb("") == ""
    assert _mb(None) == ""
    assert _mb("invalid") == ""


def test_price_totals_preserves_small_file_contributions():
    import pandas as pd
    from hpthub.site import _mb, price_totals

    catalog = pd.DataFrame([
        {
            "ccn": "024001",
            "mrf_url": "https://example.org/prices.csv",
            "mrf_format": "csv",
            "mrf_size_mb": _mb("22000"),
        },
        {
            "ccn": "024002",
            "mrf_url": "https://example.org/prices.csv",
            "mrf_format": "csv",
            "mrf_size_mb": _mb("22000"),
        },
    ])

    totals = price_totals(catalog)

    assert totals["price_files"] == 1
    assert totals["hospitals_with_files"] == 2
    assert totals["sized_files"] == 1
    assert totals["est_prices"] == 100


def _cms_dir(tmp_path, rows):
    (tmp_path / "hospital_general_information.csv").write_text(
        "Facility ID,Facility Name,Address,City/Town,State,ZIP Code,Hospital Type,Hospital Ownership\n")
    (tmp_path / "pos_hospitals.csv").write_text(
        "PRVDR_NUM,FAC_NAME,ST_ADR,CITY_NAME,STATE_CD,ZIP_CD,PRVDR_CTGRY_SBTYP_CD,BED_CNT,GNRL_CNTL_TYPE_CD,PGM_TRMNTN_CD\n"
        + "".join(f"{ccn},{name},1 MAIN ST,{city},{st},00000,01,20,{own},00\n" for ccn, name, city, st, own in rows))
    return tmp_path


def test_hospitals_run_by_an_indian_health_program_are_exempt(tmp_path):
    """#18: 45 CFR 180.30(b)(2) deems compliant hospitals operated by an Indian Health Program, which includes
    tribal health programs (25 U.S.C. 1603(12)). Hospitals with a source in indian_health_programs.csv are exempt,
    whatever CMS lists as their ownership; a CMS "Tribal" hospital without a source is not."""
    df = registry.build(_cms_dir(tmp_path, [
        ("031320", "SAN CARLOS APACHE HEALTHCARE CORPORATION", "PERIDOT", "AZ", "10"),   # CMS: Tribal
        ("340156", "CHEROKEE INDIAN HOSPITAL AUTHORITY", "CHEROKEE", "NC", "05"),        # CMS: Federal
        ("370171", "W W HASTINGS INDIAN HOSPITAL", "TAHLEQUAH", "OK", "03"),             # CMS: non-profit
        ("030113", "WHITERIVER PHS INDIAN HOSPITAL", "WHITERIVER", "AZ", "05"),          # IHS-run
        ("999998", "EXAMPLE TRIBAL HOSPITAL", "NOWHERE", "OK", "10"),                    # Tribal, no source
    ])).set_index("ccn")
    for ccn in ("031320", "340156", "370171"):
        assert df.loc[ccn, "hpt_exempt"], ccn
        assert "Indian Health Program" in df.loc[ccn, "exempt_note"] and "180.30(b)(2)" in df.loc[ccn, "exempt_note"]
    assert df.loc["030113", "hpt_exempt"] and "Indian Health Service" in df.loc["030113", "exempt_note"]
    assert not df.loc["999998", "hpt_exempt"]


def test_every_indian_health_program_hospital_cites_a_source():
    with (registry.REG_DIR / "indian_health_programs.csv").open(newline="") as f:
        rows = list(csv.DictReader(f))
    assert rows
    assert len({r["ccn"] for r in rows}) == len(rows)
    for r in rows:
        assert re.fullmatch(r"\d{6}", r["ccn"]), r
        assert r["operator"].strip(), r
        assert r["source"].split() and all(u.startswith("https://") for u in r["source"].split()), r
        assert r["evidence"].strip(), r


def test_price_totals_excludes_broken_links():
    import pandas as pd
    from hpthub.site import price_totals

    catalog = pd.DataFrame([
        {
            "ccn": "010001",
            "mrf_url": "https://example.org/valid.csv",
            "mrf_format": "csv",
            "mrf_size_mb": "22",
            "mrf_http_status": "200.0",
        },
        {
            "ccn": "010002",
            "mrf_url": "https://example.org/missing.csv",
            "mrf_format": "csv",
            "mrf_size_mb": "",
            "mrf_http_status": "404.0",
        },
        {
            "ccn": "010003",
            "mrf_url": "https://example.org/deleted.csv",
            "mrf_format": "csv",
            "mrf_size_mb": "",
            "mrf_http_status": "410",
        },
    ])

    totals = price_totals(catalog)

    assert totals["price_files"] == 3
    assert totals["hospitals_with_files"] == 3
    assert totals["broken_links"] == 2
    assert totals["est_prices"] == 100000


def test_price_totals_retains_forbidden_links():
    import pandas as pd
    from hpthub.site import price_totals

    catalog = pd.DataFrame([
        {
            "ccn": "010001",
            "mrf_url": "https://example.org/valid.csv",
            "mrf_format": "csv",
            "mrf_size_mb": "22",
            "mrf_http_status": "200",
        },
        {
            "ccn": "010002",
            "mrf_url": "https://example.org/blocked.csv",
            "mrf_format": "csv",
            "mrf_size_mb": "",
            "mrf_http_status": "403",
        },
    ])

    totals = price_totals(catalog)

    assert totals["broken_links"] == 0
    assert totals["price_files"] == 2
    assert totals["est_prices"] == 200000


def test_price_totals_retains_dead_host_links():
    import pandas as pd
    from hpthub.site import price_totals

    rows = [
        {
            "ccn": "010001",
            "mrf_url": "https://example.org/valid.csv",
            "mrf_format": "csv",
            "mrf_size_mb": "22",
            "mrf_http_status": "200",
        }
    ]

    for i in range(5):
        rows.append({
            "ccn": f"02000{i}",
            "mrf_url": f"https://blocked.org/file{i}.csv",
            "mrf_format": "csv",
            "mrf_size_mb": "",
            "mrf_http_status": "404",
        })

    totals = price_totals(pd.DataFrame(rows))

    assert totals["broken_links"] == 0
    assert totals["price_files"] == 6
    assert totals["est_prices"] == 600000


def test_price_totals_counts_broken_urls_once():
    import pandas as pd
    from hpthub.site import price_totals

    row = {
        "ccn": "010001",
        "mrf_url": "https://example.org/missing.csv",
        "mrf_format": "csv",
        "mrf_size_mb": "",
        "mrf_http_status": "404",
    }

    catalog = pd.DataFrame([
        row,
        dict(row, ccn="010002"),
    ])

    totals = price_totals(catalog)

    assert totals["price_files"] == 1
    assert totals["hospitals_with_files"] == 2
    assert totals["broken_links"] == 1
    assert totals["est_prices"] == 0


def test_price_totals_retains_api_style_links():
    import pandas as pd
    from hpthub.site import price_totals

    catalog = pd.DataFrame([
        {
            "ccn": "010001",
            "mrf_url": "https://example.org/valid.csv",
            "mrf_format": "csv",
            "mrf_size_mb": "22",
            "mrf_http_status": "200",
        },
        {
            "ccn": "010002",
            "mrf_url": "https://example.org/api/download?id=123",
            "mrf_format": "csv",
            "mrf_size_mb": "",
            "mrf_http_status": "404",
        },
        {
            "ccn": "010003",
            "mrf_url": "https://example.org/api/download?id=456",
            "mrf_format": "csv",
            "mrf_size_mb": "",
            "mrf_http_status": "410",
        },
    ])

    totals = price_totals(catalog)

    assert totals["broken_links"] == 0
    assert totals["price_files"] == 3
    assert totals["hospitals_with_files"] == 3
    assert totals["est_prices"] == 300000


def test_price_totals_ignores_missing_urls():
    import pandas as pd
    from hpthub.site import price_totals

    catalog = pd.DataFrame([
        {
            "ccn": "010001",
            "mrf_url": float("nan"),
            "mrf_format": "",
            "mrf_size_mb": "",
            "mrf_http_status": "",
        },
        {
            "ccn": "010002",
            "mrf_url": "",
            "mrf_format": "",
            "mrf_size_mb": "",
            "mrf_http_status": "",
        },
    ])

    totals = price_totals(catalog)

    assert totals["price_files"] == 0
    assert totals["hospitals_with_files"] == 0
    assert totals["broken_links"] == 0
    assert totals["est_prices"] == 0
