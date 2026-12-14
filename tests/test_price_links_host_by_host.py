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


def test_links_are_grouped_by_origin_not_by_host_name():
    urls = ["http://a.org/1", "https://a.org/1", "https://a.org:8443/1", "https://a.org/2", "https://a.org:443/3", "http://a.org:80/2"]
    groups = discover.by_host(urls)
    assert sorted(groups) == sorted([["https://a.org/1", "https://a.org/2", "https://a.org:443/3"], ["http://a.org/1", "http://a.org:80/2"], ["https://a.org:8443/1"]])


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


@pytest.mark.parametrize("error", [""])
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


def test_an_error_that_does_not_name_a_host_does_not_count(monkeypatch):
    urls = [f"https://loop.org/{i}" for i in range(9)]  # "Exceeded 10 redirects" does not say which website kept redirecting
    _, calls = run(monkeypatch, {u: "TooManyRedirects: Exceeded 10 redirects." for u in urls}, urls)
    assert calls == urls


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
