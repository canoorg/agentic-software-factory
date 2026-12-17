#!/usr/bin/env python3
"""Tests for the skill `agentic-adr` on fresh and upgraded homes, and the walk of the install document to another machine.
Run: python3 test_skill_inventory.py

A home is a throwaway clone of a throwaway bare repo under a temporary directory. The newer release is this repo's own tracked
files, the older release is the same files with the skill under its former name (folder, `name:` line and whitelist line of
`.gitignore`). An upgrade is a fast-forward merge of the older into the newer commit, a restoration a checkout of the older one,
as on the machines that pull into ~/.claude. A skill is found when a folder under skills/ holds a SKILL.md. No test touches
the real ~/.claude or the network.
"""
import getpass
import hashlib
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
THIS_FILE = os.path.relpath(os.path.abspath(__file__), REPO)
SKILL = "agentic-adr"
FORMER = "adr"
LEGACY_CALLER = re.compile(r"`%s`|\"%s\"|skills/%s\b|^name: %s$|\$%s\b|\bskill %s\b|\bSkill\(%s\)" % ((FORMER,) * 7), re.M)
INSTALLER = "skills/agentic-install/SKILL.md"
CLEAN_UP = "For the rename of the skill adr to agentic-adr:"
LEFTOVERS = {".DS_Store": "", "__pycache__/x.pyc": "x"}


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
    listed = subprocess.run(["git", "-C", REPO, "ls-files", "-co", "--exclude-standard"], capture_output=True, text=True, check=True)
    return [f for f in listed.stdout.splitlines() if os.path.isfile(os.path.join(REPO, f))]


def skill_name(skill_file):
    return re.search(r"^name: (\S+)$", read(skill_file), re.M).group(1)


def discovered(home):
    """(folder, name) of every skill under skills/ of a home."""
    skills = os.path.join(home, "skills")
    return sorted((d, skill_name(os.path.join(skills, d, "SKILL.md"))) for d in os.listdir(skills)
                  if os.path.isfile(os.path.join(skills, d, "SKILL.md")))


def rules_of(home, folder):
    text = read(os.path.join(home, "skills", folder, "SKILL.md"))
    return text.split("---\n", 2)[2]


def next_adr_number(project):
    numbers = [int(m.group(1)) for f in os.listdir(os.path.join(project, "docs", "adr"))
               for m in [re.match(r"ADR-(\d{3})-[a-z0-9-]+\.md$", f)] if m]
    return "%03d" % (max(numbers) + 1)


def tree_digest(folder):
    digest = {}
    for where, _, names in os.walk(folder):
        for name in names:
            with open(os.path.join(where, name), "rb") as f:
                digest[os.path.relpath(os.path.join(where, name), folder)] = hashlib.sha256(f.read()).hexdigest()
    return digest


def links_resolve(project):
    index = os.path.join(project, "docs", "architecture.md")
    links = re.findall(r"\]\((adr/[^)#]+)", read(index))
    return bool(links) and all(os.path.isfile(os.path.join(project, "docs", link)) for link in links)


