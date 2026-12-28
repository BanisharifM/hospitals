"""Tests for GitHub Actions discover workflow git identity configuration."""

from pathlib import Path

import pytest

from workflow_runs import command_words, commands, job_steps, single_run

DISCOVER_WORKFLOW = (
    Path(__file__).resolve().parent.parent / ".github" / "workflows" / "discover.yml"
)

CLOSING = {"if": "fi", "case": "esac", "while": "done", "until": "done", "for": "done"}


def has_commit_identity(text):
    seen_commit = False
    for steps in job_steps(text):
        prior = set()
        for step in steps:
            configured = prior.copy()
            conditional = []
            function_header = False
            chain = set()
            for before, words, after in commands(step.get("run", "")):
                if before != "&&":
                    chain.clear()
                if words[0] in ("then", "else", "do"):
                    words = words[1:]
                if not words:
                    continue
                keyword = words[0]
                if keyword in CLOSING:
                    conditional.append(CLOSING[keyword])
                elif keyword in ("{", "(") and (conditional or function_header or before not in (None, ";")):
                    conditional.append("}" if keyword == "{" else ")")
                elif conditional and keyword == conditional[-1]:
                    conditional.pop()
                function_header = keyword == "function" or words[-1] == "()"
                words = command_words(words)
                if words[:2] == ["git", "commit"]:
                    seen_commit = True
                    if (configured | chain) != {"user.name", "user.email"}:
                        return False
                if not conditional and words[:2] == ["git", "config"]:
                    args = words[2:]
                    if args[:1] == ["--global"]:
                        args = args[1:]
                    if len(args) == 2 and args[0] in ("user.name", "user.email") and args[1]:
                        if before in (None, ";") and after in (None, ";"):
                            configured.add(args[0])
                        if after == "&&" and before != "||":
                            chain.add(args[0])
            if "if" not in step and not step.get("continue-on-error"):
                prior = configured
    return seen_commit


def test_discover_workflow_sets_git_identity_unconditionally():
    assert has_commit_identity(DISCOVER_WORKFLOW.read_text())


CONFIG = 'git config user.name Bot\n          git config user.email bot@example.org'
PREFIX = "jobs:\n  publish:\n    steps:\n"
STEP = "      - run: |\n          "


@pytest.mark.parametrize("steps,valid", [
    (STEP + "git config user.name Bot && git config user.email bot@example.org && git commit", True),
    (STEP + CONFIG + "\n" + STEP + "git commit", True),
    ("      - if: condition\n        run: |\n          " + CONFIG + "\n          git commit", True),
    (STEP + CONFIG + "\n        if: condition\n" + STEP + "git commit", False),
    (STEP + CONFIG + "\n  other:\n    steps:\n" + STEP + "git commit", False),
    (STEP + "# git config user.name Bot\n          git config user.email bot@example.org\n          git commit", False),
    (STEP + "test -f marker && git config user.name Bot\n          git config user.email bot@example.org\n          git commit", False),
    (STEP + "if test -n value; then\n          " + CONFIG + "\n          fi\n          git commit", False),
    (STEP + "git commit\n          " + CONFIG, False),
    (STEP + CONFIG + "\n          git commit\n  other:\n    steps:\n" + STEP + "git commit", False),
])
def test_identity_follows_executed_steps(steps, valid):
    assert has_commit_identity(PREFIX + steps) is valid


@pytest.mark.parametrize("setup", [
    "case $x in yes)\ngit config user.name Bot\ngit config user.email b@x;;\nesac",
    "setup() {\ngit config user.name Bot\ngit config user.email b@x\n}",
    "cat <<'EOF'\ngit config user.name Bot\ngit config user.email b@x\nEOF",
    "cat <<EOF\nit's not shell\nEOF",
    "true || git config user.name Bot && git config user.email b@x &&",
    "if outer; then if inner; then :; fi\ngit config user.name Bot\ngit config user.email b@x\nfi",
])
def test_skippable_setup_cannot_supply_identity(setup):
    assert not has_commit_identity(single_run(setup + "\ngit commit"))


def test_brace_group_can_supply_unconditional_identity():
    assert has_commit_identity(single_run("{\ngit config user.name Bot\ngit config user.email b@x\n}\ngit commit"))
