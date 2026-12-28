"""A bug in the cms-hpt.txt parser must cost one website, not the whole crawl.

crawl() reads each worker's result without a try, so an exception raised while parsing one
hospital's file used to end the run for every hospital. These tests make the parser raise on
one file and require the crawl to finish, with the error written to that website's row.

Two more things are required of that row. It must not carry the error's message, which can quote
the file (staff names and emails) into a published CSV. And the hospital must come out as
"unknown", not as a hospital with no cms-hpt.txt: the file is there, it is our parser that failed.
"""

import pandas as pd

from hpthub import discover, hpttxt, http, site

GOOD = (b"location-name: Good Hospital\nsource-page-url: https://good.org/prices\n"
        b"mrf-url: https://good.org/good.csv\ncontact-name: A\ncontact-email: a@good.org\n")
BAD = (b"location-name: Bad Hospital\nmrf-url: https://bad.org/bad.csv\n"
       b"contact-name: Jane Doe\ncontact-email: jane.doe@bad.org\n")


def fetched(url, body):
    return http.Fetched(url=url, final_url=url, status=200, content_type="text/plain", content_length=len(body),
                        last_modified="", body=body, truncated=False)


def break_parser_on_bad(monkeypatch):
    real = hpttxt.parse

    def parse(text):
        if "Bad Hospital" in text:  # like many real errors, this one quotes the line it failed on
            raise ValueError(f"could not read {text.splitlines()[-1]!r}")
        return real(text)

    monkeypatch.setattr(hpttxt, "parse", parse)


def test_parse_safely_returns_what_the_parser_returns():
    text = GOOD.decode()
    assert discover.parse_safely(text) == hpttxt.parse(text)


def test_parse_safely_turns_a_parser_error_into_a_fatal_issue(monkeypatch):
    break_parser_on_bad(monkeypatch)
    parsed = discover.parse_safely(BAD.decode())
    assert parsed.entries == [] and not parsed.ok
    assert parsed.issues == ["fatal: parser error (ValueError)"]


def test_one_file_the_parser_fails_on_does_not_stop_the_crawl(monkeypatch):
    break_parser_on_bad(monkeypatch)
    bodies = {"https://good.org/cms-hpt.txt": GOOD, "https://bad.org/cms-hpt.txt": BAD}
    monkeypatch.setattr(http, "fetch_text", lambda sess, url, **kw: fetched(url, bodies[url]))

    dom, ent = discover.crawl(["good.org", "bad.org"], workers=2)

    rows = dom.set_index("domain")
    assert set(rows.index) == {"good.org", "bad.org"}
    assert bool(rows.loc["good.org", "found"]) and rows.loc["good.org", "n_entries"] == 1
    assert not bool(rows.loc["bad.org", "found"]) and rows.loc["bad.org", "n_entries"] == 0
    assert rows.loc["bad.org", "parse_issues"] == "fatal: parser error (ValueError)"
    assert list(ent["domain"]) == ["good.org"] and list(ent["location_name"]) == ["Good Hospital"]


def test_the_error_message_is_not_published(monkeypatch):
    break_parser_on_bad(monkeypatch)
    monkeypatch.setattr(http, "fetch_text", lambda sess, url, **kw: fetched(url, BAD))

    rec = discover.fetch_domain(None, "bad.org")["domain"]

    assert not any("jane" in str(v).lower() or "@" in str(v) for v in rec.values())


def crawl_then_label(monkeypatch, bodies: dict) -> tuple[str, str, str]:
    """Crawl bad.org, match its one hospital, and label it the way the catalog does.

    Two independent sources give bad.org as the hospital's website, so a missing file would be
    blamed on the hospital ("fail")."""
    monkeypatch.setattr(http, "fetch_text", lambda sess, url, **kw: bodies[url])
    dom, ent = discover.crawl(["bad.org"], workers=1)
    reg = pd.DataFrame([{"ccn": "000001", "name": "Bad Hospital", "city": "Springfield", "domains": "bad.org"}])
    m = discover.match(reg, dom, ent).iloc[0]
    row = {"ccn": "000001", "match_status": m["match_status"], "hpt_txt_domain": m["hpt_txt_domain"],
           "hpt_txt_source": dom.loc[0, "source"], "hpt_txt_access_issue": dom.loc[0, "access_issue"],
           "mrf_url": m["mrf_url"], "confidence": "", "web_wikidata": "bad.org", "web_osm": "bad.org"}
    return (m["match_status"], *site.txt_check(pd.DataFrame([row])))


def test_a_file_the_parser_fails_on_is_unknown_not_missing(monkeypatch):
    break_parser_on_bad(monkeypatch)
    monkeypatch.setattr(discover, "SNAPSHOT_DIR", discover.SNAPSHOT_DIR / "none-here")

    status, label, reason = crawl_then_label(monkeypatch, {"https://bad.org/cms-hpt.txt": fetched("https://bad.org/cms-hpt.txt", BAD)})

    assert status != "no-hpt-txt"
    assert label == "unknown"
    assert reason == "could not check: cms-hpt.txt could not be read (error in our parser)"


