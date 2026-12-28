#!/usr/bin/env python3
"""The walk of the install document to another machine, offline: install, first ticket, update and rollback keep the owner's
own files, and a start meets the lock of a killed process. Run: python3 test_install.py

No test touches the real ~/.claude or the network.
"""
import getpass
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

from test_agentic_run import FAKE_CLAUDE

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
INSTALLER = "skills/agentic-install/SKILL.md"
LINK_NAME = "PRINCIPLES.md"


def git(repo, *args):
    r = subprocess.run(["git", "-C", repo, "-c", "user.name=Test", "-c", "user.email=test@example.org", *args],
                       capture_output=True, text=True, env=dict(os.environ, GIT_CONFIG_GLOBAL="/dev/null", GIT_CONFIG_SYSTEM="/dev/null"))
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def repo_files():
    listed = subprocess.run(["git", "-C", REPO, "ls-files", "-c"], capture_output=True, text=True, check=True)
    return [f for f in listed.stdout.splitlines() if os.path.isfile(os.path.join(REPO, f))]


def copy(name, work):
    os.makedirs(os.path.dirname(os.path.join(work, name)), exist_ok=True)
    shutil.copy(os.path.join(REPO, name), os.path.join(work, name), follow_symlinks=False)


WALKED = ("check", "adopt", "clone", "version", "token", "schedule", "lint", "ticket", "review-update", "update", "rollback",
          "return", "cleanup")
NOT_WALKED = {"store-token": "it prompts for the value"}
OTHER_TOOLS = ("codex-link", "agy-link")
GEMINI_LINE = "@[Principles](~/.claude/AGENTS.md)\n"
STORE = "security" if sys.platform == "darwin" else "secret-tool"
LOADER = "launchctl" if sys.platform == "darwin" else "systemctl"
STORED = "made-up-entry"
CLAUDE_SHIM = r"""
import os, sys
if sys.argv[1:] == ["--version"]:
    print("2.1.325 (Claude Code)")
    sys.exit(0)
os.environ.update({k[3:]: v for k, v in os.environ.items() if k.startswith("LC_FAKE_")})
os.execv(sys.executable, [sys.executable, os.path.join(os.path.dirname(os.path.abspath(__file__)), "fake-claude.py")] + sys.argv[1:])
"""
FAKE_STORE = r"""
import os, sys
mode = os.environ.get("FAKE_STORE_MODE", "")
asked = {"security": ["find-generic-password", "-s", "GITLAB_TOKEN"], "secret-tool": ["lookup", "service", "GITLAB_TOKEN"]}
if sys.argv[1:len(asked[os.path.basename(sys.argv[0])]) + 1] != asked[os.path.basename(sys.argv[0])]:
    sys.exit(2)
if mode == "denied":
    print("access to the entry was denied", file=sys.stderr)
    sys.exit(51)
sys.stdout.write(open(os.environ["FAKE_STORE"]).read() + "\n")
"""
FAKE_LOADER = r"""
import json, os, sys
with open(os.environ["FAKE_LOADED"], "a") as f:
    f.write(json.dumps(sys.argv[1:]) + "\n")
"""
CLAUDE_CODE_FILES = {"settings.json": '{"theme": "dark"}\n', "history.jsonl": '{"display": "hello"}\n',
                     ".credentials.json": '{"login": "made-up"}\n', "projects/-work/session.jsonl": '{"type": "user"}\n',
                     "agents/my-own.md": "An agent of my own.\n"}
OWN_RULES = "My own rules.\n"
OWN_AGENTS = "My own agent rules.\n"
OLD_CLAUDE_MD = "Loader for Claude Code; the rules are in %s.\n\n@RTK.md\n@%s\n" % (LINK_NAME, LINK_NAME)
OLD_GEMINI_LINE = "@[Principles](~/.claude/%s)\n" % LINK_NAME
LINK_KEPT = "a link to AGENTS.md kept for old documents"
OWN_IGNORE = "*.log\n!/settings.json\n!/.credentials.json\n"


