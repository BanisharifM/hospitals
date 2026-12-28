"""The bot's data pushes must never overwrite a change someone else pushed (issue #31)."""

import os
import re
import shutil
import stat
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "push_discovery.sh"
WORKFLOWS = sorted((ROOT / ".github" / "workflows").glob("*.yml"))


def test_no_workflow_resolves_a_rebase_conflict_in_favour_of_the_bot():
    assert [w.name for w in WORKFLOWS if "-X theirs" in w.read_text() or "-Xtheirs" in w.read_text()] == []


def test_every_data_push_goes_through_one_of_the_two_scripts():
    discover = (ROOT / ".github/workflows/discover.yml").read_text()
    assert discover.count("bash scripts/push_discovery.sh") == 2 and "git push" not in discover
    for w in WORKFLOWS:
        text = w.read_text()
        if "pull --rebase" in text:
            assert w.name == "discover.yml" or "bash scripts/push_data.sh" in text, w.name


def git(cwd, *args, check=True):
    # a bare repository must be named with --git-dir when git is configured with safe.bareRepository=explicit
    base = ["git", "--git-dir", str(cwd)] if str(cwd).endswith(".git") else ["git"]
    return subprocess.run([*base, *args], cwd=cwd, check=check, capture_output=True, text=True,
                          env={**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
                               "GIT_COMMITTER_EMAIL": "t@t"}).stdout.strip()


def write(repo, path, text):
    p = repo / path
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text)


@pytest.fixture
def world(tmp_path):
    """A remote, a clone for the bot, a clone for a person, and a fake `python -m hpthub site` that builds
    data.json from the files it is given (so a wrong mix of inputs shows in data.json)."""
    remote = tmp_path / "remote.git"
    git(tmp_path, "init", "-q", "--bare", "-b", "main", str(remote))
    seed = tmp_path / "seed"
    git(tmp_path, "clone", "-q", str(remote), str(seed))
    write(seed, "data/registry/hospitals.csv", "ccn,name\n1,Old\n")
    write(seed, "data/registry/rules.csv", "rule\nold\n")
    write(seed, "data/discovery/domains.csv", "domain\nold\n")
    write(seed, "data.json", "built from: old|old\n")
    write(seed, "data/catalog.csv", "catalog old\n")
    write(seed, "data/ccn_ein.csv", "ein old\n")
    write(seed, "data/registry/domains.csv", "ccn,domain\n1,old.org\n")
    write(seed, "data/discovery/hpt_txt_snapshots/x.org.txt", "contact-email: jane@x.org\n")
    write(seed, "CATALOG.md", "catalog old\n")
    git(seed, "add", "-A")
    git(seed, "commit", "-q", "-m", "seed")
    git(seed, "push", "-q", "origin", "HEAD:main")
    bot, person = tmp_path / "bot", tmp_path / "person"
    git(tmp_path, "clone", "-q", str(remote), str(bot))
    git(tmp_path, "clone", "-q", str(remote), str(person))
    shim = tmp_path / "bin"
    shim.mkdir()
    py = shim / "python"
    py.write_text('#!/bin/sh\n[ "$1 $2 $3" = "-m hpthub site" ] || exit 2\n'
                  'h=$(tail -n +2 data/registry/hospitals.csv | tr "\\n" ";")\nr=$(tail -n +2 data/registry/rules.csv | tr "\\n" ";")\n'
                  'echo "built from: $h|$r" > data.json\necho "catalog $h" > CATALOG.md\necho "catalog $h|$r" > data/catalog.csv\necho "ein $h|$r" > data/ccn_ein.csv\n')
    py.chmod(py.stat().st_mode | stat.S_IEXEC)
    return remote, bot, person, shim


def push(bot, shim, script=SCRIPT):
    env = {**os.environ, "PATH": f"{shim}:{os.environ['PATH']}", "GIT_AUTHOR_NAME": "bot", "GIT_AUTHOR_EMAIL": "b@b",
           "GIT_COMMITTER_NAME": "bot", "GIT_COMMITTER_EMAIL": "b@b"}
    return subprocess.run(["bash", str(script)], cwd=bot, env=env, capture_output=True, text=True, timeout=120)


