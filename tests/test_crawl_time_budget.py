"""The live crawl (step 1): what is retried, how long one website can take, and the one slow pass at the end."""

import datetime as dt
import socket
import ssl
import threading
import time
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from socketserver import BaseRequestHandler, ThreadingTCPServer

import pytest
import requests

from hpthub import discover, http


@pytest.fixture
def attempts(monkeypatch):
    """Counts the failed attempts the retry policy sees (every call of increment is one failure)."""
    seen = []
    real = http.PoliteRetry.increment

    def counting(self, *args, **kwargs):
        seen.append(1)
        return real(self, *args, **kwargs)

    monkeypatch.setattr(http.PoliteRetry, "increment", counting)
    return seen


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def self_signed_context(tmp_path):
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import NameOID

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "127.0.0.1")])
    now = dt.datetime.now(dt.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(now - dt.timedelta(days=1))
            .not_valid_after(now + dt.timedelta(days=1)).sign(key, hashes.SHA256()))
    (tmp_path / "c.pem").write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    (tmp_path / "k.pem").write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.TraditionalOpenSSL,
                                                       serialization.NoEncryption()))
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(tmp_path / "c.pem", tmp_path / "k.pem")
    return ctx


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    mode = "ok"
    hits = 0

    def log_message(self, *a):
        pass

    def do_GET(self):
        type(self).hits += 1
        try:
            if type(self).mode == "unavailable":
                self.send_response(503)
                self.send_header("Retry-After", "0")
                self.send_header("Content-Length", "0")
                self.end_headers()
            elif type(self).mode == "header_trickle":
                self.wfile.write(b"HTTP/1.1 200 OK\r\n")
                for _ in range(16):
                    self.wfile.write(b"Example: a\r\n")
                    time.sleep(0.1)
                self.wfile.write(b"Connection: close\r\n\r\nok")
                self.close_connection = True
            elif type(self).mode in ("redirect_body", "retry_body", "complete_body", "limited_body") and type(self).hits == 1:
                status = {"redirect_body": 302, "retry_body": 503, "complete_body": 200, "limited_body": 429}[type(self).mode]
                self.send_response(status)
                if status == 302:
                    self.send_header("Location", "/next")
                elif status == 429:
                    self.send_header("Retry-After", "3600")
                self.send_header("Connection", "close")
                self.end_headers()
                for _ in range(16):
                    self.wfile.write(b"x")
                    time.sleep(0.1)
                self.close_connection = True
            elif type(self).mode == "trickle":
                self.send_response(200)
                self.send_header("Content-Length", "100000")
                self.end_headers()
                for _ in range(300):
                    self.wfile.write(b"x" * 50)
                    self.wfile.flush()
                    time.sleep(0.2)
            elif type(self).mode == "slow_headers":
                time.sleep(1.5)
                self.send_response(200)
                self.send_header("Content-Length", "100000")
                self.end_headers()
                for _ in range(100):
                    self.wfile.write(b"x" * 50)
                    self.wfile.flush()
                    time.sleep(0.1)
            elif type(self).mode in ("bad_ipv6_location", "latin1_location"):
                self.send_response(302)
                self.send_header("Location", "http://[::1" if type(self).mode == "bad_ipv6_location" else "/caf\u00e9/cms-hpt.txt")
                self.send_header("Content-Length", "0")
                self.end_headers()
            elif type(self).mode == "stall_headers":
                time.sleep(4)
                self.send_response(200)
                self.send_header("Content-Length", "0")
                self.end_headers()
            elif type(self).mode == "slow_redirects":
                time.sleep(0.7)
                self.send_response(302)
                self.send_header("Location", f"http://127.0.0.1:{self.server.server_port}/next{type(self).hits}")
                self.send_header("Content-Length", "0")
                self.end_headers()
            elif type(self).mode in ("limited", "limited_short_wait"):
                self.send_response(429)
                self.send_header("Retry-After", "1" if type(self).mode == "limited_short_wait" else "3600")
                self.send_header("Content-Length", "0")
                self.end_headers()
            elif type(self).mode == "not_found":
                self.send_response(404)
                self.send_header("Content-Length", "3000000")
                self.end_headers()
                self.wfile.write(b"<html>" + b"x" * 2_999_994)
            elif type(self).mode == "loop":
                self.send_response(302)
                self.send_header("Location", f"http://127.0.0.1:{self.server.server_port}/again")
                self.send_header("Content-Length", "0")
                self.end_headers()
            elif type(self).mode == "cut":
                self.send_response(200)
                self.send_header("Content-Length", "100000")
                self.end_headers()
                self.wfile.write(b"partial")
                self.wfile.flush()
                self.close_connection = True
                self.connection.shutdown(socket.SHUT_RDWR)  # the connection ends before the 100000 bytes promised
            else:
                body = b"location-name: A\nmrf-url: https://a.org/a.csv\n"
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass


@pytest.fixture
def server():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()

    def start(mode):
        Handler.mode, Handler.hits = mode, 0
        return f"http://127.0.0.1:{srv.server_port}/cms-hpt.txt"

    yield start
    srv.shutdown()


