"""Small HTTP helpers: a polite session, partial (head-of-file) downloads."""

from __future__ import annotations

import io
import math
import re
import time
from contextvars import ContextVar
from dataclasses import dataclass
from http.client import HTTPResponse

from urllib.parse import urljoin, urlparse

import requests
import urllib3
from requests.adapters import HTTPAdapter
from urllib3.exceptions import InvalidHeader, MaxRetryError, NewConnectionError, ResponseError
from urllib3.util.retry import Retry

USER_AGENT = (
    "hpt-hub/0.1 (open hospital price transparency research registry; "
    "+https://github.com/Moqri-Lab/hospitals)"
)


MAX_RETRY_AFTER_SECONDS = 30
_deadline: ContextVar[float | None] = ContextVar("response_deadline", default=None)


class PoliteRetry(Retry):
    """Retry that is patient where waiting helps and gives up where it does not.

    A refused connection or a DNS miss is the same on a second try, so it is not repeated. Retry-After is
    honoured up to MAX_RETRY_AFTER_SECONDS; for a longer request it gives up, because urllib3 would sleep for the
    whole value (a 503 with Retry-After: 3600 would hold a crawl worker for an hour). Giving up is also the polite
    answer: the page is tried again at the next crawl, not hammered sooner than the server asked."""

    def get_retry_after(self, response):
        try:
            return super().get_retry_after(response)
        except (InvalidHeader, ValueError, OverflowError):  # "1.5", "soon", two values, a date past year 9999
            return None  # urllib3 raises on these both when it increments and when it sleeps: treat them as absent

    def sleep(self, response=None):
        deadline = _deadline.get()
        if deadline is not None:
            # urllib3 discards read errors while draining a response before retrying.
            wait = self.get_retry_after(response) if response is not None and self.respect_retry_after_header else None
            if time.monotonic() + (wait or self.get_backoff_time()) >= deadline:
                if response is not None and response.status == 429:
                    raise MaxRetryError(response._pool, response.geturl(), ResponseError("too many 429 error responses"))
                raise requests.exceptions.ReadTimeout("timed out before retry")
        super().sleep(response)

    def increment(self, method=None, url=None, response=None, error=None, _pool=None, _stacktrace=None):
        if isinstance(error, NewConnectionError):
            # A refused connection, an unreachable network and a DNS miss (urllib3 makes them subclasses of
            # ConnectTimeoutError) are the same on a second try; a real connect timeout is not one of them.
            raise MaxRetryError(_pool, url, error)
        if response is not None:
            wait = self.get_retry_after(response)
            if wait is not None and wait > MAX_RETRY_AFTER_SECONDS:
                # worded like urllib3's own "too many 429 error responses", so the status still shows in the error
                reason = ResponseError(f"too many {response.status} error responses "
                                       f"(Retry-After of {math.ceil(wait)} s is longer than the {MAX_RETRY_AFTER_SECONDS} s limit)")
                raise MaxRetryError(_pool, url, reason)
        return super().increment(method, url, response, error, _pool, _stacktrace)


CONNECT_TIMEOUT = 10  # seconds to open a connection
READ_TIMEOUT = 20  # the longest wait for the next bytes
SLOW_READ_TIMEOUT = 90  # for the one extra try a slow website gets at the end of a crawl
FETCH_SECONDS = 60  # in all, to read one small file
AIA_MIN_SECONDS = 30  # looking for a missing certificate takes up to this long, so it is skipped with less time left
MAX_REDIRECTS = 10  # requests allows 30: a redirect loop cost one website about 30 requests in a second
READ_CHUNK = 65536


