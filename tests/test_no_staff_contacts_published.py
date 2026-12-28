"""Staff names and emails from cms-hpt.txt files are not republished (issue #30); only whether a contact is listed."""

import csv
import json
import re
import subprocess
from pathlib import Path
from urllib.parse import unquote

import pandas as pd
import pytest

from hpthub import hpttxt, site

ROOT = Path(__file__).resolve().parent.parent
EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+")

URL = re.compile(r"""(https?://[^/\s?#,"'<>]+)(/[^\s?#,"'<>)\]|]*)?([?#][^\s,"'<>)\]|]*)?""", re.I)
YEAR_SUFFIX = re.compile(r"@\d{4}\.(?:csv|json|zip|xlsx?|xml|txt|gz)$", re.I)


def contains_mailbox(text):
    if "@" not in text and ("%" not in text or not re.search(r"%(?:25)?(?:4|%34)(?:0|%30)", text)):
        return False

    def allow_year_filename(m):
        host, path, tail = m.groups("")
        return host + YEAR_SUFFIX.sub("", unquote(unquote(path))) + tail

    masked = URL.sub(allow_year_filename, text)
    return EMAIL.search(unquote(unquote(masked))) is not None


def entry(text):
    return hpttxt.parse(text).entries


def test_a_published_entry_says_whether_it_has_a_contact_and_not_who():
    full, name_only, none = entry(
        "location-name: A\nsource-page-url: https://a.org\nmrf-url: https://a.org/a.csv\ncontact-name: B\ncontact-email: b@a.org\n\n"
        "location-name: C\nsource-page-url: https://a.org\nmrf-url: https://a.org/c.csv\ncontact-name: D\n\n"
        "location-name: E\nsource-page-url: https://a.org\nmrf-url: https://a.org/e.csv\n")
    rows = [e.as_dict() for e in (full, name_only, none)]
    assert [r["has_contact"] for r in rows] == [True, False, False]
    assert all("contact_name" not in r and "contact_email" not in r for r in rows)
    assert "b@a.org" not in json.dumps(rows) and "B" not in {v for r in rows for v in r.values() if isinstance(v, str)}


def test_a_contact_split_off_by_a_blank_line_stays_with_its_entry():
    entries = entry("location-name: A\nsource-page-url: https://a.org\nmrf-url: https://a.org/a.csv\n\n"
                    "contact-name: B\ncontact-email: b@a.org\n")
    assert len(entries) == 1
    e = entries[0]
    assert (e.contact_name, e.contact_email) == ("B", "b@a.org") and e.as_dict()["has_contact"] is True
    assert e.issues == []


def test_a_split_contact_does_not_replace_a_contact_the_entry_already_has():
    entries = entry("location-name: A\nsource-page-url: https://a.org\nmrf-url: https://a.org/a.csv\ncontact-name: B\ncontact-email: b@a.org\n\n"
                    "contact-name: C\ncontact-email: c@a.org\n")
    assert len(entries) == 2 and entries[0].contact_name == "B"
    assert entries[1].as_dict()["has_contact"] is True


def test_a_contact_that_comes_first_in_the_file_stays_an_entry_of_its_own():
    entries = entry("contact-name: B\ncontact-email: b@a.org\n\nlocation-name: A\nsource-page-url: https://a.org\nmrf-url: https://a.org/a.csv\n")
    assert [(e.location_name, e.contact_name) for e in entries] == [("", "B"), ("A", "")]


def test_a_half_split_contact_keeps_the_missing_field_issue():
    e = entry("location-name: A\nsource-page-url: https://a.org\nmrf-url: https://a.org/a.csv\n\ncontact-name: B\n")[0]
    assert e.issues == ["missing contact-email"] and e.as_dict()["has_contact"] is False


