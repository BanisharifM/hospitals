import re
import time
import hashlib
import csv
import errno
import logging
from pathlib import Path
from urllib.parse import urlsplit

from requests import Request
from .http import session

import shutil

import gzip
import zipfile
import zlib
from urllib3.exceptions import HTTPError

ROOT = Path(__file__).resolve().parent.parent
MRF_FILE = ROOT / "data" / "discovery" / "hospital_mrfs.csv"
DOWNLOAD_DIR = Path.home() / "hospital-downloads"
MIN_FREE_SPACE = 5_000_000_000
DISK_CHECK_INTERVAL = 1_000_000_000
CHUNK_SIZE = 1024 * 1024

FIELDS = [
    "ccn",
    "mrf_url",
    "path",
    "bytes",
    "sha256",
    "http_status",
    "seconds",
    "error",
]

STRONG_ETAG = re.compile(r'"[\x21\x23-\x7e\x80-\xff]+"')


class DiskSpaceError(ValueError):
    pass

def check_disk_space(directory, required_bytes=0, min_free_space=MIN_FREE_SPACE):
    free_space = shutil.disk_usage(directory).free

    if free_space < required_bytes + min_free_space:
        raise DiskSpaceError("Insufficient disk space for download")

    return free_space - min_free_space

def write_chunks(file, chunks, directory, record, min_free_space=MIN_FREE_SPACE):
    remaining = 0

    for chunk in chunks:
        if not chunk:
            continue

        if len(chunk) > remaining:
            available = check_disk_space(directory, len(chunk), min_free_space)
            remaining = min(available, DISK_CHECK_INTERVAL)

        file.write(chunk)
        remaining -= len(chunk)
        record["bytes"] = file.tell()

def get_mrf_urls(ccn):
    urls = {}

    with MRF_FILE.open(encoding="utf-8-sig", newline="") as file:
        reader = csv.DictReader(file)

        for row in reader:
            if row["ccn"] != ccn:
                continue

            if not row["match_status"].startswith("matched"):
                continue

            url = row["mrf_url"].strip()

            if url and url not in urls:
                urls[url] = row["mrf_format"].strip().lower()

    return urls

def calculate_sha256(path):
    sha256 = hashlib.sha256()

    with path.open("rb") as file:
        for chunk in iter(lambda: file.read(CHUNK_SIZE), b""):
            sha256.update(chunk)

    return sha256.hexdigest()

def write_manifest(record):
    manifest = Path(record["path"]).parent / "manifest.csv"
    manifest.parent.mkdir(parents=True, exist_ok=True)

    new_file = not manifest.exists() or manifest.stat().st_size == 0

    with manifest.open("a", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=FIELDS)

        if new_file:
            writer.writeheader()

        writer.writerow(record)

def is_downloaded(url, destination):
    manifest = destination.parent / "manifest.csv"

    if not destination.exists() or not manifest.exists():
        return False

    saved_hash = None

    with manifest.open(encoding="utf-8", newline="") as file:
        reader = csv.DictReader(file)

        for row in reader:
            if (
                row["mrf_url"] == url
                and row["path"] == str(destination)
                and row["sha256"]
                and not row["error"]
            ):
                saved_hash = row["sha256"]

    if not saved_hash:
        return False

    return calculate_sha256(destination) == saved_hash

def get_resume_headers(temporary, etag_file):
    headers = {"Accept-Encoding": "identity"}

    if temporary.exists() and etag_file.exists():
        size = temporary.stat().st_size
        etag = etag_file.read_text().strip()

        if size > 0 and STRONG_ETAG.fullmatch(etag):
            headers["Range"] = f"bytes={size}-"
            headers["If-Range"] = etag

    return headers

