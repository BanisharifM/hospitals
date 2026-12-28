"""Links read from cms-hpt.txt end up as href attributes on the website, so only http(s) links may pass."""

import unicodedata

import pytest
from hypothesis import given, settings, strategies as st

from hpthub import hpttxt
from hpthub.hpttxt import _web_url


def clean(value):
    issues = []
    return _web_url(value, "mrf-url", issues), issues


@pytest.mark.parametrize("value", [
    "https://a.org/x", "HTTP://A.ORG/X", "https://a.org/x y.csv", "https://user:pass@a.org/p", "http://a.org:8080/x?y=1#z",
])
def test_http_links_are_kept_unchanged(value):
    assert clean(value) == (value, [])


@pytest.mark.parametrize("value", [
    "www.a.org/x", "a.org", "a.org?x=1", "a.org#frag", "a.org:8443/x", "xn--bcher-kva.de/x", "fhmc-mi.com/standardcharges",
    "apps.para-hcfs.com/PTT/FinalLinks/Reports.aspx?dbName=dbRush", "site.xn--p1ai/x", "a" * 63 + ".org/x", "a.org:65535/x",
])
def test_a_host_with_no_scheme_gets_https(value):
    out, issues = clean(value)
    assert out == "https://" + value
    assert issues == ["mrf-url had no scheme; https:// assumed"]


@pytest.mark.parametrize("value, expected", [
    ("https:www.ngcah.com/price-transparency", "https://www.ngcah.com/price-transparency"),
    ("HTTP:WWW.X.ORG", "http://WWW.X.ORG"),
    ("https:/www.x.org/p", "https://www.x.org/p"),
])
def test_a_mistyped_scheme_is_repaired(value, expected):
    assert clean(value) == (expected, ["mrf-url had a malformed scheme; repaired"])


@pytest.mark.parametrize("value", [
    "javascript:alert(1)", "JaVaScRiPt:alert(1)", "data:text/html,hi", "vbscript:x", "mailto:t@e.org", "ftp://a.org/x",
    "file:///tmp/x", "//a.org/x", "/prices.csv", "./prices.csv", "../x", " https://a.org/x", "https://", "http:///",
    "https:javascript:alert(1)",
    "a.org/x y", "a.org/\txyz", "a.org/\nxyz", "https://a.org/\x00", "-a.org/x", "a-.org/x", "a..org/x", "sub_domain.org/x",
    "a.org:99999/x", "a.org:80abc/x", "localhost:8080/x", "127.0.0.1/x", "[2001:db8::1]/x", "bücher.de/x",
    "readme.md", "prices.csv", "x.y", "a", "x.csv?download=1", "x.json#a", "standardcharges.zip",
    "hospital-standardcharges.csv", "N/A", "TBD", "see website", "-", "#", "www.a.org:/x", "https:a", "http:8080/x",
    "www.ex\u017fample.org/x", "\uff57\uff57\uff57.a.org/x",
    "https://?", "https://@", "https://:443", "https:///www.a.org", "x.ashx", "x.docx", "a.org:0/x",
    "a.org/\u202eevil", "a.org/\u200bx", "a" * 64 + ".org/x",
])
def test_anything_else_is_dropped(value):
    out, issues = clean(value)
    assert out == ""
    assert len(issues) == 1 and issues[0].startswith("mrf-url ") and "dropped" in issues[0]


def test_a_dropped_value_is_kept_in_the_issue_text():
    assert clean("javascript:alert(1)")[1] == ["mrf-url is not an http(s) link; dropped 'javascript:alert(1)'"]
    assert len(clean("x" * 500)[1][0]) < 140  # long values are cut at 80 characters


def test_an_empty_value_is_not_an_issue():
    assert clean("") == ("", [])


def test_parse_applies_the_rules_to_both_links():
    txt = ("location-name: A\nsource-page-url: www.rush.edu/cost-care\nmrf-url: javascript:alert(1)\n"
           "contact-name: B\ncontact-email: b@a.org\n")
    e = hpttxt.parse(txt).entries[0]
    assert e.source_page_url == "https://www.rush.edu/cost-care"
    assert e.mrf_url == ""
    assert e.issues == ["source-page-url had no scheme; https:// assumed",
                        "mrf-url is not an http(s) link; dropped 'javascript:alert(1)'"]


# random text rarely looks like a link, so start it like one
link_like = st.builds(lambda start, rest: start + rest, st.sampled_from(["", "http://", "https://", "https:", "http:/", "a.org/", "www."]), st.text())


@settings(max_examples=1500, deadline=None)
@given(link_like)
def test_output_is_always_empty_or_a_safe_http_link(value):
    out, _ = clean(value)
    assert out == "" or (out.lower().startswith(("http://", "https://")) and not any(unicodedata.category(c) in ("Cc", "Cf") for c in out))


@settings(max_examples=1500, deadline=None)
@given(link_like)
def test_cleaning_twice_changes_nothing(value):
    once, _ = clean(value)
    assert clean(once) == (once, [])


@settings(max_examples=300, deadline=None)
@given(
    host=st.from_regex(r"([a-z0-9]{1,12}\.){1,3}(org|com|net|edu)", fullmatch=True),
    port=st.one_of(st.none(), st.integers(1, 65535)),
    path=st.from_regex(r"[/?#][A-Za-z0-9_./?=&%-]{0,40}", fullmatch=True),
)
def test_every_valid_host_with_a_path_gets_https(host, port, path):
    value = host + (f":{port}" if port else "") + path
    assert clean(value) == ("https://" + value, ["mrf-url had no scheme; https:// assumed"])


def test_trendmicro_requires_a_dns_label_boundary():
    from hpthub.hpttxt import unwrap_link
    for host in ("trendmicro.com", "mail.trendmicro.com", "nottrendmicro.com"):
        target = "https://a.org/fees.csv"
        link = f"https://{host}/wis/clicktime/v1/query?url={target}"
        assert unwrap_link(link) == (link if host == "nottrendmicro.com" else target)
