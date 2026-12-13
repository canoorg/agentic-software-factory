import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
SPEC = importlib.util.spec_from_file_location('runner', HERE / 'agentic-run.py')
runner = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(runner)


class Profile(unittest.TestCase):
    def test_staged_installation_has_independent_roles_defaults_and_native_entry_points(self):
        from codex_install import stage
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / '.codex'
            stage(target)
            rules = (target / 'AGENTS.md').read_text()
            self.assertIn('Codex is the technical architect', rules)
            self.assertIn('~/.codex/agentic-run.defaults.json', rules)
            self.assertNotIn('.claude', rules)
            job = target / 'skills/agentic-run/launchd/agentic-software-factory.rotate-gitlab-token.plist'
            self.assertIn('$HOME/.codex/skills/agentic-run/scripts/rotate_token.py', job.read_text())
            self.assertNotIn('.claude', (target / 'skills/agentic-run/scripts/rotate_token.py').read_text())
            self.assertTrue((target / 'skills/agentic-run/scripts/codex_guard.py').is_file())
            for role in runner.AGENTS:
                self.assertTrue((target / f'agents/{role}.md').is_file())
            for path in target.glob('skills/*/SKILL.md'):
                self.assertFalse('~/.claude' in path.read_text(), path.parent.name)
            self.assertNotIn('re-arm', (target / 'skills/agentic-watchdog/SKILL.md').read_text())
            self.assertIn('~/.codex/agents/', (target / 'skills/agentic-spec-master/SKILL.md').read_text())
            self.assertNotIn('## Claude Code sessions', (target / 'skills/agentic-run/agentic-ticket-format.md').read_text())
            self.assertIn('~/.codex/skills/agentic-run/scripts/agentic-run.py',
                          (target / 'skills/agentic-master/SKILL.md').read_text())
            (target / 'agentic-run.defaults.json').write_text('custom')
            with self.assertRaises(FileExistsError):
                stage(target)
            self.assertEqual((target / 'agentic-run.defaults.json').read_text(), 'custom')

    def test_codex_install_keeps_global_denials_and_has_only_native_roles(self):
        from codex_install import profile
        defaults = json.loads((HERE.parents[2] / 'agentic-run.defaults.json').read_text())
        previous = json.loads(json.dumps(defaults))
        config = profile(defaults)
        self.assertEqual(defaults, previous)
        self.assertEqual(config['forbidden'], defaults['forbidden'])
        self.assertEqual(set(config['providers']), {'codex'})
        self.assertEqual(set(config['model_defaults']), {'S', 'M', 'L'})
        for area, checklist in config['checklists'].items():
            self.assertNotIn('plugins', checklist)
            self.assertEqual(checklist['skills'], defaults['checklists'][area]['skills'])
        for row in config['model_defaults'].values():
            self.assertEqual(len(row), 3)
            for model, effort in row:
                self.assertEqual(config['models'][model]['provider'], 'codex')
                self.assertIn(effort, ('low', 'medium', 'high'))


class Commands(unittest.TestCase):
    def check_hook(self, event, forbidden):
        env = dict(os.environ, AGENTIC_RUN_FORBIDDEN=json.dumps(forbidden), AGENTIC_RUN_GITLAB_HOSTS='["gitlab.com"]')
        return subprocess.run([sys.executable, '-I', HERE / 'codex_guard.py'], env=env, text=True,
                              input=json.dumps(event), capture_output=True, timeout=10)

    def test_allowed_command_runs_and_forbidden_commands_are_refused(self):
        patterns = json.loads((HERE.parents[2] / 'agentic-run.defaults.json').read_text())['forbidden']
        for cmd, code in [('git status', 0), ('echo safe && git push', 2), ('env claude -p test', 2),
                          ('terraform apply', 2), ('gcloud auth list', 2), ('security find-generic-password', 2)]:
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
        self.wt = self.root / '.agentic-run/wt/A-1/app'
        self.git('init', '-q', '-b', 'main')
        self.git('config', 'user.name', 'test')
        self.git('config', 'user.email', 'test@example.org')
        self.git('commit', '-q', '--allow-empty', '-m', 'base')
        self.git('worktree', 'add', '-q', '-b', 'ticket/A-1', str(self.wt))
        (self.wt / 'change.txt').write_text('new')

    def git(self, *args):
        return subprocess.check_output(['git', '-C', self.repo, *args], text=True, timeout=10).strip()

    def finish(self, files):
        from codex_worktree import finalize
        res = {'files': files, 'commit': 'Change one file'}
        finalize([('app', {'path': 'repo'}, str(self.wt))], str(self.root), 'A-1', res, runner.commit_files)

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
