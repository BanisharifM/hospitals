"""A crawl worker must not be held for long by a slow, stalled, redirecting or rate-limiting server.

Each test starts a real HTTP server on 127.0.0.1 that misbehaves in one way."""

import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
import requests

from hpthub import discover, http

BODY = b"hospital_name,last_updated_on,version\nA Hospital,2026-07-01,3.0.0\n" + b"x" * 200_000


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    behaviour = "range_ok"
    hits = 0

    def log_message(self, *args):
        pass

    def do_HEAD(self):
        self.do_GET()

    def _headers(self, status, length=None, extra=()):
        self.send_response(status)
        for k, v in extra:
            self.send_header(k, v)
        if length is not None:
            self.send_header("Content-Length", str(length))
        self.end_headers()

    def do_GET(self):
        type(self).hits += 1
        how = type(self).behaviour
        try:
            if how == "trickle":  # 50 bytes every 0.2 s, no end in sight
                self._headers(206, 10_000_000)
                for _ in range(300):
                    self.wfile.write(b"x" * 50)
                    self.wfile.flush()
                    time.sleep(0.2)
            elif how == "stall":  # the headers, then silence
                self._headers(206, 10_000_000)
                self.wfile.flush()
                time.sleep(5)
            elif how == "slow_headers":  # 1.5 s before the answer, then a trickle
                time.sleep(1.5)
                self._headers(206, 10_000_000)
                for _ in range(100):
                    self.wfile.write(b"x" * 50)
                    self.wfile.flush()
                    time.sleep(0.1)
            elif how == "retry_after_long":
                self._headers(503, 0, [("Retry-After", "3600")])
            elif how == "retry_after_junk":
                if type(self).hits == 1:
                    self._headers(503, 0, [("Retry-After", getattr(type(self), "retry_after_value", "1.5"))])
                else:
                    self._headers(200, 2)
                    self.wfile.write(b"ok")
            elif how == "retry_after_short":
                if type(self).hits == 1:
                    self._headers(503, 0, [("Retry-After", "1")])
                else:
                    self._headers(200, 2)
                    self.wfile.write(b"ok")
            elif how == "ignores_range":  # answers 200 and starts sending the whole file
                self._headers(200, len(BODY) * 20)
                for _ in range(20):
                    self.wfile.write(BODY)
            elif how == "ignores_range_then_stalls":  # 40 KB of the whole file, then silence
                self._headers(200, len(BODY))
                self.wfile.write(BODY[:40_000])
                self.wfile.flush()
                time.sleep(5)
            elif how == "redirect_loop":
                self._headers(302, 0, [("Location", f"http://127.0.0.1:{self.server.server_port}/again")])
            else:  # range_ok
                n = int(self.headers["Range"].split("-")[1]) + 1
                self._headers(206, min(n, len(BODY)))
                self.wfile.write(BODY[:n])
        except (BrokenPipeError, ConnectionResetError):
            pass


@pytest.fixture
def server():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    Handler.hits = 0

    def start(behaviour):
        Handler.behaviour = behaviour
        Handler.hits = 0
        return f"http://127.0.0.1:{srv.server_port}/file.csv"

    yield start
    srv.shutdown()


def within(seconds, fn):
    """Run fn in a thread; (finished in time, result or exception)."""
    box = []
    t = threading.Thread(target=lambda: box.append(_call(fn)), daemon=True)
    t.start()
    t.join(seconds)
    return (not t.is_alive()), (box[0] if box else None)


def _call(fn):
    try:
        return fn()
    except Exception as e:  # noqa: BLE001
        return e


def reader():
    return http.session(retries=0, max_redirects=discover.HEADER_MAX_REDIRECTS)


def test_a_server_that_trickles_bytes_is_cut_off_at_the_time_limit(server):
    url = server("trickle")
    started = time.monotonic()
    done, got = within(8, lambda: discover.read_header(reader(), url, max_seconds=1.0))
    assert done, "read_header is still waiting for the server"
    assert time.monotonic() - started < 6
    assert 0 < len(got) < discover.HEADER_BYTES  # the bytes that arrived are kept


def test_a_server_that_stalls_after_the_headers_ends_at_the_read_timeout(server, monkeypatch):
    monkeypatch.setattr(discover, "HEADER_READ_TIMEOUT", 0.5)
    url = server("stall")
    started = time.monotonic()
    done, got = within(8, lambda: discover.read_header(reader(), url))
    assert done and got == b""
    assert time.monotonic() - started < 4


