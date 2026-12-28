import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
FALLBACK = "no prod branch yet: publishing main as prod too"


def git(repo, *args):
    return subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture
def checkout(tmp_path):
    repo = tmp_path / "main"
    remote = tmp_path / "remote.git"
    git(tmp_path, "init", "-b", "main", str(repo))
    (repo / "scripts").mkdir()
    (repo / "scripts/dir_index.py").write_bytes((ROOT / "scripts/dir_index.py").read_bytes())
    (repo / "index.html").write_text("promoted")
    (repo / "data").mkdir()
    (repo / "data/example.csv").touch()
    git(repo, "add", ".")
    git(repo, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-m", "seed")
    git(tmp_path, "clone", "--bare", str(repo), str(remote))
    git(repo, "remote", "add", "origin", str(remote))
    (repo / "index.html").write_text("main")
    return repo, remote


def build(repo):
    return subprocess.run(["bash", ROOT / "scripts/build_pages.sh"], cwd=repo, capture_output=True, text=True)


@pytest.mark.parametrize("rollback", [True, False])
def test_fetch_updates_cached_prod(checkout, rollback):
    repo, remote = checkout
    git(repo, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-am", "main")
    (repo / "index.html").write_text("latest")
    git(repo, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-am", "latest")
    git(repo, "update-ref", "refs/remotes/origin/prod", "HEAD" if rollback else "HEAD~2")
    if rollback:
        git(repo, "--git-dir", str(remote), "branch", "prod", "main")
    else:
        git(repo, "--git-dir", str(remote), "fetch", str(repo), "HEAD:refs/heads/prod")
    result = build(repo)
    assert result.returncode == 0, result.stderr
    assert (repo / "_site/index.html").read_text() == ("promoted" if rollback else "latest")


def test_retry_after_interrupted_prod_build(checkout):
    repo, remote = checkout
    git(repo, "--git-dir", str(remote), "branch", "prod", "main")
    # An interrupted build left its detached checkout behind.
    git(repo, "worktree", "add", "--detach", "_prod", "HEAD")
    result = build(repo)
    assert result.returncode == 0, result.stderr
    assert (repo / "_site/index.html").read_text() == "promoted"
    assert not (repo / "_prod").exists()


@pytest.mark.parametrize("has_prod", [False, True])
def test_stable_index_comes_from_prod_when_present(checkout, has_prod):
    repo, remote = checkout
    promoted = git(repo, "rev-parse", "--short", "HEAD")
    if has_prod:
        git(repo, "--git-dir", str(remote), "branch", "prod", "main")
    else:
        # The branch is gone from origin but the local tracking ref survives.
        git(repo, "update-ref", "refs/remotes/origin/prod", "HEAD")
    git(repo, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-am", "main")
    main = git(repo, "rev-parse", "--short", "HEAD")
    result = build(repo)
    assert result.returncode == 0, result.stderr
    assert f"prod: {promoted if has_prod else main}  dev: {main}" in result.stdout.splitlines()
    assert (FALLBACK in result.stdout) == (not has_prod)
    assert (repo / "_site/index.html").read_text() == ("promoted" if has_prod else "main")
    assert (repo / "_site/dev/index.html").read_text() == "main"


@pytest.mark.parametrize("failure", ["unreachable", "fetch"])
def test_remote_failure_stops_before_build(checkout, failure):
    repo, remote = checkout
    if failure == "unreachable":
        remote.rename(remote.with_suffix(".offline"))
    else:
        git(repo, "--git-dir", str(remote), "branch", "prod", "main")
        # A failed fetch must not build from a cached tracking ref either.
        git(repo, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-am", "main")
        git(repo, "update-ref", "refs/remotes/origin/prod", "HEAD")
        (repo / ".git/refs/remotes/origin/prod.lock").touch()
    result = build(repo)
    assert result.returncode != 0
    assert result.stderr.strip()
    if failure == "fetch":
        assert "prod.lock" in result.stderr
    assert FALLBACK not in result.stdout
    assert not (repo / "_site").exists()
