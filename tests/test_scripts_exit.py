"""How find_websites.py and verify_websites.py end: with the real exit status, and without running every queued check."""

import importlib.util
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"


def load(name):
    sys.path.insert(0, str(SCRIPTS))
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


find_websites = load("find_websites")
verify_websites = load("verify_websites")


class Exited(Exception):
    def __init__(self, code):
        self.code = code


@pytest.fixture
def exit_code(monkeypatch):
    def fake_exit(code):
        raise Exited(code)
    monkeypatch.setattr(find_websites.os, "_exit", fake_exit)

    def run(main):
        with pytest.raises(Exited) as e:
            find_websites.run_then_exit(main)
        return e.value.code
    return run


def test_a_normal_run_ends_with_status_0(exit_code):
    assert exit_code(lambda: None) == 0


def test_a_crash_ends_with_status_1_and_prints_the_traceback(exit_code, capsys):
    def crash():
        raise ValueError("boom")
    assert exit_code(crash) == 1
    assert "ValueError: boom" in capsys.readouterr().err


@pytest.mark.parametrize("raised, expected", [(2, 2), (0, 0), (None, 0), ("bad argument", 1)])
def test_an_explicit_exit_keeps_its_status(exit_code, raised, expected):
    def leave():
        raise SystemExit(raised)
    assert exit_code(leave) == expected


def test_the_message_of_an_exit_with_text_is_printed(exit_code, capsys):
    def leave():
        raise SystemExit("bad argument")
    assert exit_code(leave) == 1
    assert "bad argument" in capsys.readouterr().err


def test_output_is_flushed_before_the_process_ends(exit_code, monkeypatch):
    flushed = []
    monkeypatch.setattr(find_websites.sys.stdout, "flush", lambda: flushed.append("stdout"))
    monkeypatch.setattr(find_websites.sys.stderr, "flush", lambda: flushed.append("stderr"))
    exit_code(lambda: None)
    assert flushed == ["stdout", "stderr"]


def test_collect_keeps_the_results_and_counts_the_failures():
    def check(i):
        if i == 1:
            raise RuntimeError("site down")
        return {"ccn": str(i)} if i % 2 == 0 else None

    ex = ThreadPoolExecutor(max_workers=4)
    futs = [ex.submit(check, i) for i in range(5)]
    found, errors, timed_out = verify_websites.collect(ex, futs, seconds=10)
    assert sorted(r["ccn"] for r in found) == ["0", "2", "4"]
    assert errors == ["RuntimeError: site down"]
    assert timed_out is False


def test_collect_cancels_the_checks_still_queued_when_time_runs_out():
    started = []
    release = threading.Event()

    def slow(i):
        started.append(i)
        release.wait(5)
        return None

    ex = ThreadPoolExecutor(max_workers=1)
    futs = [ex.submit(slow, i) for i in range(8)]
    found, errors, timed_out = verify_websites.collect(ex, futs, seconds=0.3)
    release.set()
    time.sleep(0.5)  # a task that was not cancelled would start now
    assert timed_out is True
    assert found == [] and errors == []
    assert started == [0]


@pytest.mark.parametrize("body, expected", [("", 0), ("raise SystemExit(3)", 3), ("raise RuntimeError('x')", 1)])
def test_a_stuck_worker_does_not_hold_the_process_and_the_status_survives(body, expected):
    """A real process: a pool thread is stuck for 30 seconds, yet the process ends at once with main's status."""
    code = f"""
import sys, time
from concurrent.futures import ThreadPoolExecutor
sys.path.insert(0, {str(SCRIPTS)!r})
from find_websites import run_then_exit

def main():
    ThreadPoolExecutor(max_workers=1).submit(time.sleep, 30)
    {body or "pass"}

run_then_exit(main)
"""
    started = time.monotonic()
    result = __import__("subprocess").run([sys.executable, "-c", code], capture_output=True, text=True, timeout=20)
    assert result.returncode == expected
    assert time.monotonic() - started < 15