def bot_run(bot):
    """What a discover run commits: new crawl tables and the data.json built from them."""
    write(bot, "data/registry/hospitals.csv", "ccn,name\n1,Bot name\n")
    write(bot, "data/discovery/domains.csv", "domain\nbot crawl\n")
    write(bot, "data.json", "built from: 1,Bot name;|old;\n")
    write(bot, "CATALOG.md", "catalog Bot name;\n")
    write(bot, "data/catalog.csv", "catalog Bot name;\n")
    write(bot, "data/ccn_ein.csv", "ein Bot name;\n")
    git(bot, "add", "-A")
    git(bot, "commit", "-q", "-m", "data: discovery run")


def test_with_nothing_in_the_way_the_commit_is_pushed(world):
    remote, bot, person, shim = world
    bot_run(bot)
    r = push(bot, shim)
    assert r.returncode == 0, r.stderr
    assert git(remote, "show", "main:data/discovery/domains.csv") == "domain\nbot crawl"


def test_a_change_to_another_file_is_kept_without_a_rebuild(world):
    remote, bot, person, shim = world
    bot_run(bot)
    write(person, "data/registry/rules.csv", "rule\nnew rule\n")
    git(person, "add", "-A"); git(person, "commit", "-q", "-m", "rule"); git(person, "push", "-q", "origin", "HEAD:main")
    assert push(bot, shim).returncode == 0
    assert git(remote, "show", "main:data/registry/rules.csv") == "rule\nnew rule"
    assert git(remote, "show", "main:data/discovery/domains.csv") == "domain\nbot crawl"


def test_a_conflict_on_data_json_keeps_the_other_change_and_rebuilds_from_both(world):
    """The Dec 7 case: a person pushes a rule and a regenerated data.json; the bot's older build must not replace them."""
    remote, bot, person, shim = world
    bot_run(bot)
    write(person, "data/registry/rules.csv", "rule\nnew rule\n")
    write(person, "data.json", "built from: old;|new rule;\n")
    write(person, "data/ccn_ein.csv", "ein person;\n")
    git(person, "add", "-A"); git(person, "commit", "-q", "-m", "rule and data.json"); git(person, "push", "-q", "origin", "HEAD:main")
    r = push(bot, shim)
    assert r.returncode == 0, r.stderr
    show = lambda p: git(remote, "show", f"main:{p}")
    assert show("data/registry/rules.csv") == "rule\nnew rule"  # the person's change is kept
    assert show("data/discovery/domains.csv") == "domain\nbot crawl"  # the run's crawl is kept
    assert show("data/registry/hospitals.csv") == "ccn,name\n1,Bot name"
    assert show("data.json") == "built from: 1,Bot name;|new rule;"  # built from both, not either side's copy
    assert show("data/ccn_ein.csv") == "ein 1,Bot name;|new rule;"  # rebuilt, not a copy of one side
    assert show("data/catalog.csv") == "catalog 1,Bot name;|new rule;"
    assert git(bot, "status", "--short", "--untracked-files=no") == ""  # nothing the rebuild wrote is left unstaged
    assert not re.search(r"^(<<<<<<<|>>>>>>>)", show("data.json"), re.M)
    assert "rule and data.json" in git(remote, "log", "--format=%s", "-3").splitlines()  # their commit is still there


def wrap_git(shim, commands):
    real_git = shutil.which("git")
    assert real_git is not None, "git is required for repository tests"
    wrapper = shim / "git"
    wrapper.write_text(f'#!/bin/sh\n{commands}\nexec "{real_git}" "$@"\n')
    wrapper.chmod(0o755)


def trace_after_rebuild(shim, commands=""):
    with (shim / "python").open("a") as builder:
        builder.write("touch .git/rebuilt\n")
    wrap_git(shim, f'if [ -f .git/rebuilt ]; then\n  echo "$1" >> .git/rebuild-commands\n{commands}\nfi')