def test_a_refused_connection_is_tried_once(attempts):
    with pytest.raises(requests.exceptions.ConnectionError):
        http.session().get(f"http://127.0.0.1:{free_port()}/", timeout=5)
    assert len(attempts) == 1


def test_a_website_name_that_does_not_resolve_is_tried_once(attempts):
    with pytest.raises(requests.exceptions.ConnectionError):
        http.session().get("https://no-such-hospital.invalid/", timeout=5)
    assert len(attempts) == 1


def test_a_tls_certificate_error_is_tried_once(attempts, tmp_path):
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    srv.socket = self_signed_context(tmp_path).wrap_socket(srv.socket, server_side=True)
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        with pytest.raises(requests.exceptions.SSLError):
            http.session().get(f"https://127.0.0.1:{srv.server_port}/", timeout=5)
    finally:
        srv.shutdown()
    assert len(attempts) == 1


def test_a_server_that_answers_5xx_is_still_retried(server):
    url = server("unavailable")
    with pytest.raises(requests.exceptions.RetryError):
        http.session(retries=2).get(url, timeout=5)
    assert Handler.hits == 3  # the first try and two retries


def test_a_session_without_retries_never_retries(server):
    url = server("unavailable")
    with pytest.raises(requests.exceptions.RetryError):
        http.session(retries=0).get(url, timeout=5)
    assert Handler.hits == 1


def test_a_file_that_arrives_whole_is_read(server):
    f = http.fetch_head(http.session(retries=0), server("ok"))
    assert f.error == "" and f.status == 200 and f.body.startswith(b"location-name: A")


def test_a_file_that_keeps_arriving_stops_at_the_time_limit_and_is_an_error(server):
    url = server("trickle")
    started = time.monotonic()
    box = []
    t = threading.Thread(target=lambda: box.append(http.fetch_head(http.session(retries=0), url, max_seconds=1.0)), daemon=True)
    t.start()
    t.join(8)
    assert not t.is_alive() and time.monotonic() - started < 6
    assert box[0].error.startswith("ReadTimeout") and box[0].body == b""  # a half-read file is not handed to the parser


def test_a_connection_cut_part_way_is_an_error_not_a_crash(server):
    f = http.fetch_head(http.session(retries=0), server("cut"))
    assert f.status is None and "Error" in f.error


class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


def test_a_website_whose_first_host_used_the_time_does_not_try_the_second(monkeypatch):
    clock = Clock()
    monkeypatch.setattr(discover.time, "monotonic", clock)
    tried = []

    def fake_fetch(sess, url, max_bytes, timeout, max_seconds):
        tried.append(url)
        clock.now += discover.DOMAIN_SECONDS  # the whole budget goes on this host
        return http.Fetched(url, url, None, "", None, "", b"", False, error="ReadTimeout: slow")

    monkeypatch.setattr(http, "fetch_text", fake_fetch)
    rec = discover.fetch_domain(object(), "slow.org")["domain"]
    assert tried == ["https://slow.org/cms-hpt.txt"]
    assert rec["access_issue"] == "timed out"


def test_the_second_host_is_tried_when_time_is_left(monkeypatch):
    tried = []

    def fake_fetch(sess, url, max_bytes, timeout, max_seconds):
        tried.append(url)
        return http.Fetched(url, url, None, "", None, "", b"", False, error="ConnectionError: refused")

    monkeypatch.setattr(http, "fetch_text", fake_fetch)
    discover.fetch_domain(object(), "down.org")
    assert tried == ["https://down.org/cms-hpt.txt", "https://www.down.org/cms-hpt.txt"]


def test_timed_out_websites_get_one_longer_try_at_the_end_and_others_do_not(monkeypatch):
    log = []
    ok = b"location-name: A Hospital\nsource-page-url: https://slow.org/p\nmrf-url: https://slow.org/a.csv\ncontact-name: B\ncontact-email: b@slow.org\n"

    def fake_fetch(sess, url, max_bytes, timeout, max_seconds):
        read_timeout = timeout[1]
        log.append((url, read_timeout))
        if "slow.org" in url and read_timeout < http.SLOW_READ_TIMEOUT:
            return http.Fetched(url, url, None, "", None, "", b"", False, error="ReadTimeout: slow")
        if "gone.org" in url:
            return http.Fetched(url, url, 404, "", None, "", b"", False)
        return http.Fetched(url, url, 200, "text/plain", None, "", ok, False)

    monkeypatch.setattr(http, "fetch_text", fake_fetch)
    dom, ent = discover.crawl(["slow.org", "gone.org"], workers=2)
    rows = dom.set_index("domain")
    assert bool(rows.loc["slow.org", "found"]) and rows.loc["slow.org", "access_issue"] == ""  # the slow try worked
    assert rows.loc["gone.org", "access_issue"] == "no cms-hpt.txt (HTTP 404)"
    slow_tries = [u for u, t in log if t == http.SLOW_READ_TIMEOUT]
    assert slow_tries == ["https://slow.org/cms-hpt.txt"]  # only the timed-out website, once
    assert [u for u, t in log if "gone.org" in u and t == http.READ_TIMEOUT] != []
    assert list(ent["domain"]) == ["slow.org"]
    assert list(dom["domain"]) == ["slow.org", "gone.org"]  # the order of the input


