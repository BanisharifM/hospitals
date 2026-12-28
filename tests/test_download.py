import gzip
import zipfile
import csv
from io import BytesIO
from unittest.mock import patch

import pytest
import requests

from urllib3.response import HTTPResponse
from hpthub import cli, download

from types import SimpleNamespace

@pytest.fixture
def mock_http(tmp_path, monkeypatch):
    monkeypatch.setattr(download, "DOWNLOAD_DIR", tmp_path)

    with patch.object(requests.Session, "send") as send:
        yield send

def response(status, body, headers):
    result = requests.Response()
    result.status_code = status
    result.raw = BytesIO(body)
    result.headers.update(headers)

    return result

def test_lookup_matched_urls(tmp_path, monkeypatch):
    catalog = tmp_path / "mrf.csv"

    catalog.write_text(
        "ccn,match_status,mrf_url,mrf_format\n"
        "042012,matched,https://example.org/export,csv\n"
        "042012,matched,https://example.org/export,csv\n"
        "042012,matched-manual,https://example.org/b.zip,zip\n"
        "042012,low-confidence,https://example.org/c.csv,csv\n",
        encoding="utf-8"
    )

    monkeypatch.setattr(download, "MRF_FILE", catalog)

    assert download.get_mrf_urls("042012") == {
        "https://example.org/export": "csv",
        "https://example.org/b.zip": "zip",
    }

    assert download.get_mrf_urls("999999") == {}

def test_skip_detects_same_size_corruption(tmp_path, monkeypatch):
    monkeypatch.setattr(download, "DOWNLOAD_DIR", tmp_path)

    path = tmp_path / "prices.csv"
    path.write_bytes(b"abc")

    url = "https://example.org/prices.csv"

    assert not download.is_downloaded(url, path)

    download.write_manifest({
        "mrf_url": url,
        "path": str(path),
        "sha256": download.calculate_sha256(path),
    })

    assert download.is_downloaded(url, path)

    path.write_bytes(b"xyz")

    assert not download.is_downloaded(url, path)

def test_404_is_logged(mock_http, tmp_path):
    mock_http.return_value = response(404, b"", {})

    with pytest.raises(requests.HTTPError):
        download.download_mrf("042012", "https://example.org/a.csv", "a.csv")

    assert not (tmp_path / "a.csv").exists()

    with (tmp_path / "manifest.csv").open(encoding="utf-8", newline="") as file:
        row = next(csv.DictReader(file))

    assert row["http_status"] == "404"
    assert row["error"]

def test_resume_partial_file(mock_http):
    url = "https://example.org/a.csv"

    mock_http.side_effect = [
        response(200, b"abc", {
            "Content-Length": "6",
            "Accept-Ranges": "bytes",
            "ETag": '"v1"',
        }),
        response(206, b"def", {
            "Content-Length": "3",
            "Content-Range": "bytes 3-5/6",
            "ETag": '"v1"',
        }),
    ]

    with pytest.raises(ValueError, match="size mismatch"):
        download.download_mrf("042012", url, "a.csv")

    path = download.download_mrf("042012", url, "a.csv")

    request = mock_http.call_args.args[0]

    assert request.headers["Range"] == "bytes=3-"
    assert request.headers["If-Range"] == '"v1"'
    assert path.read_bytes() == b"abcdef"

def test_gzip_preserves_zip(mock_http):
    buffer = BytesIO()

    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("prices.csv", b"price\n100\n")

    original = buffer.getvalue()
    body = gzip.compress(original)

    mock_http.return_value = response(200, body, {
        "Content-Encoding": "gzip",
        "Content-Length": str(len(body)),
    })

    path = download.download_mrf(
        "220119", "https://example.org/a.zip", "a.zip"
    )

    assert path.read_bytes() == original

@pytest.mark.parametrize("etag, byte_range, message", [
    ('"v2"', "bytes 3-5/6", "Remote file has changed"),
    ('"v1"', "bytes 2-5/6", "Incorrect resume position"),
])
def test_reject_unsafe_resume(mock_http, tmp_path, etag, byte_range, message):
    url = "http://example.org/a.csv"

    mock_http.side_effect = [
        response(200, b"abc", {
            "Content-Length": "6",
            "Accept-Ranges": "bytes",
            "ETag": '"v1"',
        }),
        response(206, b"def", {
            "Content-Range": byte_range,
            "Etag": etag,
        }),
    ]

    with pytest.raises(ValueError, match="size mismatch"):
        download.download_mrf("042012", url, "a.csv")

    with pytest.raises(ValueError, match=message):
        download.download_mrf("042012", url, "a.csv")

    assert not (tmp_path / "a.csv").exists()
    assert not list(tmp_path.glob("*.part"))
    assert not list(tmp_path.glob("*.etag"))

