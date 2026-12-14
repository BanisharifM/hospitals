"""Step 2 checks the price-file links one website at a time and stops asking a website that cannot be reached."""

import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pandas as pd
import pytest

from urllib.parse import urlsplit

from hpthub import cli, discover


def failure(url, kind="SSLError", host=None):
    """The mrf_error of a link that failed on `host` (default: the link's own host), as requests words it."""
    host = host or urlsplit(url).hostname
    return f"{kind}: HTTPSConnectionPool(host='{host}', port=443): Max retries exceeded with url: /x"


def rec(url, error="", status=200):
    return {"mrf_url": url, "mrf_http_status": None if error else status, "mrf_error": error, "mrf_check_method": "HEAD"}


def test_links_are_grouped_by_website_longest_queue_first():
    urls = ["https://b.org/1", "https://a.org/1", "https://b.org/2", "https://B.org/3", "https://c.org/1"]
    groups = discover.by_host(urls)
    assert groups == [["https://b.org/1", "https://b.org/2", "https://B.org/3"], ["https://a.org/1"], ["https://c.org/1"]]
    assert sorted(u for g in groups for u in g) == sorted(urls)


def test_all_origins_of_one_host_name_are_one_group():
    urls = ["http://a.org/1", "https://a.org/1", "https://a.org:8443/1", "https://A.org/2", "http://b.org/1"]
    groups = discover.by_host(urls)
    assert groups == [["http://a.org/1", "https://a.org/1", "https://a.org:8443/1", "https://A.org/2"], ["http://b.org/1"]]


def test_origins_tell_default_and_explicit_ports_apart_from_other_ports_and_invalid_ones():
    o = discover.origin
    assert o("https://a.org/1") == o("https://A.org:443/2") != o("https://a.org:8443/1") != o("http://a.org/1") == o("http://a.org:80/")
    assert len({o("https://a.org/1"), o("https://a.org:0/1"), o("https://a.org:abc/1")}) == 3


def test_the_unicode_and_punycode_spelling_of_a_host_are_one_origin():
    assert discover.origin("https://b\u00fccher-nx.example/1") == discover.origin("https://xn--bcher-nx-65a.example/2")


def test_a_link_with_an_invalid_port_is_still_checked():
    urls = ["https://a.org:abc/1", "https://a.org/1"]
    assert sorted(u for g in discover.by_host(urls) for u in g) == sorted(urls)


def run(monkeypatch, outcomes, urls, workers=4):
    """head_all with a fake head_mrf: outcomes maps a URL to its error text ('' = fine)."""
    calls = []

    def fake(sess, url, read_sess=None):
        calls.append(url)
        return rec(url, outcomes.get(url, ""))

    monkeypatch.setattr(discover, "head_mrf", fake)
    return discover.head_all(urls, workers=workers), calls


def test_a_website_that_fails_to_connect_is_asked_three_times_not_for_every_link(monkeypatch):
    bad = [f"https://bad.org/{i}" for i in range(10)]
    good = [f"https://good.org/{i}" for i in range(4)]
    df, calls = run(monkeypatch, {u: failure(u) for u in bad}, good + bad)
    assert [c for c in calls if "bad.org" in c] == bad[:discover.MAX_HOST_FAILURES]
    assert len([c for c in calls if "good.org" in c]) == 4
    skipped = df[df["mrf_url"].isin(bad[discover.MAX_HOST_FAILURES:])]
    assert len(skipped) == 7 and skipped["mrf_error"].str.startswith("not tried").all()
    assert skipped["mrf_error"].str.contains("SSLError").all()
    assert df["mrf_url"].tolist() == good + bad  # one row per link, in the order given (the longer queue ran first)


def test_failures_that_are_not_in_a_row_do_not_stop_the_website(monkeypatch):
    urls = [f"https://flaky.org/{i}" for i in range(9)]
    outcomes = {u: failure(u, "ConnectionError") for i, u in enumerate(urls) if i % 3 != 2}  # F F ok F F ok F F ok
    _, calls = run(monkeypatch, outcomes, urls)
    assert calls == urls