def test_the_slow_pass_uses_a_session_that_does_not_retry(monkeypatch):
    used = []  # (is it the slow pass, how many retries the session that made the request has)

    def fake_fetch(sess, url, max_bytes, timeout, max_seconds):
        slow = timeout[1] >= http.SLOW_READ_TIMEOUT
        used.append((slow, sess.get_adapter(url).max_retries.total))
        error = "" if slow else "ReadTimeout: slow"
        return http.Fetched(url, url, 200 if slow else None, "", None, "", b"location-name: A\nmrf-url: https://a.org/a.csv\n" if slow else b"",
                            False, error=error)

    monkeypatch.setattr(http, "fetch_text", fake_fetch)
    discover.crawl(["slow.org"], workers=1)
    assert used == [(False, 1), (False, 1), (True, 0)]  # both hosts in the main pass, then the one that timed out first


def test_the_page_that_comes_with_an_error_status_is_not_read(server, monkeypatch):
    read = []
    real = http.read_body
    monkeypatch.setattr(http, "read_body", lambda *a, **k: read.append(1) or real(*a, **k))
    f = http.fetch_head(http.session(retries=0), server("not_found"))
    assert f.status == 404 and f.body == b"" and f.error == ""
    assert read == []
    http.fetch_head(http.session(retries=0), server("ok"))
    assert read == [1]  # a 200 is read


def test_a_redirect_loop_is_followed_for_a_few_hops_only(server):
    url = server("loop")
    f = http.fetch_head(http.session(retries=0), url)
    assert f.error.startswith("TooManyRedirects")
    assert Handler.hits == 11  # the first request and 10 redirects


def test_a_429_with_a_long_retry_after_is_still_reported_as_rate_limited(server):
    url = server("limited")
    f = http.fetch_head(http.session(retries=3), url)
    assert f.status is None and "429" in f.error
    assert discover.access_issue(f.status, f.error) == "rate-limited automated access (HTTP 429)"
    assert Handler.hits == 1  # it did not wait for the hour


def test_the_slow_pass_allows_more_time_to_read_the_file(monkeypatch):
    seen = []

    def fake_fetch(sess, url, max_bytes, timeout, max_seconds):
        seen.append((timeout[1], max_seconds))
        if timeout[1] < http.SLOW_READ_TIMEOUT:
            return http.Fetched(url, url, None, "", None, "", b"", False, error="ReadTimeout: slow")
        return http.Fetched(url, url, 200, "text/plain", None, "", b"location-name: A\nmrf-url: https://a.org/a.csv\n", False)

    monkeypatch.setattr(http, "fetch_text", fake_fetch)
    discover.crawl(["slow.org"], workers=1)
    main_pass = [s for s in seen if s[0] == http.READ_TIMEOUT]
    slow_pass = [s for s in seen if s[0] == http.SLOW_READ_TIMEOUT]
    assert main_pass and slow_pass
    assert slow_pass[0][1] > main_pass[0][1]


def test_a_file_read_from_the_second_host_is_not_recorded_as_timed_out(monkeypatch):
    body = b"location-name: A\nmrf-url: https://a.org/a.csv\n"

    def fake_fetch(sess, url, max_bytes, timeout, max_seconds):
        if "//www." in url:
            return http.Fetched(url, url, 200, "text/plain", None, "", body, False)
        return http.Fetched(url, url, None, "", None, "", b"", False, error="ReadTimeout: slow")

    monkeypatch.setattr(http, "fetch_text", fake_fetch)
    res = discover.fetch_domain(object(), "a.org")
    assert res["domain"]["access_issue"] == "" and res["domain"]["found"] and res["domain"]["source"] == "live"
    assert len(res["entries"]) == 1
    assert res["slow_hosts"] == ["a.org"]  # the host that timed out still gets its slow-pass try, when the file was not read
    assert not discover.timed_out(res)  # ... which it does not when the second host gave the file


def test_a_website_whose_second_host_gave_the_file_is_not_asked_again_in_the_slow_pass(monkeypatch):
    body = b"location-name: A\nmrf-url: https://a.org/a.csv\n"
    slow_asked = []

    def fake_fetch(sess, url, max_bytes, timeout, max_seconds):
        slow_asked.append(timeout[1] >= http.SLOW_READ_TIMEOUT)
        if "//www." in url:
            return http.Fetched(url, url, 200, "text/plain", None, "", body, False)
        return http.Fetched(url, url, None, "", None, "", b"", False, error="ReadTimeout: slow")

    monkeypatch.setattr(http, "fetch_text", fake_fetch)
    dom, ent = discover.crawl(["a.org"], workers=1)
    assert slow_asked == [False, False] and len(ent) == 1 and dom.iloc[0]["access_issue"] == ""


def test_the_second_host_gets_only_the_time_the_first_left(monkeypatch):
    clock = Clock()
    monkeypatch.setattr(discover.time, "monotonic", clock)
    seen = []

    def fake_fetch(sess, url, max_bytes, timeout, max_seconds):
        seen.append((url, round(max_seconds), timeout[1]))
        clock.now += 45
        return http.Fetched(url, url, None, "", None, "", b"", False, error="ReadTimeout: slow")

    monkeypatch.setattr(http, "fetch_text", fake_fetch)
    discover.fetch_domain(object(), "slow.org")
    assert seen == [("https://slow.org/cms-hpt.txt", 60, http.READ_TIMEOUT), ("https://www.slow.org/cms-hpt.txt", 15, 15)]


