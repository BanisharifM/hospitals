"""Keep a failed or partial download from replacing a committed data file with a much smaller one."""

from __future__ import annotations

import csv
import os
from functools import cached_property
from io import BytesIO, TextIOWrapper
from pathlib import Path
from shutil import copymode
from typing import TYPE_CHECKING, Iterable
from urllib.parse import urlsplit
from uuid import uuid4

if TYPE_CHECKING:
    import pandas as pd

MIN_SHARE = 0.8  # a new file must keep at least this share of the rows the old one had
FOUND_PERCENT = 90  # Lowest normal retention was 98.15%; Dec 15 retained 81.38%.
PRICE_URL_PERCENT = 90
HEAD_PERCENT = 90
MIN_COMMON_PERCENT = 50
MIN_HEALTHY_SHARE = 0.50  # Discovery history, Nov 15 to Dec 21, 2026: fresh health was 88.85 to 91.04 percent.
HTTP_PREFIXES = ("http://", "https://")
CSV_FIELD_LIMIT = 2**31 - 1  # The CSV limit must also fit a Windows C long.


def csv_target(path: Path) -> Path:
    target = path.resolve()
    if path.suffix.lower() != ".csv" or target.suffix.lower() != ".csv":
        raise SystemExit(f"{path}: pass an uncompressed .csv path")
    return target


def _corrupt_csv(path: Path, exc: Exception, *, required: bool = False) -> SystemExit:
    advice = ("Fix or restore it. The input must be readable even with HPTHUB_ALLOW_SHRINK=1."
              if required else "Fix or restore it or set HPTHUB_ALLOW_SHRINK=1.")
    return SystemExit(f"{path}: cannot parse committed CSV: {exc}. {advice}")


class PreviousCSV:
    """One disk read shared by the strict record counter and the pandas table parser."""

    def __init__(self, path: Path, *, required: bool = False):
        csv_target(path)
        self.path = path
        self.required = required

    @cached_property
    def _data(self) -> bytes:
        try:
            return self.path.read_bytes()
        except FileNotFoundError as exc:
            if self.required:
                raise _corrupt_csv(self.path, exc, required=True) from exc
            return b""

    @cached_property
    def frame(self) -> pd.DataFrame:
        import pandas as pd

        try:
            return pd.read_csv(BytesIO(self._data), dtype=str, keep_default_na=False)
        except pd.errors.EmptyDataError as exc:
            if not self.required:
                return pd.DataFrame()
            raise _corrupt_csv(self.path, exc, required=True) from exc
        except (OSError, UnicodeDecodeError, pd.errors.ParserError) as exc:
            if not self.required and shrink_allowed():
                return pd.DataFrame()
            raise _corrupt_csv(self.path, exc, required=self.required) from exc

    def count_rows(self) -> int:
        with TextIOWrapper(BytesIO(self._data), encoding="utf-8", newline="") as stream:
            return _count_records(self.path, stream)


def _count_records(path: Path, lines: Iterable[str]) -> int:
    limit = csv.field_size_limit(CSV_FIELD_LIMIT)
    try:
        return max(0, sum(1 for row in csv.reader(lines, strict=True) if row) - 1)
    except (csv.Error, UnicodeDecodeError) as exc:
        raise _corrupt_csv(path, exc) from exc
    finally:
        csv.field_size_limit(limit)


def count_rows(path: Path) -> int:
    """Data rows in a CSV file (the header is not counted)."""
    path = csv_target(path)
    if not path.exists():
        return 0
    with path.open(newline="", encoding="utf-8") as f:
        return _count_records(path, f)


def shrink_allowed() -> bool:
    return os.environ.get("HPTHUB_ALLOW_SHRINK") == "1"


def check_not_smaller(path: Path, new_rows: int, min_share: float = MIN_SHARE, *,
                      old_rows: int | None = None) -> None:
    """Stop the script, before it writes, when the new result is far smaller than the file on disk."""
    if shrink_allowed():
        return
    if old_rows is None:
        old_rows = count_rows(path)
    if old_rows and new_rows < old_rows * min_share:
        raise SystemExit(f"{path.name}: this run found {new_rows} rows but the committed file has {old_rows}. "
                         "Not overwriting it (a failed or partial download?). "
                         "Set HPTHUB_ALLOW_SHRINK=1 if the smaller result is correct.")


def _require_share(path: Path, old: int, new: int, percent: int, metric: str) -> None:
    if 100 * new < old * percent:
        raise SystemExit(f"{path.name}: this run kept {new}/{old} ({new / old:.1%}) of the previous {metric}, "
                         f"below {percent}%. "
                         "Not overwriting it (a failed or partial crawl?). "
                         "Set HPTHUB_ALLOW_SHRINK=1 if the smaller result is correct.")


