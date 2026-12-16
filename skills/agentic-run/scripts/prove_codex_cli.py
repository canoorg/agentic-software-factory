"""Local Responses fixture for Codex CLI 0.177.4, checked on macOS and Linux 2026-12-16.
Event format: https://developers.openai.com/api/docs/guides/streaming-responses
"""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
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


if __name__ == '__main__':
    unittest.main()