def read_body(response, max_bytes: int, max_seconds: float) -> tuple[bytes, Exception | str | None]:
    """(the first max_bytes of the body, why reading stopped early or None).

    The deadline is checked after every network read (read1), not after a full buffer, so a server that sends
    a few bytes every few seconds cannot hold a worker for long: a read that waits more than the read timeout
    fails, and the total is at most max_seconds plus one read timeout. Connection errors come back as
    requests exceptions, the way iter_content reports them."""
    buf = bytearray()
    deadline = time.monotonic() + max_seconds
    raw = response.raw
    read = raw.read1  # returns after one network read (urllib3 2.2 or later); read() waits until the buffer is full
    try:
        while len(buf) < max_bytes:
            if time.monotonic() >= deadline:
                return bytes(buf), "deadline"
            chunk = read(min(READ_CHUNK, max_bytes - len(buf)), decode_content=True)
            if not chunk:
                break
            buf += chunk
    except urllib3.exceptions.ReadTimeoutError as e:
        return bytes(buf), requests.exceptions.ReadTimeout(str(e))
    except urllib3.exceptions.HTTPError as e:
        return bytes(buf), requests.exceptions.ConnectionError(str(e))
    except requests.RequestException as e:
        return bytes(buf), e
    return bytes(buf), None


def error_text(e: Exception) -> str:
    """One line for a failed request. The exception types and the status of a retry that gave up come first, because
    the text that follows is cut and a long URL would push the cause out of it (access_issue reads the cause)."""
    full, kinds = str(e), []
    while e is not None and len(kinds) < 6:
        kinds.append(type(e).__name__)
        nxt = e.__cause__ or e.__context__ or getattr(e, "reason", None)
        e = nxt if isinstance(nxt, BaseException) else None  # urllib3 sets .reason to a plain string on SSLCertVerificationError
    gave_up = re.search(r"too many \d{3} error responses", full)
    return "/".join(kinds) + ": " + (gave_up.group(0) + " " if gave_up else "") + full[:200]


class _DeadlineReader(io.RawIOBase):
    """Apply both time limits below buffering, including reads made inside the HTTP libraries."""

    def __init__(self, raw, sock, deadline):
        self.raw, self.sock, self.deadline = raw, sock, deadline
        self.timeout = sock.gettimeout()

    def readable(self):
        return True

    def fileno(self):
        return self.raw.fileno()

    def readinto(self, buffer):
        left = self.deadline - time.monotonic()
        if left <= 0:
            raise TimeoutError("response read timed out")
        if self.timeout is not None and self.timeout <= left:
            return self.raw.readinto(buffer)
        self.sock.settimeout(left)
        try:
            return self.raw.readinto(buffer)
        finally:
            self.sock.settimeout(self.timeout)

    def close(self):
        self.raw.close()
        super().close()


class _DeadlineResponse(HTTPResponse):
    def __init__(self, sock, *args, **kwargs):
        super().__init__(sock, *args, **kwargs)
        deadline = _deadline.get()
        if deadline is not None:
            self.fp = io.BufferedReader(_DeadlineReader(self.fp.detach(), sock, deadline))


def _cap_timeout(timeout: float | None, left: float) -> float:
    return left if timeout is None else min(timeout, left)


def _configure_pools(manager):
    # Keep the original connection type, including TLS and proxy transports. Never change the shared pool map.
    pools = manager.pool_classes_by_scheme.copy()
    for scheme, pool in pools.items():
        if pool.ConnectionCls.response_class is not _DeadlineResponse:
            class DeadlinePool(pool):
                class ConnectionCls(pool.ConnectionCls):
                    response_class = _DeadlineResponse

                    def connect(self):
                        deadline = _deadline.get()
                        if deadline is not None:
                            left = deadline - time.monotonic()
                            if left <= 0:
                                raise requests.exceptions.ReadTimeout("timed out before connecting")
                            self.timeout = _cap_timeout(self.timeout, left)
                        return super().connect()

                    def _new_conn(self):
                        sock = super()._new_conn()
                        deadline = _deadline.get()
                        if deadline is not None:
                            left = deadline - time.monotonic()
                            if left <= 0:
                                sock.close()
                                raise requests.exceptions.ReadTimeout("timed out after connecting")
                            sock.settimeout(_cap_timeout(sock.gettimeout(), left))
                        return sock

            pools[scheme] = DeadlinePool
    manager.pool_classes_by_scheme = pools
    return manager


class _DeadlineAdapter(HTTPAdapter):
    def init_poolmanager(self, *args, **kwargs):
        super().init_poolmanager(*args, **kwargs)
        _configure_pools(self.poolmanager)

    def proxy_manager_for(self, *args, **kwargs):
        return _configure_pools(super().proxy_manager_for(*args, **kwargs))