def test_416_restarts_on_next_run(mock_http):
    url = "https://example.org/a.csv"

    mock_http.side_effect = [
        response(200, b"abc", {
            "Content-Length": "6",
            "Accept-Ranges": "bytes",
            "ETag": '"v1"',
        }),
        response(416, b"", {}),
        response(200, b"uvwxyz", {"Content-Length": "6"}),
    ]

    with pytest.raises(ValueError, match="size mismatch"):
        download.download_mrf("042012", url, "a.csv")

    with pytest.raises(requests.HTTPError) as error:
        download.download_mrf("042012", url, "a.csv")

    assert error.value.response.status_code == 416
    assert mock_http.call_args.args[0].headers["Range"] == "bytes=3-"

    path = download.download_mrf("042012", url, "a.csv")
    headers = mock_http.call_args.args[0].headers

    assert "Range" not in headers
    assert "If-Range" not in headers
    assert path.read_bytes() == b"uvwxyz"

def test_retry_after_on_429():
    with download.session() as client:
        retry = client.get_adapter("https://example.org").max_retries

        assert retry.total > 0
        assert retry.is_retry("GET", 429, has_retry_after=True)

        limited = HTTPResponse(
            status=429,
            headers={"Retry-After": "2"}
        )

        with patch("urllib3.util.retry.time.sleep") as sleep:
            retry.sleep(limited)
            sleep.assert_called_once_with(2)

def test_cli_dry_run(mock_http, monkeypatch, capsys, tmp_path):
    url = "https://example.org/a.csv"

    monkeypatch.setattr(
        download, "get_mrf_urls", lambda ccn: {url: "csv"}
    )

    cli.main(["download", "--ccn", "042012", "042012", "--dry-run"])

    assert capsys.readouterr().out.strip() == f"042012: {url}"
    mock_http.assert_not_called()
    assert not (tmp_path / "manifest.csv").exists()

def test_cli_blocks_downloads_in_ci(mock_http, monkeypatch):
    monkeypatch.setenv("GITHUB_ACTIONS", "true")

    with pytest.raises(SystemExit, match="must be run locally"):
        cli.main(["download", "--ccn", "042012"])

    mock_http.assert_not_called()

def test_reject_invalid_zip(mock_http, tmp_path):
    mock_http.return_value = response(200, b"not a zip", {})

    with pytest.raises(ValueError, match="Invalid ZIP"):
        download.download_mrf(
            "220119",
            "https://example.org/a.zip",
            "a.zip"
        )

    assert not (tmp_path / "a.zip").exists()

def test_low_disk_space(mock_http, tmp_path):
    reply = response(200, b"abc", {"Content-Length": "3"})
    mock_http.return_value = reply

    with patch.object(download.shutil, "disk_usage") as usage:
        usage.return_value.free = download.MIN_FREE_SPACE + 2

        with patch.object(reply, "iter_content") as chunks:
            with pytest.raises(download.DiskSpaceError):
                download.download_mrf(
                    "042012", "https://example.org/a.csv", "a.csv"
                )

            chunks.assert_not_called()

        assert not (tmp_path / "a.csv").exists()
        assert not list(tmp_path.glob("*.part"))
        assert "Insufficient disk space" in (
            tmp_path / "manifest.csv"
        ).read_text()

@pytest.mark.parametrize("encoding", ["identity", "gzip"])
def test_disk_full_mid_download(mock_http, tmp_path, monkeypatch, encoding):
    monkeypatch.setattr(download, "CHUNK_SIZE", 3)
    monkeypatch.setattr(download, "DISK_CHECK_INTERVAL", 3)

    body = b"abcdef"

    if encoding == "gzip":
        body = gzip.compress(body)

    mock_http.return_value = response(200, body, {
        "Content-Encoding": encoding,
        "Content-Length": str(len(body)),
        "Accept-Ranges": "bytes",
        "ETag": '"v1"',
    })

    with patch.object(download.shutil, "disk_usage") as usage:
        usage.side_effect = [
            SimpleNamespace(free=download.MIN_FREE_SPACE + n)
            for n in (100, 100, 0)
        ]

        with pytest.raises(download.DiskSpaceError):
            download.download_mrf(
                "042012", "https://example.org/a.csv", "a.csv"
            )

    files = {path.name for path in tmp_path.iterdir()}
    partial = [name for name in files if name.endswith(".part")]

    if encoding == "identity":
        assert len(partial) == 1
        assert any(name.endswith(".etag") for name in files)
        assert (tmp_path / partial[0]).read_bytes() == b"abc"
    else:
        assert files == {"manifest.csv"}

    with (tmp_path / "manifest.csv").open(encoding="utf-8") as file:
        row = next(csv.DictReader(file))

    assert row["bytes"] == "3"
    assert "Insufficient disk space" in row["error"]

