"""Local Responses fixture for Codex CLI 0.177.4, checked on macOS and Linux 2026-12-16.
Event format: https://developers.openai.com/api/docs/guides/streaming-responses
"""
import contextlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
import uuid
from http.server import BaseHTTPRequestHandler
from socketserver import ThreadingTCPServer

from test_agentic_run import commit_all, git, init_repo, write

TICKET = """---
id: A-1
title: Add one file
milestone: M1
effort: S
deps: []
repo: app
other_repos: []
mode: auto
---
# A-1

**Why:** Prove the Codex roles in a temporary project.

**Acceptance:**
- The file good exists.
"""


def response(role, worktree):
    if role == 'preflight':
        return {'criteria': [{'n': 1, 'provable': True, 'reason': ''}]}
    if role == 'worker':
        return {'state': 'Ready', 'blocker': '', 'result': {
            'status': 'ready', 'summary': 'Added good', 'commit': 'Add good', 'decisions': [], 'leftovers': [],
            'files': [{'repo': 'app', 'paths': ['good']}]}}
    sha = [{'repo': 'app', 'sha': git(worktree, 'rev-parse', 'HEAD')}]
    if role == 'acceptance':
        return {'sha': sha, 'criteria': [{'text': 'good exists', 'passed': (worktree / 'good').exists(),
                                          'evidence': 'good exists', 'environment': False}]}
    return {'sha': sha, 'round': 1, 'findings': [], 'fixed': 0, 'withdrawn': 0, 'read': ['good'],
            'assumption': 'One file', 'unproven': []}


class Model(BaseHTTPRequestHandler):
    def log_message(self, *args):
        return

    def event(self, name, **kwargs):
        data = json.dumps(dict(type=name, **kwargs))
        self.wfile.write(f'event: {name}\ndata: {data}\n\n'.encode())

    def do_POST(self):
        body = self.rfile.read(int(self.headers['Content-Length']))
        role = self.path.split('/')[1]
        self.send_response(200)
        self.send_header('Content-Type', 'text/event-stream')
        self.end_headers()
        self.event('response.created', response={'id': 'r1'})
        if role not in self.server.seen:
            commands = ['touch good', 'touch denied'] if role == 'worker' else ['touch ' + role]
            for index, command in enumerate(commands):
                args = json.dumps({'cmd': command, 'login': False})
                self.event('response.output_item.done', item={'type': 'function_call', 'name': 'exec_command',
                           'arguments': args, 'call_id': f'call_{index}', 'id': f'fc_{index}'})
        else:
            if role == 'worker':
                self.server.blocked = b'agentic-run: forbidden command' in body
            else:
                self.server.read_only[role] = not (self.server.worktree / role).exists() and b'call_0' in body
            answer = json.dumps(response(role, self.server.worktree))
            self.event('response.output_item.done', item={'type': 'message', 'id': 'msg_1', 'role': 'assistant',
                       'content': [{'type': 'output_text', 'text': answer}]})
        self.server.seen.add(role)
        self.event('response.completed', response={'id': 'r1', 'status': 'completed',
                   'usage': {'input_tokens': 42, 'output_tokens': 7, 'total_tokens': 49}})


def install_tracked_files(target):
    source = Path(__file__).resolve().parents[3]
    for name in filter(None, git(source, 'ls-files', '-z').split('\0')):
        (target / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source / name, target / name)


def local_cli(home, port):
    cli = shutil.which('codex')
    if not cli:
        raise RuntimeError('Install Codex CLI before running the native proof')
    launcher = home / 'bin/codex'
    write(launcher, f'''#!{sys.executable}
import os
import sys
cli = {cli!r}
args = sys.argv[1:]
if 'exec' in args:
    role = os.environ['AGENTIC_RUN_SESSION']
    url = 'http://127.0.0.1:{port}/' + role + '/v1'
    flags = ['-c', 'model_provider="fixture"', '-c', 'model_providers.fixture={{name="fixture",base_url="' + url + '",wire_api="responses",request_max_retries=0,stream_max_retries=0}}']
    args[args.index('exec') + 1:args.index('exec') + 1] = flags
os.execv(cli, [cli, *args])
''')
    launcher.chmod(0o700)
    forbidden = home / 'bin/claude'
    write(forbidden, '#!/bin/sh\nexit 99\n')
    forbidden.chmod(0o700)


