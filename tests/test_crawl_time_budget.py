"""The live crawl (step 1): what is retried, how long one website can take, and the one slow pass at the end."""

import datetime as dt
import socket
import ssl
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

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
            elif type(self).mode == "limited":
                self.send_response(429)
                self.send_header("Retry-After", "3600")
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


def test_a_server_that_answers_5xx_is_still_retried(server, attempts):
    url = server("unavailable")
    with pytest.raises(requests.exceptions.RetryError):
        http.session(retries=2).get(url, timeout=5)
    assert Handler.hits == 3  # the first try and two retries


def test_a_session_without_retries_never_retries(server, attempts):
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
    made = []
    real = http.session
    monkeypatch.setattr(http, "session", lambda *a, **k: made.append((a, k)) or real(*a, **k))

    def fake_fetch(sess, url, max_bytes, timeout, max_seconds):
        error = "ReadTimeout: slow" if timeout[1] < http.SLOW_READ_TIMEOUT else ""
        return http.Fetched(url, url, None if error else 200, "", None, "", b"" if error else b"location-name: A\nmrf-url: https://a.org/a.csv\n",
                            False, error=error)

    monkeypatch.setattr(http, "fetch_text", fake_fetch)
    discover.crawl(["slow.org"], workers=1)
    assert made == [((), {"retries": 1}), ((), {"retries": 0})]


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
    Handler.mode = "limited"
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
    assert not discover.timed_out(res)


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
    assert not discover.timed_out(res)


def test_time_spent_waiting_for_the_headers_counts_against_the_limit(server):
    Handler.mode = "slow_headers"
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
