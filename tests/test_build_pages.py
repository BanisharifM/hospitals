import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/build_pages.sh"


@pytest.mark.parametrize("leftover,exit_code", [("missing", 0), ("missing", 23), ("present", 0), ("unregistered", 0)])
def test_build_recovers_only_its_own_worktree(tmp_path, leftover, exit_code):
    def git(*args):
        return subprocess.check_output(["git", *args], cwd=tmp_path, text=True)

    git("init", "-q")
    (tmp_path / "data").mkdir()
    (tmp_path / "data/file").touch()
    (tmp_path / "scripts").mkdir()
    (tmp_path / "scripts/dir_index.py").write_text(f"raise SystemExit({exit_code})")
    git("add", ".")
    git("-c", "user.name=test", "-c", "user.email=t@example.org", "commit", "-qm", "fixture")
    git("branch", "prod")
    git("remote", "add", "origin", ".")
    for name in ("_prod", "other"):
        if name == "_prod" and leftover == "unregistered":
            (tmp_path / name).mkdir()
            (tmp_path / name / "stale").touch()
            continue
        git("worktree", "add", "-q", "--detach", name)
        if name == "other" or leftover == "missing":
            (tmp_path / name).rename(tmp_path / (name + ".missing"))
    result = subprocess.run(["bash", str(SCRIPT)], cwd=tmp_path, capture_output=True, text=True)
    assert result.returncode == exit_code, result.stderr
    registered = git("worktree", "list", "--porcelain")
    assert f"{tmp_path}/_prod\n" not in registered
    assert f"{tmp_path}/other\n" in registered
