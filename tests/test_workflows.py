"""Tests for GitHub Actions workflow invariants."""

from pathlib import Path

import pytest

from workflow_runs import command_words, commands, job_steps, single_run

WORKFLOWS_DIR = Path(__file__).resolve().parent.parent / ".github" / "workflows"


def swallows_commit(text):
    return any(run_swallows_commit(step.get("run", "")) for steps in job_steps(text) for step in steps)


def run_swallows_commit(run):
    after_commit = False
    group_depth = 0
    success = False
    for before, words, after in commands(run):
        words = command_words(words)
        fallback = after_commit and before == "||"
        if (group_depth or fallback) and words in (["{"], ["("]):
            group_depth += 1
            success = False
        elif group_depth and words in (["}"], [")"]):
            group_depth -= 1
            if not group_depth and success:
                return True
        else:
            success = words[:1] in (["true"], [":"], ["echo"]) or words == ["exit", "0"]
            if fallback and success:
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
    ("if clean; then :; else git commit || exit 0; fi", True),
    ("GIT_AUTHOR_NAME=bot git commit || true", True),
    ("git commit -m fix#1 || true", True),
    ("git commit -q &>/dev/null || true", True),
    ('git commit -m "line 1\nline 2" || true', True),
    ("git commit || { echo skipped; exit 0; }", True),
    ("git commit || (exit 0)", True),
    ("git commit || { echo failed; exit 1; }", False),
    ("git commit || :", True),
    ("git commit ||\n echo skipped", True),
    ("git commit; git diff || true", False),
])
def test_commit_success_fallbacks(run, bad):
    assert swallows_commit(single_run(run)) is bad


def test_commit_in_compact_step_list():
    assert swallows_commit("jobs:\n  job:\n    steps:\n    - uses: actions/checkout@v4\n    - run: git commit || exit 0")