def test_expired_fetch_holds_admission_until_it_finishes(monkeypatch):
    release = threading.Event()
    started = []

    def fetch(sess, url, **kwargs):
        started.append(url)
        release.wait(3)
        return url

    monkeypatch.setattr(find_websites, "_FETCH_SLOTS", threading.BoundedSemaphore(1))
    monkeypatch.setattr(find_websites, "_FETCH_SECONDS", 0.15)
    monkeypatch.setattr(find_websites.http, "fetch_text", fetch)
    try:
        assert find_websites._get(None, "one", 1) is None
        with pytest.raises(RuntimeError, match="fetch capacity"):
            find_websites._get(None, "two", 1)
        assert started == ["one"]
    finally:
        release.set()
    assert find_websites._get(None, "three", 1) == "three"


def test_failed_submission_does_not_consume_a_fetch_slot(monkeypatch):
    slots = threading.BoundedSemaphore(1)
    monkeypatch.setattr(find_websites, "_FETCH_SLOTS", slots)
    with ThreadPoolExecutor(max_workers=1) as closed_pool:
        pass
    monkeypatch.setattr(find_websites, "_FETCH_POOL", closed_pool)
    with pytest.raises(RuntimeError):
        find_websites._get(None, "one", 1)
    assert slots.acquire(blocking=False)


def test_unrelated_www_listing_does_not_hide_matching_bare_host(monkeypatch):
    from types import SimpleNamespace
    calls = []

    def get(sess, url, max_bytes):
        calls.append(url)
        name = "Other Facility" if "//www." in url else "New General"
        return SimpleNamespace(status=200, body=f"location-name: {name}\nmrf-url: https://example.org/file.csv".encode())

    monkeypatch.setattr(find_websites, "_get", get)
    for name, expected_calls in [("New General", 2), ("Other Facility", 1)]:
        calls.clear()
        assert find_websites.hpt_names(None, "example.org", {"name": name, "city": "Town"}) == name
        assert len(calls) == expected_calls


def test_submission_oserror_returns_admission(monkeypatch):
    def fail(*args, **kwargs):
        raise OSError("cannot start worker")

    slots = threading.BoundedSemaphore(1)
    monkeypatch.setattr(find_websites, "_FETCH_SLOTS", slots)
    monkeypatch.setattr(find_websites._FETCH_POOL, "submit", fail)
    with pytest.raises(OSError):
        find_websites._get(None, "one", 1)
    assert slots.acquire(blocking=False)


def test_admitted_fetch_gets_its_full_timeout(monkeypatch):
    from unittest.mock import Mock

    pool = Mock()
    slots = Mock()
    monkeypatch.setattr(find_websites, "_FETCH_POOL", pool)
    monkeypatch.setattr(find_websites, "_FETCH_SLOTS", slots)
    monkeypatch.setattr(find_websites.time, "monotonic", iter([0, 29]).__next__)
    find_websites._get(None, "one", 1)
    pool.submit.return_value.result.assert_called_once_with(timeout=30)


def test_capacity_failure_stops_before_publishing(tmp_path, monkeypatch):
    def saturated(*args):
        raise find_websites.FetchCapacityError("no fetch capacity")

    (tmp_path / "domain_leads.csv").write_text("ccn,domains,source\n")
    (tmp_path / "hospitals.csv").write_text("ccn,domains,hpt_exempt,state\n000001,,False,IL\n")
    monkeypatch.setattr(find_websites, "REG_DIR", tmp_path)
    monkeypatch.setattr(find_websites, "ROOT", tmp_path)
    monkeypatch.setattr(find_websites, "cross_matches", lambda targets: {})
    monkeypatch.setattr(find_websites, "check", saturated)
    monkeypatch.setattr(sys, "argv", ["find_websites.py"])
    with pytest.raises(find_websites.FetchCapacityError):
        find_websites.main()
    assert not (tmp_path / "inferred_websites.csv").exists()
