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


# Keep a shell word intact across quotes and newlines. A comment can start only
# at a token boundary, not in the unquoted part of a word such as fix#1.
TOKEN = re.compile(
    r"[ \t\r]+|\#[^\n]*|\n|&&|\|\||>&|&>|[;&|]|\(\)|[()]|<<<|<<-?|[<>]|"
    r'''(?:[^\s;&|()<>"'\\]|\\.|'[^']*'|"(?:[^"\\]|\\.)*")+''',
    re.S,
)


def shell_tokens(run):
    pos = 0
    heredocs = []
    redirect = None
    while pos < len(run):
        match = TOKEN.match(run, pos)
        if not match:
            raise ValueError(f"Unsupported shell token at {run[pos:pos + 30]!r}")
        token = match[0]
        pos = match.end()
        if token == "\n":
            for delimiter, strip_tabs in heredocs:
                while pos < len(run):
                    end = run.find("\n", pos)
                    end = len(run) if end < 0 else end
                    line = run[pos:end]
                    pos = end + 1
                    if (line.lstrip("\t") if strip_tabs else line) == delimiter:
                        break
                else:
                    raise ValueError(f"Unterminated heredoc: {delimiter}")
            heredocs.clear()
        elif token.isspace() or token.startswith("#"):
            continue
        elif redirect:
            heredocs.append((shlex.split(token)[0], redirect == "<<-"))
            redirect = None
        elif token in ("<<", "<<-"):
            redirect = token
        yield token


def commands(run):
    """Yield simple commands and group boundaries with their adjacent operators."""
    words = []
    before = None
    for token in shell_tokens(run.replace("\\\n", "")):
        if token in ("&&", "||", ";", "|", "&", "\n"):
            if token == "\n" and not words and before in ("&&", "||", "|"):
                continue
            after = None if token == "\n" else token
            if words:
                yield before, words, after
            before, words = after, []
        elif token in ("(", ")", "{", "}"):
            if words:
                yield before, words, None
                before, words = None, []
            yield before, [token], None
            before = None
        else:
            words.extend(shlex.split(token))
    if words:
        yield before, words, None


def command_words(words):
    for i, word in enumerate(words):
        if word not in ("if", "then", "else", "elif", "while", "until", "do", "!", "env") and not re.match(
            r"[A-Za-z_][A-Za-z_0-9]*=", word
        ):
            return words[i:]
    return []


def workflow_commands(text):
    return (cmd for steps in job_steps(text) for step in steps for cmd in commands(step.get("run", "")))


def single_run(script):
    return "jobs:\n  job:\n    steps:\n      - run: |\n          " + script.replace("\n", "\n          ")