def test_a_refusal_on_www_is_not_hidden_by_a_timeout_on_the_bare_host(monkeypatch):
    def fake_fetch(sess, url, max_bytes, timeout, max_seconds):
        if "//www." in url:
            return http.Fetched(url, url, 403, "text/html", None, "", b"forbidden", False)
        return http.Fetched(url, url, None, "", None, "", b"", False, error="ReadTimeout: slow")

    monkeypatch.setattr(http, "fetch_text", fake_fetch)
    res = discover.fetch_domain(object(), "a.org")
    assert res["domain"]["access_issue"] == "refused automated access (HTTP 403)"
    assert res["slow_hosts"] == ["a.org"]  # the host that timed out still gets its slow-pass try


def test_time_spent_waiting_for_the_headers_counts_against_the_limit(server):
    url = server("slow_headers")
    started = time.monotonic()
    f = http.fetch_head(http.session(retries=0), url, timeout=(2, 5), max_seconds=2.0)
    assert time.monotonic() - started < 3.0  # 1.5 s for the headers, so the body gets 0.5 s, not 2 s
    assert f.error.startswith("ReadTimeout") and f.body == b""


def test_a_refusal_on_the_bare_host_is_not_hidden_by_a_timeout_on_www(monkeypatch):
    def fake_fetch(sess, url, max_bytes, timeout, max_seconds):
        if "//www." in url:
            return http.Fetched(url, url, None, "", None, "", b"", False, error="ReadTimeout: slow")
        return http.Fetched(url, url, 403, "text/html", None, "", b"forbidden", False)

    monkeypatch.setattr(http, "fetch_text", fake_fetch)
    assert discover.fetch_domain(object(), "a.org")["domain"]["access_issue"] == "refused automated access (HTTP 403)"


@pytest.mark.parametrize("code, label", [(503, "HTTP 503"), (500, "HTTP 500"), (429, "rate-limited automated access (HTTP 429)")])
def test_a_long_retry_after_keeps_its_status_in_the_published_reason(code, label):
    error = f"RetryError: too many {code} error responses (Retry-After of 3600 s is longer than the 30 s limit)"
    assert discover.access_issue(None, error) == label


def test_a_chain_of_slow_redirects_counts_against_the_limit_as_a_whole(server):
    url = server("slow_redirects")
    started = time.monotonic()
    f = http.fetch_head(http.session(retries=0), url, timeout=(2, 5), max_seconds=1.5)
    assert time.monotonic() - started < 3.0  # each hop takes 0.7 s, so the chain stops after two or three hops, not ten
    assert "timed out" in f.error.lower() and Handler.hits <= 4


def test_a_redirect_loop_is_reported_as_too_many_redirects_within_the_limit(server):
    url = server("loop")
    f = http.fetch_head(http.session(retries=0), url, max_seconds=10)
    assert f.error.startswith("TooManyRedirects") and Handler.hits == http.MAX_REDIRECTS + 1


def test_the_certificate_search_is_skipped_when_little_time_is_left(monkeypatch):
    looked = []
    calls = []

    def fake_head(sess, url, **kw):
        calls.append(kw.get("max_seconds"))
        return http.Fetched(url, url, None, "", None, "", b"", False, error="SSLError/MaxRetryError/SSLError/SSLCertVerificationError: CERTIFICATE_VERIFY_FAILED")

    monkeypatch.setattr(http, "fetch_head", fake_head)
    monkeypatch.setattr(http, "aia_bundle", lambda host: looked.append(host) or "bundle.pem")
    http.fetch_text(object(), "https://a.org/cms-hpt.txt", max_seconds=http.AIA_MIN_SECONDS - 1)
    assert looked == [] and len(calls) == 1
    ticks = iter([0, 10, 40, 40, 40])  # fetch_text starts, the first try ends at 10 s, the certificate search ends at 40 s
    monkeypatch.setattr(http.time, "monotonic", lambda: next(ticks))
    http.fetch_text(object(), "https://a.org/cms-hpt.txt", max_seconds=60)
    assert looked == ["a.org"] and len(calls) == 3 and calls[2] == 20  # the retry gets the 20 s that are left, not a fresh 60 s


def answer(url, status=None, body=b"", error=""):
    return http.Fetched(url, url, status, "text/html" if status else "", None, "", body, False, error=error)


