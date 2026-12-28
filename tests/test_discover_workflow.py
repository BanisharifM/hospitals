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


def test_only_manual_crawl_steps_can_override_shrink_guard() -> None:
    text = DISCOVER_WORKFLOW.read_text(encoding="utf-8")
    inputs = text.split("  workflow_dispatch:\n    inputs:\n")[1].split("  schedule:")[0]
    option = re.search(r"(?m)^      allow_shrink:\n((?:        [^\n]*\n)+)", inputs)
    assert option and "        type: boolean\n" in option[1] and "        default: false\n" in option[1]
    setting = "          HPTHUB_ALLOW_SHRINK: ${{ inputs.allow_shrink && '1' || '' }}"
    for number in (1, 2):
        step = text.split(f"      - name: Step {number} of 2,")[1].split("\n      - ")[0]
        assert setting in step.split("        env:\n")[1].splitlines()
    assert text.count("HPTHUB_ALLOW_SHRINK:") == 2