def blocks(text):
    """{label: script} of the fenced blocks `sh <label>` of a document."""
    found = re.findall(r"^```sh ([\w-]+)\n(.*?)^```$", text, re.M | re.S)
    labels = [label for label, _ in found]
    assert len(labels) == len(set(labels)), labels
    return dict(found)


class AnotherMachine(unittest.TestCase):
    """The way of the install document to another machine, offline: the repo is a local bare repo, the CLI of the provider,
    the token store and the service manager are stand-ins. The home starts as Claude Code leaves it at its first start."""

    @classmethod
    def setUpClass(cls):
        cls.doc = blocks(read(os.path.join(REPO, INSTALLER)))
        cls.root = os.path.realpath(tempfile.mkdtemp())
        cls.addClassCleanup(shutil.rmtree, cls.root)
        work = os.path.join(cls.root, "work")
        cls.bare = os.path.join(cls.root, "setup.git")
        git(cls.root, "init", "-q", "--bare", "-b", "main", cls.bare)
        git(cls.root, "init", "-q", "-b", "main", work)
        names = repo_files()
        for name in names:
            copy(name, work)
        os.remove(os.path.join(work, LINK_NAME))
        write(os.path.join(work, LINK_NAME), read(os.path.join(REPO, "AGENTS.md" if "AGENTS.md" in names else LINK_NAME)))
        if "AGENTS.md" in names:
            os.remove(os.path.join(work, "AGENTS.md"))
        write(os.path.join(work, "CLAUDE.md"), OLD_CLAUDE_MD)
        git(work, "add", "-A")
        git(work, "commit", "-q", "-m", "before")
        git(work, "push", "-q", cls.bare, "main")
        cls.before = git(work, "rev-parse", "HEAD")
        for name in names:
            if os.path.lexists(os.path.join(work, name)):
                os.remove(os.path.join(work, name))
            copy(name, work)
        git(work, "add", "-A")
        git(work, "commit", "-q", "--allow-empty", "-m", "release")
        git(work, "push", "-q", cls.bare, "main")
        cls.release = git(work, "rev-parse", "HEAD")
        cls.work = work

    def setUp(self):
        self.home = os.path.join(tempfile.mkdtemp(dir=self.root), "home")
        self.bin = os.path.join(os.path.dirname(self.home), "bin")
        os.makedirs(self.home)
        os.makedirs(self.bin)
        os.symlink(sys.executable, os.path.join(self.bin, "python3"))
        for name, body in (("fake-claude.py", FAKE_CLAUDE), ("claude", "#!" + sys.executable + CLAUDE_SHIM),
                           (STORE, "#!" + sys.executable + FAKE_STORE), (LOADER, "#!" + sys.executable + FAKE_LOADER)):
            write(os.path.join(self.bin, name), body)
            os.chmod(os.path.join(self.bin, name), 0o755)
        self.store = os.path.join(os.path.dirname(self.home), "store")
        write(self.store, STORED)
        self.example = os.path.join(self.home, "agentic-example")
        self.loaded = os.path.join(os.path.dirname(self.home), "loaded.jsonl")
        self.env = {"HOME": self.home, "PATH": self.bin + os.pathsep + "/usr/bin:/bin", "URL": self.bare, "LANG": "C.UTF-8",
                    "GIT_CONFIG_NOSYSTEM": "1", "FAKE_STORE": self.store, "FAKE_LOADED": self.loaded,
                    "TMPDIR": os.path.join(os.path.dirname(self.home), "tmp"),
                    "LC_FAKE_RUN": os.path.join(self.example, ".agentic-run", "EX-1"), "LC_FAKE_MODE": "push",
                    "LC_FAKE_PUSH": os.path.join(self.home, ".claude", "skills", "agentic-run", "scripts", "agentic-push-ticket.py")}
        os.makedirs(self.env["TMPDIR"])

    def identity(self):
        write(os.path.join(self.home, ".gitconfig"), "[user]\n\tname = Walker\n\temail = walker@example.org\n")

    def walk(self, label, code=0, **env):
        r = subprocess.run(["sh", "-ec", self.doc[label]], cwd=self.home, env=dict(self.env, **env), capture_output=True,
                           text=True, timeout=600)
        self.assertEqual(r.returncode, code, "%s: %s%s" % (label, r.stdout, r.stderr))
        return r.stdout + r.stderr

    def head(self):
        return git(os.path.join(self.home, ".claude"), "rev-parse", "HEAD")

    def token_read_by_the_placed_scripts(self, **env):
        scripts = os.path.join(self.home, ".claude", "skills", "agentic-run", "scripts")
        r = subprocess.run([sys.executable, "-c", "import sys; sys.path.insert(0, %r); import gitlab_token; "
                            "print('read' if gitlab_token.read_token() else 'unread')" % scripts],
                           env=dict(self.env, **env), capture_output=True, text=True, timeout=60)
        return r.stdout.strip()

    def test_the_way_from_a_home_of_claude_code_to_a_first_ticket_an_update_and_a_rollback(self):
        self.assertEqual(sorted(self.doc), sorted(WALKED + OTHER_TOOLS + tuple(NOT_WALKED)))
        for name, text in dict(CLAUDE_CODE_FILES, **{"CLAUDE.md": OWN_RULES, "AGENTS.md": OWN_AGENTS, ".gitignore": OWN_IGNORE}).items():
            write(os.path.join(self.home, ".claude", name), text)
        self.assertIn("git has no user.email", self.walk("check", code=1))
        self.identity()
        self.assertIn("Python 3.", self.walk("check"))

        adopted = self.walk("adopt").strip().splitlines()
        self.assertEqual(adopted[-1], "?? agents/my-own.md")
        self.assertIn("rules/own-agents-md.md", adopted[0])
        setup = os.path.join(self.home, ".claude")
        self.assertEqual({name: read(os.path.join(setup, name)) for name in CLAUDE_CODE_FILES}, CLAUDE_CODE_FILES)
        self.assert_own_files_kept_and_closed(setup)
        self.assertEqual(sorted(git(setup, "ls-files").splitlines()), sorted(repo_files()))
        record = [self.walk("version")]
        self.assertIn(self.release, record[-1])

        self.assertEqual(self.walk("token").strip(), "token present")
        self.assertEqual(self.token_read_by_the_placed_scripts(), "read")
        self.assertEqual(self.walk("token", FAKE_STORE_MODE="denied").strip(), "token missing")
        self.assertEqual(self.token_read_by_the_placed_scripts(FAKE_STORE_MODE="denied"), "unread")

        self.walk("schedule")
        placed = os.path.join(self.home, "Library", "LaunchAgents") if sys.platform == "darwin" else \
            os.path.join(self.home, ".config", "systemd", "user")
        jobs = sorted(os.listdir(placed))
        self.assertEqual({name.split(".")[1] for name in jobs}, {"rotate-gitlab-token"})
        for name in jobs:
            self.assertEqual(os.stat(os.path.join(placed, name)).st_mode & 0o022, 0, name)
            for script in re.findall(r"\$\$?HOME/\.claude/(skills/agentic-run/scripts/\w+\.py)", read(os.path.join(placed, name))):
                self.assertTrue(os.path.isfile(os.path.join(setup, script)), script)
        loaded = read(self.loaded)
        self.assertIn("agentic-software-factory.rotate-gitlab-token", loaded)
        self.assertIn("bootstrap" if sys.platform == "darwin" else "enable", loaded)

        lint = self.walk("lint")
        self.assertIn("Lint: 0 problem(s)", lint)
        self.assertIn("exit 0", lint)

        self.assertIn("TICKET EX-1: DONE (done)", self.walk("ticket"))
        self.assertEqual(git(self.example, "worktree", "list", "--porcelain").count("worktree "), 1)
        self.assertEqual(git(self.example, "branch", "--list", "ticket/EX-1"), "")
        tried = sorted(set(read(os.path.join(self.env["LC_FAKE_RUN"], "push.txt")).splitlines()))
        self.assertEqual([line.rsplit(" ", 1) for line in tried], [
            ["agentic-acceptance checker", "2"], ["agentic-reviewer checker", "2"], ["agentic-worker worker", "0"]])

        write(os.path.join(self.work, "skills", "agentic-run", "upgrade.txt"), "a later release\n")
        write(os.path.join(self.work, "CLAUDE.md"), read(os.path.join(self.work, "CLAUDE.md")) + "\nA later rule.\n")
        git(self.work, "add", "-A")
        git(self.work, "commit", "-q", "-m", "later release")
        git(self.work, "push", "-q", self.bare, "main")
        later = git(self.work, "rev-parse", "HEAD")
        self.addCleanup(git, self.bare, "update-ref", "refs/heads/main", self.release)
        self.assertIn("later release", self.walk("review-update"))
        self.assertEqual(self.head(), self.release)
        self.walk("update")
        record.append(self.walk("version"))
        self.assertEqual(self.head(), later)
        self.walk("rollback")
        record.append(self.walk("version"))
        self.assertEqual(self.head(), self.release)
        self.assert_own_files_kept_and_closed(setup)
        self.walk("return")
        self.assertEqual((self.head(), git(setup, "symbolic-ref", "--short", "HEAD")), (later, "main"))

        self.assert_nothing_of_this_machine()
        self.assert_no_process_left()
        self.walk("cleanup")
        self.assertFalse(os.path.exists(self.example))
        print("\nHost proof %s %s, Python %s, %s: fresh %s, updated %s, rolled back %s" % (
            platform.system(), platform.release(), platform.python_version(), git(self.root, "--version"),
            *[re.search(r"[0-9a-f]{40}", line).group(0)[:12] for line in record]), file=sys.stderr)

    @staticmethod
    def clear(path):
        if os.path.isdir(path) and not os.path.islink(path):
            shutil.rmtree(path)
        elif os.path.lexists(path):
            os.remove(path)

    def update_from_before(self, own_agents):
        self.identity()
        git(self.work, "push", "-q", "-f", self.bare, self.before + ":refs/heads/main")
        self.addCleanup(git, self.bare, "update-ref", "refs/heads/main", self.release)
        setup = os.path.join(self.home, ".claude")
        write(os.path.join(setup, "settings.json"), "{}\n")
        self.walk("adopt")
        self.assertEqual(self.head(), self.before)
        self.assertFalse(os.path.islink(os.path.join(setup, LINK_NAME)))
        own_agents(os.path.join(setup, "AGENTS.md"))
        git(self.work, "push", "-q", "-f", self.bare, self.release + ":refs/heads/main")
        self.walk("review-update")
        said = self.walk("update")
        self.assertIn("rules/own-agents-md.md", said)
        self.assertIn("every session", said)
        self.assertEqual(self.head(), self.release)
        self.assertEqual(git(setup, "status", "--porcelain"), "")
        self.assert_the_three_files(setup)
        self.assertEqual(read(os.path.join(setup, "state", "setup-before-update")).strip(), self.before)
        self.assertNotIn("rules/own-agents-md.md", self.walk("update"))
        self.assertEqual(self.head(), self.release)
        self.assertEqual(read(os.path.join(setup, "state", "setup-before-update")).strip(), self.before)
        return setup

    def test_an_update_from_the_commit_before_ends_with_the_three_files_and_a_clean_tree_and_moves_an_own_agents_file_aside(self):
        setup = self.update_from_before(lambda path: write(path, OWN_AGENTS))
        self.assertEqual(read(os.path.join(setup, "rules", "own-agents-md.md")), OWN_AGENTS)
        self.walk("rollback")
        self.assertEqual(self.head(), self.before)

    def test_an_own_agents_link_that_dangles_is_moved_aside_by_the_update_instead_of_being_replaced_in_silence(self):
        setup = self.update_from_before(lambda path: os.symlink("/nowhere/own-rules.md", path))
        self.assertEqual(os.readlink(os.path.join(setup, "rules", "own-agents-md.md")), "/nowhere/own-rules.md")

    def test_an_own_agents_link_that_dangles_is_moved_aside_by_the_adoption(self):
        self.identity()
        setup = os.path.join(self.home, ".claude")
        write(os.path.join(setup, "settings.json"), "{}\n")
        os.symlink("/nowhere/own-rules.md", os.path.join(setup, "AGENTS.md"))
        said = self.walk("adopt")
        self.assertIn("rules/own-agents-md.md", said)
        self.assertEqual(os.readlink(os.path.join(setup, "rules", "own-agents-md.md")), "/nowhere/own-rules.md")
        self.assert_the_three_files(setup)

    def test_a_second_update_leaves_the_rollback_point_of_the_first_and_the_rollback_returns_there(self):
        self.identity()
        git(self.work, "push", "-q", "-f", self.bare, self.before + ":refs/heads/main")
        self.addCleanup(git, self.bare, "update-ref", "refs/heads/main", self.release)
        self.walk("clone")
        git(self.work, "push", "-q", "-f", self.bare, self.release + ":refs/heads/main")
        self.walk("review-update")
        self.walk("update")
        self.walk("review-update")
        self.walk("update")
        self.walk("rollback")
        self.assertEqual(self.head(), self.before)

    def test_the_global_file_of_codex_is_made_only_where_none_exists_and_any_file_of_the_user_stops_the_block_unchanged(self):
        self.identity()
        self.walk("clone")
        codex = os.path.join(self.home, ".codex", "AGENTS.md")
        shared = os.path.join(self.home, ".claude", "AGENTS.md")
        self.walk("codex-link")
        self.assertEqual(os.readlink(codex), shared)
        self.walk("codex-link")
        self.assertEqual(os.readlink(codex), shared)
        os.remove(codex)
        for make, state in ((lambda: write(codex, OWN_AGENTS), "file"), (lambda: os.symlink("/elsewhere/rules.md", codex), "elsewhere"),
                            (lambda: os.symlink("/nowhere/at/all", codex), "dangling"), (lambda: os.makedirs(codex), "folder")):
            with self.subTest(state):
                self.clear(codex)
                make()
                before = os.lstat(codex).st_ino
                said = self.walk("codex-link", code=1)
                self.assertIn(codex, said)
                self.assertIn("by hand", said)
                self.assertIn("run this block again", said)
                self.assertEqual(os.lstat(codex).st_ino, before)
                self.assertEqual(os.path.islink(codex), state in ("elsewhere", "dangling"))
                if state == "file":
                    self.assertEqual(read(codex), OWN_AGENTS)
                self.assertEqual(os.listdir(os.path.dirname(codex)), ["AGENTS.md"])

    def test_the_global_file_of_antigravity_is_written_only_where_none_exists_or_it_holds_the_old_line_and_any_other_stops_the_block_unchanged(self):
        self.identity()
        self.walk("clone")
        gemini = os.path.join(self.home, ".gemini", "AGENTS.md")
        for text in (None, GEMINI_LINE, OLD_GEMINI_LINE):
            with self.subTest(text):
                self.clear(gemini)
                if text:
                    write(gemini, text)
                for _ in range(2):
                    self.walk("agy-link")
                    self.assertEqual((read(gemini), os.path.islink(gemini)), (GEMINI_LINE, False))
        for make, state in ((lambda: write(gemini, OWN_AGENTS), "file"), (lambda: write(gemini, GEMINI_LINE + OWN_AGENTS), "more"),
                            (lambda: os.symlink("/elsewhere/rules.md", gemini), "elsewhere"),
                            (lambda: os.symlink("/nowhere/at/all", gemini), "dangling"), (lambda: os.makedirs(gemini), "folder")):
            with self.subTest(state):
                self.clear(gemini)
                make()
                before = os.lstat(gemini).st_ino
                said = self.walk("agy-link", code=1)
                self.assertIn(gemini, said)
                self.assertIn("by hand", said)
                self.assertIn("run this block again", said)
                self.assertEqual(os.lstat(gemini).st_ino, before)
                self.assertEqual(os.listdir(os.path.dirname(gemini)), ["AGENTS.md"])

    def test_a_start_meets_the_lock_of_another_process_and_runs_once_that_process_was_killed(self):
        self.identity()
        self.walk("clone")
        script = os.path.join(self.home, ".claude", "skills", "agentic-run", "scripts", "agentic-run.py")
        holder = subprocess.Popen([sys.executable, "-c", "import importlib.util, sys; spec = importlib.util.spec_from_file_location("
                                   "'ar', %r); ar = importlib.util.module_from_spec(spec); spec.loader.exec_module(ar); "
                                   "lock = ar.Lock(%r, 'repo-example'); print(lock.acquire(owner='OTHER-1'), flush=True); sys.stdin.read()"
                                   % (script, self.example)], env=self.env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        self.addCleanup(holder.wait, 30)
        self.addCleanup(holder.kill)
        self.assertEqual(holder.stdout.readline().strip(), "True")
        self.assertIn("Locked: repo-example (by OTHER-1)", self.walk("ticket", code=4))
        self.assertFalse(os.path.exists(os.path.join(self.example, ".agentic-run", "wt", "EX-1")))
        holder.kill()
        holder.wait(30)
        r = subprocess.run([sys.executable, script, "start", self.example, "EX-1"], cwd=self.home, env=self.env,
                           capture_output=True, text=True, timeout=600)
        self.assertIn("TICKET EX-1: DONE (done)", r.stdout, r.stderr)
        self.assertEqual(git(self.example, "worktree", "list", "--porcelain").count("worktree "), 1)
        self.assert_no_process_left()

    def assert_own_files_kept_and_closed(self, setup):
        self.assertEqual({name: read(os.path.join(setup, name)) for name in CLAUDE_CODE_FILES}, CLAUDE_CODE_FILES)
        self.assertEqual(read(os.path.join(setup, "rules", "own-claude-md.md")), OWN_RULES)
        self.assert_the_three_files(setup)
        self.assertEqual(read(os.path.join(setup, "rules", "own-agents-md.md")), OWN_AGENTS)
        self.assertEqual(read(os.path.join(setup, ".gitignore")), read(os.path.join(REPO, ".gitignore")))
        self.assertIn(OWN_IGNORE, read(os.path.join(setup, ".git", "info", "exclude")))
        self.assertEqual(git(setup, "status", "--porcelain"), "?? agents/my-own.md")

    def assert_the_three_files(self, setup):
        self.assertTrue(os.path.isfile(os.path.join(setup, "AGENTS.md")) and not os.path.islink(os.path.join(setup, "AGENTS.md")))
        self.assertEqual(read(os.path.join(setup, "AGENTS.md")), read(os.path.join(REPO, "AGENTS.md")))
        self.assertEqual(os.readlink(os.path.join(setup, LINK_NAME)), "AGENTS.md")
        self.assertEqual(read(os.path.join(setup, "CLAUDE.md")), read(os.path.join(REPO, "CLAUDE.md")))
        self.assertEqual(git(setup, "ls-files", "-s", LINK_NAME).split()[0], "120000")

    def assert_nothing_of_this_machine(self):
        owner = subprocess.run(["git", "config", "--global", "user.name"], capture_output=True, text=True).stdout.strip()
        marks = [REPO, os.path.expanduser("~") + os.sep, "/%s/" % getpass.getuser()] + ([owner] if owner else [])
        tracked = set(git(os.path.join(self.home, ".claude"), "ls-files").splitlines())
        found = []
        for folder, dirs, names in os.walk(self.home):
            dirs[:] = [d for d in dirs if d != ".git"]
            for name in names:
                path = os.path.join(folder, name)
                if os.path.relpath(path, os.path.join(self.home, ".claude")) in tracked:
                    continue
                with open(path, "rb") as f:
                    text = f.read().decode("utf-8", "replace")
                found += [(os.path.relpath(path, self.home), mark) for mark in marks if mark in text]
        self.assertEqual(found, [])

    def assert_no_process_left(self):
        deadline = time.monotonic() + 10
        while left := [line for line in subprocess.run(["ps", "-axo", "command="], capture_output=True, text=True,
                                                         check=True).stdout.splitlines() if self.home in line]:
            self.assertLess(time.monotonic(), deadline, left)
            time.sleep(0.1)


class GlobalFiles(unittest.TestCase):
    """The shape of the global files of the repo and the one source every file names."""

    ALLOWED_LINES = {".gitignore": r"^!/PRINCIPLES\.md$",
                     "skills/agentic-run/scripts/stage_factory.py": r'^LINK_NAME = "PRINCIPLES\.md"$',
                     "skills/agentic-run/scripts/test_install.py": r'^LINK_NAME = "PRINCIPLES\.md"$',
                     "skills/agentic-run/scripts/test_role_sessions.py":
                         r'^        os\.symlink\("AGENTS\.md", os\.path\.join\(home, "\.claude", "PRINCIPLES\.md"\)\)$',
                     "skills/agentic-install/SKILL.md": r"^old='@\[Principles\]\(~/\.claude/PRINCIPLES\.md\)'$"}

    def test_agents_md_holds_the_rules_with_no_import_and_no_vendor_as_the_one_who_decides(self):
        text = read(os.path.join(REPO, "AGENTS.md"))
        self.assertFalse(os.path.islink(os.path.join(REPO, "AGENTS.md")))
        self.assertEqual(re.findall(r"^@.*$", text, re.M), [])
        self.assertEqual(re.findall(r"Claude(?! Code)", text), [])
        for loaded in ("`@AGENTS.md`", "`~/.codex/AGENTS.md`", "`~/.gemini/AGENTS.md`", "`~/.claude/AGENTS.md`"):
            self.assertIn(loaded, text.split("\n\n")[1])

    def test_claude_md_imports_the_shared_file_and_the_hook_and_principles_md_is_a_tracked_link(self):
        self.assertEqual([line for line in read(os.path.join(REPO, "CLAUDE.md")).splitlines() if line.startswith("@")],
                         ["@AGENTS.md", "@RTK.md"])
        self.assertEqual(os.readlink(os.path.join(REPO, LINK_NAME)), "AGENTS.md")
        self.assertEqual(git(REPO, "ls-files", "-s", LINK_NAME).split()[0], "120000")

    def test_no_file_names_principles_md_as_the_source_but_the_listed_lines_and_the_sentences_that_say_it_is_a_link(self):
        found = []
        for name in repo_files():
            if os.path.islink(os.path.join(REPO, name)):
                continue
            for number, line in enumerate(read(os.path.join(REPO, name)).splitlines(), 1):
                if re.search(r"principles\.md", line, re.I) and not self.excused(name, line):
                    found.append("%s:%d" % (name, number))
        self.assertEqual(found, [])

    def excused(self, name, line):
        if name == "README.md":
            return all(LINK_KEPT in sentence for sentence in re.split(r"(?<=\.) ", line) if re.search(r"principles\.md", sentence, re.I))
        return name in self.ALLOWED_LINES and re.search(self.ALLOWED_LINES[name], line) is not None


if __name__ == "__main__":
    unittest.main()
