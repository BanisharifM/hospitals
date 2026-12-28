import re
import time
import hashlib
import csv
from pathlib import Path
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

class DiskSpaceError(ValueError):
    pass

def check_disk_space(directory, required_bytes=0, min_free_space=MIN_FREE_SPACE):
    free_space = shutil.disk_usage(directory).free

    if free_space < required_bytes + min_free_space:
        raise DiskSpaceError("Insufficient disk space for download")

    return free_space - min_free_space

def write_chunks(file, chunks, directory, record, digest, min_free_space):
    remaining = 0

    for chunk in chunks:
        if not chunk:
            continue

        if len(chunk) > remaining:
            available = check_disk_space(directory, len(chunk), min_free_space)
            remaining = min(available, DISK_CHECK_INTERVAL)

        file.write(chunk)
        digest.update(chunk)
        remaining -= len(chunk)
        record["bytes"] = file.tell()

def get_mrf_url_groups(ccns, catalog=None):
    groups = {ccn: {} for ccn in ccns}
    path = Path(catalog) if catalog is not None else MRF_FILE
    with path.open(encoding="utf-8-sig", newline="") as file:
        reader = csv.DictReader(file)
        missing = {"ccn", "match_status", "mrf_url", "mrf_format"}.difference(reader.fieldnames or ())
        if missing:
            raise ValueError(f"{path}: missing columns: {', '.join(sorted(missing))}")
        for row in reader:
            urls = groups.get(row["ccn"])
            if urls is None or not row["match_status"].startswith("matched"):
                continue
            url = row["mrf_url"].strip()
            if url and url not in urls:
                urls[url] = row["mrf_format"].strip().lower()
    return groups


def get_mrf_urls(ccn):
    return get_mrf_url_groups([ccn])[ccn]


def file_digest(path):
    digest = hashlib.sha256()
    with path.open("rb") as file:
        for chunk in iter(lambda: file.read(CHUNK_SIZE), b""):
            digest.update(chunk)
    return digest


def calculate_sha256(path):
    return file_digest(path).hexdigest()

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

        if size > 0 and re.fullmatch(r'"[\x21\x23-\x7e\x80-\xff]+"', etag):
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
    digest = hashlib.sha256()
    raw = response.raw
    raw.decode_content = False

    try:
        with gzip.GzipFile(fileobj=raw, mode="rb") as source:
            with temporary.open("wb") as file:
                chunks = iter(lambda: source.read(CHUNK_SIZE), b"")
                write_chunks(
                    file, chunks, destination.parent, record, digest, min_free_space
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
    record["sha256"] = digest.hexdigest()

    return destination


def download_file(url, destination, record, min_free_space=MIN_FREE_SPACE):
    directory = destination.parent
    directory.mkdir(parents=True, exist_ok=True)
    url_hash = hashlib.sha256(url.encode()).hexdigest()

    temporary = directory / f"{url_hash}.part"
    etag_file = directory / f"{url_hash}.etag"

    try:
        return _transfer(
            url, destination, temporary, etag_file, record, min_free_space
        )
    except DiskSpaceError:

        if not etag_file.exists():
            temporary.unlink(missing_ok=True)
        raise

def _transfer(url, destination, temporary, etag_file, record, min_free_space):
    headers = get_resume_headers(temporary, etag_file)

    with session() as client:
        with client.get(url, stream=True, timeout=60, headers=headers) as response:
            status = response.status_code
            record["http_status"] = status

            if status == 416:
                etag_file.unlink(missing_ok=True)

            response.raise_for_status()

            h = response.headers

            if "html" in h.get("Content-Type", "").lower():
                raise ValueError("Received HTML instead of an MRF")

            content_length = h.get("Content-Length")

            required_bytes = (
                int(content_length) if content_length is not None else 0
            )

            check_disk_space(destination.parent, required_bytes, min_free_space)

            encoding = h.get("Content-Encoding", "identity").lower().strip()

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

                digest = file_digest(temporary)
                mode = "ab"

            elif status == 200:
                expected_size = h.get("Content-Length")
                etag_file.unlink(missing_ok=True)
                digest = hashlib.sha256()
                mode = "wb"

            else:
                raise ValueError(f"Unexpected HTTP status {status}")

            with temporary.open(mode) as file:
                if mode == "wb" and h.get("Accept-Ranges","").lower() == "bytes":
                    etag = h.get("ETag", "")

                    if re.fullmatch(r'"[\x21\x23-\x7e\x80-\xff]+"', etag):
                        etag_file.write_text(etag)

                chunks = response.iter_content(chunk_size=CHUNK_SIZE)
                write_chunks(file, chunks, destination.parent, record, digest, min_free_space)

    actual_size = temporary.stat().st_size

    if actual_size == 0:
        raise ValueError("Downloaded file is empty")

    if expected_size is not None and actual_size != int(expected_size):
        raise ValueError("Downloaded file size mismatch")

    if destination.suffix == ".zip" and not zipfile.is_zipfile(temporary):
        etag_file.unlink(missing_ok=True)
        raise ValueError("Invalid ZIP archive")

    temporary.replace(destination)
    record["sha256"] = digest.hexdigest()
    etag_file.unlink(missing_ok=True)

    return destination

def download_mrf(ccn, url, filename, *, out=None, min_free_gb=None):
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
        return download_file(url, destination, record, min_free_space)

    except Exception as error:
        record["error"] = str(error)

        if getattr(error, "response", None) is not None:
            record["http_status"] = error.response.status_code

        raise

    finally:
        record["seconds"] = round(time.perf_counter() - start, 3)
        write_manifest(record)