def session(retries: int = 3, max_redirects: int = MAX_REDIRECTS) -> requests.Session:
    s = requests.Session()
    s.max_redirects = max_redirects
    s.headers.update({"User-Agent": USER_AGENT, "Accept": "*/*"})
    # Be patient with rate limits: honour Retry-After (up to MAX_RETRY_AFTER_SECONDS) and back off (2s, 4s, 8s).
    # Retry what can pass on a second try: a timeout, or a server that answered 429 or 5xx. A refused connection, a
    # DNS miss and a TLS error (urllib3 counts them as "other") are the same every time, so they are not retried.
    retry = PoliteRetry(total=retries, connect=min(retries, 1), read=min(retries, 1), other=0, status=retries,
                        backoff_factor=2, status_forcelist=(429, 500, 502, 503, 504),
                        allowed_methods=("GET", "HEAD"), respect_retry_after_header=True)
    adapter = _DeadlineAdapter(max_retries=retry, pool_connections=32, pool_maxsize=32)
    s.mount("http://", adapter)
    s.mount("https://", adapter)
    return s


@dataclass
class Fetched:
    url: str
    final_url: str
    status: int | None
    content_type: str
    content_length: int | None
    last_modified: str
    body: bytes
    truncated: bool
    error: str = ""


def get_within(sess: requests.Session, url: str, *, started: float, max_seconds: float, max_redirects: int = MAX_REDIRECTS, **kwargs):
    """sess.get(stream=True) that follows redirects itself, so that the time left counts at every hop.

    requests gives each hop its own timeout, so a chain of slow redirects could take several times ``max_seconds``.
    Enforcing the same deadline on transport reads, including headers, requires the crawl session returned by ``session()``.
    The transport deadline does not discard body bytes already buffered with the headers.
    DNS resolution is outside the socket timeout and can outlast the deadline.
    Supply ``timeout`` as a number or a (connect, read) tuple of numbers (or ``None``), not a ``urllib3.util.Timeout`` object.
    The caller closes the response. Raises ReadTimeout when the time is up unless a refusal is already known,
    and TooManyRedirects past ``max_redirects``."""
    deadline = started + max_seconds
    token = _deadline.set(deadline)
    try:
        for _ in range(max_redirects + 1):
            left = deadline - time.monotonic()
            if left <= 0:
                raise requests.exceptions.ReadTimeout(f"no answer after {max_seconds:.0f} s")
            t = kwargs.get("timeout")
            if isinstance(t, tuple):
                kwargs["timeout"] = (_cap_timeout(t[0], left), _cap_timeout(t[1], left))
            else:
                kwargs["timeout"] = _cap_timeout(t, left)
            r = sess.get(url, stream=True, allow_redirects=False, **kwargs)
            if not r.is_redirect:
                return r
            r.close()
            url = urljoin(url, r.headers["Location"])
        raise requests.exceptions.TooManyRedirects(f"more than {max_redirects} redirects")
    except (requests.exceptions.RetryError, requests.exceptions.ReadTimeout):
        raise  # preserve a known refusal or a more specific timeout
    except requests.RequestException as e:
        if time.monotonic() >= deadline:
            raise requests.exceptions.ReadTimeout(f"request timed out after {max_seconds:.0f} s") from e
        raise
    finally:
        _deadline.reset(token)


def fetch_head(sess: requests.Session, url: str, max_bytes: int = 2_000_000,
               timeout: float | tuple[float, float] = (CONNECT_TIMEOUT, READ_TIMEOUT), verify: bool | str = True,
               max_seconds: float = FETCH_SECONDS) -> Fetched:
    """GET a URL but read at most ``max_bytes`` of the (decoded) body, within about ``max_seconds`` in all.

    Used only for small discovery files (cms-hpt.txt), never for price files. A body that is not complete when
    the time runs out is an error (a half-read file would be parsed as if it were whole).
    """
    started = time.monotonic()  # max_seconds counts from here: connecting and waiting for the headers use it up too
    try:
        with get_within(sess, url, started=started, max_seconds=max_seconds, timeout=timeout, verify=verify) as r:
            # Only a 200 is ever parsed; the page that comes with 403, 404 and the like is thrown away, so it is not read
            left = max_seconds - (time.monotonic() - started)
            body, problem = read_body(r, max_bytes, left) if r.status_code == 200 else (b"", None)
            if isinstance(problem, Exception):
                raise problem
            if problem == "deadline":
                raise requests.exceptions.ReadTimeout(f"the file was not complete after {max_seconds:.0f} s")
            cl = r.headers.get("Content-Length")
            return Fetched(
                url=url,
                final_url=r.url,
                status=r.status_code,
                content_type=r.headers.get("Content-Type", ""),
                content_length=int(cl) if cl and cl.isdigit() else None,
                last_modified=r.headers.get("Last-Modified", ""),
                body=body,
                truncated=len(body) >= max_bytes,
            )
    except (requests.RequestException, ValueError) as e:  # ValueError: requests cannot parse a bad Location header
        return Fetched(url, url, None, "", None, "", b"", False, error=error_text(e))