def test_a_timeout_on_one_host_is_kept_over_a_404_on_the_other_and_only_that_host_is_tried_again(monkeypatch):
    log = []

    def fake_fetch(sess, url, max_bytes, timeout, max_seconds):
        log.append((url, timeout[1]))
        if "//www." not in url:
            return answer(url, 404, b"missing")
        if timeout[1] < http.SLOW_READ_TIMEOUT:
            return answer(url, error="ReadTimeout: slow")
        return answer(url, 200, b"location-name: A\nmrf-url: https://a.org/a.csv\n")

    monkeypatch.setattr(http, "fetch_text", fake_fetch)
    first = discover.fetch_domain(object(), "a.org")
    assert first["domain"]["access_issue"] == "timed out" and first["domain"]["error"].startswith("ReadTimeout")
    assert first["slow_hosts"] == ["www.a.org"] and discover.timed_out(first)
    log.clear()
    dom, ent = discover.crawl(["a.org"], workers=1)
    slow_calls = [u for u, t in log if t == http.SLOW_READ_TIMEOUT]
    assert slow_calls == ["https://www.a.org/cms-hpt.txt"]  # only the host that timed out; the bare host answered 404
    assert bool(dom.iloc[0]["found"]) and len(ent) == 1  # a file served only by the slow host is not missed


def test_without_a_timeout_a_404_beats_a_web_page_and_a_tls_error(monkeypatch):
    pages = {"//www.": answer("u", 200, b"<html>hi</html>")}
    monkeypatch.setattr(http, "fetch_text", lambda sess, url, **kw: pages["//www."] if "//www." in url else answer(url, 404, b"x"))
    assert discover.fetch_domain(object(), "a.org")["domain"]["access_issue"] == "no cms-hpt.txt (HTTP 404)"
    monkeypatch.setattr(http, "fetch_text", lambda sess, url, **kw: answer(url, error="SSLError: bad certificate") if "//www." in url else answer(url, 404, b"x"))
    assert discover.fetch_domain(object(), "a.org")["domain"]["access_issue"] == "no cms-hpt.txt (HTTP 404)"
    monkeypatch.setattr(http, "fetch_text", lambda sess, url, **kw: answer(url, error="NameResolutionError: no such host") if "//www." in url else answer(url, error="ReadTimeout: slow"))
    res = discover.fetch_domain(object(), "a.org")
    assert res["domain"]["access_issue"] == "timed out" and res["slow_hosts"] == ["a.org"]


def test_a_host_that_was_skipped_for_lack_of_time_gets_its_turn_in_the_slow_pass(monkeypatch):
    clock = Clock()
    monkeypatch.setattr(discover.time, "monotonic", clock)
    log = []

    def fake_fetch(sess, url, max_bytes, timeout, max_seconds):
        log.append((url, timeout[1]))
        if timeout[1] < http.SLOW_READ_TIMEOUT:
            clock.now += discover.DOMAIN_SECONDS - 5  # the first host uses nearly all the time and times out
            return answer(url, error="ReadTimeout: slow")
        if "//www." in url:
            return answer(url, 200, b"location-name: A\nmrf-url: https://a.org/a.csv\n")
        return answer(url, error="ReadTimeout: slow")

    monkeypatch.setattr(http, "fetch_text", fake_fetch)
    first = discover.fetch_domain(object(), "a.org")
    assert [u for u, _ in log] == ["https://a.org/cms-hpt.txt"]  # www. was not started in the main pass
    assert first["slow_hosts"] == ["a.org", "www.a.org"]
    log.clear()
    dom, ent = discover.crawl(["a.org"], workers=1)
    assert bool(dom.iloc[0]["found"]) and len(ent) == 1  # the file on www. is found in the slow pass


def test_the_slow_pass_keeps_the_other_hosts_answer_when_it_still_fails(monkeypatch):
    def fake_fetch(sess, url, max_bytes, timeout, max_seconds):
        if "//www." not in url:
            return answer(url, 404, b"missing")
        if timeout[1] < http.SLOW_READ_TIMEOUT:
            return answer(url, error="ReadTimeout: slow")
        return answer(url, error="SSLError: certificate verify failed")  # in the slow pass www. fails in another way

    monkeypatch.setattr(http, "fetch_text", fake_fetch)
    dom, _ = discover.crawl(["a.org"], workers=1)
    row = dom.iloc[0]
    assert row["access_issue"] == "no cms-hpt.txt (HTTP 404)" and row["http_status"] == 404  # the 404 is not lost


def test_a_refused_connection_or_a_5xx_ranks_with_a_timeout_ahead_of_a_404(monkeypatch):
    for error, expected in [("ConnectionError: refused", "connection failed"), ("RetryError: too many 503 error responses", "HTTP 503")]:
        monkeypatch.setattr(http, "fetch_text", lambda sess, url, e=error, **kw: answer(url, 404, b"x") if "//www." in url else answer(url, error=e))
        issue = discover.fetch_domain(object(), "a.org")["domain"]["access_issue"]
        assert issue == expected, issue  # not "no cms-hpt.txt": the other host may have the file


def test_a_retry_after_value_with_the_digits_429_does_not_make_a_503_a_rate_limit():
    error = "RetryError: too many 503 error responses (Retry-After of 4290 s is longer than the 30 s limit)"
    assert discover.access_issue(None, error) == "HTTP 503"


def test_a_stalled_server_is_not_waited_on_for_the_full_read_timeout_when_little_time_is_left(server):
    url = server("stall_headers")  # sends nothing for 4 s
    started = time.monotonic()
    f = http.fetch_head(http.session(retries=0), url, timeout=(5, 30), max_seconds=0.5)
    assert time.monotonic() - started < 2.0  # the 30 s read timeout is cut to the 0.5 s that were left
    assert "timed out" in f.error.lower() and discover.access_issue(f.status, f.error) == "timed out"