@pytest.mark.parametrize("error", [
    "",
    "InvalidURL: HTTPSConnectionPool(host='slowish.org', port=443): Invalid URL",
    "ChunkedEncodingError: HTTPSConnectionPool(host='slowish.org', port=443): Connection broken",
    "TooManyRedirects: HTTPSConnectionPool(host='slowish.org', port=443): Exceeded 10 redirects.",
])
def test_only_failures_to_connect_or_answer_count_toward_stopping(monkeypatch, error):
    urls = [f"https://slowish.org/{i}" for i in range(8)]
    _, calls = run(monkeypatch, {u: error for u in urls}, urls)
    assert calls == urls


def test_a_website_that_keeps_timing_out_is_asked_three_times(monkeypatch):
    urls = [f"https://hung.org/{i}" for i in range(9)]
    _, calls = run(monkeypatch, {u: failure(u, "ReadTimeout") for u in urls}, urls)
    assert calls == urls[:discover.MAX_HOST_FAILURES]


def test_a_website_that_keeps_rate_limiting_is_asked_three_times(monkeypatch):
    urls = [f"https://busy.org/{i}" for i in range(9)]
    _, calls = run(monkeypatch, {u: failure(u, "RetryError") for u in urls}, urls)
    assert calls == urls[:discover.MAX_HOST_FAILURES]


@pytest.mark.parametrize("error", ["ReadTimeout: timed out", "SSLError: certificate verify failed", "ConnectionError: Connection aborted."])
def test_an_error_that_does_not_name_a_host_does_not_count(monkeypatch, error):
    urls = [f"https://loop.org/{i}" for i in range(9)]
    _, calls = run(monkeypatch, {u: error for u in urls}, urls)
    assert calls == urls


def test_an_error_that_names_the_host_counts(monkeypatch):
    urls = [f"https://loop.org/{i}" for i in range(9)]
    _, calls = run(monkeypatch, {u: failure(u, "ReadTimeout") for u in urls}, urls)
    assert calls == urls[:discover.MAX_HOST_FAILURES]


def test_a_connection_error_followed_by_a_good_answer_starts_the_count_again(monkeypatch):
    urls = [f"https://w.org/{i}" for i in range(7)]
    outcomes = {urls[i]: failure(urls[i]) for i in (0, 1, 3, 4)}
    _, calls = run(monkeypatch, outcomes, urls)
    assert calls == urls  # two failures, a success, two failures, then successes: never three in a row


def test_failing_http_links_do_not_stop_the_working_https_links_of_the_same_host(monkeypatch):
    http_links = [f"http://rca.org/old/{i}" for i in range(3)]
    https_links = [f"https://rca.org/new/{i}" for i in range(5)]
    outcomes = {u: failure(u, "ConnectTimeout").replace("HTTPSConnectionPool", "HTTPConnectionPool").replace("port=443", "port=80") for u in http_links}
    df, calls = run(monkeypatch, outcomes, http_links + https_links)
    assert sorted(calls) == sorted(http_links + https_links)
    assert not df["mrf_error"].str.startswith("not tried").any()


def test_links_that_fail_on_another_host_after_a_redirect_do_not_stop_the_wrapper_host(monkeypatch):
    wrapper = [f"https://wrapper.org/url?a={i}" for i in range(6)]
    outcomes = {u: failure(u, host="target.org") for u in wrapper[:4]}  # the first four redirect to target.org and fail there
    df, calls = run(monkeypatch, outcomes, wrapper)
    assert calls == wrapper
    assert not df["mrf_error"].str.startswith("not tried").any()


def test_a_unicode_host_name_that_cannot_be_reached_is_asked_three_times(monkeypatch):
    urls = [f"https://b\u00fccher-nx.example/{i}" for i in range(8)]  # requests names the host in its punycode form
    err = failure(urls[0], host="xn--bcher-nx-65a.example")
    _, calls = run(monkeypatch, {u: err for u in urls}, urls)
    assert calls == urls[:discover.MAX_HOST_FAILURES]


