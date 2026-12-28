"""Tests for GitHub Actions discover workflow git identity configuration."""

import re
from pathlib import Path

DISCOVER_WORKFLOW = (
    Path(__file__).resolve().parent.parent / ".github" / "workflows" / "discover.yml"
)


def test_discover_workflow_sets_git_identity_unconditionally() -> None:
    text = DISCOVER_WORKFLOW.read_text(encoding="utf-8")
    commit_match = re.search(r"\bgit\s+commit\b", text)
    assert commit_match is not None

    # The git user.name / user.email config in the commit step (or an earlier
    # unconditional step) must appear before git commit.
    before_commit = text[: commit_match.start()]
    assert re.search(r"git\s+config\s+user\.name\b", before_commit) is not None
    assert re.search(r"git\s+config\s+user\.email\b", before_commit) is not None


def test_discovery_pages_is_optional_but_configuration_errors_fail():
    pages = DISCOVER_WORKFLOW.read_text().split("- uses: actions/configure-pages@v5")[1]
    configure, publication = pages.split("- name:", 1)
    assert "continue-on-error" not in configure
    assert "vars.DISABLE_DISCOVERY_PAGES != 'true'" in configure
    assert publication.count("if: steps.pages.outcome == 'success'") == 3
