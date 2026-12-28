"""Parse the CMS `cms-hpt.txt` discovery file.

Since January 1, 2024 (45 CFR 180.50(d)(6)) every hospital must publish a
plain-text file at the root of its public website
(``https://<domain>/cms-hpt.txt``) that lists one block per hospital
location::

    location-name: West Mercy Hospital
    source-page-url: https://westmercy.org/price-transparency
    mrf-url: https://westmercy.org/files/12-3456789_west-mercy_standardcharges.csv
    contact-name: Jane Doe
    contact-email: jane.doe@westmercy.org

Blocks are separated by blank lines. A repeated key also starts the next block. A file
that puts a blank line after most fields is read by key order instead (a field that
comes earlier than the previous one starts a new block), and a line that holds three or
more fields in the CMS order is split. Real-world files are messy, so the parser
is lenient: keys are case-insensitive, separators may be ``:`` or ``=``, and
BOMs / CRLF / stray HTML are tolerated or flagged.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field, asdict
from urllib.parse import unquote, urlsplit

KNOWN_KEYS = ("location-name", "source-page-url", "mrf-url", "contact-name", "contact-email")
REQUIRED_KEYS = ("location-name", "source-page-url", "mrf-url", "contact-name", "contact-email")

_KEY_ALIASES = {
    "location_name": "location-name",
    "locationname": "location-name",
    "location": "location-name",
    "hospital_location_name": "location-name",
    "source_page_url": "source-page-url",
    "sourcepageurl": "source-page-url",
    "source-page": "source-page-url",
    "mrf_url": "mrf-url",
    "mrfurl": "mrf-url",
    "mrf": "mrf-url",
    "contact_name": "contact-name",
    "contactname": "contact-name",
    "contact_email": "contact-email",
    "contactemail": "contact-email",
}

_LINE_RE = re.compile(r"^\s*([A-Za-z_\- ]{2,40}?)\s*[:=]\s*(.*?)\s*$")


_LABEL = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
# a host (two or more labels, ASCII or punycode) with an optional port and an optional path, query or fragment
_SCHEMELESS = re.compile(
    rf"(?:{_LABEL}\.)+(?P<tld>[a-z]{{2,24}}|xn--[a-z0-9-]{{1,59}})(?::(?P<port>\d{{1,5}}))?(?P<rest>[/?#]\S*)?",
    re.I | re.A,
)
_MISTYPED_SCHEME = re.compile(r"(https?):/{0,2}(?=\w)(.*)", re.I | re.S | re.A)
# a bare "readme.md" or "prices.csv" is a file name, not a website
_FILE_EXTENSIONS = frozenset({
    "csv", "json", "zip", "xlsx", "xlsm", "xls", "xml", "txt", "gz", "pdf", "doc", "docx", "htm", "html", "md",
    "aspx", "ashx", "asp", "jsp", "cfm", "php",
})


def _is_host_and_path(value: str) -> bool:
    m = _SCHEMELESS.fullmatch(value)
    if not m:
        return False
    if m.group("port") and not 1 <= int(m.group("port")) <= 65535:
        return False
    rest = m.group("rest") or ""
    return rest.startswith("/") or m.group("tld").lower() not in _FILE_EXTENSIONS


def _has_host(url: str) -> bool:
    try:
        return bool(urlsplit(url).hostname)
    except ValueError:  # e.g. an unbalanced [ in the host
        return False


def _web_url(value: str, key: str, issues: list[str]) -> str:
    """Return a link the website can safely render, or "".

    Only http(s) links come out. A host with a path (``www.a.org/prices``) gets ``https://``,
    ``https:www.a.org`` is repaired, and everything else (``javascript:``, ``data:``, relative paths,
    control characters, a bare ``https://``) is dropped, because the site renders these as links."""
    if not value:
        return value
    if any(unicodedata.category(c) in ("Cc", "Cf") for c in value):  # control and invisible formatting characters
        issues.append(f"{key} contains control characters; dropped {value[:80]!r}")
        return ""
    scheme, sep, _ = value.partition("://")
    if sep and scheme.lower() in ("http", "https"):
        if _has_host(value):
            return value
        issues.append(f"{key} has no host; dropped {value[:80]!r}")
        return ""
    mistyped = _MISTYPED_SCHEME.fullmatch(value)
    if mistyped and _is_host_and_path(mistyped.group(2)):
        issues.append(f"{key} had a malformed scheme; repaired")
        return f"{mistyped.group(1).lower()}://{mistyped.group(2)}"
    if _is_host_and_path(value):
        issues.append(f"{key} had no scheme; https:// assumed")
        return "https://" + value
    issues.append(f"{key} is not an http(s) link; dropped {value[:80]!r}")
    return ""


_EMAIL = re.compile(r"[\w.%+'-]+@[\w-]+(?:\.[\w-]+)+")


def scrub_emails(text: str) -> str:
    """An email address can reach a published field by accident (a contact on the same line as a location name, a
    dropped value quoted in an issue), so no published field keeps one."""
    return _EMAIL.sub("[email removed]", text)


# Email-security services rewrite the links in an email they scan. A hospital that copies its price-file link out of such
# an email lists the wrapper in its cms-hpt.txt, and the wrapper can carry the address of the person it was sent to (#101).
_WRAPPED_TARGET_PARAM = {"safelinks.protection.outlook.com": "url", "linkprotect.cudasvc.com": "a"}
_ONE_SLASH_SCHEME = re.compile(r"^(https?):/(?!/)", re.I)


def _query_value(query: str, key: str) -> str:
    for pair in query.split("&"):
        k, _, v = pair.partition("=")
        if k.removeprefix("amp;") == key:  # a link copied out of HTML can keep "&amp;"
            return unquote(v)
    return ""


def _wrapped_target(url: str) -> str:
    try:
        parts = urlsplit(url)
        host = (parts.hostname or "").lower()
    except ValueError:
        return ""
    for wrapper, key in _WRAPPED_TARGET_PARAM.items():
        if host == wrapper or host.endswith("." + wrapper):
            return _query_value(parts.query, key)
    if (host == "trendmicro.com" or host.endswith(".trendmicro.com")) and parts.path.startswith("/wis/clicktime"):
        return _query_value(parts.query, "url")
    if host == "urldefense.proofpoint.com" and parts.path.startswith("/v2/url"):
        u = _query_value(parts.query, "u")
        return unquote(u.replace("-", "%").replace("_", "/")) if u else ""
    if host == "urldefense.com" and parts.path.startswith("/v3/__"):
        rest = url.split("/v3/__", 1)[1]
        if "__;" not in rest:
            return ""
        inner = rest.split("__;", 1)[0]
        if "*" in inner:  # a "*" stands for a character encoded in the tail; leave those wrapped
            return ""
        return _ONE_SLASH_SCHEME.sub(r"\1://", inner)
    return ""


def unwrap_link(url: str) -> str:
    """https://nam02.safelinks.protection.outlook.com/?url=https%3A%2F%2Fa.org%2Ff.csv&data=... -> https://a.org/f.csv.

    Microsoft SafeLinks, Barracuda, Trend Micro and Proofpoint links are replaced by the link they wrap, so the site links
    to (and the crawl checks) the hospital's own file. A wrapper whose target cannot be read, such as Mimecast's, is kept,
    and so is one whose target would not pass the same checks as any other link (control characters, no host, not http)."""
    for _ in range(3):  # a wrapped wrapper
        target = _wrapped_target(url)
        rejected: list[str] = []
        if not target or _web_url(target, "wrapped link", rejected) != target or rejected:
            break
        url = target
    return url


def drop_email_params(url: str) -> str:
    """https://a.org/f.csv?x=1&to=jane%40a.org -> https://a.org/f.csv?x=1: a query or fragment part that holds an email
    address, even percent-encoded (%40 for @), is not published. An @ in the path is left alone (#126)."""
    try:
        parts = urlsplit(url)
    except ValueError:
        return url

    def keep(text: str) -> str:
        return "&".join(p for p in text.split("&") if not _EMAIL.search(unquote(unquote(p))))

    query, fragment = keep(parts.query), keep(parts.fragment)
    return url if (query, fragment) == (parts.query, parts.fragment) else parts._replace(query=query, fragment=fragment).geturl()


_CONTACT_LABEL = re.compile(r"\s*\bcontact[-_ ]?(?:name|email)\s*:.*$", re.I | re.S)


def strip_contact(text: str) -> str:
    """A line that lists only two keys is not split, so "West Mercy contact-name: Jane Doe" can end up as one location name:
    everything from the contact label on is dropped from what is published."""
    return _CONTACT_LABEL.sub("", text)


def strip_userinfo(url: str) -> str:
    """https://jane@a.org/x -> https://a.org/x: the part before the @ in a link's host is a login, and can be a person's address."""
    parts = urlsplit(url)
    return parts._replace(netloc=parts.netloc.rsplit("@", 1)[1]).geturl() if "@" in parts.netloc else url


@dataclass
class HptEntry:
    location_name: str = ""
    source_page_url: str = ""
    mrf_url: str = ""
    contact_name: str = ""
    contact_email: str = ""
    issues: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        """The published row. Staff names and emails are not part of it, only whether the entry names a contact."""
        d = asdict(self)
        name, email = d.pop("contact_name"), d.pop("contact_email")
        d["has_contact"] = bool(name and email)
        d["issues"] = "; ".join(self.issues)
        d["location_name"] = strip_contact(d["location_name"])
        for k in ("source_page_url", "mrf_url"):
            d[k] = drop_email_params(strip_userinfo(d[k]))  # a link keeps its path (an "@" there is not an address)
        return {k: scrub_emails(v) if isinstance(v, str) and k not in ("source_page_url", "mrf_url") else v for k, v in d.items()}


@dataclass
class HptFile:
    entries: list[HptEntry]
    issues: list[str]

    @property
    def ok(self) -> bool:
        return bool(self.entries) and not any(i.startswith("fatal") for i in self.issues)


_INLINE_KEY = re.compile(
    r"(?<!\S)(location[-_ ]?name|source[-_ ]?page[-_ ]?url|mrf[-_ ]?url|contact[-_ ]?name|contact[-_ ]?email)\s*:",
    re.I,
)


# A line is split into fields only when it holds at least this many keys, in the CMS order, so a value that
# happens to contain text like "contact email:" stays whole.
_INLINE_MIN_KEYS = 3
# A file is "double spaced" when at least this share of its field lines is followed by a blank line.
# Normally spaced files stay under one half, because only the last field of an entry is followed by one.
_DOUBLE_SPACED_SHARE = 0.6


def _value(raw: str, more_follows: bool) -> str:
    value = raw.strip()
    return value.rstrip(";,|").rstrip() if more_follows else value


def _fields(line: str) -> list[tuple[str, str]]:
    """The (key, value) pairs on one line: normally one, but some files put every field on one line."""
    # Dash substitution preserves offsets, so values can be sliced from the original line.
    key_line = re.sub(r"[\u2010-\u2015]", "-", line)
    # _INLINE_KEY accepts more spellings than _norm_key resolves ("source pageurl:"); those are not keys
    hits = [h for h in _INLINE_KEY.finditer(key_line) if _norm_key(h.group(1))]
    order = [KNOWN_KEYS.index(_norm_key(h.group(1))) for h in hits]
    # a one-line entry lists its keys in the CMS order, so key-like words inside a value do not qualify
    if len(hits) >= _INLINE_MIN_KEYS and order == sorted(set(order)) and hits[0].start() == 0:
        ends = [h.start() for h in hits[1:]] + [len(line)]
        # a ; , or | between two fields is a separator, not part of the value
        return [(h.group(1), _value(line[h.end():end], end < len(line))) for h, end in zip(hits, ends)]
    m = _LINE_RE.match(key_line)
    return [(m.group(1), line[m.start(2):m.end(2)])] if m else []


def _norm_key(raw: str) -> str | None:
    # any run of spaces, hyphens and underscores between the words counts as one hyphen ("contact -name")
    k = re.sub(r"[\s_-]+", "-", raw.strip().lower())
    if k in KNOWN_KEYS:
        return k
    return _KEY_ALIASES.get(k) or _KEY_ALIASES.get(k.replace("-", "_"))


def _is_double_spaced(lines: list[str]) -> bool:
    """True when nearly every field is followed by a blank line (blank lines then say nothing about entries)."""
    field_lines = [i for i, line in enumerate(lines) if line and not line.startswith("#") and _fields(line)]
    if len(field_lines) < 2:
        return False
    blank_after = sum(1 for i in field_lines[:-1] if i + 1 < len(lines) and not lines[i + 1])
    return blank_after / (len(field_lines) - 1) >= _DOUBLE_SPACED_SHARE


def parse(text: str) -> HptFile:
    issues: list[str] = []
    text = text.replace("\x00", "")
    text = re.sub("[\u200b\u200c\u200d\u2060\ufeff]", "", text).replace("\u00a0", " ")
    head = text[:2000].lower()
    if "<html" in head or "<!doctype" in head:
        return HptFile([], ["fatal: response is HTML, not a cms-hpt.txt file"])

    entries: list[HptEntry] = []
    cur: dict[str, str] = {}

    contact_keys = {"contact-name", "contact-email"}
    contact_first = False  # the file starts with a contact-only block: then contacts are not split off the entry before

    def flush():
        nonlocal contact_first
        if not cur:
            return
        previous = entries[-1] if entries else None
        if set(cur) <= contact_keys and not entries:
            contact_first = True
        if set(cur) <= contact_keys and previous and not contact_first and not (previous.contact_name or previous.contact_email):
            # a blank line split the contact off its entry (the files seen so far, such as Bournewood, always put it
            # after the entry): it belongs to the entry before it
            previous.contact_name, previous.contact_email = cur.get("contact-name", ""), cur.get("contact-email", "")
            previous.issues = [i for i in previous.issues if i not in ("missing contact-name", "missing contact-email")]
            previous.issues += [f"missing {k}" for k in ("contact-name", "contact-email") if not cur.get(k)]
        else:
            e = HptEntry(
                location_name=cur.get("location-name", ""),
                source_page_url=cur.get("source-page-url", ""),
                mrf_url=cur.get("mrf-url", ""),
                contact_name=cur.get("contact-name", ""),
                contact_email=cur.get("contact-email", ""),
            )
            for k in REQUIRED_KEYS:
                if not cur.get(k):
                    e.issues.append(f"missing {k}")
            e.source_page_url = _web_url(e.source_page_url, "source-page-url", e.issues)
            e.mrf_url = _web_url(e.mrf_url, "mrf-url", e.issues)
            for attr, key in (("source_page_url", "source-page-url"), ("mrf_url", "mrf-url")):
                value = getattr(e, attr)
                unwrapped = unwrap_link(value)
                if unwrapped != value:
                    e.issues.append(f"{key} was an email-security link; unwrapped")
                    setattr(e, attr, unwrapped)
            entries.append(e)
        cur.clear()

    unknown = set()
    lines = [raw_line.strip() for raw_line in text.splitlines()]
    double_spaced = _is_double_spaced(lines)
    last, after_blank = -1, False  # position of the last key read in the CMS field order, and whether a blank line followed it
    for line in lines:
        if not line or line.startswith("#"):
            if not line:
                if double_spaced:
                    after_blank = True
                else:
                    flush()
            continue
        for raw_key, value in _fields(line):
            key = _norm_key(raw_key)
            if key is None:
                unknown.add(raw_key.strip().lower())
                continue
            order = KNOWN_KEYS.index(key)
            # a repeated key starts the next block; so does a key that comes earlier in the CMS field
            # order than the last one when a blank line came between them (an entry that lacks fields)
            if key in cur or (after_blank and order < last):
                flush()
            cur[key] = value
            last, after_blank = order, False
    flush()

    if unknown:
        issues.append("unknown keys: " + ", ".join(sorted(unknown))[:200])
    if not entries:
        issues.append("fatal: no location blocks found")
    return HptFile(entries, [scrub_emails(i) for i in issues])
