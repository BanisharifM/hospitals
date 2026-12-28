"""How find_websites.py and verify_websites.py end: with the real exit status, and without running every queued check."""

import importlib.util
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"


@pytest.fixture
def load(monkeypatch):
    def load_module(name):
        with monkeypatch.context() as scoped:
            scoped.setattr(sys, "path", sys.path.copy())
            sys.path.insert(0, str(SCRIPTS))
            spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            return module
    return load_module


@pytest.mark.parametrize("name", ["verify_websites", "missing_module"])
def test_loading_restores_path(load, name):
    before = sys.path.copy()
    if name == "missing_module":
        with pytest.raises(FileNotFoundError):
            load(name)
    else:
        load(name)
    assert sys.path == before


@pytest.fixture
def verify_websites(load):
    return load("verify_websites")


class Exited(Exception):
    def __init__(self, code):
        self.code = code


@pytest.fixture
def exit_code(load, monkeypatch):
    find_websites = load("find_websites")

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
    monkeypatch.setattr(sys.stdout, "flush", lambda: flushed.append("stdout"))
    monkeypatch.setattr(sys.stderr, "flush", lambda: flushed.append("stderr"))
    exit_code(lambda: None)
    assert flushed == ["stdout", "stderr"]


def test_collect_keeps_the_results_and_counts_the_failures(verify_websites):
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


def test_collect_cancels_the_checks_still_queued_when_time_runs_out(verify_websites):
    started = threading.Event()
    release = threading.Event()

    def slow():
        started.set()
        release.wait()

    with ThreadPoolExecutor(max_workers=1) as ex:
        try:
            first = ex.submit(slow)
            assert started.wait(5)
            queued = [ex.submit(slow) for _ in range(7)]
            found, errors, timed_out = verify_websites.collect(ex, [first, *queued], seconds=0)
            assert timed_out and not found and not errors
            assert all(f.cancelled() for f in queued)
        finally:
            release.set()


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
