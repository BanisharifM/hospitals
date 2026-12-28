"""Read the shell commands in workflow steps without executing them."""

import re
import shlex

import yaml


def job_steps(text):
    return (job.get("steps", []) for job in yaml.safe_load(text)["jobs"].values())


def commands(run):
    """Yield the simple commands in the workflow's shell lists, with their adjacent operators."""
    run = re.sub(r"(&&|\|\|)[ \t]*\n", r"\1 ", run.replace("\\\n", ""))
    for line in run.splitlines():
        lexer = shlex.shlex(line, posix=True, punctuation_chars="|&;")
        lexer.whitespace_split = True
        words = []
        before = None
        for token in lexer:
            if token in ("&&", "||", ";", "|"):
                if words:
                    yield before, words, token
                before, words = token, []
            else:
                words.append(token)
        if words:
            yield before, words, None


def workflow_commands(text):
    return (cmd for steps in job_steps(text) for step in steps for cmd in commands(step.get("run", "")))


def single_run(script):
    return "jobs:\n  job:\n    steps:\n      - run: |\n          " + script.replace("\n", "\n          ")