@pytest.mark.parametrize("mode, expected", [("stall_headers", "timed out"), ("limited", "rate-limited automated access (HTTP 429)")])
def test_the_cause_survives_a_long_url(server, mode, expected):
    # a production session retries once, and requests then wraps the cause after the URL: a redirect target of
    # 140 characters pushed "ReadTimeout" and "too many 429 error responses" out of the 200 kept characters
    url = server(mode).replace("/cms-hpt.txt", "/-/media/" + "a" * 160 + "/wfb_cms-hpt.txt?rev=1")
    f = http.fetch_head(http.session(retries=1), url, timeout=(2, 2), max_seconds=2)
    assert discover.access_issue(f.status, f.error) == expected, f.error


@pytest.mark.parametrize("host_path", ["/cms-hpt.txt", "/-/media/" + "a" * 160 + "/wfb_cms-hpt.txt"])
def test_a_real_tls_certificate_error_is_reported_and_does_not_crash_the_crawl(tmp_path, host_path, monkeypatch):
    looked = []
    monkeypatch.setattr(http, "aia_bundle", lambda host: looked.append(host) or None)
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    srv.socket = self_signed_context(tmp_path).wrap_socket(srv.socket, server_side=True)
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        url = f"https://127.0.0.1:{srv.server_port}{host_path}"
        for fetch in (http.fetch_head, http.fetch_text):
            f = fetch(http.session(retries=1), url)
            assert discover.access_issue(f.status, f.error) == "TLS certificate error", f.error
            assert "SSLCertVerificationError" in f.error
        assert looked == ["127.0.0.1"]  # the missing-certificate search still runs, once, for fetch_text
    finally:
        srv.shutdown()


@pytest.mark.parametrize("mode", ["bad_ipv6_location", "latin1_location"])
def test_a_redirect_the_client_cannot_parse_is_one_failed_website_not_a_crashed_crawl(server, mode):
    url = server(mode)
    f = http.fetch_text(http.session(retries=1), url)
    assert f.status is None and f.error and discover.access_issue(f.status, f.error) == "connection failed"


def unparsable(monkeypatch):
    def boom(text):
        raise ValueError("a file the parser cannot read")

    monkeypatch.setattr(discover.hpttxt, "parse", boom)


def slow_pass_requests(seen, url, sess):
    """What the fake records for a request of the slow pass: the URL, and the retries of the session that made it."""
    seen.append((url, sess.get_adapter(url).max_retries.total))


@pytest.mark.parametrize("slow_answer", [
    lambda url: http.Fetched(url, url, 404, "text/html", None, "", b"", False),
    lambda url: http.Fetched(url, url, None, "", None, "", b"", False, error="ReadTimeout: slow"),
    lambda url: http.Fetched(url, url, 403, "text/html", None, "", b"forbidden", False),
    lambda url: http.Fetched(url, url, 429, "text/html", None, "", b"", False),
    lambda url: http.Fetched(url, url, None, "", None, "", b"", False, error="SSLError: certificate verify failed (SSL)"),
], ids=["404", "timeout", "403", "429", "tls"])
def test_a_file_the_parser_fails_on_stays_unreadable_when_the_other_host_is_asked_again_in_the_slow_pass(monkeypatch, slow_answer):
    unparsable(monkeypatch)
    slow_requests = []

    def fake_fetch(sess, url, max_bytes, timeout, max_seconds):
        if "//www." in url:
            return http.Fetched(url, url, 200, "text/plain", None, "", b"location-name: A\n", False)
        if timeout[1] >= http.SLOW_READ_TIMEOUT:
            slow_pass_requests(slow_requests, url, sess)
            return slow_answer(url)
        return http.Fetched(url, url, None, "", None, "", b"", False, error="ReadTimeout: slow")

    monkeypatch.setattr(http, "fetch_text", fake_fetch)
    dom, _ = discover.crawl(["a.org"], workers=1)
    assert slow_requests == [("https://a.org/cms-hpt.txt", 0)]  # the bare host was asked again, by the session without retries
    r = dom.iloc[0]
    assert r["access_issue"] == discover.UNREADABLE and r["parse_issues"].startswith(discover.PARSER_ERROR)
    assert r["http_status"] == 200 and not r["found"]


def test_the_answer_kept_for_the_slow_pass_is_not_changed_by_a_saved_copy(monkeypatch, tmp_path):
    (tmp_path / "jackson.org.txt").write_bytes(b"location-name: A\nmrf-url: https://a.org/a.csv\n")
    monkeypatch.setattr(discover, "SNAPSHOT_DIR", tmp_path)
    slow_requests = []

    def fake_fetch(sess, url, max_bytes, timeout, max_seconds):
        if "//www." not in url:
            return http.Fetched(url, url, 403, "text/html", None, "", b"forbidden", False)
        if timeout[1] >= http.SLOW_READ_TIMEOUT:
            slow_pass_requests(slow_requests, url, sess)
            return http.Fetched(url, url, 404, "text/html", None, "", b"", False)
        return http.Fetched(url, url, None, "", None, "", b"", False, error="ReadTimeout: slow")

    monkeypatch.setattr(http, "fetch_text", fake_fetch)
    first = discover.fetch_domain(object(), "jackson.org")
    assert first["domain"]["source"] == "saved copy" and first["domain"]["http_status"] == 403
    assert [(f.status, f.body) for _, f, _ in first["tried"]] == [(403, b"forbidden"), (None, b"")]  # the kept answers are as fetched
    dom, ent = discover.crawl(["jackson.org"], workers=1)
    assert slow_requests == [("https://www.jackson.org/cms-hpt.txt", 0)]  # the host that timed out was asked again, without retries
    r = dom.iloc[0]
    assert (r["access_issue"], r["http_status"], r["source"]) == ("refused automated access (HTTP 403)", 403, "saved copy")
    assert len(ent) == 1


