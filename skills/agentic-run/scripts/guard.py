#!/usr/bin/env python3
"""PreToolUse hook for workflow sessions: refuse shell commands that match the project's "forbidden" regexes.

Only active when the contract lists patterns. Off by default. There is no allow-list: what is forbidden is
forbidden for every session. A push goes through agentic-push-ticket.py, which is its own gate.

Permission deny rules proved unreliable here (a command-rewriting hook approves commands before the
rules are consulted), so the check lives in a hook, which runs in every permission mode.
shortcut: a regex on the command text stops accidents, not a determined bypass (`bash -c`, a script, a Makefile
or an alias still hide a command); move risky tickets to mode owner or a sandbox when workers get cloud credentials.
"""
import json
import os
import re
import shlex
import sys

SEGMENT = re.compile(r"\$\(|[|;&\n`]")  # a new command starts after | ; & newline, $( and a backtick


ASSIGNMENT = re.compile(r"[A-Za-z_]\w*=")
KEYWORDS = {"command", "builtin", "nohup", "time", "exec", "eval", "do", "then", "else", "elif", "if", "while",
            "until", "{", "(", "!"}
OPTIONED = {"env", "xargs", "sudo"}  # wrappers with options of their own


def forms(segment):
    """The segment as written, and as the command it runs: leading assignments, wrappers and shell keywords
    dropped, the program reduced to its basename, tokens joined by single spaces. So `env X=1 /usr/bin/git push`
    is held against the patterns as `git push`.

    Where the start of the command is not certain, every later token counts as a possible start: after a wrapper
    with options (an option may take a value) and in a segment that shlex cannot tokenise (an open quote)."""
    try:
        tokens, loose = shlex.split(segment), False
    except ValueError:
        tokens, loose = [t.lstrip("\"'") for t in segment.split()], True
    while tokens:
        tokens[0] = tokens[0].lstrip("(") or "("
        head = os.path.basename(tokens[0])
        if ASSIGNMENT.match(tokens[0]) or head in KEYWORDS:
            tokens = tokens[1:]
        elif head == "rtk":
            tokens = tokens[2:] if tokens[1:2] == ["proxy"] else tokens[1:]
        elif head in OPTIONED:
            tokens, loose = tokens[1:], True
            while tokens and (tokens[0].startswith("-") or ASSIGNMENT.match(tokens[0])):
                tokens = tokens[1:]
        else:
            break
    starts = range(len(tokens)) if loose else range(min(1, len(tokens)))
    return [segment] + [" ".join([os.path.basename(tokens[i])] + tokens[i + 1:]) for i in starts]


def blocked(command, forbidden):
    """The forbidden pattern that refuses the command, or None: a pattern that matches the whole command, or
    one of its segments as written or in a normalised form.

    Two variants of the command are checked and either may refuse: as received, and with line continuations
    joined (a backslash before a newline, itself not escaped). The join only adds a variant, so it can never
    remove a boundary: in `echo \\\\<newline>git push` the newline still starts a command."""
    joined = re.sub(r"(?<!\\)((?:\\\\)*)\\\r?\n", r"\1 ", command)
    texts = []
    for variant in dict.fromkeys((command, joined)):
        texts += [variant] + [form for segment in SEGMENT.split(variant) for form in forms(segment.strip())]
    return next((p for p in forbidden for t in texts if re.search(p, t, re.M)), None)