def test_the_catalog_has_no_contact_columns_and_a_hospital_has_a_contact_if_any_entry_does(tmp_path, monkeypatch):
    disc = tmp_path / "data" / "discovery"
    disc.mkdir(parents=True)
    pd.DataFrame([
        {"ccn": "000001", "hpt_txt_domain": "a.org", "match_status": "matched", "location_name": "A1", "has_contact": "False"},
        {"ccn": "000001", "hpt_txt_domain": "a.org", "match_status": "matched", "location_name": "A2", "has_contact": "True"},
        {"ccn": "000002", "hpt_txt_domain": "b.org", "match_status": "matched", "location_name": "B", "has_contact": "False"},
        {"ccn": "000003", "hpt_txt_domain": "", "match_status": "", "location_name": "", "has_contact": ""},
    ]).to_csv(disc / "hospital_mrfs.csv", index=False)
    reg = pd.DataFrame({"ccn": ["000001", "000002", "000003"], "name": ["A", "B", "C"], "state": ["IL"] * 3, "beds": ["1"] * 3})
    monkeypatch.setattr(site, "ROOT", tmp_path)
    monkeypatch.setattr(site.registry, "load", lambda *a, **k: reg.copy())
    cat = site.catalog()
    assert not [c for c in cat.columns if c.startswith("contact")]
    by_ccn = cat.groupby("ccn")["has_contact"].agg(set).to_dict()
    assert by_ccn == {"000001": {"True"}, "000002": {"False"}, "000003": {""}}


def tracked(*patterns):
    out = subprocess.run(["git", "ls-files", *patterns], cwd=ROOT, capture_output=True, text=True, check=True).stdout.split()
    return [ROOT / p for p in out]


def test_no_email_address_is_in_any_published_data_file():
    files = [p for p in tracked("data", "data.json", "CATALOG.md") if p.suffix in (".csv", ".json", ".md", ".txt")]
    assert len(files) > 5
    # decoded too: a link can carry an address as %40 (or %2540) instead of @ (#101)
    found = [str(p.relative_to(ROOT)) for p in files if contains_mailbox(p.read_text(errors="ignore"))]
    assert found == []


def test_every_saved_cms_hpt_txt_has_only_empty_or_redacted_contacts():
    snapshots = [p for p in tracked("data/discovery/hpt_txt_snapshots") if p.suffix == ".txt"]
    assert snapshots
    for p in snapshots:
        for e in hpttxt.parse(p.read_text(errors="ignore")).entries:
            assert e.contact_name in ("", "redacted") and e.contact_email in ("", "redacted"), p.name


def test_the_published_tables_have_the_has_contact_column_and_no_contact_columns():
    for name in ("data/catalog.csv", "data/discovery/hospital_mrfs.csv", "data/discovery/hpt_txt_entries.csv"):
        with (ROOT / name).open(newline="") as f:
            header = next(csv.reader(f))
        assert "has_contact" in header and not [c for c in header if c.startswith("contact")], name
    data = json.loads((ROOT / "data.json").read_text())
    assert "has_contact" in data["columns"] and not [c for c in data["columns"] if c.startswith("contact")]


def test_an_email_that_ends_up_in_another_field_or_in_an_issue_is_not_published():
    # a dropped source-page-url value is quoted in the issues text
    e = entry("location-name: A\nsource-page-url: billing@a.org\nmrf-url: https://a.org/a.csv\ncontact-name: B\ncontact-email: b@a.org\n")[0]
    row = e.as_dict()
    assert "billing@a.org" not in json.dumps(row) and "[email removed]" in row["issues"]
    # fewer than three keys on one line: the contact stays inside the location name
    row = entry("location-name: A contact-email: jane@a.org\nmrf-url: https://a.org/a.csv\n")[0].as_dict()
    assert "jane@a.org" not in json.dumps(row)



def test_in_a_file_that_puts_the_contact_first_no_contact_is_given_to_the_entry_before_it():
    text = ("contact-name: C1\ncontact-email: c1@a.org\n\nlocation-name: A\nsource-page-url: https://a.org\nmrf-url: https://a.org/a.csv\n\n"
            "contact-name: C2\ncontact-email: c2@a.org\n\nlocation-name: B\nsource-page-url: https://a.org\nmrf-url: https://a.org/b.csv\n")
    entries = entry(text)
    assert [(e.location_name, bool(e.contact_name)) for e in entries] == [("", True), ("A", False), ("", True), ("B", False)]