@pytest.mark.parametrize("failure", ["add", "diff", "commit"])
def test_rebuild_errors_prevent_publication(world, failure):
    remote, bot, person, shim = world
    bot_run(bot)
    write(person, "data.json", "person's catalog\n")
    git(person, "commit", "-qam", "update catalog")
    git(person, "push", "-q", "origin", "HEAD:main")
    before = git(remote, "rev-parse", "main")
    trace_after_rebuild(shim, f'[ "$1" != "{failure}" ] || exit 2')

    result = push(bot, shim)
    commands = (bot / ".git/rebuild-commands").read_text().splitlines()
    assert result.returncode != 0, commands
    assert commands[-1] == failure
    assert "push" not in commands
    assert git(remote, "rev-parse", "main") == before
    index = [] if failure == "add" else ["--cached"]
    assert git(bot, "diff", *index, "--name-only", "--", "data.json") == "data.json"
    assert "finish the rebuild before retrying" in result.stderr


def test_unchanged_rebuild_pushes_without_committing(world):
    remote, bot, person, shim = world
    bot_run(bot)
    write(person, "data/registry/rules.csv", "rule\nnew rule\n")
    generated = {
        "data.json": "built from: 1,Bot name;|new rule;",
        "CATALOG.md": "catalog 1,Bot name;",
        "data/catalog.csv": "catalog 1,Bot name;|new rule;",
        "data/ccn_ein.csv": "ein 1,Bot name;|new rule;",
    }
    for path, content in generated.items():
        write(person, path, content + "\n")
    git(person, "commit", "-qam", "current catalog")
    git(person, "push", "-q", "origin", "HEAD:main")
    trace_after_rebuild(shim)

    result = push(bot, shim)
    assert result.returncode == 0, result.stderr
    commands = (bot / ".git/rebuild-commands").read_text().splitlines()
    assert "commit" not in commands
    assert git(remote, "show", "main:data/discovery/domains.csv") == "domain\nbot crawl"
    for path, content in generated.items():
        assert git(remote, "show", f"main:{path}") == content


def test_a_change_to_a_file_the_bot_did_not_touch_is_never_undone(world):
    """The #30 case: a redacted snapshot and a regenerated data.json land while a discover run is in progress."""
    remote, bot, person, shim = world
    bot_run(bot)
    write(person, "data/discovery/hpt_txt_snapshots/x.org.txt", "contact-email: redacted\n")
    write(person, "data.json", "built from: old|old;redacted\n")
    git(person, "add", "-A"); git(person, "commit", "-q", "-m", "redact"); git(person, "push", "-q", "origin", "HEAD:main")
    assert push(bot, shim).returncode == 0
    assert git(remote, "show", "main:data/discovery/hpt_txt_snapshots/x.org.txt") == "contact-email: redacted"
    assert git(remote, "grep", "-c", "jane@x.org", "main", check=False) == ""


def test_a_conflict_in_a_file_that_a_person_edits_stops_the_push_with_an_error(world):
    remote, bot, person, shim = world
    bot_run(bot)
    write(bot, "data/registry/domains.csv", "ccn,domain\n1,bot.org\n")
    git(bot, "add", "-A"); git(bot, "commit", "-q", "-m", "bot touched a human file")
    write(person, "data/registry/domains.csv", "ccn,domain\n1,person.org\n")
    git(person, "add", "-A"); git(person, "commit", "-q", "-m", "person"); git(person, "push", "-q", "origin", "HEAD:main")
    before = git(remote, "rev-parse", "main")
    r = push(bot, shim)
    assert r.returncode != 0 and "domains.csv" in r.stderr
    assert git(remote, "rev-parse", "main") == before  # nothing was pushed
    assert git(bot, "status", "--short", "--untracked-files=no") == ""  # and the rebase was aborted, not left half done


def test_two_conflicting_commits_are_resolved_before_rebuilding(world):
    remote, bot, person, shim = world
    bot_run(bot)
    write(bot, "data.json", "second build\n")
    git(bot, "commit", "-qam", "second build")
    write(person, "data.json", "another build\n")
    git(person, "commit", "-qam", "another build")
    git(person, "push", "-q", "origin", "HEAD:main")
    result = push(bot, shim)
    assert result.returncode == 0, result.stderr
    assert git(remote, "show", "main:data.json") == "built from: 1,Bot name;|old;"