class SkillInventory(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = os.path.realpath(tempfile.mkdtemp())
        cls.addClassCleanup(shutil.rmtree, cls.root)
        work = os.path.join(cls.root, "work")
        cls.bare = os.path.join(cls.root, "origin.git")
        git(cls.root, "init", "-q", "--bare", "-b", "main", cls.bare)
        git(cls.root, "init", "-q", "-b", "main", work)
        for name in repo_files():
            if not name.startswith("skills/%s/" % FORMER):
                cls.copy(name, work, name)
        cls.make_former(work)
        git(work, "add", "-A")
        git(work, "commit", "-q", "-m", "older release")
        cls.older = git(work, "rev-parse", "HEAD")
        git(work, "rm", "-q", "-r", "skills/%s" % FORMER)
        for name in repo_files():
            cls.copy(name, work, name)
        git(work, "add", "-A")
        git(work, "commit", "-q", "-m", "newer release")
        cls.newer = git(work, "rev-parse", "HEAD")
        git(work, "push", "-q", cls.bare, "main")

    @staticmethod
    def copy(name, work, target):
        os.makedirs(os.path.dirname(os.path.join(work, target)), exist_ok=True)
        shutil.copy(os.path.join(REPO, name), os.path.join(work, target))

    @staticmethod
    def make_former(work):
        os.rename(os.path.join(work, "skills", SKILL), os.path.join(work, "skills", FORMER))
        write(os.path.join(work, "skills", FORMER, "SKILL.md"),
              read(os.path.join(work, "skills", FORMER, "SKILL.md")).replace("name: %s\n" % SKILL, "name: %s\n" % FORMER, 1))
        write(os.path.join(work, ".gitignore"),
              read(os.path.join(work, ".gitignore")).replace("!/skills/%s/" % SKILL, "!/skills/%s/" % FORMER))

    def clone(self, name):
        home = os.path.join(self.root, name)
        git(self.root, "clone", "-q", self.bare, home)
        return home

    def home_at_older(self, name):
        home = self.clone(name)
        git(home, "checkout", "-q", "-B", "main", self.older)
        return home

    def upgrade(self, home):
        git(home, "fetch", "-q", "origin")
        git(home, "merge", "-q", "--ff-only", "origin/main")

    def sample_project(self, name):
        project = os.path.join(self.root, name)
        write(os.path.join(project, "docs", "adr", "ADR-001-use-postgres.md"),
              "# ADR-001 — Use Postgres\n\n**Status:** accepted · 2026-01-05\n\n**Decision:** Postgres.\n\n"
              "[Back to the index](../architecture.md#2-architecture-decision-records)\n")
        write(os.path.join(project, "docs", "architecture.md"),
              "## 2. Architecture decision records\n\n- [ADR-001 — Use Postgres](adr/ADR-001-use-postgres.md)\n\nNext free number: 002\n")
        return project

    def assert_found_once(self, home):
        found = discovered(home)
        self.assertEqual(found, sorted(found, key=lambda pair: pair[0]))
        self.assertEqual([name for _, name in found].count(SKILL), 1, found)
        self.assertNotIn(FORMER, [name for _, name in found], found)
        self.assertNotIn(FORMER, [folder for folder, _ in found], found)
        self.assertTrue(all(folder == name for folder, name in found), found)
        self.assertEqual({folder for folder, _ in found},
                         {n.split("/")[1] for n in git(home, "ls-files", "skills").splitlines() if n.endswith("/SKILL.md")})

    def test_the_older_release_has_the_former_skill_and_the_newer_one_only_the_new_name(self):
        older, newer = self.home_at_older("older"), self.clone("newer")
        self.assertIn((FORMER, FORMER), discovered(older))
        self.assertNotIn(SKILL, [name for _, name in discovered(older)])
        self.assert_found_once(newer)

    def test_a_fresh_home_finds_the_skill_once_and_no_legacy_folder(self):
        home = self.clone("fresh")
        self.assert_found_once(home)
        self.assertFalse(os.path.exists(os.path.join(home, "skills", FORMER)))
        self.assertEqual(git(home, "status", "--porcelain", "--ignored"), "")

    def test_an_upgraded_home_finds_the_skill_once_and_leaves_no_legacy_folder(self):
        home = self.home_at_older("upgraded")
        self.assertIn((FORMER, FORMER), discovered(home))
        self.upgrade(home)
        self.assertEqual(git(home, "rev-parse", "HEAD"), self.newer)
        self.assert_found_once(home)
        self.assertFalse(os.path.exists(os.path.join(home, "skills", FORMER)))
        self.assertEqual(git(home, "status", "--porcelain", "--ignored"), "")

    def test_a_folder_of_ignored_files_left_by_the_upgrade_holds_no_skill_and_the_installer_says_to_remove_it(self):
        home = self.home_at_older("leftover")
        for name, text in LEFTOVERS.items():
            write(os.path.join(home, "skills", FORMER, name), text)
        self.upgrade(home)
        self.assert_found_once(home)
        left = os.path.join(home, "skills", FORMER)
        self.assertEqual(sorted(os.path.relpath(os.path.join(w, n), left) for w, _, ns in os.walk(left) for n in ns),
                         sorted(LEFTOVERS))
        self.assertEqual(git(home, "status", "--porcelain", "--untracked-files=all"), "")
        installer = read(os.path.join(REPO, "skills", "agentic-install", "SKILL.md"))
        self.assertIn("skills/%s" % FORMER, installer)
        shutil.rmtree(left)
        self.assert_found_once(home)

    def test_the_rules_of_the_skill_are_the_same_on_both_paths_and_leave_an_accepted_adr_as_it_is(self):
        fresh, upgraded = self.clone("fresh-sample"), self.home_at_older("upgraded-sample")
        self.upgrade(upgraded)
        project = self.sample_project("project")
        accepted = tree_digest(os.path.join(project, "docs", "adr"))
        self.assertEqual(rules_of(fresh, SKILL), rules_of(upgraded, SKILL))
        self.assertEqual(rules_of(fresh, SKILL), rules_of(self.home_at_older("older-sample"), FORMER))
        for rules in (rules_of(fresh, SKILL), rules_of(upgraded, SKILL)):
            self.assertIn("Consecutive, three digits, never reused", rules)
            self.assertIn("docs/adr/ADR-NNN-<english-slug>.md", rules)
            self.assertEqual(next_adr_number(project), "002")
            self.assertTrue(links_resolve(project))
        self.assertEqual(tree_digest(os.path.join(project, "docs", "adr")), accepted)

    def test_repeated_upgrade_and_restoration_keep_the_inventory_and_the_sample_unchanged(self):
        home = self.home_at_older("repeated")
        project = self.sample_project("repeated-project")
        accepted = tree_digest(os.path.join(project, "docs", "adr"))
        older_inventory = discovered(home)
        for _ in range(2):
            self.upgrade(home)
            self.assert_found_once(home)
            git(home, "checkout", "-q", self.older)
            self.assertEqual(discovered(home), older_inventory)
            self.assertEqual(git(home, "status", "--porcelain", "--ignored"), "")
            git(home, "checkout", "-q", "main")
            self.assertEqual(git(home, "rev-parse", "HEAD"), self.newer)
            self.assertEqual(tree_digest(os.path.join(project, "docs", "adr")), accepted)
        self.assertEqual(tree_digest(os.path.join(project, "docs", "adr")), accepted)
        self.assertTrue(links_resolve(project))

    def test_every_form_of_a_call_of_the_former_skill_is_found(self):
        for call in ("the `adr` skill", '"skills": ["adr"]', "~/.claude/skills/adr/SKILL.md", "skills/adr", "name: adr", "$adr",
                     "the skill adr", "Skill(adr)"):
            with self.subTest(call=call):
                self.assertRegex(call, LEGACY_CALLER)
        for other in ("docs/adr/ADR-001-x.md", "the skill agentic-adr", "`agentic-adr`", "skills/agentic-adr"):
            with self.subTest(other=other):
                self.assertNotRegex(other, LEGACY_CALLER)

    def test_no_tracked_file_calls_the_former_skill(self):
        texts = {name: read(os.path.join(REPO, name)) for name in repo_files()
                 if name != THIS_FILE and not name.endswith(".pyc") and name != "LICENSE"
                 and not os.path.dirname(name).endswith("scripts/samples")}
        self.assertEqual(texts[INSTALLER].count(CLEAN_UP), 1)
        before, after = texts[INSTALLER].split(CLEAN_UP)
        texts[INSTALLER] = before + after.partition("\n")[2]
        callers = {name: LEGACY_CALLER.findall(text) for name, text in texts.items()}
        self.assertEqual({name: found for name, found in callers.items() if found}, {})

    def test_the_readme_names_the_skill_under_its_new_name(self):
        self.assertRegex(read(os.path.join(REPO, "README.md")), r"(?m)^\| `%s` \|" % SKILL)


WALKED = ("check", "adopt", "clone", "version", "token", "schedule", "lint", "ticket", "review-update", "update", "rollback",
          "return", "cleanup")
NOT_WALKED = {"store-token": "it prompts for the value"}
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
        for name in repo_files():
            SkillInventory.copy(name, work, name)
        git(work, "add", "-A")
        git(work, "commit", "-q", "-m", "release")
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
        self.assertEqual(sorted(self.doc), sorted(WALKED + tuple(NOT_WALKED)))
        for name, text in dict(CLAUDE_CODE_FILES, **{"CLAUDE.md": OWN_RULES, ".gitignore": OWN_IGNORE}).items():
            write(os.path.join(self.home, ".claude", name), text)
        self.assertIn("git has no user.email", self.walk("check", code=1))
        self.identity()
        self.assertIn("Python 3.", self.walk("check"))

        self.assertEqual(self.walk("adopt").strip(), "?? agents/my-own.md")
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
        self.assertEqual(read(os.path.join(setup, ".gitignore")), read(os.path.join(REPO, ".gitignore")))
        self.assertIn(OWN_IGNORE, read(os.path.join(setup, ".git", "info", "exclude")))
        self.assertEqual(git(setup, "status", "--porcelain"), "?? agents/my-own.md")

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


if __name__ == "__main__":
    unittest.main()
