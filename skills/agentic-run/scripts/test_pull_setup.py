#!/usr/bin/env python3
"""Tests for pull_setup.py. Run: python3 test_pull_setup.py

The setup repo is a throwaway clone of a throwaway bare repo under a temporary HOME; its origin URL is the GitHub address and
`url.<bare>.insteadOf` sends git to the bare repo. GitHub's API is a fake `curl` that answers from samples/github-actions-runs.json
(recorded on 2026-12-10), the notification a fake `osascript`, the process list a fake `ps`, and `git` a shim that records its
arguments and environment and runs the real one, all on PATH. No test touches the real ~/.claude, the network or launchd.
"""
import copy
import hashlib
import html
import http.server
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(HERE, "pull_setup.py")
PLIST = os.path.join(os.path.dirname(HERE), "launchd", "agentic-software-factory.pull-setup.plist")
REAL_GIT = shutil.which("git")
ORIGIN_URL = "https://github.com/owner/setup.git"
WORKFLOW_PATH = ".github/workflows/tests.yml"
SECRETS = {"GITHUB_TOKEN": "ghp_0123456789abcdefghijklmnopqrstuvwxyz", "GH_TOKEN": "ghp_zyxwvutsrqponmlkjihgfedcba9876543210",
           "GITLAB_TOKEN": "glpat-aaaaaaaaaaaaaaaaaaaa", "GIT_ASKPASS": "/tmp/askpass", "MY_SECRET": "s3cr3t-value"}

RECORD = r"""
import json, os, sys
with open(os.environ["FAKE_CALLS"], "a") as f:
    f.write(json.dumps({"tool": os.path.basename(sys.argv[0]), "argv": sys.argv[1:], "env": dict(os.environ)}) + "\n")
"""
FAKE_CURL = RECORD + r"""
answer = open(os.environ["FAKE_GITHUB"]).read()
if answer == "timeout":
    print("curl: (28) Operation timed out after 30001 milliseconds with 0 bytes received", file=sys.stderr)
    sys.exit(28)
if answer == "403":
    print("curl: (22) The requested URL returned error: 403", file=sys.stderr)
    sys.exit(22)
if os.environ.get("FAKE_EXPECT_HEADER") and sys.stdin.read() != open(os.environ["FAKE_EXPECT_HEADER"]).read():
    print("curl: (22) The requested URL returned error: 401", file=sys.stderr)
    sys.exit(22)
if sys.argv[-1] != open(os.environ["FAKE_EXPECT_URL"]).read():
    print("curl: (22) The requested URL returned error: 404", file=sys.stderr)
    sys.exit(22)
sys.stdout.write(answer)
"""
FAKE_OSASCRIPT = RECORD + r"""
if os.environ.get("FAKE_NOTIFY_BROKEN"):
    print("execution error: no window server", file=sys.stderr)
    sys.exit(1)
"""
FAKE_PS = RECORD + r"""
sys.stdout.write(open(os.environ["FAKE_PROCESSES"]).read())
"""
GIT_SHIM = r"""
import hashlib, json, os, subprocess, sys
real, args, given = %r, sys.argv[1:], {}
if any(a in ("fetch", "ls-remote") for a in args):
    pairs = [x for i, a in enumerate(args[:-1]) if a == "-c" for x in ("-c", args[i + 1])]
    for host in ("gitlab.com", "elsewhere.example"):
        fill = subprocess.run([real] + pairs + ["credential", "fill"], input="protocol=https\nhost=%%s\n\n" %% host,
                              capture_output=True, text=True, env=dict(os.environ, GIT_TERMINAL_PROMPT="0"))
        password = dict(line.split("=", 1) for line in fill.stdout.splitlines() if "=" in line).get("password", "")
        given[host] = hashlib.sha256(password.encode()).hexdigest() if password else ""
with open(os.environ["FAKE_CALLS"], "a") as f:
    f.write(json.dumps({"tool": "git", "argv": args, "env": dict(os.environ), "credential": given}) + "\n")
os.execv(real, [real] + args)
""" % REAL_GIT
IDLE_PROCESSES = "/sbin/launchd\n/usr/bin/python3 /Users/x/.claude/skills/agentic-run/scripts/agentic-run.py next proj\n-zsh\n"
START_RUNNING = IDLE_PROCESSES + "/usr/bin/python3 /Users/x/.claude/skills/agentic-run/scripts/agentic-run.py start proj MAN-19\n"


def git(repo, *args):
    r = subprocess.run([REAL_GIT, "-C", repo] + list(args), capture_output=True, text=True,
                       env=dict(os.environ, GIT_CONFIG_GLOBAL="/dev/null", GIT_CONFIG_SYSTEM="/dev/null"))
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


SAMPLES = json.loads(read(os.path.join(HERE, "samples", "github-actions-runs.json")))


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


