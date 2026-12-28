"""Tests for GitHub Actions workflow invariants."""

import re
import subprocess
import textwrap
from pathlib import Path

import pytest

WORKFLOWS_DIR = Path(__file__).resolve().parent.parent / ".github" / "workflows"


def test_no_commit_step_swallows_failure() -> None:
    pattern = re.compile(r"git\s+commit[^\n]*\|\|\s*exit\s+0")
    offenders: list[str] = [
        wf_path.name
        for wf_path in sorted(WORKFLOWS_DIR.glob("*.yml"))
        if pattern.search(wf_path.read_text(encoding="utf-8"))
    ]

    assert offenders == [], f"Commit steps swallowing failures: {offenders}"


@pytest.mark.parametrize("workflow,step,file", [
    ("urlcheck", "Check", "p.html"), ("care-compare", "Spot-check pages", "page.html"),
    ("exempt-eins", "Spot-check ProPublica pages", "page.html"),
])
def test_failed_transfer_never_reports_a_previous_body(tmp_path, workflow, step, file):
    block = (WORKFLOWS_DIR / f"{workflow}.yml").read_text().split(f"- name: {step}\n")[1]
    script = textwrap.dedent(block.split("run: |\n", 1)[1].split("      - name:", 1)[0])
    (tmp_path / file).write_text("<title>Previous</title>")
    prelude = f'''curl() {{
      if [[ " $* " == *" -o {file} "* ]]; then
        [[ ! -e {file} ]] || echo "stale output" >&2
        echo "<title>Partial</title>" > {file}
      fi
      echo 000; return 7
    }}; SAMPLE=123; EINS=123; TPL=example.org\n'''
    result = subprocess.run(["bash", "-e", "-c", prelude + script], cwd=tmp_path, capture_output=True, text=True)
    assert result.returncode == 0
    assert "Previous" not in result.stdout
    assert "Request failed:" in result.stdout
    assert "Partial" not in result.stdout
    assert "stale output" not in result.stderr + result.stdout