_AIA_BUNDLES: dict[str, str] = {}


def aia_bundle(host: str) -> str | None:
    """CA bundle that adds the intermediate certificate a server forgot to send.

    Browsers fetch a missing intermediate from the certificate's "Authority
    Information Access" URL; Python does not. We do the same thing here, so
    the certificate is still fully verified against the normal CA store."""
    if host in _AIA_BUNDLES:
        return _AIA_BUNDLES[host]
    import ssl
    import tempfile

    import certifi
    from cryptography import x509
    from cryptography.hazmat.primitives.serialization import Encoding
    from cryptography.x509.oid import AuthorityInformationAccessOID, ExtensionOID

    bundle = None
    try:
        leaf = x509.load_pem_x509_certificate(ssl.get_server_certificate((host, 443), timeout=15).encode())
        aia = leaf.extensions.get_extension_for_oid(ExtensionOID.AUTHORITY_INFORMATION_ACCESS).value
        urls = [d.access_location.value for d in aia if d.access_method == AuthorityInformationAccessOID.CA_ISSUERS]
        pems = []
        for u in urls[:2]:
            raw = requests.get(u, timeout=15, headers={"User-Agent": USER_AGENT}).content
            try:
                cert = x509.load_der_x509_certificate(raw)
            except ValueError:
                cert = x509.load_pem_x509_certificate(raw)
            pems.append(cert.public_bytes(Encoding.PEM).decode())
        if pems:
            f = tempfile.NamedTemporaryFile("w", suffix=".pem", delete=False)
            f.write(open(certifi.where()).read() + "\n" + "\n".join(pems))
            f.close()
            bundle = f.name
    except Exception:  # noqa: BLE001
        bundle = None
    _AIA_BUNDLES[host] = bundle
    return bundle


def fetch_text(sess: requests.Session, url: str, max_bytes: int = 2_000_000,
               timeout: float | tuple[float, float] = (CONNECT_TIMEOUT, READ_TIMEOUT),
               max_seconds: float = FETCH_SECONDS) -> Fetched:
    """fetch_head, retrying once with the missing intermediate certificate on a TLS error."""
    started = time.monotonic()
    f = fetch_head(sess, url, max_bytes=max_bytes, timeout=timeout, max_seconds=max_seconds)
    left = max_seconds - (time.monotonic() - started)
    if f.error and "SSLCertVerificationError" in f.error and left >= AIA_MIN_SECONDS:
        bundle = aia_bundle(urlparse(url).hostname or "")
        if bundle:
            left = max_seconds - (time.monotonic() - started)  # looking for the certificate took some of it
            if left > 0:
                f = fetch_head(sess, url, max_bytes=max_bytes, timeout=timeout, verify=bundle, max_seconds=left)
    return f


def decode_text(body: bytes) -> str:
    # UTF-16 files (BOM, or NUL bytes between ASCII letters) are common from Windows tools
    if body[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return body.decode("utf-16", errors="replace")
    if len(body) > 8 and body[:200].count(b"\x00") > len(body[:200]) // 4:
        enc = "utf-16-le" if body[1:2] == b"\x00" else "utf-16-be"
        return body.decode(enc, errors="replace")
    for enc in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            return body.decode(enc)
        except UnicodeDecodeError:
            continue
    return body.decode("utf-8", errors="replace")


__all__ = ["session", "fetch_head", "decode_text", "Fetched"]