def test_a_retry_after_too_large_for_a_float_is_a_refusal_not_a_crash(monkeypatch):
    monkeypatch.setattr(http.Retry, "get_retry_after", lambda self, response: 10 ** 400)  # urllib3 2.2.x parses any number of digits
    response = type("R", (), {"status": 503, "headers": {}})()
    with pytest.raises(http.MaxRetryError, match="too many 503 error responses"):
        http.PoliteRetry(total=3).increment("GET", "http://x/", response=response)


@pytest.mark.parametrize("wait, shown", [(30.75, "31"), (45, "45"), (10 ** 400, "1" + "0" * 400)])
def test_the_give_up_message_names_the_wait_rounded_up_so_it_is_always_longer_than_the_limit(monkeypatch, wait, shown):
    monkeypatch.setattr(http.Retry, "get_retry_after", lambda self, response: wait)
    response = type("R", (), {"status": 503, "headers": {}})()
    with pytest.raises(http.MaxRetryError) as e:
        http.PoliteRetry(total=3).increment("GET", "http://x/", response=response)
    assert f"Retry-After of {shown} s is longer than the {http.MAX_RETRY_AFTER_SECONDS} s limit" in str(e.value.reason)


@pytest.mark.parametrize("mode", ["header_trickle", "redirect_body", "retry_body"])
def test_internal_reads_share_the_fetch_deadline(server, mode):
    url = server(mode)
    with http.session(retries=int(mode == "retry_body")) as sess:
        started = time.monotonic()
        f = http.fetch_head(sess, url, timeout=(2, 2), max_seconds=0.5)
        elapsed = time.monotonic() - started
    assert elapsed < 1.2, elapsed
    assert f.status is None and discover.access_issue(f.status, f.error) == "timed out", f.error
    assert Handler.hits == 1


@pytest.mark.parametrize("mode", ["complete_body", "retry_body", "redirect_body", "ok"])
def test_a_response_completing_within_the_budget_is_kept(server, mode):
    with http.session(retries=1) as sess:
        f = http.fetch_head(sess, server(mode), timeout=0.7, max_seconds=2.2)
    assert f.status == 200 and f.error == ""
    assert (f.body == b"x" * 16) if mode == "complete_body" else f.body.startswith(b"location")
    assert Handler.hits == (2 if mode in ("retry_body", "redirect_body") else 1)


def test_a_stream_cannot_start_a_transport_read_after_its_deadline(server):
    url = server("complete_body")
    with http.session(retries=0) as sess:
        with http.get_within(sess, url, started=time.monotonic(), max_seconds=0.5) as response:
            time.sleep(0.55)
            with pytest.raises(requests.ConnectionError, match="timed out"):
                _ = response.content
        refused = http.fetch_head(sess, url, max_seconds=0)
        assert discover.access_issue(refused.status, refused.error) == "timed out" and Handler.hits == 1


def test_an_expired_hop_keeps_its_timeout_message():
    with http.session(retries=0) as sess:
        with pytest.raises(requests.exceptions.ReadTimeout, match="^no answer after 0 s$"):
            http.get_within(sess, "http://localhost/", started=time.monotonic(), max_seconds=0)


def test_a_slow_read_through_a_proxy_obeys_the_deadline(server):
    with http.session(retries=0) as sess:
        sess.trust_env = False
        sess.proxies["http"] = server("header_trickle")
        started = time.monotonic()
        f = http.fetch_head(sess, "http://example.invalid/", max_seconds=0.5)
        assert time.monotonic() - started < 1.2
        assert f.status is None and discover.access_issue(f.status, f.error) == "timed out", f.error


def test_the_time_limit_holds_over_tls_too(tmp_path, monkeypatch):
    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as srv:
        srv.socket = self_signed_context(tmp_path).wrap_socket(srv.socket, server_side=True)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        monkeypatch.setattr(Handler, "mode", "header_trickle")
        try:
            with http.session(retries=0) as sess, pytest.warns(http.urllib3.exceptions.InsecureRequestWarning):
                started = time.monotonic()
                f = http.fetch_head(sess, f"https://127.0.0.1:{srv.server_port}/", max_seconds=0.5, verify=False)
                assert time.monotonic() - started < 1.2
                assert f.status is None and discover.access_issue(f.status, f.error) == "timed out", f.error
        finally:
            srv.shutdown()