def test_the_issue_text_of_a_split_contact_does_not_depend_on_the_hash_seed():
    import os, subprocess, sys
    code = ("from hpthub import hpttxt; "
            "e = hpttxt.parse('location-name: A\\nsource-page-url: https://a.org\\nmrf-url: https://a.org/a.csv\\n\\n"
            "contact-name:\\ncontact-email:\\n').entries; print(e[0].issues)")
    outs = {subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True,
                           env={**os.environ, "PYTHONHASHSEED": seed}).stdout for seed in ("0", "1", "2", "3", "4", "5")}
    assert outs == {"['missing contact-name', 'missing contact-email']\n"}


def test_an_at_sign_in_the_path_of_a_link_does_not_change_the_link():
    row = entry("location-name: A\nsource-page-url: https://a.org/p@home\nmrf-url: https://cdn.w.org/files/123456789_west-mercy@2024.csv\n")[0].as_dict()
    assert row["mrf_url"] == "https://cdn.w.org/files/123456789_west-mercy@2024.csv"
    assert row["source_page_url"] == "https://a.org/p@home"


def test_a_login_in_the_host_of_a_link_is_removed():
    row = entry("location-name: A\nsource-page-url: https://jane.doe@a.org/p\nmrf-url: https://user:pw@cdn.w.org/f.csv\n")[0].as_dict()
    assert row["source_page_url"] == "https://a.org/p" and row["mrf_url"] == "https://cdn.w.org/f.csv"


def test_a_contact_label_inside_a_location_name_is_cut_before_publishing():
    row = entry("location-name: West Mercy contact-name: Jane Doe\nmrf-url: https://a.org/a.csv\n")[0].as_dict()
    assert row["location_name"] == "West Mercy" and "Jane" not in str(row)
    row = entry("location-name: West Mercy Hospital, Contact Email : jane@a.org\nmrf-url: https://a.org/a.csv\n")[0].as_dict()
    assert row["location_name"] == "West Mercy Hospital," and "jane" not in str(row)
    row = entry("location-name: Contact Center Hospital\nmrf-url: https://a.org/a.csv\n")[0].as_dict()
    assert row["location_name"] == "Contact Center Hospital"  # the word alone is not a label


SAFELINKS = ("https://nam02.safelinks.protection.outlook.com/?url=https%3A%2F%2Fa.org%2Fwp-content%2F12-3456789_a_standardcharges.csv"
             "&data=05%7C02%7Cjane.doe%40example.org%7Ccb0f%7C0&sdata=abc%3D&reserved=0")


def test_an_email_security_link_is_replaced_by_the_link_it_wraps():
    e = entry(f"location-name: A\nsource-page-url: https://a.org\nmrf-url: {SAFELINKS}\n")[0]
    assert e.mrf_url == "https://a.org/wp-content/12-3456789_a_standardcharges.csv"
    assert "mrf-url was an email-security link; unwrapped" in e.issues
    assert "jane" not in json.dumps(e.as_dict())


@pytest.mark.parametrize("wrapped, target", [
    ("https://linkprotect.cudasvc.com/url?a=https%3a%2f%2fa.org%2ff.json&c=E,1,xyz&typo=1", "https://a.org/f.json"),
    ("https://urldefense.proofpoint.com/v2/url?u=https-3A__a.org_files_f.csv&d=DwMF&c=x&r=y", "https://a.org/files/f.csv"),
    ("https://urldefense.com/v3/__https://a.org/files/f.csv__;!!AbC!xyz$", "https://a.org/files/f.csv"),
    ("https://urldefense.com/v3/__https:/a.org/files/f.csv__;!!AbC!xyz$", "https://a.org/files/f.csv"),
    ("https://imsva91-ctp.trendmicro.com/wis/clicktime/v1/query?url=https%3a%2f%2fa.org%2ff.csv&umid=abc&auth=def", "https://a.org/f.csv"),
    ("https://linkprotect.cudasvc.com/url?amp;a=https%3a%2f%2fa.org%2ff.json", "https://a.org/f.json"),
    ("https://eur01.safelinks.protection.outlook.com/?url=" + "https%3A%2F%2Feur01.safelinks.protection.outlook.com%2F%3Furl%3Dhttps%253A%252F%252Fa.org%252Ff.csv", "https://a.org/f.csv"),
])
def test_known_wrappers_are_unwrapped(wrapped, target):
    assert hpttxt.unwrap_link(wrapped) == target