def test_a_rate_limited_read_is_not_asked_again(server):
    url = server("retry_after_long")
    started = time.monotonic()
    done, got = within(8, lambda: discover.read_header(reader(), url))
    assert done and isinstance(got, requests.exceptions.RetryError)  # head_mrf keeps the HEAD result when this fails
    assert time.monotonic() - started < 5
    assert Handler.hits == 1


def test_a_server_that_ignores_range_is_read_for_16_kb_only(server):
    url = server("ignores_range")
    done, got = within(8, lambda: discover.read_header(reader(), url))
    assert done and got == BODY[:discover.HEADER_BYTES]


def test_a_server_that_ignores_range_is_not_waited_on_for_the_rest_of_the_file(server):
    url = server("ignores_range_then_stalls")
    started = time.monotonic()
    done, got = within(8, lambda: discover.read_header(reader(), url))
    assert done and got == BODY[:discover.HEADER_BYTES]
    assert time.monotonic() - started < 3  # the 16 KB are in; the stalled rest is not waited for


def test_a_server_that_honours_range_gives_the_start_of_the_file(server):
    url = server("range_ok")
    done, got = within(8, lambda: discover.read_header(reader(), url))
    assert done and got == BODY[:discover.HEADER_BYTES]
    assert discover.last_updated_on(got) == "2026-07-01"


def test_a_redirect_loop_stops_after_a_few_hops(server):
    url = server("redirect_loop")
    done, got = within(8, lambda: discover.read_header(reader(), url))
    assert done and isinstance(got, requests.TooManyRedirects)
    assert Handler.hits <= discover.HEADER_MAX_REDIRECTS + 2


def test_the_shared_session_gives_up_on_a_long_retry_after(server):
    url = server("retry_after_long")
    started = time.monotonic()
    done, got = within(8, lambda: http.session().get(url, timeout=5))
    assert done and isinstance(got, requests.exceptions.RetryError)
    assert time.monotonic() - started < 5
    assert Handler.hits == 1  # no second request


def test_the_shared_session_still_honours_a_short_retry_after(server):
    url = server("retry_after_short")
    started = time.monotonic()
    done, got = within(15, lambda: http.session().get(url, timeout=5))
    assert done and got.status_code == 200
    assert 1 <= time.monotonic() - started < 8
    assert Handler.hits == 2


def test_a_retry_wait_that_cannot_fit_does_not_send_another_request(server):
    with http.session(retries=1) as sess:
        f = http.fetch_head(sess, server("retry_after_short"), max_seconds=0.5)
    assert f.status is None and discover.access_issue(f.status, f.error) == "timed out", f.error
    assert Handler.hits == 1


def test_head_all_reads_headers_through_a_session_without_retries(monkeypatch):
    seen = {}

    def fake_head_mrf(sess, url, read_sess=None):
        seen["read_retries"] = read_sess.get_adapter("https://h.org/").max_retries.total
        seen["read_redirects"] = read_sess.max_redirects
        seen["head_retries"] = sess.get_adapter("https://h.org/").max_retries.total
        return {"mrf_url": url}

    monkeypatch.setattr(discover, "head_mrf", fake_head_mrf)
    discover.head_all(["https://h.org/a.csv"], workers=1)
    assert seen == {"read_retries": 0, "read_redirects": discover.HEADER_MAX_REDIRECTS, "head_retries": 3}


@pytest.mark.parametrize("n", [1, 5000, http.READ_CHUNK, http.READ_CHUNK + 1])
def test_exactly_n_bytes_are_returned_even_when_n_is_not_a_multiple_of_the_chunk(server, n):
    url = server("ignores_range")
    done, got = within(8, lambda: discover.read_header(reader(), url, n=n))
    assert done and got == BODY[:n]


@pytest.mark.parametrize("value", ["1.5", "soon", "-1", "1, 7200", "Fri, 31 Dec 99999 23:59:59 GMT"])
def test_an_unreadable_retry_after_is_treated_as_absent_not_as_a_failure(server, value, monkeypatch):
    url = server("retry_after_junk")
    monkeypatch.setattr(Handler, "retry_after_value", value, raising=False)
    done, got = within(15, lambda: http.session().get(url, timeout=5))
    assert done and got.status_code == 200 and Handler.hits == 2


def test_read_header_counts_the_wait_for_the_headers_against_its_limit(server):
    url = server("slow_headers")
    started = time.monotonic()
    head = discover.read_header(http.session(retries=0), url, max_seconds=2.0)
    assert time.monotonic() - started < 3.0  # 1.5 s went on the headers, so the body gets 0.5 s, not 2 s
    assert 0 < len(head) <= 500  # about 5 trickles of 50 bytes fit in the 0.5 s left; with the whole 2 s it would be about 1000