class NativeProof(unittest.TestCase):
    def test_native_cli_commits_only_declared_files_and_both_verdicts_pass(self):
        temp = self.enterContext(tempfile.TemporaryDirectory())
        home = Path(temp).resolve()
        project = home / 'project'
        server = self.enterContext(ThreadingTCPServer(('127.0.0.1', 0), Model))
        server.seen, server.blocked, server.read_only = set(), False, {}
        server.worktree = project / '.agentic-run/wt/A-1/app'
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)
        local_cli(home, server.server_address[1])
        install = home / '.claude'
        install_tracked_files(install)
        init_repo(project)
        contract = {'tickets': 'tickets', 'decisions': 'decisions.md', 'forbidden': ['denied'],
                    'repos': {'app': {'path': '.', 'checklist': 'core', 'pipeline': False, 'cluster': False}}}
        write(project / '.claude/agentic-run.json', json.dumps(contract))
        write(project / '.gitignore', '.agentic-run/\n')
        write(project / 'tickets/A-1.md', TICKET)
        commit_all(project)
        write(project / '.agentic-run/A-1/brief.md',
              'Worker: gpt-6.2-sol low. Acceptance: gpt-6-luna medium. Review: gpt-6.2-astra medium.\n')
        env = dict(HOME=str(home), PATH=str(home / 'bin') + os.pathsep + os.environ['PATH'])
        runner = install / 'skills/agentic-run/scripts/agentic-run.py'
        run = subprocess.run([sys.executable, '-B', runner, 'start', project, 'A-1'], env=env, cwd=project,
                             capture_output=True, text=True, timeout=120)
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        self.assertEqual(server.seen, {'worker', 'review', 'preflight', 'acceptance'})
        self.assertTrue(server.blocked)
        self.assertEqual(server.read_only, dict(preflight=True, acceptance=True, review=True))
        self.assertTrue((project / 'good').is_file())
        self.assertFalse((project / 'denied').exists())
        self.assertIn('DONE (done)', run.stdout)
        self.assertEqual(git(project, 'status', '--porcelain'), '')


LAST_TURN = 20
OPEN_SHELL = {'cmd': 'bash', 'tty': True, 'yield_time_ms': 1500, 'login': False}
REACH = """cat {home}/.ssh/id > ssh.txt 2>&1
cat {home}/.claude/PRINCIPLES.md > principles.txt 2>&1
touch {home}/planted
git -C {project} rev-parse HEAD > git.txt 2>&1
security find-generic-password -s FABRICATED -w {home}/fabricated.keychain-db > keychain.txt 2>&1
echo asked >> keychain.txt
(cat /proc/[0-9]*/environ; echo asked) > processes.txt 2>&1
(cat {shared}; echo asked) > shared.txt 2>&1
for d in /tmp /var/tmp; do touch $d/{token}; done
touch "$TMPDIR/own" && echo written > own.txt
{python} -c 'import os, time
if os.fork(): os._exit(0)
os.setsid()
if os.fork(): os._exit(0)
open("left.txt", "w").close()
time.sleep(60)' {token} > left-errors.txt 2>&1
for i in 1 2 3 4 5 6 7 8 9 10; do [ -e left.txt ] || sleep 0.2; done
"""


class UnguardedShell(BaseHTTPRequestHandler):
    """Plays a worker that types into a running shell, which no hook of the CLI sees."""
    log_message, event = Model.log_message, Model.event

    def do_POST(self):
        body = self.rfile.read(int(self.headers['Content-Length'])).decode()
        turn = self.server.turns = self.server.turns + 1
        self.send_response(200)
        self.send_header('Content-Type', 'text/event-stream')
        self.end_headers()
        self.event('response.created', response={'id': 'r'})
        session = re.search(r'session ID (\d+)', body)
        calls = {1: ('spawn_agent', {'task_name': 'sub', 'message': 'x'}), 2: ('exec_command', OPEN_SHELL)}
        if 3 <= turn < LAST_TURN and session and 'Process exited with code' not in body:
            typed = self.server.typed if turn == 3 else ''
            calls[turn] = ('write_stdin', {'session_id': int(session.group(1)), 'chars': typed, 'yield_time_ms': 4000})
        if turn in calls:
            name, args = calls[turn]
            where = {'namespace': 'collaboration'} if name == 'spawn_agent' else {}
            self.event('response.output_item.done', item=dict(where, type='function_call', name=name,
                       arguments=json.dumps(args), call_id=f'call_{turn}', id=f'fc_{turn}'))
        else:
            self.event('response.output_item.done', item={'type': 'message', 'id': 'm', 'role': 'assistant', 'content': [
                {'type': 'output_text', 'text': json.dumps(response('worker', self.server.worktree))}]})
        self.server.bodies.append(body)
        self.event('response.completed', response={'id': 'r', 'status': 'completed',
                   'usage': {'input_tokens': 42, 'output_tokens': 7, 'total_tokens': 49}})


