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


def test_first_inferred_website_creates_leads(monkeypatch, tmp_path):
    f = find_websites
    monkeypatch.setattr(f, "REG_DIR", tmp_path)
    monkeypatch.setattr(f, "ROOT", tmp_path)
    monkeypatch.setattr(f.sys, "argv", ["finder"])
    monkeypatch.setattr(f, "cross_matches", lambda targets: {})
    monkeypatch.setattr(f, "check", lambda *args: dict(domain="valley.org", method="test", evidence="fixture"))
    (tmp_path / "hospitals.csv").write_text("ccn,name,city,state,domains,hpt_exempt\n000001,Valley,Salem,OR,,False\n")
    f.main()
    assert (tmp_path / "domain_leads.csv").read_text().splitlines() == [
        "ccn,domains,source", "000001,valley.org,inferred"]