def test_cli_custom_output(mock_http, tmp_path, monkeypatch):
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)

    url = "https://example.org/a.csv"
    monkeypatch.setattr(download, "get_mrf_urls", lambda ccn: {url: "csv"})

    out = tmp_path / "custom downloads"
    args = ["download", "--ccn", "042012", "--out", str(out)]

    cli.main(args + ["--dry-run"])
    mock_http.assert_not_called()
    assert not out.exists()

    mock_http.return_value = response(
        200, b"abc", {"Content-Length": "3"}
    )

    cli.main(args)
    cli.main(args)

    assert mock_http.call_count == 1
    assert set(tmp_path.iterdir()) == {out}

    path, = out.glob("042012_*.csv")
    assert path.read_bytes() == b"abc"

    with (out / "manifest.csv").open(encoding="utf-8") as file:
        rows = list(csv.DictReader(file))

    assert len(rows) == 1
    assert rows[0]["path"] == str(path.resolve())
    assert rows[0]["sha256"] == download.calculate_sha256(path)

def test_disk_full_without_resume_support(mock_http, tmp_path, monkeypatch):
    monkeypatch.setattr(download, "CHUNK_SIZE", 3)
    monkeypatch.setattr(download, "DISK_CHECK_INTERVAL", 3)

    mock_http.return_value = response(200, b"abcdef", {"Content-Length": "6"})

    with patch.object(download.shutil, "disk_usage") as usage:
        usage.side_effect = [
            SimpleNamespace(free=download.MIN_FREE_SPACE + n)
            for n in (100, 100, 0)
        ]

        with pytest.raises(download.DiskSpaceError):
            download.download_mrf(
                "042012", "https://example.org/a.csv", "a.csv"
            )

    assert {path.name for path in tmp_path.iterdir()} == {"manifest.csv"}

def test_min_free_gb_option(mock_http, tmp_path):
    mock_http.side_effect = [
        response(200, b"abc", {"Content-Length": "3"}) for _ in range(2)
    ]

    with patch.object(download.shutil, "disk_usage") as usage:
        usage.return_value.free = 1_000_000_000

        with pytest.raises(download.DiskSpaceError):
            download.download_mrf(
                "042012", "https://example.org/a.csv", "a.csv"
            )

        path = download.download_mrf(
            "042012", "https://example.org/a.csv", "a.csv", min_free_gb=0.5
        )

    assert path.read_bytes() == b"abc"

def test_full_restart_reclaims_partial_before_reserving(mock_http, tmp_path, monkeypatch):
    url = 'https://example.org/a.csv'
    mock_http.side_effect = [response(200, b'123456', {'Content-Length': '10', 'ETag': '"old"', 'Accept-Ranges': 'bytes'}),
                             response(200, b'0123456789', {'Content-Length': '10'})]
    monkeypatch.setattr(download.shutil, 'disk_usage', lambda directory: SimpleNamespace(
        free=18 - sum(p.stat().st_size for p in directory.glob('*.part'))))
    with pytest.raises(ValueError, match='size mismatch'):
        download.download_file(url, tmp_path / 'a.csv', {}, 5)
    assert download.download_file(url, tmp_path / 'a.csv', {}, 5).read_bytes() == b'0123456789'