def test_a_slow_refusal_body_keeps_its_status_without_extending_the_drain(server):
    with http.session(retries=1) as sess:
        started = time.monotonic()
        f = http.fetch_head(sess, server("limited_body"), max_seconds=0.5)
        elapsed = time.monotonic() - started
    assert elapsed < 0.8, elapsed
    assert Handler.hits == 1
    assert discover.access_issue(f.status, f.error) == "rate-limited automated access (HTTP 429)", f.error
    assert "too many 429 error responses" in f.error


def test_a_rate_limit_survives_a_retry_wait_that_will_not_fit(server):
    with http.session(retries=1) as sess:
        started = time.monotonic()
        f = http.fetch_head(sess, server("limited_short_wait"), max_seconds=0.5)
        elapsed = time.monotonic() - started
    assert discover.access_issue(f.status, f.error) == "rate-limited automated access (HTTP 429)", f.error
    assert "too many 429 error responses" in f.error
    assert Handler.hits == 1
    assert elapsed < 0.7, elapsed


def test_an_open_stream_exposes_the_socket_descriptor(server):
    url = server("ok")
    with requests.Session() as plain, http.session(retries=0) as crawl:
        for sess in (plain, crawl):
            with http.get_within(sess, url, started=time.monotonic(), max_seconds=2) as r:
                assert r.raw.fileno() == r.raw.connection.sock.fileno() >= 0
                _ = r.content


@contextmanager
def silent_tls_peer(retry_context=None):
    connections = []
    release = threading.Event()

    class Peer(BaseRequestHandler):
        def handle(self):
            connections.append(time.monotonic())
            if retry_context is not None and len(connections) == 1:
                with retry_context.wrap_socket(self.request, server_side=True) as sock, sock.makefile("rb") as request:
                    for line in request:
                        if line == b"\r\n":
                            break
                    sock.sendall(b"HTTP/1.1 503 Busy\r\nRetry-After: 1\r\nConnection: close\r\nContent-Length: 0\r\n\r\n")
            else:
                release.wait(3)  # bound the test even if the client sets no handshake timeout

    with ThreadingTCPServer(("127.0.0.1", 0), Peer) as srv:
        srv.daemon_threads = True
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            yield f"https://127.0.0.1:{srv.server_address[1]}/", connections
        finally:
            release.set()
            srv.shutdown()


def test_a_retry_connection_gets_only_the_time_left_after_the_wait(tmp_path):
    with silent_tls_peer(self_signed_context(tmp_path)) as (url, connections), http.session(retries=1) as sess:
        started = time.monotonic()
        with pytest.warns(http.urllib3.exceptions.InsecureRequestWarning):
            f = http.fetch_head(sess, url, timeout=(5, 5), max_seconds=1.5, verify=False)
        elapsed = time.monotonic() - started
    assert len(connections) == 2 and connections[1] - connections[0] >= 1
    assert discover.access_issue(f.status, f.error) == "timed out", f.error
    assert elapsed < 1.8, elapsed


def test_a_silent_handshake_gets_only_the_time_left_after_tcp(monkeypatch):
    connect = socket.socket.connect

    def slow_connect(sock, address):
        time.sleep(0.4)
        return connect(sock, address)

    with silent_tls_peer() as (url, connections), http.session(retries=0) as sess:
        monkeypatch.setattr(socket.socket, "connect", slow_connect)
        started = time.monotonic()
        f = http.fetch_head(sess, url, max_seconds=0.5)
        elapsed = time.monotonic() - started
    assert len(connections) == 1
    assert discover.access_issue(f.status, f.error) == "timed out", f.error
    assert 0.48 <= elapsed < 0.7, elapsed


def test_an_omitted_timeout_bounds_a_silent_handshake():
    with silent_tls_peer() as (url, connections), requests.Session() as sess:
        started = time.monotonic()
        with pytest.raises(requests.exceptions.ReadTimeout):
            http.get_within(sess, url, started=started, max_seconds=0.5)
        elapsed = time.monotonic() - started
    assert len(connections) == 1
    assert elapsed < 0.8, elapsed


@pytest.mark.parametrize("timeout, expected", [((None, 0.25), (1, 0.25)), ((2, None), (1, 1))])
def test_an_unbounded_timeout_component_uses_the_remaining_time(monkeypatch, timeout, expected):
    clock = Clock()
    clock.now = 2
    monkeypatch.setattr(http.time, "monotonic", clock)
    with requests.Session() as sess:
        def get(url, **kwargs):
            assert kwargs["timeout"] == expected
            return requests.Response()

        monkeypatch.setattr(sess, "get", get)
        http.get_within(sess, "http://localhost/", started=0, max_seconds=3, timeout=timeout)


def test_expiry_keeps_body_bytes_buffered_with_the_headers(monkeypatch):
    clock = Clock()
    monkeypatch.setattr(http.time, "monotonic", clock)
    client, peer = socket.socketpair()
    with client, peer, http.session(retries=0) as sess:
        peer.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\nok")
        monkeypatch.setattr(http.urllib3.connection.HTTPConnection, "_new_conn", lambda self: client)
        with http.get_within(sess, "http://localhost/", started=0, max_seconds=0.5) as response:
            clock.now = 0.55
            monkeypatch.setattr(http._DeadlineReader, "readinto", lambda *a: pytest.fail("unexpected transport read"))
            assert response.content == b"ok"
