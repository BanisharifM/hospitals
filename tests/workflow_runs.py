"""Read the shell commands in workflow steps without executing them."""

import re
import shlex
from textwrap import dedent


def blocks(lines):
    """Group sibling workflow lines with their indented content."""
    header = None
    body = []
    for line in lines:
        content = line.lstrip()
        if content and not content.startswith("#"):
            indent = len(line) - len(content)
            if header is None or indent < level or (indent == level and (
                header.lstrip().startswith("- ") or not content.startswith("- ")
            )):
                if header is not None:
                    yield header, body
                header, level, body = line, indent, []
                continue
        body.append(line)
    if header is not None:
        yield header, body


def section(lines, name):
    for header, body in blocks(lines):
        if header.partition("#")[0].strip() == name + ":":
            return body
    return []


def read_step(header, body):
    first = re.sub(r"^( *)- ", r"\1  ", header)
    step = {}
    for field, nested in blocks([first, *body]):
        key, _, value = field.strip().partition(":")
        value = value.strip()
        if key == "run":
            if re.fullmatch(r"\|[+-]?(?:\s+#.*)?", value):
                value = dedent("\n".join(nested))
            elif value.startswith((">", "|", "'", '"')) or any(
                line.strip() and not line.lstrip().startswith("#") for line in nested
            ):
                raise ValueError(f"Unsupported workflow run syntax: {field}")
            step[key] = value
        elif key == "if":
            step[key] = value
        elif key == "continue-on-error":
            step[key] = value.partition("#")[0].strip().lower() != "false"
    return step


def job_steps(text):
    for _, job in blocks(section(text.splitlines(), "jobs")):
        yield [read_step(header, body) for header, body in blocks(section(job, "steps"))]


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