@pytest.mark.parametrize('interrupted', [False, True])
def test_unresumable_failure_removes_partial(mock_http, tmp_path, interrupted):
    reply = response(200, b'abc', {'Content-Length': '6'})
    if interrupted:
        def chunks(chunk_size):
            yield b'abc'
            raise requests.ConnectionError('connection lost')
        reply.iter_content = chunks
    mock_http.return_value = reply
    with pytest.raises((ValueError, requests.ConnectionError), match='connection lost|size mismatch'):
        download.download_file('https://example.org/a.csv', tmp_path / 'a.csv', {}, 0)
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize('case', ['unchanged', 'same200', 'changed', 'credentials', 'private', 'weak', 'auth_header', 'cookie', 'redirect', 'vary', 'query', 'set_cookie', 'no_store', 'no_links'])
def test_shared_representation_per_run(mock_http, tmp_path, monkeypatch, case):
    monkeypatch.delenv('GITHUB_ACTIONS', raising=False)
    url = 'https://example.org/prices.csv'
    if case == 'credentials':
        url = url.replace('example.org', 'reader:secret@example.org')
    if case == 'no_links':
        import errno
        def unavailable(path, source):
            raise OSError(errno.ENOTSUP, 'hard links unavailable')
        monkeypatch.setattr(type(tmp_path), 'hardlink_to', unavailable)
    if case == 'query':
        url += '?access=token'
    if case in ('auth_header', 'cookie'):
        sess = download.session()
        sess.headers['Authorization' if case == 'auth_header' else 'Cookie'] = 'private'
        monkeypatch.setattr(download, 'session', lambda: sess)
    monkeypatch.setattr(download, 'get_mrf_urls', lambda ccn: {url: 'csv'})
    def send(request, **kwargs):
        if mock_http.call_count == 1:
            reply = response(200, b'one', {'ETag': 'W/"1"' if case == 'weak' else '"1"',
                                          'Cache-Control': 'private' if case == 'private' else 'public'})
            if case == 'redirect':
                reply.history = [response(302, b'', {})]
            if case == 'set_cookie':
                reply.headers['Set-Cookie'] = 'session=value'
            if case == 'no_store':
                reply.headers['Cache-Control'] = 'no-store'
            if case == 'vary':
                reply.headers['Vary'] = '*'
            return reply
        conditional = request.headers.get('If-None-Match')
        if case in ('credentials', 'private', 'weak', 'auth_header', 'cookie', 'redirect', 'vary', 'query', 'set_cookie', 'no_store'):
            assert not conditional
        if case == 'same200':
            reply = response(200, b'one', {'ETag': '"1"'})
            def unnecessary_body(**kwargs):
                pytest.fail('downloaded a verified representation twice')
            reply.iter_content = unnecessary_body
            return reply
        if conditional == '"1"' and case in ('unchanged', 'no_links'):
            return response(304, b'', {'ETag': '"1"'})
        return response(200, b'two', {'ETag': '"2"'})
    mock_http.side_effect = send
    cli.main(['download', '--ccn', '001234', '001235', '--out', str(tmp_path)])
    with (tmp_path / 'manifest.csv').open() as f:
        rows = list(csv.DictReader(f))
    assert [r['ccn'] for r in rows] == ['001234', '001235']
    for row, content in zip(rows, [b'one', b'one' if case in ('unchanged', 'same200', 'no_links') else b'two']):
        path, = tmp_path.glob(row['ccn'] + '_*.csv')
        assert path.read_bytes() == content
        assert download.calculate_sha256(path) == row['sha256']


def test_shared_file_changed_during_validation_is_not_published(mock_http, tmp_path, monkeypatch):
    monkeypatch.delenv('GITHUB_ACTIONS', raising=False)
    url = 'https://example.org/a.csv'
    monkeypatch.setattr(download, 'get_mrf_urls', lambda ccn: {url: 'csv'})
    def send(request, **kwargs):
        if mock_http.call_count == 1:
            return response(200, b'one', {'ETag': '"1"'})
        (tmp_path / (download.hashlib.sha256(url.encode()).hexdigest() + '.etag')).write_text('"stale"')
        next(tmp_path.glob('000001_*.csv')).write_bytes(b'bad')
        return response(304, b'', {'ETag': '"1"'})
    mock_http.side_effect = send
    with pytest.raises(SystemExit):
        cli.main(['download', '--ccn', '000001', '000002', '--out', str(tmp_path)])
    assert not list(tmp_path.glob('000002_*.csv'))
    assert not list(tmp_path.glob('*.part'))
    assert not list(tmp_path.glob('*.etag'))


def test_excess_bytes_are_not_a_resumable_prefix(mock_http, tmp_path):
    mock_http.return_value = response(200, b'oversized', {
        'Content-Length': '3', 'ETag': '"1"', 'Accept-Ranges': 'bytes'})
    with pytest.raises(ValueError, match='size mismatch'):
        download.download_file('https://example.org/a.csv', tmp_path / 'a.csv', {}, 0)
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize('headers', [{}, {'ETag': '"1"', 'Vary': 'Accept-Encoding'}])
def test_unusable_conditional_response_retries_without_validator(mock_http, tmp_path, headers):
    url = 'https://example.org/prices.csv'
    shared = {}
    mock_http.side_effect = [response(200, b'one', {'ETag': '"1"'}),
                             response(304, b'', headers), response(200, b'two', {})]
    download.download_file(url, tmp_path / 'first.csv', {}, 0, shared)
    second = download.download_file(url, tmp_path / 'second.csv', {}, 0, shared)
    assert second.read_bytes() == b'two'
    assert [call.args[0].headers.get('If-None-Match') for call in mock_http.call_args_list] == [None, '"1"', None]
