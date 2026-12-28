"""Tests for GitHub Actions workflow invariants."""

from pathlib import Path

import pytest

from workflow_runs import single_run, workflow_commands

WORKFLOWS_DIR = Path(__file__).resolve().parent.parent / ".github" / "workflows"


def swallows_commit(text):
    after_commit = False
    for before, words, after in workflow_commands(text):
        if after_commit and before == "||" and (words[0] in ("true", ":", "echo") or words == ["exit", "0"]):
            return True
        after_commit = words[:2] == ["git", "commit"] and after == "||"
    return False


def test_no_commit_step_swallows_failure():
    assert [p.name for p in WORKFLOWS_DIR.glob("*.yml") if swallows_commit(p.read_text())] == []


@pytest.mark.parametrize("run,bad", [
    ("git diff --cached --quiet || git commit -m change", False),
    ("# git commit || exit 0", False),
    ("git commit -m change || \\\ntrue", True),
    ("git diff --cached --quiet || git commit || exit 0", True),
    ("git commit -m fix#1 || true", True),
    ('git commit -m "line 1\nline 2" || true', True),
    ("git commit || :", True),
    ("git commit ||\n echo skipped", True),
    ("git commit; git diff || true", False),
])
def test_commit_success_fallbacks(run, bad):
    assert swallows_commit(single_run(run)) is bad


def test_commit_in_compact_step_list():
    assert swallows_commit("jobs:\n  job:\n    steps:\n    - uses: actions/checkout@v4\n    - run: git commit || exit 0")