def validate_partial_response(response, offset, expected_etag):
    content_range = response.headers.get("Content-Range","")
    etag = response.headers.get("Etag","")

    match = re.fullmatch(r"bytes (\d+)-(\d+)/(\d+)", content_range)

    if not match:
        raise ValueError("Invalid Content_Range header")

    start, end, total = map(int, match.groups())

    if start != offset:
        raise ValueError("Incorrect resume position")

    if end != total -1 or start > end:
        raise ValueError("Unexpected byte range")

    if etag != expected_etag:
        raise ValueError("Remote file has changed or cannot be verified")

    content_length = response.headers.get("Content-Length")

    if content_length is not None:
        if int(content_length) != total - offset:
            raise ValueError("Partial download size mismatch")

    return total

def save_gzip(response, temporary, destination, record, min_free_space=MIN_FREE_SPACE):
    raw = response.raw
    raw.decode_content = False

    try:
        with gzip.GzipFile(fileobj=raw, mode="rb") as source:
            with temporary.open("wb") as file:
                chunks = iter(lambda: source.read(CHUNK_SIZE), b"")
                write_chunks(
                    file, chunks, destination.parent, record, min_free_space
                )

    except (EOFError, zlib.error, HTTPError) as error:
        raise ValueError("Incomplete or invalid gzip transfer") from error

    length = response.headers.get("Content-Length")

    if length is not None and raw.tell() != int(length):
        raise ValueError("Compressed transfer size mismatch")

    if not temporary.stat().st_size:
        raise ValueError("Empty gzip payload")

    if destination.suffix == ".zip" and not zipfile.is_zipfile(temporary):
        raise ValueError("Expected a ZIP inside the gzip response")

    temporary.replace(destination)

    return destination


def download_file(url, destination, record, min_free_space=MIN_FREE_SPACE, shared=None):
    directory = destination.parent
    directory.mkdir(parents=True, exist_ok=True)
    url_hash = hashlib.sha256(url.encode()).hexdigest()

    temporary = directory / f"{url_hash}.part"
    etag_file = directory / f"{url_hash}.etag"

    try:
        return _transfer(
            url, destination, temporary, etag_file, record, min_free_space, shared
        )
    except Exception:
        try:
            if "Range" not in get_resume_headers(temporary, etag_file):
                etag_file.unlink(missing_ok=True)
                temporary.unlink(missing_ok=True)
        except (OSError, UnicodeError) as error:
            logging.warning("Could not clean up %s: %s", temporary, error)
        raise

