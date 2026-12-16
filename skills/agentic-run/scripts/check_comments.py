#!/usr/bin/env python3
"""check_comments.py <repo>: print every comment of the Python and workflow files git tracks there, as file:line: text.

Exit 1 when there is one. A docstring is no comment, nor is a line a tool reads: the interpreter in the
first line and a directive of flake8 or Ruff."""
import io
import os
import re
import subprocess
import sys
import tokenize

INTERPRETER = re.compile(r"#!/\S+( \S+)?")
LINTER_DIRECTIVE = re.compile(r"# noqa: [A-Z]+\d+")
QUOTED = re.compile(r"'[^']*'|\"(?:\\.|[^\"\\])*\"")
WORKFLOW_COMMENT = re.compile(r"(?:^|\s)(#.*)")


def python_comments(text):
    return [(token.start[0], token.string) for token in tokenize.generate_tokens(io.StringIO(text).readline)
            if token.type == tokenize.COMMENT]


def workflow_comments(text):
    """Also those of a script in a `run` block. A quoted text is blanked out first, so its `#` starts no comment."""
    found = []
    for number, line in enumerate(text.splitlines(), 1):
        comment = WORKFLOW_COMMENT.search(QUOTED.sub(lambda quoted: "_" * len(quoted.group()), line))
        if comment:
            found.append((number, line[comment.start(1):]))
    return found


def comments(repo):
    tracked = subprocess.run(["git", "-C", repo, "ls-files", "-z", "--", "*.py", ".github/workflows", ".gitlab-ci.yml"],
                             capture_output=True, text=True, check=True, timeout=60).stdout
    for name in sorted(filter(None, tracked.split("\0"))):
        with open(os.path.join(repo, name), encoding="utf-8") as f:
            text = f.read()
        for number, comment in (python_comments if name.endswith(".py") else workflow_comments)(text):
            if not (number == 1 and INTERPRETER.fullmatch(comment) or LINTER_DIRECTIVE.fullmatch(comment)):
                yield "%s:%d: %s" % (name, number, comment)


if __name__ == "__main__":
    found = list(comments(sys.argv[1]))
    print("\n".join(found), end="\n" if found else "")
    sys.exit(1 if found else 0)
