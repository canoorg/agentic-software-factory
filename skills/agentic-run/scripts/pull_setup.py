#!/usr/bin/env python3
"""pull_setup.py: fast-forward ~/.claude to the head of its default branch on origin (GitHub) once the tests of that commit ran green.

Run by the launchd job `agentic-software-factory.pull-setup` (../launchd/). A pull needs all of: no `agentic-run.py start`
process runs, no tracked file of ~/.claude is changed, the fetched head is a fast-forward of the local branch, and GitHub
reports every push run of .github/workflows/tests.yml for that commit as completed with the conclusion success. The API is read
without a token. Anything else leaves the commit and the tree as they are.

One line per pull, refusal, deferral or failure goes to ~/.claude/state/pull-setup.log: time, outcome, commit, detail. Outcomes:
pulled; deferred (a start runs or the run is still going: the next tick tries again; no notification); refused (a rule above
does not hold or GitHub's answer cannot be read) and failed (git or the call did not work): both show a notification, and a
notification that does not show writes a second line, failed. Every call runs with HOME set to an empty directory, outside the
user's git config and without credential variables, so no ~/.netrc, header, askpass or helper of the user reaches a remote.
Exit 0 pulled, nothing to pull or deferred, 1 refused or failed.
"""
import datetime
import json
import os
import re
import signal
import subprocess
import sys

SETUP = os.path.join(os.path.expanduser("~"), ".claude")
LOG = os.path.join(SETUP, "state", "pull-setup.log")
WORKFLOW_PATH = ".github/workflows/tests.yml"
API_SECONDS = 30
GIT_REMOTE_SECONDS = 120
GIT_LOCAL_SECONDS = 30
NOTIFY_SECONDS = 30
HOME_WITHOUT_NETRC = "/var/empty"
GITHUB_ORIGIN = re.compile(r"^https://github\.com/([\w.-]+)/([\w.-]+?)(?:\.git)?/?$")
CREDENTIAL_KEY = re.compile(r"TOKEN|SECRET|PASSWORD|CREDENTIAL|ASKPASS|SSH_AUTH_SOCK|^GH_|^GITHUB_|^GITLAB_|^GIT_", re.IGNORECASE)
GIT_SAFE = ["-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false", "-c", "credential.helper=", "-c", "protocol.ssh.allow=never", "-c", "core.askPass="]
PULLED, DEFERRED, REFUSED, FAILED = "pulled", "deferred", "refused", "failed"


class Stop(Exception):
    def __init__(self, outcome, detail):
        super().__init__(detail)
        self.outcome = outcome
        self.detail = detail
        self.commit = ""


def clean_environment():
    env = {k: v for k, v in os.environ.items() if not CREDENTIAL_KEY.search(k)}
    env.update(HOME=HOME_WITHOUT_NETRC, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1", GIT_TERMINAL_PROMPT="0", GIT_NO_REPLACE_OBJECTS="1", GIT_OPTIONAL_LOCKS="0", LC_ALL="C")
    return env


def run(args, seconds):
    """(exit code, output, error output) of a call that ends after `seconds`, its process group killed; with `seconds` None the
    call runs to its end."""
    proc = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                            env=clean_environment(), start_new_session=True)
    try:
        out, error = proc.communicate(timeout=seconds)
    except subprocess.TimeoutExpired:
        os.killpg(proc.pid, signal.SIGKILL)
        proc.communicate()
        raise Stop(FAILED, "%s gave no answer within %d s" % (args[0], seconds))
    return proc.returncode, out.rstrip(), error.strip()


def git(*args, seconds=GIT_LOCAL_SECONDS, ok=(0,)):
    code, out, error = run(["git", "-C", SETUP] + GIT_SAFE + list(args), seconds)
    if code not in ok:
        raise Stop(FAILED, "git %s: %s" % (args[0], " ".join((error or out).split())[-200:] or "exit %d" % code))
    return code, out


def current_branch():
    _, out = git("symbolic-ref", "--quiet", "--short", "HEAD", ok=(0, 1))
    if not out:
        raise Stop(REFUSED, "HEAD is detached, there is no branch to fast-forward")
    return out


def github_repo():
    _, url = git("config", "--get", "remote.origin.url")
    found = GITHUB_ORIGIN.match(url)
    if not found:
        raise Stop(REFUSED, "origin is not an https://github.com/<owner>/<repo> URL")
    return "%s/%s" % found.groups()


def fetch_head(branch):
    _, symref = git("ls-remote", "--symref", "origin", "HEAD", seconds=GIT_REMOTE_SECONDS)
    default = re.match(r"ref: refs/heads/(\S+)\s+HEAD", symref)
    if not default or default.group(1) != branch:
        raise Stop(REFUSED, "the local branch %s is not the default branch of origin (%s)"
                   % (branch, default.group(1) if default else "unknown"))
    git("fetch", "--quiet", "--no-tags", "--no-recurse-submodules", "origin", "refs/heads/" + branch, seconds=GIT_REMOTE_SECONDS)
    return git("rev-parse", "FETCH_HEAD^{commit}")[1]


def is_ancestor(older, newer):
    return git("merge-base", "--is-ancestor", older, newer, ok=(0, 1))[0] == 0