class Machine(unittest.TestCase):
    origin, notifier = ORIGIN_URL, "osascript"

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = os.path.realpath(tmp.name)
        self.home = os.path.join(self.root, "home")
        self.setup = os.path.join(self.home, ".claude")
        self.bare = os.path.join(self.root, "origin.git")
        self.work = os.path.join(self.root, "work")
        self.fake = os.path.join(self.root, "fake")
        self.calls = os.path.join(self.fake, "calls.jsonl")
        os.makedirs(os.path.join(self.fake, "bin"))
        for name, body in (("curl", FAKE_CURL), ("osascript", FAKE_OSASCRIPT), ("ps", FAKE_PS), ("git", GIT_SHIM)):
            path = os.path.join(self.fake, "bin", name)
            write(path, "#!" + sys.executable + "\n" + body)
            os.chmod(path, os.stat(path).st_mode | stat.S_IEXEC)
        git(self.root, "init", "-q", "--bare", "-b", "main", self.bare)
        git(self.root, "clone", "-q", self.bare, self.work)
        for key, value in (("user.name", "Test"), ("user.email", "test@example.org")):
            git(self.work, "config", key, value)
        self.first = self.push_commit("skills/a.txt", "one\n")
        git(self.root, "clone", "-q", self.bare, self.setup)
        git(self.setup, "config", "remote.origin.url", self.origin)
        git(self.setup, "config", "url.%s.insteadOf" % self.bare, self.origin)
        git(self.setup, "config", "user.name", "Owner")
        git(self.setup, "config", "user.email", "owner@example.org")
        self.processes = IDLE_PROCESSES

    def push_commit(self, name, text):
        write(os.path.join(self.work, name), text)
        git(self.work, "add", name)
        git(self.work, "commit", "-q", "-m", "change " + name)
        git(self.work, "push", "-q", "origin", "main")
        return git(self.work, "rev-parse", "HEAD")

    def runs_of(self, sha, kind="success", others=True):
        """GitHub's answer for `sha`, shaped by the recorded sample: the run of the tests workflow in the state `kind`, beside
        runs of other workflows (a failing one among them) that must play no part."""
        template = copy.deepcopy([r for r in SAMPLES["success"]["workflow_runs"] if r["path"].endswith("test.yml")][0])
        template.update(path=WORKFLOW_PATH, head_sha=sha, name="tests")
        if kind == "in_progress":
            template.update(SAMPLES["in_progress"]["workflow_runs"][0], path=WORKFLOW_PATH, head_sha=sha, name="tests")
        elif kind in ("failure", "cancelled", "skipped"):
            template["conclusion"] = kind
        noise = [dict(r, head_sha=sha) for r in SAMPLES["success"]["workflow_runs"] if not r["path"].endswith("test.yml")]
        noise.append(dict(SAMPLES["failure"]["workflow_runs"][0], head_sha=sha, event="push"))
        runs = ([] if kind == "missing" else [template]) + (noise if others else [])
        return json.dumps({"total_count": len(runs), "workflow_runs": runs})

    def pull(self, answer, processes=None, sha=None, extra_env=None):
        sha = sha or git(self.bare, "rev-parse", "main")
        for name, text in (("answer", answer), ("url", "https://api.github.com/repos/owner/setup/actions/runs?head_sha=%s"
                                                        "&event=push&per_page=100" % sha), ("ps", processes or self.processes)):
            write(os.path.join(self.fake, name), text)
        env = dict(os.environ, HOME=self.home, PATH=os.path.join(self.fake, "bin") + os.pathsep + os.environ["PATH"],
                   FAKE_CALLS=self.calls, FAKE_GITHUB=os.path.join(self.fake, "answer"),
                   FAKE_EXPECT_URL=os.path.join(self.fake, "url"), FAKE_PROCESSES=os.path.join(self.fake, "ps"),
                   GIT_CONFIG_GLOBAL="/dev/null", GIT_CONFIG_SYSTEM="/dev/null", **SECRETS)
        env.update(extra_env or {})
        return subprocess.run([sys.executable, SCRIPT], capture_output=True, text=True, env=env, timeout=120)

    def log_lines(self):
        path = os.path.join(self.setup, "state", "pull-setup.log")
        return read(path).splitlines() if os.path.exists(path) else []

    def recorded(self, tool=None):
        if not os.path.exists(self.calls):
            return []
        calls = [json.loads(line) for line in read(self.calls).splitlines()]
        return [c for c in calls if tool is None or c["tool"] == tool]

    def notifications(self):
        return self.recorded(self.notifier)

    def state(self):
        return (git(self.setup, "rev-parse", "HEAD"), git(self.setup, "rev-parse", "HEAD^{tree}"),
                git(self.setup, "status", "--porcelain", "--untracked-files=no"), sorted(os.listdir(os.path.join(self.setup, "skills"))))

    def assert_untouched(self, before):
        self.assertEqual(self.state(), before)

    def log_path(self):
        return os.path.join(self.setup, "state", "pull-setup.log")

    def serve_and_record_headers(self):
        seen = []

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(handler):
                seen.append(dict(handler.headers))
                handler.send_response(401)
                handler.send_header("WWW-Authenticate", 'Basic realm="x"')
                handler.send_header("Content-Length", "0")
                handler.end_headers()

            def log_message(handler, *args):
                pass

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return "http://127.0.0.1:%d/" % server.server_address[1], seen


