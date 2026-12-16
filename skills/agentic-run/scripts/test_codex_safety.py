import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

HERE = Path(__file__).resolve().parent
SPEC = importlib.util.spec_from_file_location('runner', HERE / 'agentic-run.py')
runner = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(runner)


class Commands(unittest.TestCase):
    def check_hook(self, event, forbidden):
        env = dict(os.environ, AGENTIC_RUN_FORBIDDEN=json.dumps(forbidden), AGENTIC_RUN_GITLAB_HOSTS='["gitlab.com"]')
        return subprocess.run([sys.executable, '-I', HERE / 'codex_guard.py'], env=env, text=True,
                              input=json.dumps(event), capture_output=True, timeout=10)

    def test_allowed_command_runs_and_forbidden_commands_are_refused(self):
        patterns = json.loads((HERE.parents[2] / 'agentic-run.defaults.json').read_text())['forbidden']
        for cmd, code in [('git status', 0), ('echo safe && git push', 2), ('env claude -p test', 2),
                          ('terraform apply', 2), ('gcloud auth list', 2), ('security dump-keychain', 2), ('secret-tool search service x', 2),
                          ('git -C . push', 2)]:
            with self.subTest(command=cmd):
                result = self.check_hook({'tool_name': 'Bash', 'tool_input': {'command': cmd}}, patterns)
                self.assertEqual(result.returncode, code, result.stderr)
                if code:
                    self.assertIn('agentic-run:', result.stderr)

    def test_invalid_hook_input_and_missing_policy_are_refused(self):
        for event, rules in [({}, ['push']), ({'tool_input': {'command': 'git status'}}, []),
                             ({'tool_input': {'command': ['ls']}}, ['push'])]:
            result = self.check_hook(event, rules)
            self.assertEqual(result.returncode, 2)
            self.assertIn('agentic-run:', result.stderr)


class Commit(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.repo = self.root / 'repo'
        self.repo.mkdir()
        self.wt = self.root / '.agentic-run/A-1/work-1/app'
        self.git('init', '-q', '-b', 'main')
        self.git('config', 'user.name', 'test')
        self.git('config', 'user.email', 'test@example.org')
        self.git('commit', '-q', '--allow-empty', '-m', 'base')
        self.git('worktree', 'add', '-q', '-b', 'ticket/A-1', str(self.wt))
        (self.wt / 'change.txt').write_text('new')

    def git(self, *args):
        return subprocess.check_output(['git', '-C', self.repo, *args], text=True, timeout=10).strip()

    def finish(self, files, **contract):
        from codex_worktree import finalize
        res = {'files': files, 'commit': 'Change one file'}
        finalize([('app', dict(contract, path='repo'), str(self.wt))], str(self.root), 'A-1', res, runner.commit_files)

    def test_mismatched_repository_is_rejected_before_commit(self):
        from codex_worktree import finalize
        res = {'files': [{'repo': 'app', 'paths': ['change.txt']}], 'commit': 'Change one file'}
        with self.assertRaises(ValueError):
            finalize([('app', {'path': 'another'}, str(self.wt))], str(self.root), 'A-1', res, runner.commit_files)
        self.assertEqual(self.git('rev-parse', 'ticket/A-1'), self.git('rev-parse', 'main'))

    def test_deleted_files_and_literal_brackets_are_committed(self):
        (self.wt / 'file[1]').write_text('one')
        self.finish([{'repo': 'app', 'paths': ['change.txt', 'file[1]']}])
        (self.wt / 'file[1]').unlink()
        self.finish([{'repo': 'app', 'paths': ['file[1]']}])
        self.assertEqual(self.git('ls-tree', '--name-only', 'ticket/A-1'), 'change.txt')

    def test_a_declared_file_that_became_a_folder_after_the_check_is_not_committed(self):
        import codex_worktree
        verify = codex_worktree.verify

        def swapped_after(*args):
            verify(*args)
            (self.wt / 'change.txt').unlink()
            (self.wt / 'change.txt').mkdir()
            (self.wt / 'change.txt/undeclared.txt').write_text('x')
        with mock.patch.object(codex_worktree, 'verify', swapped_after), self.assertRaises(SystemExit) as stopped:
            self.finish([{'repo': 'app', 'paths': ['change.txt']}])
        self.assertIn('change.txt/undeclared.txt was not named', str(stopped.exception))
        self.assertEqual(self.git('rev-parse', 'ticket/A-1'), self.git('rev-parse', 'main'))

    def test_a_refused_push_says_why(self):
        import codex_worktree
        refusing = self.root / 'push.py'
        refusing.write_text('import sys; sys.exit("the remote\\nsaid no")')
        with mock.patch.object(codex_worktree, 'PUSH', refusing), self.assertRaisesRegex(ValueError, 'the remote said no'):
            self.finish([{'repo': 'app', 'paths': ['change.txt']}], merge='request')

    def test_only_ticket_branch_changes_and_index_is_clean(self):
        self.finish([{'repo': 'app', 'paths': ['change.txt']}])
        self.assertEqual(self.git('show', 'ticket/A-1:change.txt'), 'new')
        self.assertEqual(self.git('log', '-1', '--format=%s', 'main'), 'base')
        self.assertEqual(self.git('-C', str(self.wt), 'status', '--porcelain'), '')

    def test_pathspecs_undeclared_changes_and_non_ticket_branches_are_refused(self):
        for name, path in [('app', '*'), ('app', '.'), ('app', '../outside'), ('unknown', 'change.txt'),
                           ('app', ':(glob)**'), ('app', '.git'), ('app', 'missing.txt')]:
            with self.subTest(path=path), self.assertRaises(ValueError):
                self.finish([{'repo': name, 'paths': [path]}])
        (self.wt / 'other.txt').write_text('unrelated')
        with self.assertRaises(ValueError):
            self.finish([{'repo': 'app', 'paths': ['change.txt']}])
        self.git('-C', str(self.wt), 'switch', '-qc', 'unrelated')
        with self.assertRaises(ValueError):
            self.finish([{'repo': 'app', 'paths': ['change.txt', 'other.txt']}])
        self.assertEqual(self.git('rev-parse', 'ticket/A-1'), self.git('rev-parse', 'main'))


if __name__ == '__main__':
    unittest.main()