def start_running():
    code, out, error = run(["ps", "-axo", "command="], GIT_LOCAL_SECONDS)
    if code != 0:
        raise Stop(FAILED, "ps: %s" % (error or "exit %d" % code))
    for line in out.splitlines():
        words = line.split()
        for i, word in enumerate(words[:-1]):
            if os.path.basename(word) == "agentic-run.py" and words[i + 1] == "start":
                return True
    return False


def tracked_changes():
    _, out = git("status", "--porcelain", "--untracked-files=no")
    return [line[3:] for line in out.splitlines()]


def refuse_filters():
    _, out = git("config", "--show-scope", "--get-regexp", r"^filter\..*\.(smudge|clean|process)$", ok=(0, 1))
    own = [line.split()[1] for line in out.splitlines() if line.split()[0] in ("local", "worktree")]
    if own:
        raise Stop(REFUSED, "the repo defines a filter that would run on the checkout: %s" % own[0])


def refuse_repo_headers():
    _, out = git("config", "--get-regexp", r"^http\..*extraheader$", ok=(0, 1))
    if out:
        raise Stop(REFUSED, "the repo defines an http extraheader that would go to the remote: %s" % out.split()[0])


def run_verdict(repo, commit):
    url = "https://api.github.com/repos/%s/actions/runs?head_sha=%s&event=push&per_page=100" % (repo, commit)
    code, out, error = run(["curl", "-q", "-sS", "--fail", "--proto", "=https", "--max-time", str(API_SECONDS),
                            "-H", "Accept: application/vnd.github+json", "-H", "X-GitHub-Api-Version: 2022-11-28", url],
                           API_SECONDS + 10)
    if code != 0:
        raise Stop(FAILED, "GitHub's API: %s" % (error[:200] or "curl exit %d" % code))
    try:
        answer = json.loads(out)
        runs, total = answer["workflow_runs"], answer["total_count"]
        assert isinstance(runs, list) and isinstance(total, int)
    except (ValueError, KeyError, TypeError, AssertionError):
        raise Stop(REFUSED, "GitHub's answer cannot be read")
    if total > len(runs):
        raise Stop(REFUSED, "GitHub lists %d runs of the commit, more than one page of %d" % (total, len(runs)))
    mine = [r for r in runs if isinstance(r, dict) and r.get("path") == WORKFLOW_PATH and r.get("head_sha") == commit
            and r.get("event") == "push"]
    if not mine:
        raise Stop(REFUSED, "no run of %s for this commit" % WORKFLOW_PATH)
    broken = [r for r in mine if r.get("status") == "completed" and r.get("conclusion") != "success"]
    if broken:
        raise Stop(REFUSED, "the run of %s ended %s" % (WORKFLOW_PATH, broken[0].get("conclusion")))
    unfinished = [r for r in mine if r.get("status") != "completed"]
    if unfinished:
        raise Stop(DEFERRED, "the run of %s is %s" % (WORKFLOW_PATH, unfinished[0].get("status")))


def pull_if_allowed():
    """Stops with the outcome, also when the pull happened; Stop.commit is the fetched head once there is one, the local head
    before."""
    commit = ""
    try:
        branch = current_branch()
        head = commit = git("rev-parse", "HEAD")[1]
        repo = github_repo()
        refuse_repo_headers()
        fetched = commit = fetch_head(branch)
        if fetched == head or is_ancestor(fetched, head):
            return
        if not is_ancestor(head, fetched):
            raise Stop(REFUSED, "the head of origin is not a fast-forward of %s" % branch)
        refuse_filters()
        run_verdict(repo, fetched)
        if start_running():
            raise Stop(DEFERRED, "an agentic-run.py start process runs, the next tick tries again")
        changed = tracked_changes()
        if changed:
            raise Stop(REFUSED, "tracked file changed: %s" % ", ".join(changed[:5]))
        git("merge", "--quiet", "--ff-only", fetched, seconds=None)
        if git("rev-parse", "HEAD")[1] != fetched:
            raise Stop(FAILED, "the fast-forward did not reach the fetched head")
        raise Stop(PULLED, "fast-forwarded %s from %s" % (branch, head[:12]))
    except Stop as stop:
        stop.commit = commit
        raise


def write_line(outcome, commit, detail):
    line = "%s %s %s %s" % (datetime.datetime.now().isoformat(timespec="seconds"), outcome, commit or "-", " ".join(detail.split()))
    os.makedirs(os.path.dirname(LOG), exist_ok=True)
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(line + "\n")
    print(line, file=sys.stderr)


def notification_error(message):
    """Why the notification did not show, empty when it did."""
    try:
        code, _, error = run(["osascript", "-e", "on run argv", "-e", "display notification (item 1 of argv) with title "
                              "\"agentic-software-factory\" sound name \"Basso\"", "-e", "end run", message], NOTIFY_SECONDS)
    except Stop as stop:
        return stop.detail
    return "" if code == 0 else error or "exit %d" % code


def record(outcome, commit, detail):
    write_line(outcome, commit, detail)
    if outcome in (REFUSED, FAILED):
        error = notification_error("setup not pulled (%s %s): %s" % (outcome, (commit or "-")[:12], " ".join(detail.split())))
        if error:
            write_line(FAILED, commit, "notification failed: %s" % error[:200])


def main():
    try:
        pull_if_allowed()
    except Stop as stop:
        record(stop.outcome, stop.commit, stop.detail)
        return 1 if stop.outcome in (REFUSED, FAILED) else 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
