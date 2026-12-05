#!/usr/bin/env python3
"""agentic-push-ticket.py <repo-path>: push the ticket branch of one ticket worktree. The only way a ticket session pushes.

The guard refuses every `git push`. This wrapper is its own gate. It refuses (exit 2) unless
- the runner marked the session as the worker of the ticket (AGENTIC_RUN_ROLE=worker, AGENTIC_RUN_ID,
  AGENTIC_RUN_PROJECT; acceptance and review sessions get another role),
- <repo-path> is the worktree of one of the ticket's repos,
- the worktree is on the ticket branch as the runner names it, and that is not the main branch,
- that repo has `push_url` in the contract, the same in the file and in its committed version on the main
  branch of the project (the owner pre-authorises per repo by writing and committing the key).

It pushes the commit to push_url as refs/heads/ticket/<ID>, never forced, never with a `+` refspec. If that remote
branch has diverged (the runner rebased the branch after a red merge gate), it pushes to ticket/<ID>-r<N> with the
next free N instead. The push runs from an empty repo of its own that borrows the objects of the worktree, without
GIT_* variables and without hooks: remotes, pushurl, push refspecs, URL rewrites and hooks of the worktree, which
a session can change, play no part.

shortcut: a session can set the AGENTIC_RUN_* variables itself and can commit on the main branch; this is no
sandbox, it narrows what an honest mistake or an injected instruction can do. Sandbox the sessions when that
is not enough.

Exit: 0 pushed (prints url, remote ref and commit), 2 refused, 1 git failed, 4 contract unreadable.
"""
import importlib.util
import json
import os
import re
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ENV = dict({k: v for k, v in os.environ.items() if not k.startswith("GIT_")}, GIT_TERMINAL_PROMPT="0")


def refuse(msg):
    print("agentic-push: refused: " + msg, file=sys.stderr)
    sys.exit(2)


def git(cwd, *args, check=True):
    r = subprocess.run(["git", "-C", cwd] + list(args), env=ENV, text=True, capture_output=True)
    if check and r.returncode != 0:
        print("agentic-push: git %s failed: %s" % (" ".join(args[:6]), (r.stderr or r.stdout).strip()[-300:]),
              file=sys.stderr)
        sys.exit(1)
    return r.stdout.strip() if r.returncode == 0 else None


def main(argv):
    if len(argv) != 1 or argv[0].startswith("-"):
        refuse("usage: agentic-push-ticket.py <repo-path>, no other arguments")
    tid, project, role = (os.environ.get("AGENTIC_RUN_" + k, "") for k in ("ID", "PROJECT", "ROLE"))
    if role != "worker" or not tid or not os.path.isdir(project):
        refuse("only the worker session of a ticket run pushes")
    spec = importlib.util.spec_from_file_location("agentic_run", os.path.join(HERE, "agentic-run.py"))
    ar = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ar)
    c = ar.load_contract(project)
    t = ar.load_tickets(project, c).get(tid) or refuse("unknown ticket " + tid)
    wt = os.path.realpath(argv[0])
    name = next((n for n, _, _ in ar.ticket_repos(t, c, project)
                 if os.path.realpath(os.path.join(project, ".agentic-run", "wt", tid, n)) == wt), None)
    if name is None:
        refuse("%s is not a worktree of ticket %s" % (argv[0], tid))
    branch, main_branch = ar.ticket_branch(tid), c.get("main_branch", "main")
    if branch == main_branch or git(wt, "rev-parse", "--abbrev-ref", "HEAD", check=False) != branch:
        refuse("the worktree is not on %s, or that is the main branch" % branch)
    url = c["repos"][name].get("push_url")
    try:  # the contract file is writable for a session: the committed version on the main branch must agree
        committed = json.loads(git(project, "show", "%s:.claude/agentic-run.json" % main_branch, check=False) or "{}")
        same = url == committed["repos"][name]["push_url"]
    except (ValueError, KeyError, TypeError):
        same = False
    if not url or not same or not isinstance(url, str) or url.startswith("-"):
        refuse("repo %s has no push_url in the contract as committed on %s" % (name, main_branch))

    sha = git(wt, "rev-parse", "--verify", "refs/heads/" + branch)
    objects = os.path.join(os.path.realpath(os.path.join(wt, git(wt, "rev-parse", "--git-common-dir"))), "objects")
    with tempfile.TemporaryDirectory() as tmp:
        git(tmp, "init", "-q", "--bare")
        with open(os.path.join(tmp, "objects", "info", "alternates"), "w", encoding="utf-8") as f:
            f.write(objects + "\n")
        git(tmp, "update-ref", "refs/heads/" + branch, sha)
        ref = "refs/heads/" + branch
        remote = dict(reversed(line.split("\t")) for line in git(tmp, "ls-remote", "--heads", "--", url, ref, ref + "-r*").splitlines())
        rounds = sorted((int(m.group(1) or 1), r) for r in remote
                        for m in [re.fullmatch(re.escape(ref) + r"(?:-r([0-9]+))?", r)] if m)
        target = ref
        if rounds:  # fast-forward the newest name, or take the next one: a diverged branch is never forced
            n, target = rounds[-1]
            if remote[target] != sha and git(tmp, "merge-base", "--is-ancestor", remote[target], sha, check=False) is None:
                target = "%s-r%d" % (ref, n + 1)
        if remote.get(target) != sha:
            git(tmp, "-c", "core.hooksPath=/dev/null", "-c", "push.default=nothing", "push", "-q", "--", url,
                "%s:%s" % (ref, target))
    print("pushed %s %s %s" % (url, target, sha[:12]))


if __name__ == "__main__":
    main(sys.argv[1:])