@pytest.mark.parametrize("url", [
    "https://a.org/f.csv",
    "https://protect-us.mimecast.com/s/AbCdEf?domain=a.org",  # the target cannot be read from a Mimecast link
    "https://urldefense.com/v3/__https://a.org/f*20x.csv__;JQ!!AbC$",  # "*" codes need the tail; left wrapped
    "https://nam02.safelinks.protection.outlook.com/?url=javascript%3Aalert(1)",  # only an http(s) target replaces it
    "https://nam02.safelinks.protection.outlook.com/?url=https%3A%2F%2Fa.org%2Fx%0Ay.csv",  # nor one with a control character
    "https://urldefense.com/v3/__https://a.org/f.csv__$x",  # no "__;" ending
])
def test_other_links_are_not_unwrapped(url):
    assert hpttxt.unwrap_link(url) == url


def test_a_query_part_with_an_encoded_email_is_dropped_and_the_rest_of_the_link_is_kept():
    assert hpttxt.drop_email_params("https://a.org/f.csv?v=2&to=jane%40a.org&x=1") == "https://a.org/f.csv?v=2&x=1"
    assert hpttxt.drop_email_params("https://a.org/f.csv#u=jane%2540a.org") == "https://a.org/f.csv"
    assert hpttxt.drop_email_params("https://cdn.w.org/files/west-mercy@2024.csv?v=1") == "https://cdn.w.org/files/west-mercy@2024.csv?v=1"
    wrapped_mimecast = "https://protect-us.mimecast.com/s/AbC?domain=a.org&r=jane%40a.org"
    row = entry(f"location-name: A\nsource-page-url: https://a.org\nmrf-url: {wrapped_mimecast}\n")[0].as_dict()
    assert row["mrf_url"] == "https://protect-us.mimecast.com/s/AbC?domain=a.org"


@pytest.mark.parametrize("content, flagged", [
    ("https://example.org/files/west-mercy@2024.csv?v=1", False),
    ("https://example.org/files/west%20mercy@2024.csv", False),
    ("west-mercy@2024.csv", True),
    ("https://example.org/f.csv?to=west-mercy@2024.csv", True),
    ("https://example.org/f.csv#west-mercy@2024.csv", True),
    ("https://example.org/f.csv?to=person%2540example.org", True),
    ("https://example.org/person%2540example.org/west-mercy@2024.csv", True),
    ("https://example.org/west-mercy@2024.csv.example.org", True),
    ("https://example.org/person@example.org", True),
    ("https://west-mercy@2024.csv/prices", True),
], ids=["filename", "encoded_space", "plain", "query", "fragment", "encoded_query", "encoded", "longer_domain", "path", "authority"])
def test_publication_scan_reports_only_paths(tmp_path, monkeypatch, content, flagged):
    files = [tmp_path / f"record{i}.txt" for i in range(6)]
    for p in files:
        p.write_text("")
    files[0].write_text(content)
    monkeypatch.setitem(globals(), "ROOT", tmp_path)
    monkeypatch.setitem(globals(), "tracked", lambda *args: files)
    if flagged:
        with pytest.raises(AssertionError) as exc:
            test_no_email_address_is_in_any_published_data_file()
        assert "record0.txt" in str(exc.value)
        assert "@" not in str(exc.value)
    else:
        test_no_email_address_is_in_any_published_data_file()


def test_markdown_boundaries_end_a_year_filename():
    url = "https://example.org/files/west-mercy@2024.csv"
    assert not contains_mailbox(f"[{url}]({url})")
    assert not contains_mailbox(f"|{url}|next|")
    assert contains_mailbox(f"|{url}|user@example.org|")


def test_plain_publication_text_needs_no_url_decoding(monkeypatch):
    monkeypatch.setitem(globals(), "unquote", lambda _: pytest.fail("unexpected decoding"))
    assert not contains_mailbox("example.org/file.csv")