@pytest.mark.parametrize(("command", "path"), [
    ("checkout", "data.json"), ("checkout", "data/registry/hospitals.csv"), ("add", "data.json"),
])
def test_failed_conflict_resolution_aborts_rebase(world, command, path):
    remote, bot, person, shim = world
    bot_run(bot)
    original = git(bot, "rev-parse", "HEAD")
    write(person, path, "person edit\n")
    git(person, "commit", "-qam", "person edit")
    git(person, "push", "-q", "origin", "HEAD:main")
    wrap_git(shim, f'if [ "$1" = "{command}" ] && [ ! -f .git/failed ]; then touch .git/failed; exit 2; fi')
    assert push(bot, shim).returncode != 0
    assert git(remote, "rev-parse", "main") == git(person, "rev-parse", "HEAD")
    assert git(bot, "symbolic-ref", "--short", "HEAD") == "main"
    assert git(bot, "rev-parse", "HEAD") == original
    assert git(bot, "status", "--short") == ""


def test_a_person_s_change_to_the_run_s_own_tables_loses_to_the_run(world):
    remote, bot, person, shim = world
    bot_run(bot)
    write(person, "data/registry/hospitals.csv", "ccn,name\n1,Person name\n")
    git(person, "add", "-A"); git(person, "commit", "-q", "-m", "person"); git(person, "push", "-q", "origin", "HEAD:main")
    assert push(bot, shim).returncode == 0
    assert git(remote, "show", "main:data/registry/hospitals.csv") == "ccn,name\n1,Bot name"


def blocked_remote(remote):
    hook = remote / "hooks" / "pre-receive"
    hook.write_text("#!/bin/sh\nexit 1\n")
    hook.chmod(0o755)


def no_sleep(shim):
    s = shim / "sleep"
    s.write_text("#!/bin/sh\nexit 0\n")
    s.chmod(0o755)


def test_both_scripts_fail_when_the_push_never_works(world):
    remote, bot, person, shim = world
    bot_run(bot)
    blocked_remote(remote)
    no_sleep(shim)
    assert push(bot, shim).returncode != 0
    assert push(bot, shim, ROOT / "scripts" / "push_data.sh").returncode != 0


def test_the_plain_script_pushes_and_stops_on_a_conflict_without_choosing_a_side(world):
    remote, bot, person, shim = world
    no_sleep(shim)
    write(bot, "data/registry/rules.csv", "rule\nbot\n")
    git(bot, "add", "-A"); git(bot, "commit", "-q", "-m", "bot")
    assert push(bot, shim, ROOT / "scripts" / "push_data.sh").returncode == 0
    write(bot, "data/registry/rules.csv", "rule\nbot 2\n")
    git(bot, "add", "-A"); git(bot, "commit", "-q", "-m", "bot 2")
    write(person, "data/registry/rules.csv", "rule\nperson\n")
    git(person, "add", "-A"); git(person, "commit", "-q", "-m", "p")
    git(person, "pull", "-q", "--rebase", "origin", "main", check=False)
    git(person, "rebase", "--abort", check=False)
    git(person, "push", "-q", "-f", "origin", "HEAD:main")
    before = git(remote, "rev-parse", "main")
    assert push(bot, shim, ROOT / "scripts" / "push_data.sh").returncode != 0
    assert git(remote, "rev-parse", "main") == before


def test_a_failed_pull_that_is_not_a_conflict_is_not_treated_as_one(world):
    """The remote is unreachable: nothing is rebuilt or committed, and the job fails."""
    remote, bot, person, shim = world
    bot_run(bot)
    no_sleep(shim)
    log = shim / "site.log"
    py = shim / "python"
    py.write_text(f"#!/bin/sh\necho site >> {log}\n")
    git(bot, "remote", "set-url", "origin", str(remote) + "-gone")
    before = git(bot, "rev-parse", "HEAD")
    assert push(bot, shim).returncode != 0
    assert not log.exists()
    assert git(bot, "rev-parse", "HEAD") == before


def test_a_pull_that_fails_once_for_another_reason_is_retried_and_then_pushed(world):
    """The remote is unreachable on the first try and back on the second: the script tries again and pushes."""
    remote, bot, person, shim = world
    bot_run(bot)
    git(bot, "remote", "set-url", "origin", str(remote) + "-gone")
    sleeper = shim / "sleep"  # runs between the tries: the remote comes back
    sleeper.write_text(f"#!/bin/sh\ngit -C {bot} remote set-url origin {remote}\n")
    sleeper.chmod(0o755)
    assert push(bot, shim).returncode == 0
    assert git(remote, "show", "main:data/discovery/domains.csv") == "domain\nbot crawl"