def test_a_host_name_that_cannot_be_encoded_never_raises(monkeypatch):
    urls = [f"https://a..b.org/{i}" for i in range(5)]
    _, calls = run(monkeypatch, {}, urls)
    assert calls == urls


@pytest.mark.parametrize("scheme, other", [("http", "port=443"), ("https", "port=8443")])
def test_a_failure_on_another_scheme_or_port_of_the_same_host_counts(monkeypatch, scheme, other):
    urls = [f"{scheme}://apps.example.org/f{i}.json" for i in range(10)]  # the link redirects to a pool that fails
    err = failure("https://apps.example.org/x", "SSLError").replace("port=443", other)
    _, calls = run(monkeypatch, {u: err for u in urls}, urls)
    assert calls == urls[:discover.MAX_HOST_FAILURES]


def test_a_success_on_one_origin_does_not_reset_the_failures_of_another_origin_of_the_same_host(monkeypatch):
    bad = [f"http://a.org/{i}" for i in range(4)]
    good = [f"https://a.org/{i}" for i in range(4)]
    urls = [u for pair in zip(bad, good) for u in pair]  # http fails, https works, alternating
    _, calls = run(monkeypatch, {u: failure(u) for u in bad}, urls)
    assert [c for c in calls if c.startswith("http://")] == bad[:discover.MAX_HOST_FAILURES]
    assert [c for c in calls if c.startswith("https://")] == good


@pytest.mark.parametrize("pool, port", [("HTTPConnectionPool", 80), ("HTTPSConnectionPool", 443)])
def test_a_failure_in_a_plain_http_or_a_tls_pool_message_counts(monkeypatch, pool, port):
    urls = [f"http://a.org/{i}" for i in range(7)]
    err = f"ConnectionError: {pool}(host='a.org', port={port}): Max retries exceeded with url: /x"
    _, calls = run(monkeypatch, {u: err for u in urls}, urls)
    assert calls == urls[:discover.MAX_HOST_FAILURES]


@pytest.mark.parametrize("pool_host, counts", [
    ("a.org", True), ("A.ORG", True), ("a.org.", True),
    ("www.a.org", False), ("aa.org", False), ("a.org.evil", False), ("org", False), ("a.or", False),
])
def test_only_the_exact_host_of_a_link_counts(monkeypatch, pool_host, counts):
    urls = [f"https://a.org/{i}" for i in range(7)]
    _, calls = run(monkeypatch, {u: failure(u, host=pool_host) for u in urls}, urls)
    assert calls == (urls[:discover.MAX_HOST_FAILURES] if counts else urls)


def test_a_failure_on_the_parent_host_does_not_count_for_a_subdomain_link(monkeypatch):
    urls = [f"https://www.a.org/{i}" for i in range(7)]
    _, calls = run(monkeypatch, {u: failure(u, host="a.org") for u in urls}, urls)
    assert calls == urls


def test_the_host_in_an_error_is_compared_without_a_trailing_dot_or_capitals(monkeypatch):
    urls = [f"https://localhost/{i}" for i in range(6)]
    err = failure(urls[0], host="LocalHost.")
    _, calls = run(monkeypatch, {u: err for u in urls}, urls)
    assert calls == urls[:discover.MAX_HOST_FAILURES]


def test_a_host_name_with_a_trailing_dot_is_the_same_host():
    assert discover.origin("https://a.org./1") == discover.origin("https://a.org/2")
    assert discover.by_host(["https://a.org./1", "https://a.org/2"]) == [["https://a.org./1", "https://a.org/2"]]


def test_a_host_name_written_in_a_links_query_string_is_not_the_failing_host(monkeypatch):
    urls = [f"https://wrapper.org/x?host='wrapper.org'&n={i}" for i in range(6)]
    outcomes = {u: f"SSLError: HTTPSConnectionPool(host='cdn.org', port=443): Max retries exceeded with url: /x?host='wrapper.org'" for u in urls[:4]}
    _, calls = run(monkeypatch, outcomes, urls)
    assert calls == urls