def _transfer(url, destination, temporary, etag_file, record, min_free_space, shared):
    headers = get_resume_headers(temporary, etag_file)
    key = (url, destination.suffix)
    with session() as client:
        public = shared is not None and not urlsplit(url).query and urlsplit(url).username is None
        if public:
            prepared = client.prepare_request(Request("GET", url))
            public = not any(h in prepared.headers for h in ("Authorization", "Cookie", "Proxy-Authorization"))
        prior = shared.get(key) if public and "Range" not in headers else None
        if prior and prior[1].is_file():
            headers["If-None-Match"] = prior[0]
        with client.get(url, stream=True, timeout=60, headers=headers) as response:
            status = response.status_code
            record["http_status"] = status

            if status == 416:
                etag_file.unlink(missing_ok=True)

            response.raise_for_status()

            h = response.headers

            public = (public and not response.history and not h.get("Set-Cookie") and not h.get("Vary")
                      and not re.search(r"private|no-store", h.get("Cache-Control", ""), re.I))
            etag = h.get("ETag", "")
            encoding = h.get("Content-Encoding", "identity").lower().strip()
            html = "html" in h.get("Content-Type", "").lower()
            reuse = (public and prior and status in (200, 304) and headers.get("If-None-Match") == etag
                     and encoding == "identity" and not html)
            if status == 304 and "If-None-Match" in headers and not reuse:
                response.close()
                return _transfer(url, destination, temporary, etag_file, record, min_free_space, None)
            if html:
                raise ValueError("Received HTML instead of an MRF")

            if reuse:
                etag_file.unlink(missing_ok=True)
                temporary.unlink(missing_ok=True)
                try:
                    temporary.hardlink_to(prior[1])
                except OSError as error:
                    if error.errno not in (errno.ENOTSUP, errno.EPERM, errno.EXDEV, errno.ENOSYS):
                        raise
                    check_disk_space(destination.parent, prior[1].stat().st_size, min_free_space)
                    with prior[1].open("rb") as source, temporary.open("wb") as target:
                        write_chunks(target, iter(lambda: source.read(CHUNK_SIZE), b""),
                                     destination.parent, record, min_free_space)
                if calculate_sha256(temporary) != prior[2]:
                    raise ValueError("Shared download no longer matches its recorded hash")
                temporary.replace(destination)
                record["sha256"] = prior[2]
                return destination

            content_length = h.get("Content-Length")

            required_bytes = (
                int(content_length) if content_length is not None else 0
            )

            if status == 200:
                etag_file.unlink(missing_ok=True)
                temporary.unlink(missing_ok=True)
            check_disk_space(destination.parent, required_bytes, min_free_space)

            if encoding != "identity":
                etag_file.unlink(missing_ok=True)

                if encoding == "gzip" and status == 200:
                    return save_gzip(
                        response, temporary, destination, record, min_free_space
                    )

                raise ValueError(
                    f"Unsupported encoding {encoding} for HTTP {status}"
                )

            if status == 206 and "Range" in headers:
                try:
                    expected_size = validate_partial_response(
                        response, temporary.stat().st_size, headers["If-Range"]
                    )
                except ValueError:
                    etag_file.unlink(missing_ok=True)
                    raise

                mode = "ab"

            elif status == 200:
                expected_size = h.get("Content-Length")
                mode = "wb"

            else:
                raise ValueError(f"Unexpected HTTP status {status}")

            with temporary.open(mode) as file:
                if mode == "wb" and h.get("Accept-Ranges","").lower() == "bytes":
                    if STRONG_ETAG.fullmatch(etag):
                        etag_file.write_text(etag)

                chunks = response.iter_content(chunk_size=CHUNK_SIZE)
                write_chunks(file, chunks, destination.parent, record, min_free_space)

    actual_size = temporary.stat().st_size

    if actual_size == 0:
        raise ValueError("Downloaded file is empty")

    if expected_size is not None and actual_size != int(expected_size):
        if actual_size > int(expected_size):
            etag_file.unlink(missing_ok=True)
        raise ValueError("Downloaded file size mismatch")

    if destination.suffix == ".zip" and not zipfile.is_zipfile(temporary):
        etag_file.unlink(missing_ok=True)
        raise ValueError("Invalid ZIP archive")

    temporary.replace(destination)
    etag_file.unlink(missing_ok=True)

    if public and status == 200 and STRONG_ETAG.fullmatch(etag):
        record["sha256"] = calculate_sha256(destination)
        shared[key] = (etag, destination, record["sha256"])
    return destination

def download_mrf(ccn, url, filename, *, out=None, min_free_gb=None, shared=None):
    directory = DOWNLOAD_DIR if out is None else Path(out).expanduser().resolve()
    destination = directory / filename
    min_free_space = (
        MIN_FREE_SPACE if min_free_gb is None else int(min_free_gb * 1_000_000_000)
    )

    if is_downloaded(url, destination):
        print(f"Skipping verified file: {filename}")
        return destination

    start = time.perf_counter()

    record = {
        "ccn": ccn,
        "mrf_url": url,
        "path": str(destination),
        "bytes": 0,
        "sha256": "",
        "http_status": "",
        "seconds": 0,
        "error": "",
    }

    try:

        path = download_file(url, destination, record, min_free_space, shared)

        record["bytes"] = path.stat().st_size
        if not record["sha256"]:
            record["sha256"] = calculate_sha256(path)

        return path

    except Exception as error:
        record["error"] = str(error)

        if getattr(error, "response", None) is not None:
            record["http_status"] = error.response.status_code

        raise

    finally:
        record["seconds"] = round(time.perf_counter() - start, 3)
        write_manifest(record)