def test_a_file_that_really_is_missing_is_still_a_fail(monkeypatch):
    monkeypatch.setattr(discover, "SNAPSHOT_DIR", discover.SNAPSHOT_DIR / "none-here")
    gone = {f"https://{h}/cms-hpt.txt": http.Fetched(url=f"https://{h}/cms-hpt.txt", final_url=f"https://{h}/cms-hpt.txt",
                                                      status=404, content_type="text/html", content_length=0,
                                                      last_modified="", body=b"", truncated=False)
            for h in ("bad.org", "www.bad.org")}

    status, label, reason = crawl_then_label(monkeypatch, gone)

    assert (status, label, reason) == ("no-hpt-txt", "fail", "no cms-hpt.txt at the root of bad.org")


def test_the_archive_pass_also_survives_a_parser_error(monkeypatch):
    break_parser_on_bad(monkeypatch)
    reg = pd.DataFrame([{"ccn": "000001", "domains": "bad.org"}])
    dom = pd.DataFrame([{"domain": "bad.org", "access_issue": "refused automated access (HTTP 403)", "found": False,
                         "source": "", "url": "", "bytes": 0, "n_entries": 0, "parse_issues": ""}])
    monkeypatch.setattr(discover, "archived_copy", lambda sess, d: ("Internet Archive 2026", "https://web.archive.org/x", BAD, False))

    dom, ent = discover.archive_pass(reg, dom, pd.DataFrame())

    assert dom.loc[0, "parse_issues"] == "fatal: parser error (ValueError)"
    assert dom.loc[0, "access_issue"] == "refused automated access (HTTP 403)"  # why the live file was not read
    assert not bool(dom.loc[0, "found"]) and dom.loc[0, "n_entries"] == 0 and len(ent) == 0


def test_archive_releases_each_capture_before_waiting_again(monkeypatch):
    import weakref

    class Body(bytearray):
        pass

    bodies = {}
    domains = ["first.org", "second.org"]
    reg = pd.DataFrame({"domains": ["first.org first.org", "second.org"]})
    dom = pd.DataFrame({"domain": domains, "found": False, "access_issue": "timed out"})

    def capture(sess, domain):
        body = Body(GOOD)
        bodies[domain] = weakref.ref(body)
        return "archive", "https://archive.org/", body, False

    completed = discover.as_completed

    def completions(futures, timeout):
        for future in completed(futures, timeout=timeout):
            domain = futures[future]
            yield future
            del future
            assert bodies[domain]() is None

    monkeypatch.setattr(discover, "archived_copy", capture)
    monkeypatch.setattr(discover, "as_completed", completions)
    dom, ent = discover.archive_pass(reg, dom, pd.DataFrame())
    assert dom["found"].all() and sorted(ent["domain"]) == domains


def test_wayback_cut_inside_a_character_uses_prefix_decoding(monkeypatch):
    from types import SimpleNamespace

    def request(url, **kwargs):
        snap = {"available": True, "status": "200", "timestamp": "20260101"}
        return SimpleNamespace(json=lambda: {"archived_snapshots": {"closest": snap}})

    body = b"location-name: North\xc3"
    partial = fetched("archive", body)
    partial.truncated = True
    monkeypatch.setattr(http, "fetch_head", lambda *a, **kw: partial)
    monkeypatch.setattr(http, "session", lambda **kw: SimpleNamespace(get=request))
    dom = pd.DataFrame({"domain": ["north.org"], "found": False, "access_issue": "timed out"})
    _, entries = discover.archive_pass(pd.DataFrame({"domains": ["north.org"]}), dom, pd.DataFrame())
    assert list(entries["location_name"]) == ["North"]


def test_commoncrawl_decodes_only_marked_records_as_prefixes(monkeypatch):
    import gzip
    import json
    from types import SimpleNamespace

    monkeypatch.setattr(discover, "fetch_archive", lambda *a: None)
    monkeypatch.setattr(discover, "_CC_INDEXES", ["index"])
    cap = {"status": "200", "offset": "0", "timestamp": "20260101", "filename": "capture"}

    def request(url, **kwargs):
        if url == "index":
            return SimpleNamespace(status_code=200, text=json.dumps(cap))
        return SimpleNamespace(content=record)

    for marked, name, suffix in [(True, "Hôpital", ""), (False, "North", "Ã")]:
        body = f"location-name: {name}\nmrf-url: https://a.org/".encode() + b"\xc3"
        block = b"HTTP/1.1 200 OK\r\nWARC-Truncated: length\r\n\r\n" + body
        headers = f"WARC/1.0\r\nContent-Length: {len(block)}".encode()
        if marked:
            headers += b"\r\nWaRc-TrUnCaTeD: length"
        record = gzip.compress(headers + b"\r\n\r\n" + block + b"\r\n\r\n")
        cap["length"] = str(len(record))
        _, _, captured, truncated = discover.archived_copy(SimpleNamespace(get=request), "a.org")
        entry, = hpttxt.parse(http.decode_text(captured, truncated=truncated)).entries
        assert entry.mrf_url == "https://a.org/" + suffix
        assert entry.location_name == name