class PullSetup(Machine):
    def test_all_hold_and_it_pulls_the_head_a_green_run_covers_and_logs_one_line_without_a_notification(self):
        new = self.push_commit("skills/b.txt", "two\n")
        r = self.pull(self.runs_of(new))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(git(self.setup, "rev-parse", "HEAD"), new)
        self.assertEqual(read(os.path.join(self.setup, "skills", "b.txt")), "two\n")
        lines = self.log_lines()
        self.assertEqual(len(lines), 1, lines)
        self.assertRegex(lines[0], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d pulled %s " % new)
        self.assertEqual(self.notifications(), [])
        api = self.recorded("curl")
        self.assertEqual(len(api), 1)
        self.assertIn("--max-time", api[0]["argv"])

    def test_nothing_new_makes_no_call_to_github_and_no_line(self):
        r = self.pull(self.runs_of(self.first))
        self.assertEqual((r.returncode, self.log_lines(), self.recorded("curl"), self.notifications()), (0, [], [], []))

    def test_a_run_that_is_not_a_success_is_no_pull_and_is_logged_with_the_commit(self):
        new = self.push_commit("skills/b.txt", "two\n")
        before = self.state()
        cases = (("failure", True), ("cancelled", True), ("skipped", True), ("missing", True), ("in_progress", False))
        for kind, notified in cases:
            with self.subTest(kind=kind):
                write(self.calls, "")
                if os.path.exists(self.log_path()):
                    os.remove(self.log_path())
                r = self.pull(self.runs_of(new, kind))
                self.assertEqual(r.returncode, 0 if kind == "in_progress" else 1, r.stderr)
                self.assert_untouched(before)
                lines = self.log_lines()
                self.assertEqual(len(lines), 1, lines)
                self.assertRegex(lines[0], r"^\S+ (refused|deferred) %s " % new)
                self.assertIn("deferred" if kind == "in_progress" else "refused", lines[0])
                self.assertEqual(len(self.notifications()), 1 if notified else 0)

    def test_a_run_of_another_workflow_or_another_commit_is_no_proof(self):
        new = self.push_commit("skills/b.txt", "two\n")
        before = self.state()
        only_others = json.loads(self.runs_of(new, "missing"))
        wrong_commit = json.loads(self.runs_of(new))
        for run in wrong_commit["workflow_runs"]:
            run["head_sha"] = self.first
        for name, answer in (("other workflows only", only_others), ("another commit", wrong_commit)):
            with self.subTest(name=name):
                r = self.pull(json.dumps(answer))
                self.assertEqual(r.returncode, 1)
                self.assert_untouched(before)

    def test_a_second_run_of_the_commit_that_failed_holds_the_pull(self):
        new = self.push_commit("skills/b.txt", "two\n")
        before = self.state()
        doc = json.loads(self.runs_of(new))
        again = copy.deepcopy([r for r in doc["workflow_runs"] if r["path"] == WORKFLOW_PATH][0])
        again.update(id=again["id"] + 1, conclusion="failure")
        doc["workflow_runs"].append(again)
        self.assertEqual(self.pull(json.dumps(doc)).returncode, 1)
        self.assert_untouched(before)

    def test_an_answer_that_cannot_be_read_a_timeout_or_a_refusal_of_github_each_leave_head_and_tree_and_show_a_notification(self):
        new = self.push_commit("skills/b.txt", "two\n")
        before = self.state()
        truncated = json.dumps({"total_count": 200, "workflow_runs": json.loads(self.runs_of(new))["workflow_runs"]})
        for name, answer in (("not json", "<html>rate limited</html>"), ("timeout", "timeout"), ("403", "403"),
                             ("no list", json.dumps({"message": "Not Found"})), ("more runs than the page", truncated),
                             ("run without conclusion field", json.dumps({"total_count": 1, "workflow_runs": [{"path": WORKFLOW_PATH,
                                                                          "head_sha": new, "status": "completed"}]}))):
            with self.subTest(name=name):
                write(self.calls, "")
                r = self.pull(answer)
                self.assertEqual(r.returncode, 1)
                self.assert_untouched(before)
                self.assertEqual(len(self.notifications()), 1)
                self.assertRegex(self.log_lines()[-1], r"^\S+ (failed|refused) %s " % new)

    def test_a_changed_tracked_file_is_no_pull_and_the_line_names_the_file(self):
        new = self.push_commit("skills/b.txt", "two\n")
        write(os.path.join(self.setup, "skills", "a.txt"), "edited by hand\n")
        before = self.state()
        r = self.pull(self.runs_of(new))
        self.assertEqual(r.returncode, 1)
        self.assert_untouched(before)
        self.assertEqual(read(os.path.join(self.setup, "skills", "a.txt")), "edited by hand\n")
        self.assertRegex(self.log_lines()[-1], r"^\S+ refused %s .*skills/a\.txt" % new)
        self.assertEqual(len(self.notifications()), 1)

    def test_a_staged_change_and_an_untracked_or_ignored_file_are_told_apart(self):
        new = self.push_commit("skills/b.txt", "two\n")
        write(os.path.join(self.setup, "state", "note.txt"), "untracked, not part of the setup\n")
        write(os.path.join(self.setup, "skills", "a.txt"), "staged\n")
        git(self.setup, "add", "skills/a.txt")
        self.assertEqual(self.pull(self.runs_of(new)).returncode, 1)
        self.assertRegex(self.log_lines()[-1], r"refused .*skills/a\.txt")
        git(self.setup, "reset", "-q", "--hard")
        r = self.pull(self.runs_of(new))
        self.assertEqual((r.returncode, git(self.setup, "rev-parse", "HEAD")), (0, new), r.stderr)

    def test_a_running_start_is_no_pull_and_the_next_tick_pulls(self):
        new = self.push_commit("skills/b.txt", "two\n")
        before = self.state()
        r = self.pull(self.runs_of(new), processes=START_RUNNING)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assert_untouched(before)
        self.assertRegex(self.log_lines()[-1], r"^\S+ deferred %s .*start" % new)
        r = self.pull(self.runs_of(new))
        self.assertEqual((r.returncode, git(self.setup, "rev-parse", "HEAD")), (0, new), r.stderr)
        self.assertRegex(self.log_lines()[-1], r"^\S+ pulled ")

    def test_a_head_that_is_no_fast_forward_is_not_pulled_and_is_reported(self):
        self.push_commit("skills/b.txt", "remote\n")
        write(os.path.join(self.setup, "skills", "c.txt"), "local\n")
        git(self.setup, "add", "skills/c.txt")
        git(self.setup, "commit", "-q", "-m", "local only")
        before = self.state()
        head = git(self.bare, "rev-parse", "main")
        r = self.pull(self.runs_of(head))
        self.assertEqual(r.returncode, 1)
        self.assert_untouched(before)
        self.assertRegex(self.log_lines()[-1], r"^\S+ refused %s .*fast-forward" % head)
        self.assertEqual(len(self.notifications()), 1)
        self.assertEqual(self.recorded("curl"), [])

    def test_a_detached_head_and_an_origin_that_is_no_github_repo_are_refused(self):
        new = self.push_commit("skills/b.txt", "two\n")
        git(self.setup, "checkout", "-q", "--detach")
        before = self.state()
        self.assertEqual(self.pull(self.runs_of(new)).returncode, 1)
        self.assertRegex(self.log_lines()[-1], r"refused .*branch")
        git(self.setup, "checkout", "-q", "main")
        git(self.setup, "config", "remote.origin.url", self.bare)
        git(self.setup, "config", "--unset-all", "url.%s.insteadOf" % self.bare)
        self.assertEqual(self.pull(self.runs_of(new)).returncode, 1)
        self.assertRegex(self.log_lines()[-1], r"refused .*github\.com")
        self.assertEqual(self.state()[0], before[0])

    def test_an_ssh_origin_is_refused_because_it_would_use_the_private_key_of_the_user(self):
        new = self.push_commit("skills/b.txt", "two\n")
        before = self.state()
        for url in ("git@github.com:owner/setup.git", "ssh://git@github.com/owner/setup.git"):
            with self.subTest(url=url):
                git(self.setup, "config", "remote.origin.url", url)
                git(self.setup, "config", "url.%s.insteadOf" % self.bare, url)
                self.assertEqual(self.pull(self.runs_of(new)).returncode, 1)
                self.assertRegex(self.log_lines()[-1], r"refused .*https://github\.com/")
                self.assert_untouched(before)

    def test_a_rewrite_of_https_into_ssh_in_the_config_of_the_repo_never_starts_ssh(self):
        new = self.push_commit("skills/b.txt", "two\n")
        before = self.state()
        marker = os.path.join(self.root, "ssh-ran")
        ssh = os.path.join(self.fake, "bin", "ssh")
        write(ssh, "#!/bin/sh\ntouch %s\nexit 1\n" % marker)
        os.chmod(ssh, 0o755)
        git(self.setup, "config", "--unset", "url.%s.insteadOf" % self.bare)
        git(self.setup, "config", "url.git@github.com:owner/setup.git.insteadOf", ORIGIN_URL)
        r = self.pull(self.runs_of(new))
        self.assertEqual(r.returncode, 1)
        self.assertFalse(os.path.exists(marker), "ssh was started with the key of the user")
        self.assert_untouched(before)

    def test_a_header_an_askpass_a_netrc_or_a_credential_helper_never_reaches_the_remote(self):
        new = self.push_commit("skills/b.txt", "two\n")
        before = self.state()
        url, seen = self.serve_and_record_headers()
        marker = os.path.join(self.root, "askpass-ran")
        askpass = os.path.join(self.root, "askpass.sh")
        write(askpass, "#!/bin/sh\ntouch %s\necho secret\n" % marker)
        os.chmod(askpass, 0o755)
        write(os.path.join(self.home, ".gitconfig"),
              '[http]\n\textraHeader = Authorization: Bearer plain-leak\n[http "%s"]\n\textraHeader = Authorization: Bearer url-leak\n'
              '[core]\n\taskPass = %s\n' % (url, askpass))
        write(os.path.join(self.home, ".netrc"), "machine 127.0.0.1 login x password netrc-leak\n")
        os.chmod(os.path.join(self.home, ".netrc"), 0o600)
        git(self.setup, "config", "--unset", "url.%s.insteadOf" % self.bare)
        git(self.setup, "config", "url.%s.insteadOf" % url, ORIGIN_URL)
        git(self.setup, "config", "credential.helper", "!echo password=hunter2; echo username=x #")
        r = self.pull(self.runs_of(new), extra_env={"GIT_CONFIG_GLOBAL": os.path.join(self.home, ".gitconfig")})
        self.assertEqual(r.returncode, 1)
        self.assertTrue(seen, "the remote was never reached, the test proves nothing")
        self.assertEqual([h for h in seen if "Authorization" in h], [])
        self.assertFalse(os.path.exists(marker), "the askpass program of the user ran")
        self.assert_untouched(before)

    def test_a_header_in_the_config_of_the_repo_is_refused_before_any_remote_call(self):
        new = self.push_commit("skills/b.txt", "two\n")
        before = self.state()
        git(self.setup, "config", "http.https://github.com/.extraHeader", "Authorization: Bearer repo-leak")
        r = self.pull(self.runs_of(new))
        self.assertEqual(r.returncode, 1)
        self.assertRegex(self.log_lines()[-1], r"refused .*extraheader")
        self.assertEqual([c for c in self.recorded("git") if any(a in ("fetch", "ls-remote") for a in c["argv"])], [])
        self.assert_untouched(before)

    def test_an_origin_that_cannot_be_reached_is_a_failure_with_a_notification_and_the_previous_commit(self):
        before = self.state()
        shutil.move(self.bare, self.bare + ".gone")
        r = self.pull(self.runs_of(self.first), sha=self.first)
        self.assertEqual(r.returncode, 1)
        self.assert_untouched(before)
        self.assertRegex(self.log_lines()[-1], r"^\S+ failed %s " % before[0])
        self.assertEqual(len(self.notifications()), 1)

    def test_a_filter_of_the_repo_is_refused_and_a_hook_of_the_repo_does_not_run(self):
        new = self.push_commit("skills/b.txt", "two\n")
        marker = os.path.join(self.root, "hook-ran")
        for hook in ("post-merge", "post-checkout", "reference-transaction"):
            write(os.path.join(self.setup, ".git", "hooks", hook), "#!/bin/sh\ntouch %s\n" % marker)
            os.chmod(os.path.join(self.setup, ".git", "hooks", hook), 0o755)
        write(os.path.join(self.setup, ".git", "info", "attributes"), "*.txt filter=sneaky\n")
        git(self.setup, "config", "filter.sneaky.smudge", "touch %s; cat" % marker)
        before = self.state()
        self.assertEqual(self.pull(self.runs_of(new)).returncode, 1)
        self.assert_untouched(before)
        self.assertRegex(self.log_lines()[-1], r"refused .*filter")
        git(self.setup, "config", "--remove-section", "filter.sneaky")
        r = self.pull(self.runs_of(new))
        self.assertEqual((r.returncode, git(self.setup, "rev-parse", "HEAD")), (0, new), r.stderr)
        self.assertFalse(os.path.exists(marker), "a hook of the repo ran")

    def test_a_filter_of_the_user_in_his_own_gitconfig_does_not_hold_the_pull(self):
        new = self.push_commit("skills/b.txt", "two\n")
        write(os.path.join(self.home, ".gitconfig"), '[filter "lfs"]\n\tsmudge = git-lfs smudge -- %f\n\tclean = git-lfs clean -- %f\n'
                                                  '\tprocess = git-lfs filter-process\n')
        r = self.pull(self.runs_of(new))
        self.assertEqual((r.returncode, git(self.setup, "rev-parse", "HEAD")), (0, new), r.stderr)

    def test_a_clean_filter_of_the_repo_is_refused_before_any_git_status_could_run_it(self):
        new = self.push_commit("skills/b.txt", "two\n")
        marker = os.path.join(self.root, "clean-ran")
        write(os.path.join(self.setup, ".git", "info", "attributes"), "*.txt filter=sneaky\n")
        git(self.setup, "config", "filter.sneaky.clean", "touch %s; cat" % marker)
        os.utime(os.path.join(self.setup, "skills", "a.txt"), (1, 1))
        self.assertEqual(self.pull(self.runs_of(new)).returncode, 1)
        self.assertRegex(self.log_lines()[-1], r"refused .*filter")
        self.assertFalse(os.path.exists(marker), "the clean filter of the repo ran")

    def test_no_call_carries_a_credential(self):
        leaky = {"SSH_AUTH_SOCK": "/tmp/agent.sock", "GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "http.extraHeader",
                 "GIT_CONFIG_VALUE_0": "Authorization: Bearer abc"}
        new = self.push_commit("skills/b.txt", "two\n")
        r = self.pull(self.runs_of(new), extra_env=leaky)
        self.assertEqual((r.returncode, git(self.setup, "rev-parse", "HEAD")), (0, new), r.stderr)
        refused = self.push_commit("skills/c.txt", "three\n")
        self.assertEqual(self.pull(self.runs_of(refused, "failure"), extra_env=leaky).returncode, 1)
        calls = self.recorded()
        self.assertTrue({"curl", "git", "ps", "osascript"} <= {c["tool"] for c in calls})
        for call in calls:
            with self.subTest(tool=call["tool"], argv=call["argv"][:3]):
                text = json.dumps(call["argv"])
                for value in list(SECRETS.values()) + ["Bearer", "Authorization", "PRIVATE-TOKEN"]:
                    self.assertNotIn(value, text)
                leaked = [k for k, v in call["env"].items() if re.search(r"TOKEN|SECRET|PASSWORD|CREDENTIAL|ASKPASS|^GH_|^GITHUB_|^GITLAB_"
                                                                         r"|^GIT_CONFIG_(COUNT|KEY|VALUE)|SSH_AUTH_SOCK", k)
                          or v in SECRETS.values()]
                self.assertEqual(leaked, [])
        for call in self.recorded("git"):
            self.assertEqual((call["env"].get("GIT_CONFIG_GLOBAL"), call["env"].get("GIT_CONFIG_NOSYSTEM")), (os.devnull, "1"))
        self.assertIn("-q", self.recorded("curl")[0]["argv"][:1])
        self.assertTrue(all("credential.helper=" in c["argv"] for c in calls if c["tool"] == "git"
                            and any(a in ("fetch", "ls-remote") for a in c["argv"])))
        self.assertTrue(all(not any(a in ("-H", "--header", "--user", "-u", "--netrc") and "uthoriz" in " ".join(c["argv"])
                                    for a in c["argv"]) for c in self.recorded("curl")))

    def test_a_notification_that_does_not_show_writes_a_second_line(self):
        new = self.push_commit("skills/b.txt", "two\n")
        r = self.pull(self.runs_of(new, "failure"), extra_env={"FAKE_NOTIFY_BROKEN": "1"})
        self.assertEqual(r.returncode, 1)
        lines = self.log_lines()
        self.assertEqual(len(lines), 2, lines)
        self.assertRegex(lines[0], r"^\S+ refused %s " % new)
        self.assertRegex(lines[1], r"^\S+ failed %s notification failed: execution error: no window server$" % new)

    def test_a_pull_is_one_fast_forward_without_hooks(self):
        new = self.push_commit("skills/b.txt", "two\n")
        self.pull(self.runs_of(new))
        merges = [c["argv"] for c in self.recorded("git") if "merge" in c["argv"]]
        self.assertEqual(len(merges), 1)
        self.assertIn("--ff-only", merges[0])
        self.assertIn("core.hooksPath=/dev/null", merges[0])


GITLAB_ORIGIN = "https://gitlab.com/group/sub/setup.git"
GITLAB_PIPELINES = "https://gitlab.com/api/v4/projects/group%2Fsub%2Fsetup/pipelines?sha={}&order_by=id&sort=desc&per_page=1"
TOKEN = "glpat-pull-1a2b3c"
PIPELINE = json.loads(read(os.path.join(HERE, "samples", "gitlab.json")))["pipelines"][0]
FAKE_STORE = RECORD + r"""
entry = os.environ["FAKE_KEYCHAIN"]
mode = os.environ.get("FAKE_KEYCHAIN_MODE", "")
asked = {"security": ["find-generic-password", "-s", "GITLAB_TOKEN", "-w"], "secret-tool": ["lookup", "service", "GITLAB_TOKEN"]}
if sys.argv[1:] != asked[os.path.basename(sys.argv[0])]:
    sys.exit(2)
if mode == "fails":
    sys.stdout.write(open(entry).read())
    print("the store is locked, access denied", file=sys.stderr)
    sys.exit(1)
if mode == "missing":
    sys.exit(44)
sys.stdout.write(open(entry).read() + "\n")
"""


class GitLabPipeline(Machine):
    """The same machine with origin on GitLab, the token in the Keychain (`security`) and notifications by `osascript`."""

    origin, store, notifier = GITLAB_ORIGIN, "security", "osascript"

    def setUp(self):
        super().setUp()
        for name in ("osascript", "security", "secret-tool", "notify-send"):
            path = os.path.join(self.fake, "bin", name)
            if os.path.exists(path):
                os.remove(path)
        for name, body in ((self.store, FAKE_STORE), (self.notifier, FAKE_OSASCRIPT)):
            path = os.path.join(self.fake, "bin", name)
            write(path, "#!" + sys.executable + "\n" + body)
            os.chmod(path, 0o755)
        self.keychain = os.path.join(self.fake, "keychain")
        write(self.keychain, TOKEN)
        write(os.path.join(self.home, ".netrc"), "machine gitlab.com login oauth2 password glpat-netrc-plain\n")

    def pipeline(self, sha, status="success"):
        return json.dumps([dict(PIPELINE, sha=sha, status=status, web_url="https://gitlab.com/group/sub/setup/-/pipelines/1")])

    def pull(self, answer, processes=None, sha=None, extra_env=None):
        sha = sha or git(self.bare, "rev-parse", "main")
        for name, text in (("answer", answer), ("url", GITLAB_PIPELINES.format(sha)), ("ps", processes or self.processes),
                           ("header", "PRIVATE-TOKEN: %s\n" % TOKEN)):
            write(os.path.join(self.fake, name), text)
        env = {"HOME": self.home, "PATH": os.path.join(self.fake, "bin"), "USER": "owner", "FAKE_CALLS": self.calls,
               "FAKE_GITHUB": os.path.join(self.fake, "answer"), "FAKE_EXPECT_URL": os.path.join(self.fake, "url"),
               "FAKE_EXPECT_HEADER": os.path.join(self.fake, "header"), "FAKE_PROCESSES": os.path.join(self.fake, "ps"),
               "FAKE_KEYCHAIN": self.keychain, "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_SYSTEM": "/dev/null",
               "GITLAB_TOKEN": "glpat-env-plain", "TMPDIR": os.path.join(self.root, "tmp")}
        os.makedirs(env["TMPDIR"], exist_ok=True)
        env.update(extra_env or {})
        return subprocess.run([sys.executable, SCRIPT], capture_output=True, text=True, env=env, timeout=120)

    def remote_calls(self):
        return [c for c in self.recorded("git") if any(a in ("fetch", "ls-remote") for a in c["argv"])]

    def assert_token_nowhere(self, r):
        texts = [r.stdout, r.stderr] + [json.dumps(c) for c in self.recorded()]
        for folder, _, names in os.walk(self.home):
            for name in names:
                with open(os.path.join(folder, name), "rb") as f:
                    texts.append(f.read().decode("utf-8", "replace"))
        self.assertEqual([t[:80] for t in texts if TOKEN in t], [])

    def test_a_green_pipeline_of_the_commit_is_pulled_and_git_holds_the_token_for_gitlab_alone(self):
        new = self.push_commit("skills/b.txt", "two\n")
        r = self.pull(self.pipeline(new))
        self.assertEqual((r.returncode, git(self.setup, "rev-parse", "HEAD")), (0, new), r.stderr)
        self.assertRegex(self.log_lines()[-1], r"^\S+ pulled %s " % new)
        self.assertEqual(self.notifications(), [])
        [api] = self.recorded("curl")
        self.assertEqual(api["argv"][-1], GITLAB_PIPELINES.format(new))
        self.assertIn("@-", api["argv"])
        remote = self.remote_calls()
        self.assertEqual(len(remote), 2, remote)
        digest = hashlib.sha256(TOKEN.encode()).hexdigest()
        self.assertEqual([c["credential"] for c in remote], [{"gitlab.com": digest, "elsewhere.example": ""}] * 2)
        self.assert_token_nowhere(r)

    def test_no_pipeline_a_running_a_failed_and_a_canceled_one_leave_commit_and_tree(self):
        new = self.push_commit("skills/b.txt", "two\n")
        before = self.state()
        cases = (("no pipeline", "[]", 1, "refused", 1), ("running", self.pipeline(new, "running"), 0, "deferred", 0),
                 ("pending", self.pipeline(new, "pending"), 0, "deferred", 0),
                 ("failed", self.pipeline(new, "failed"), 1, "refused", 1),
                 ("canceled", self.pipeline(new, "canceled"), 1, "refused", 1),
                 ("of another commit", self.pipeline(self.first), 1, "refused", 1),
                 ("not readable", "<html>sign in</html>", 1, "refused", 1), ("refused by GitLab", "403", 1, "failed", 1))
        for name, answer, code, outcome, notified in cases:
            with self.subTest(name=name):
                write(self.calls, "")
                r = self.pull(answer)
                self.assertEqual(r.returncode, code, r.stderr)
                self.assert_untouched(before)
                self.assertRegex(self.log_lines()[-1], r"^\S+ %s %s " % (outcome, new))
                self.assertEqual(len(self.notifications()), notified)
                self.assert_token_nowhere(r)

    def test_a_missing_a_failing_or_an_absent_helper_fails_closed_without_a_plaintext_fallback(self):
        new = self.push_commit("skills/b.txt", "two\n")
        before = self.state()
        for name in ("missing", "fails", "absent"):
            with self.subTest(helper=name):
                write(self.calls, "")
                if name == "absent":
                    os.remove(os.path.join(self.fake, "bin", self.store))
                r = self.pull(self.pipeline(new), extra_env={"FAKE_KEYCHAIN_MODE": name})
                self.assertEqual(r.returncode, 1, r.stderr)
                self.assert_untouched(before)
                self.assertRegex(self.log_lines()[-1], r"^\S+ failed %s .*GitLab token" % before[0])
                self.assertEqual((self.remote_calls(), self.recorded("curl")), ([], []))
                self.assertEqual(len(self.notifications()), 1)
                self.assert_token_nowhere(r)

    def test_the_credential_ends_with_the_run_and_leaves_no_process(self):
        new = self.push_commit("skills/b.txt", "two\n")
        self.assertEqual(self.pull(self.pipeline(new)).returncode, 0)
        helpers = {a for c in self.remote_calls() for a in c["argv"] if a.startswith("credential.helper=cache")}
        self.assertEqual(len(helpers), 1, helpers)
        socket = re.search(r"--socket (\S+)", helpers.pop()).group(1)
        self.assertFalse(os.path.exists(os.path.dirname(socket)))
        deadline = time.monotonic() + 10
        while left := [line for line in subprocess.run(["ps", "-axo", "command="], capture_output=True, text=True,
                                                         check=True).stdout.splitlines() if os.path.dirname(socket) in line]:
            self.assertLess(time.monotonic(), deadline, left)
            time.sleep(0.1)

    def test_a_rewrite_of_the_gitlab_address_to_another_host_gets_no_token(self):
        new = self.push_commit("skills/b.txt", "two\n")
        before = self.state()
        url, seen = self.serve_and_record_headers()
        git(self.setup, "config", "--unset", "url.%s.insteadOf" % self.bare)
        git(self.setup, "config", "url.%s.insteadOf" % url, GITLAB_ORIGIN)
        r = self.pull(self.pipeline(new))
        self.assertEqual(r.returncode, 1)
        self.assertTrue(seen, "the other host was never reached, the test proves nothing")
        self.assertEqual([h for h in seen if "Authorization" in h], [])
        self.assert_untouched(before)


class GitLabPipelineOnLinux(GitLabPipeline):
    """The same where the Secret Service holds the token and `notify-send` shows the notice."""

    store, notifier = "secret-tool", "notify-send"


class Plist(unittest.TestCase):
    def setUp(self):
        with open(PLIST, encoding="utf-8") as f:
            self.text = f.read()

    def value(self, key):
        found = re.search(r"<key>%s</key>\s*<(\w+)(?:/>|>(.*?)</\1>)" % key, self.text, flags=re.S)
        return (found.group(1), found.group(2)) if found else None

    def test_it_runs_every_900_seconds_and_at_load(self):
        self.assertEqual(self.value("StartInterval"), ("integer", "900"))
        self.assertEqual(self.value("RunAtLoad"), ("true", None))
        self.assertEqual(self.value("Label"), ("string", "agentic-software-factory.pull-setup"))

    def test_the_program_lies_under_the_setup_and_the_plist_holds_no_secret(self):
        command = html.unescape(" ".join(re.findall(r"<string>(.*?)</string>", self.text, flags=re.S)))
        self.assertIn('exec /usr/bin/python3 "$HOME/.claude/skills/agentic-run/scripts/pull_setup.py"', command)
        self.assertNotIn("EnvironmentVariables", self.text)
        self.assertEqual(re.findall(r"glpat-|ghp_|github_pat_|token|secret|password|Bearer", self.text, flags=re.I), [])


README = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(HERE))), "README.md")


class Readme(unittest.TestCase):
    def test_it_names_gitlab_the_source_of_truth_github_the_mirror_and_how_a_machine_subscribes_to_either(self):
        text = read(README)
        self.assertIn("GitLab is the source of truth of this repo: `https://gitlab.com/canoorg/agentic-software-factory`", text)
        self.assertIn("GitHub holds its public mirror: `https://github.com/canoorg/agentic-software-factory`", text)
        self.assertNotIn("GitHub is the source of truth", text)
        for origin in ("git -C ~/.claude remote set-url origin https://gitlab.com/canoorg/agentic-software-factory.git",
                       "git -C ~/.claude remote set-url origin https://github.com/canoorg/agentic-software-factory.git"):
            self.assertIn(origin, text)


class Recorded(unittest.TestCase):
    def test_the_sample_names_its_day_and_place_and_holds_no_token(self):
        self.assertRegex(SAMPLES["source"], r"^GitHub REST API, read on 2026-12-10 ")
        self.assertEqual(re.findall(r"ghp_|github_pat_|glpat-|@", json.dumps(SAMPLES)), [])


if __name__ == "__main__":
    unittest.main()