def _found_count(frame: pd.DataFrame) -> int:
    if "found" not in frame:
        return 0
    return int(frame["found"].astype("string").str.strip().str.lower().eq("true").sum())


def check_found_floor(path: Path, previous: pd.DataFrame, current: pd.DataFrame) -> None:
    if not shrink_allowed() and "found" in previous:
        _require_share(path, _found_count(previous), _found_count(current), FOUND_PERCENT, "found domain count")


def price_url_key(value: object) -> str | None:
    if not isinstance(value, str) or not value.lower().startswith(HTTP_PREFIXES):
        return None
    try:
        parts = urlsplit(value)
        host = parts.hostname
        if not host:
            return None
    except ValueError:
        return None
    try:
        port = parts.port
    except ValueError:
        return value
    userinfo, at, hostport = parts.netloc.rpartition("@")
    authority = userinfo + at + (f"[{host.lower()}]" if hostport.startswith("[") else host.lower())
    if port not in (None, 443 if parts.scheme == "https" else 80):
        authority += f":{port}"
    # SplitResult does not distinguish absent delimiters from empty fields.
    query = "?" + parts.query if "?" in value.partition("#")[0] else ""
    fragment = "#" + parts.fragment if "#" in value else ""
    return f"{parts.scheme}://{authority}{parts.path}{query}{fragment}"


def _link_health(linked: pd.DataFrame) -> pd.Series:
    """One result per URL: true for healthy, false for failed, missing for not checked."""
    import pandas as pd  # The standalone row guard scripts do not install pandas.

    urls = linked.reindex(columns=["mrf_url", "mrf_http_status", "mrf_error"])
    keys = urls["mrf_url"].map(price_url_key)
    status = pd.to_numeric(urls["mrf_http_status"], errors="coerce")
    checked = status.notna() | urls["mrf_error"].astype("string").fillna("").ne("")
    healthy = status.between(100, 400, inclusive="left").fillna(False).astype("boolean").where(checked)
    # A URL is healthy only if every observation is healthy.
    return healthy.groupby(keys, sort=False).all(skipna=False)


def check_price_floors(path: Path, previous: pd.DataFrame, current: pd.DataFrame, *, head: bool) -> None:
    if shrink_allowed():
        return
    if "mrf_url" in previous:
        old = int(previous["mrf_url"].map(price_url_key).count())
        new = int(current["mrf_url"].map(price_url_key).count()) if "mrf_url" in current else 0
        _require_share(path, old, new, PRICE_URL_PERCENT, "rows with a price URL")
    if not head:
        return
    fresh = _link_health(current).fillna(False)
    if fresh.empty:
        return
    healthy = int(fresh.sum())
    # Even an already unhealthy file needs an explicit override to publish below the floor.
    if healthy < len(fresh) * MIN_HEALTHY_SHARE:
        raise SystemExit(f"{path.name}: healthy link share is {healthy}/{len(fresh)} ({healthy / len(fresh):.1%}), "
                         f"below {MIN_HEALTHY_SHARE:.0%}. Not overwriting it. "
                         "If the committed file is already this unhealthy, set HPTHUB_ALLOW_SHRINK=1 once.")
    baseline = _link_health(previous).dropna()
    common = baseline.index.intersection(fresh.index)
    if 100 * len(common) >= len(fresh) * MIN_COMMON_PERCENT:
        _require_share(path, int(baseline.loc[common].sum()), int(fresh.loc[common].sum()),
                       HEAD_PERCENT, "healthy link share on previously checked URLs")


def replace_all(frames: list[tuple[Path, pd.DataFrame]]) -> None:
    """Stage all CSVs first; the ordered renames are not atomic together."""
    targets = {}
    for path, frame in frames:
        target = csv_target(path)
        if target in targets:
            raise SystemExit(f"Multiple output paths resolve to the same file: {target}")
        targets[target] = frame
    staged = []
    try:
        for path, frame in targets.items():
            temp_path = path.with_name(f".{path.name}.{uuid4().hex}.tmp")
            with temp_path.open("x", encoding="utf-8", newline="") as temp:
                staged.append((temp_path, path))
                if path.exists():
                    copymode(path, temp_path)
                frame.to_csv(temp, index=False)
                temp.flush()
                os.fsync(temp.fileno())
        for temp_path, path in staged:
            os.replace(temp_path, path)
    finally:
        for temp_path, _ in staged:
            temp_path.unlink(missing_ok=True)