def test_links_with_port_zero_or_an_unreadable_port_are_checked_after_the_default_port_failed(monkeypatch):
    bad = [f"https://a.org/{i}" for i in range(3)]
    odd = ["https://a.org:0/4", "https://a.org:abc/5"]
    _, calls = run(monkeypatch, {u: failure(u) for u in bad}, bad + odd)
    assert calls == bad + odd


def test_an_empty_list_of_links_gives_no_records():
    assert discover.check_host(None, None, []) == []


def test_the_origins_of_one_website_are_checked_one_after_another_and_other_websites_alongside(monkeypatch):
    lock, active, peak = threading.Lock(), {}, {}

    def fake(sess, url, read_sess=None):
        host = urlsplit(url).hostname
        with lock:
            active[host] = active.get(host, 0) + 1
            peak[host] = max(peak.get(host, 0), active[host])
            peak["all"] = max(peak.get("all", 0), sum(active.values()))
        time.sleep(0.05)
        with lock:
            active[host] -= 1
        return rec(url)

    monkeypatch.setattr(discover, "head_mrf", fake)
    urls = [f"{s}://{h}{p}/{i}" for h in ("a.org", "b.org", "c.org") for s, p in (("http", ""), ("https", ""), ("https", ":8443")) for i in range(2)]
    df = discover.head_all(urls, workers=8)
    assert len(df) == 18
    assert {peak["a.org"], peak["b.org"], peak["c.org"]} == {1}
    assert peak["all"] >= 2


class Counting(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    active = 0
    peak = 0
    lock = threading.Lock()

    def log_message(self, *a):
        pass

    def do_HEAD(self):
        cls = type(self)
        with cls.lock:
            cls.active += 1
            cls.peak = max(cls.peak, cls.active)
        time.sleep(0.05)
        with cls.lock:
            cls.active -= 1
        self.send_response(200)
        self.send_header("Content-Type", "text/csv")
        self.send_header("Content-Length", "5000")
        self.end_headers()

    def do_GET(self):
        self.do_HEAD()
        self.wfile.write(b"x" * 5000)


def test_one_server_never_gets_two_requests_at_the_same_time():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Counting)
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    Counting.active = Counting.peak = 0
    urls = [f"http://127.0.0.1:{srv.server_port}/file{i}.csv" for i in range(12)]
    try:
        df = discover.head_all(urls, workers=8)
    finally:
        srv.shutdown()
    assert Counting.peak == 1
    assert (df["mrf_http_status"] == 200).all() and len(df) == 12


def test_different_websites_are_checked_at_the_same_time(monkeypatch):
    started, release = [], threading.Event()

    def fake(sess, url, read_sess=None):
        started.append(url)
        release.wait(3)
        return rec(url)

    monkeypatch.setattr(discover, "head_mrf", fake)
    urls = [f"https://site{i}.org/a" for i in range(6)]
    t = threading.Thread(target=lambda: discover.head_all(urls, workers=6), daemon=True)
    t.start()
    time.sleep(0.5)
    seen = len(started)
    release.set()
    t.join(5)
    assert seen == 6  # all six websites were being checked before any finished


def test_the_workers_option_reaches_step_2(monkeypatch):
    seen = {}
    monkeypatch.setattr(discover, "head_all", lambda urls, workers=None: seen.setdefault("workers", workers) and pd.DataFrame({"mrf_url": urls}))
    m = pd.DataFrame([{"ccn": "1", "mrf_url": "https://h.org/a.csv"}])
    discover.add_head(m, workers=7)
    assert seen["workers"] == 7


def test_the_command_line_passes_workers_to_the_prices_stage(monkeypatch):
    seen = {}
    monkeypatch.setattr(discover, "run_head", lambda path=None, workers=None: seen.setdefault("workers", workers))
    cli.cmd_discover(type("A", (), {"stage": "prices", "workers": 32})())
    assert seen["workers"] == 32