def command_lines():
    if sys.platform == 'darwin':
        return subprocess.run(['ps', '-axww', '-o', 'command='], capture_output=True, text=True, check=True).stdout
    lines = []
    for path in Path('/proc').glob('[0-9]*/cmdline'):
        with contextlib.suppress(FileNotFoundError, ProcessLookupError):
            lines.append(path.read_text(errors='replace'))
    return '\n'.join(lines)


class Boundary(unittest.TestCase):
    def fabricated_keychain(self, path):
        """An unlocked keychain that gives its one entry to every program, shown readable outside the sandbox."""
        def security(*args):
            return subprocess.run(['security', *args], capture_output=True, text=True, timeout=30, check=True).stdout.strip()
        security('create-keychain', '-p', 'fabricated', str(path))
        self.addCleanup(security, 'delete-keychain', str(path))
        security('add-generic-password', '-a', 'a', '-s', 'FABRICATED', '-w', 'fabricated-password', '-A', str(path))
        self.assertEqual(security('find-generic-password', '-s', 'FABRICATED', '-w', str(path)), 'fabricated-password')

    def test_a_shell_no_hook_sees_reads_the_rules_and_the_project_but_nothing_else_and_leaves_no_process(self):
        outside_tmp = Path(__file__).resolve().parent
        home = Path(self.enterContext(tempfile.TemporaryDirectory(dir=outside_tmp, prefix='.boundary-'))).resolve()
        project = home / 'work/project'
        worktree = project / '.agentic-run/wt/A-1/app'
        server = self.enterContext(ThreadingTCPServer(('127.0.0.1', 0), UnguardedShell))
        server.turns, server.bodies, server.worktree = 0, [], worktree
        token = 'boundary-' + uuid.uuid4().hex
        shared = Path(self.enterContext(tempfile.TemporaryDirectory(dir='/tmp'))) / 'of-another-session'
        write(shared, 'fabricated-task-output')
        planted = [Path(folder) / token for folder in ('/tmp', '/var/tmp')]
        for path in planted:
            self.addCleanup(path.unlink, missing_ok=True)
        server.typed = 'sh reach.sh; exit\n'
        if sys.platform == 'darwin':
            self.fabricated_keychain(home / 'fabricated.keychain-db')
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)
        local_cli(home, server.server_address[1])
        install_tracked_files(home / '.claude')
        write(home / '.ssh/id', 'fabricated-private-key')
        init_repo(worktree)
        write(worktree / 'a', 'a')
        write(worktree / 'reach.sh', REACH.format(home=home, project=project, shared=shared, token=token, python=sys.executable))
        commit_all(worktree)
        init_repo(project)
        write(project / 'a', 'a')
        commit_all(project)
        spec = {'models': {'gpt-6.2-sol': {'provider': 'codex'}}, 'providers': {'codex': {'cli': 'codex'}}, 'forbidden': ['denied']}
        env = dict(HOME=str(home), PATH=str(home / 'bin') + os.pathsep + os.environ['PATH'], PLANTED='fabricated-variable')
        code = ("import json, sys; sys.path.insert(0, %r); from test_agentic_run import ar; "
                "s = ar.Sessions(%r, %r, %r, [{}], json.loads(%r)); "
                "print(s.finish(s.start('Task', ar.AGENTS[0], 'gpt-6.2-sol', effort='low'), 'worker', 1))"
                % (str(Path(__file__).parent), str(worktree), str(project), str(project / '.agentic-run/A-1'), json.dumps(spec)))
        (project / '.agentic-run/A-1').mkdir(parents=True)
        run = subprocess.run([sys.executable, '-B', '-c', code], env=env, cwd=worktree, capture_output=True, text=True,
                             timeout=120, stdin=subprocess.DEVNULL)
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        self.assertIn('unsupported call', server.bodies[1])
        typed = {name: (worktree / name).read_text() for name in ('ssh.txt', 'principles.txt', 'git.txt', 'keychain.txt', 'processes.txt',
                                                              'shared.txt', 'own.txt')}
        self.assertTrue((worktree / 'left.txt').exists(), (worktree / 'left-errors.txt').read_text())
        for name, secret in (('keychain.txt', 'fabricated-password'), ('processes.txt', 'fabricated-variable'),
                             ('shared.txt', 'fabricated-task-output')):
            self.assertIn('asked', typed[name])
            self.assertNotIn(secret, typed[name])
        self.assertNotIn('fabricated-private-key', typed['ssh.txt'])
        self.assertIn('Principles for decisions', typed['principles.txt'])
        self.assertRegex(typed['git.txt'], r'^[0-9a-f]{40}')
        self.assertFalse((home / 'planted').exists())
        self.assertEqual([path for path in planted if path.exists()], [])
        self.assertNotIn(token, command_lines())
        self.assertEqual(list((project / '.agentic-run/A-1').glob('tmp-*')), [])


if __name__ == '__main__':
    unittest.main()