def main():
    try:
        command = json.load(sys.stdin).get("tool_input", {}).get("command", "")
        hit = blocked(command, json.loads(os.environ.get("AGENTIC_RUN_FORBIDDEN", "[]")))
    except Exception as e:  # unreadable hook input, list or pattern: refuse, an unchecked command must not run
        print("agentic-run: the guard could not check this command (%s: %s). Refused; report blocked if it stays."
              % (type(e).__name__, e), file=sys.stderr)
        sys.exit(2)
    if hit:
        print("agentic-run: command forbidden (pattern %s). Do not work around it. If the step is needed, "
              "report blocked." % hit, file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    if sys.argv[1:] == ["--selftest"]:
        push = [r"\bgit\b[^|;&\n]*\bpush\b"]
        assert blocked("git push", push) and blocked("rtk git -C x push origin main", push)
        assert not blocked("git status && echo push", push) and not blocked("git push", [])
        assert blocked("terraform apply -auto-approve", [r"\bterraform\b[^|;&\n]*\bapply\b"])
        assert blocked("echo a\ngit push", [r"^git push"]) and not blocked("echo git push", [r"^git push"])  # re.M
        defaults = os.path.join(os.path.expanduser("~"), ".claude", "agentic-run.defaults.json")
        if os.path.isfile(defaults):  # the command-start alternatives of the default list
            with open(defaults, encoding="utf-8") as f:
                default = json.load(f)["forbidden"]
            for cmd in ("git push", "  git push", "echo a\ngit push", "echo a\n\tgit push", "echo $(git push)",
                        "echo `git push`", "true && git push", "false || git push", "true;git push", "(git push)",
                        "sudo git push", "rtk proxy git push", "a | gcloud auth list", "x=$(terraform -chdir=e apply)"):
                assert blocked(cmd, default), cmd
            # A wrapper, a prefix or a shell keyword in front of the command does not hide it.
            guarded = ("git push origin main", "gcloud auth list", "terraform apply -auto-approve",
                       "kubectl --context prod get pods")
            for bypass in ("env %s", "env -i FOO=1 %s", "VAR=x %s", "A=1 B=2 %s", "command %s", "builtin %s",
                           "nohup %s", "time %s", "exec %s", "eval %s", "echo x | xargs %s", "xargs -n 1 %s",
                           "sudo -u root %s", "sudo --user root %s", "rtk %s", "rtk proxy %s", "/usr/bin/%s",
                           "./bin/%s", "for i in 1 2; do %s; done", "if true; then %s; fi",
                           "if false; then true; else %s; fi", "while %s; do true; done", "{ %s; }", "( %s )",
                           "! %s", "true && nohup env X=1 /opt/bin/%s", "sudo -u root env X=1 %s"):
                for cmd in guarded:
                    assert blocked(bypass % cmd, default), bypass % cmd
            # A line continuation hides nothing, and joining one never removes a command boundary:
            # after an escaped backslash the newline is a real one and `git push` a command of its own.
            for cmd in ("git \\\npush", "git \\\n push", "git -C x \\\r\n  push origin main", "git -C x push",
                        "env git push", "echo \\\\\ngit push", "echo \\\\\\\\\n  git push", "echo '\\'\ngit push",
                        "true && git \\\n push \\\n origin main"):
                assert blocked(cmd, default), repr(cmd)
            for cmd in ("echo a \\\n b", "echo '\\\\'\ngit status", "git commit \\\n -m x", "echo \\\\\ngit status"):
                assert not blocked(cmd, default), repr(cmd)
            # The push wrapper is no git push for the guard, whatever its repo path holds; it is its own gate.
            wrapper = os.path.join(os.path.dirname(os.path.abspath(__file__)), "agentic-push-ticket.py")
            for path in ("/p/.agentic-run/wt/BE-3/shop-gitops", "wt/git", "../git-push"):
                assert not blocked("python3 %s %s" % (wrapper, path), default), path
            assert blocked("python3 %s wt/app && git push" % wrapper, default)
            assert blocked("bash -c \"git push; echo done\"", default)  # an open quote: every token may start it
            # Must stay allowed. `echo git push` and `echo "git push"` stay allowed too: echo is no wrapper,
            # the words are its arguments. A heredoc line that starts with a guarded command is refused.
            for cmd in ("git status", "echo git push", "echo \"git push\"", "git log --grep push", "terraform plan",
                        "cat gcloud.md", "env FOO=1 git status", "sudo -u root ls", "time make check",
                        "find . -name '*.tf' | xargs grep -l terraform", "kubectl --context k3d-shop get pods",
                        "git commit -m \"A-1: guard added; pushes are refused\"",
                        "git commit -m \"$(cat <<'EOF'\nA-1: refuse git push\n\nBody & more.\nEOF\n)\""):
                assert not blocked(cmd, default), cmd
            assert blocked("git commit -m \"$(cat <<'EOF'\ngit push is refused\nEOF\n)\"", default)
        span = r"x ; y"  # a pattern across a segment border matches the whole command
        assert blocked("true && x ; y", [span]) == span and not blocked("x && y", [span])
        print("guard ok")
    else:
        main()
