"""Tests for check_comments.py, and the check itself over this repo."""
import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
CHECK = os.path.join(HERE, "check_comments.py")
REPO = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
PYTHON = """#!/usr/bin/env python3
import os  # noqa: E402
# a plain comment
limit = 3  # a comment after code
text = "# no comment"
"""
WORKFLOW = """jobs:
  # a plain comment
  build:
    name: "a # in a text"
    run: make  # a comment after code
    if: startsWith('a#b', 'a')
"""


class Comments(unittest.TestCase):
    def check(self, repo):
        return subprocess.run([sys.executable, CHECK, repo], capture_output=True, text=True, timeout=60)

    def repo_with(self, files):
        repo = self.enterContext(tempfile.TemporaryDirectory())
        subprocess.run(["git", "init", "-q", repo], check=True)
        for name, text in files.items():
            os.makedirs(os.path.dirname(os.path.join(repo, name)), exist_ok=True)
            with open(os.path.join(repo, name), "w", encoding="utf-8") as f:
                f.write(text)
        subprocess.run(["git", "-C", repo, "add", "-A"], check=True)
        return repo

    def test_a_plain_comment_and_one_after_code_are_found_and_a_line_a_tool_reads_is_not(self):
        r = self.check(self.repo_with({"tools/a.py": PYTHON, ".github/workflows/b.yml": WORKFLOW, "README.md": "# Title\n"}))
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertEqual(r.stdout.splitlines(), [
            ".github/workflows/b.yml:2: # a plain comment", ".github/workflows/b.yml:5: # a comment after code",
            "tools/a.py:3: # a plain comment", "tools/a.py:4: # a comment after code"])

    def test_a_tool_line_that_says_more_than_its_directive_is_a_comment(self):
        r = self.check(self.repo_with({"tools/a.py": "import os  # noqa: E402 because of the path\n"}))
        self.assertEqual((r.returncode, r.stdout), (1, "tools/a.py:1: # noqa: E402 because of the path\n"))

    def test_only_the_first_line_names_the_interpreter(self):
        r = self.check(self.repo_with({"tools/a.py": "import os\n#!/usr/bin/env python3\n"}))
        self.assertEqual((r.returncode, r.stdout), (1, "tools/a.py:2: #!/usr/bin/env python3\n"))

    def test_this_repo_holds_no_comment(self):
        r = self.check(REPO)
        self.assertEqual((r.returncode, r.stdout), (0, ""), r.stderr)


if __name__ == "__main__":
    unittest.main()
