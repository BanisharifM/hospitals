"""Tests for GitHub Actions workflow invariants."""

import re
import subprocess
import textwrap
from pathlib import Path

WORKFLOWS_DIR = Path(__file__).resolve().parent.parent / ".github" / "workflows"


def test_no_commit_step_swallows_failure() -> None:
    pattern = re.compile(r"git\s+commit[^\n]*\|\|\s*exit\s+0")
    offenders: list[str] = [
        wf_path.name
        for wf_path in sorted(WORKFLOWS_DIR.glob("*.yml"))
        if pattern.search(wf_path.read_text(encoding="utf-8"))
    ]

    assert offenders == [], f"Commit steps swallowing failures: {offenders}"


def test_promote_reports_the_requested_ref_when_resolution_fails(tmp_path):
    workflow = (WORKFLOWS_DIR / "promote.yml").read_text()
    step = workflow.split("        run: |\n", 1)[1].split("\n  publish:", 1)[0]
    # Stub git so no real ref is resolved or pushed.
    script = 'git() { [ "$1" = rev-parse ] || exit 97; return 1; }\n' + textwrap.dedent(step)
    result = subprocess.run(
        ["bash", "-e", "-c", script], cwd=tmp_path, env={"REF": "missing-release"},
        text=True, capture_output=True,
    )
    assert result.returncode == 1
    assert "no commit found for missing-release" in result.stdout + result.stderr
