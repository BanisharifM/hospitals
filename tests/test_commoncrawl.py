import gzip
import json
import threading
import zlib
from http.server import BaseHTTPRequestHandler, HTTPServer
from types import SimpleNamespace

import pytest
import requests

from hpthub import discover


@pytest.mark.parametrize("case", ["valid", "ignored range", "over budget", "incomplete", "trailing data",
                                  "wrong range", "missing range", "invalid total", "slow stream", "late completion",
                                  "large index length", "empty range", "large header length", "long stream", "short stream"])
def test_commoncrawl_record(case, monkeypatch):
    body = b"".join(f"location-name: Hospital {n}\n".encode() for n in range(30000))
    record = b"WARC/1.0\r\n\r\nHTTP/1.1 200 OK\r\n\r\n" + body
    compressed = gzip.compress(record, compresslevel=1)
    older = gzip.compress(b"WARC/1.0\r\n\r\nHTTP/1.1 200 OK\r\n\r\nolder")
    fallback = case in ("long stream", "over budget")
    if case == "incomplete":
        compressed = compressed[:-1]
    if case == "trailing data":
        compressed += b"invalid"
    budget = len(record) - (case == "over budget")
    monkeypatch.setattr(discover, "_CC_MAX_RECORD_BYTES", budget, raising=False)
    length = {"large index length": budget + 1, "empty range": 0, "long stream": len(compressed) - 1,
              "short stream": len(compressed) + 1}.get(case, len(compressed))
    seen = []
    allowances = []
    first_allowances = []
    elapsed = 0
    if case in ("slow stream", "late completion"):
        monkeypatch.setattr(discover, "time", SimpleNamespace(monotonic=lambda: elapsed))
    inflater = zlib.decompressobj

    class Meter:
        def __init__(self, *args, **kwargs):
            self.inner = inflater(*args, **kwargs)

        def decompress(self, data, max_length=0):
            nonlocal elapsed
            allowances.append(max_length)
            out = self.inner.decompress(data, max_length)
            if case == "slow stream" or (case == "late completion" and self.inner.eof):
                elapsed = 61
            return out

        def __getattr__(self, name):
            return getattr(self.inner, name)

    monkeypatch.setattr(zlib, "decompressobj", Meter)

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path.startswith(("/index?", "/older?")):
                old = self.path.startswith("/older?")
                data = json.dumps(dict(status="200", timestamp="20260101000000", offset="12",
                                       length=str(len(older) if old else length),
                                       filename="previous" if old else "capture")).encode()
                self.send_response(200)
            else:
                seen.append(self.headers["Range"])
                data = older if self.path == "/previous" else compressed
                self.send_response(200 if case == "ignored range" else 206)
                start = 0 if case == "wrong range" else 12
                end = start + (len(older) if data is older else length) - 1
                if case != "missing range":
                    total = end if case == "invalid total" else end + 100
                    self.send_header("Content-Range", f"bytes {start}-{end}/{total}")
            if case == "large header length" and data is compressed:
                self.send_header("Content-Length", str(budget + 1))
            elif case not in ("long stream", "short stream"):
                self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    with HTTPServer(("127.0.0.1", 0), Handler) as server, requests.Session() as session:
        base = f"http://127.0.0.1:{server.server_port}"
        api = base + "/index"
        indexes = [api, base + "/older"] if fallback else [api]
        monkeypatch.setattr(discover, "_CC_INDEXES", indexes)
        get = session.get
        streamed = []

        def local_get(url, **kwargs):
            if url == base + "/older":
                first_allowances.extend(allowances)
            if url in ("https://data.commoncrawl.org/capture", "https://data.commoncrawl.org/previous"):
                streamed.append(kwargs.get("stream", False))
                url = base + "/" + url.rsplit("/", 1)[1]
            assert url in (*indexes, base + "/capture", base + "/previous")
            return get(url, **kwargs)

        monkeypatch.setattr(session, "get", local_get)
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01})
        thread.start()
        try:
            result = discover.fetch_commoncrawl(session, "hospital.test", n_indexes=len(indexes))
        finally:
            server.shutdown()
            thread.join()

    if fallback:
        if case == "over budget":
            assert first_allowances and all(0 < n <= budget + 1 for n in first_allowances)
        assert result == (b"older", indexes[1] + "?url=hospital.test/cms-hpt.txt", "2026-01-01")
        assert seen == [f"bytes=12-{11 + length}", f"bytes=12-{11 + len(older)}"]
        return
    assert seen == ([] if case in ("large index length", "empty range") else [f"bytes=12-{11 + length}"])
    if case in ("ignored range", "large header length", "wrong range", "missing range", "invalid total"):
        assert not allowances
    if case == "slow stream":
        assert len(allowances) == 1
    if case == "valid":
        assert result == (body, api + "?url=hospital.test/cms-hpt.txt", "2026-01-01")
        assert streamed == [True]
        assert len(allowances) > 1 and all(0 < n <= budget + 1 for n in allowances)
        assert allowances[-1] < allowances[0]
    else:
        assert result is None
