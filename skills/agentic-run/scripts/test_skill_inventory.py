#!/usr/bin/env python3
"""Tests for the skill `agentic-adr` on fresh and upgraded homes. Run: python3 test_skill_inventory.py

A home is a throwaway clone of a throwaway bare repo under a temporary directory. The newer release is this repo's own tracked
files, the older release is the same files with the skill under its former name (folder, `name:` line and whitelist line of
`.gitignore`). An upgrade is a fast-forward merge of the older into the newer commit, a restoration a checkout of the older one,
as on the machines that pull into ~/.claude. A skill is found when a folder under skills/ holds a SKILL.md. No test touches
the real ~/.claude or the network.
"""
import hashlib
import os
import re
import shutil
import subprocess
import tempfile
import unittest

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


if __name__ == "__main__":
    unittest.main()
