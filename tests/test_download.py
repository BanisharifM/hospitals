import hashlib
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

    assert download.get_mrf_url_groups(["042012"], str(catalog))["042012"] == download.get_mrf_urls("042012")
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

def test_resume_partial_file(mock_http, monkeypatch):
    monkeypatch.setattr(download, "calculate_sha256", lambda path: pytest.fail("reread completed file"))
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
    with (path.parent / "manifest.csv").open() as f:
        assert list(csv.DictReader(f))[-1]["sha256"] == hashlib.sha256(b"abcdef").hexdigest()

def test_gzip_preserves_zip(mock_http, monkeypatch):
    monkeypatch.setattr(download, "calculate_sha256", lambda path: pytest.fail("reread completed file"))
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
    with (path.parent / "manifest.csv").open() as f:
        assert next(csv.DictReader(f))["sha256"] == hashlib.sha256(original).hexdigest()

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
    assert next(tmp_path.glob("*.part")).read_bytes() == b"abc"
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
        download, "get_mrf_url_groups", lambda ccns, catalog: {c: {url: "csv"} for c in ccns}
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
    monkeypatch.setattr(download, "get_mrf_url_groups", lambda ccns, catalog: {c: {url: "csv"} for c in ccns})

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

def test_cli_selects_in_argument_order_from_one_catalog_scan(tmp_path, capsys):
    catalog = tmp_path / "catalog.csv"
    catalog.write_text("ccn,match_status,mrf_url,mrf_format\n"
                       "A,matched,a,json\nB,matched,b,csv\nA,matched-manual,c,csv\nA,matched,a,zip\n")
    with patch.object(download.csv, "DictReader", wraps=csv.DictReader) as scans:
        with pytest.raises(SystemExit) as exc:
            cli.main(["download", "--catalog", str(catalog), "--dry-run", "--ccn", "B", "C", "A", "B"])
    assert exc.value.code == 1
    assert capsys.readouterr().out.splitlines() == ["B: b", "C: No matching MRF found", "A: a", "A: c"]
    assert scans.call_count == 1


def test_missing_catalog_explains_how_to_supply_it(tmp_path, monkeypatch):
    monkeypatch.setattr(download, "MRF_FILE", tmp_path / "missing.csv")
    with pytest.raises(SystemExit, match=r"missing.csv.*--catalog"):
        cli.main(["download", "--dry-run", "--ccn", "A"])


@pytest.mark.parametrize("directory", [True, False])
def test_cli_reports_unusable_catalog(tmp_path, directory):
    path = tmp_path / "custom.csv"
    if directory:
        path.mkdir()
    else:
        path.write_text("ccn,mrf_url,mrf_format\nA,url,csv\n")
    with pytest.raises(SystemExit) as exc:
        cli.main(["download", "--catalog", str(path), "--dry-run", "--ccn", "A"])
    assert str(path) in str(exc.value) and "--catalog" in str(exc.value)
    if not directory:
        assert "match_status" in str(exc.value)
