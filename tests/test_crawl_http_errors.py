from contextlib import nullcontext
from unittest.mock import Mock

import pandas as pd

from hpthub import discover, http


def test_fetch_ignores_non_ascii_content_length():
    url = "https://example.invalid/cms-hpt.txt"
    response = Mock(url=url, status_code=200, headers={"Content-Length": b"\xb2".decode("latin1")})
    response.iter_content.return_value = [b"location-name: A\n"]
    sess = Mock()
    sess.get.return_value = nullcontext(response)

    result = http.fetch_head(sess, url)

    assert result.error == "" and result.status == 200
    assert result.content_length is None and result.body == b"location-name: A\n"


def test_mrf_keeps_status_without_non_ascii_content_length():
    url = "https://example.invalid/prices.zip"
    sess = Mock()
    sess.head.return_value = Mock(url=url, status_code=200, headers={"Content-Length": "\xb2"})

    result = discover.head_mrf(sess, url)

    assert result["mrf_error"] == "" and result["mrf_http_status"] == 200
    assert result["mrf_bytes"] is None


def test_fetch_returns_error_for_overlong_label():
    with http.session(retries=0) as sess:
        sess.trust_env = False
        result = http.fetch_head(sess, "https://" + "a" * 64 + ".invalid/cms-hpt.txt")

    assert result.status is None and result.error


def test_impossible_hostnames_skip_archive_lookup(monkeypatch):
    hosts = ["a" * 64 + ".invalid", "foo..invalid"]
    archive = Mock(return_value=None)
    monkeypatch.setattr(discover, "archived_copy", archive)
    with http.session(retries=0) as sess:
        sess.trust_env = False
        rows = pd.DataFrame([discover.fetch_domain(sess, host)["domain"] for host in hosts])

    discover.archive_pass(pd.DataFrame({"domains": hosts}), rows, pd.DataFrame())

    archive.assert_not_called()
    assert rows.access_issue.tolist() == ["website address does not resolve"] * len(hosts)


def test_failed_worker_preserves_other_sites(monkeypatch):
    def fetch(sess, domain):
        if domain == "bad.invalid":
            raise RuntimeError("private message")
        return {"domain": {"domain": domain, "found": True}, "entries": [{"domain": domain}]}

    monkeypatch.setattr(discover, "fetch_domain", fetch)
    domains, entries = discover.crawl(["bad.invalid", "good.invalid"])

    rows = domains.set_index("domain")
    assert bool(rows.loc["good.invalid", "found"]) and entries.domain.tolist() == ["good.invalid"]
    bad = rows.loc["bad.invalid"]
    assert not bad.found and bad.n_entries == 0 and bad.error == "RuntimeError"
    assert bad.access_issue and "private message" not in bad.to_string()
