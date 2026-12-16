import os
from pathlib import Path
import re
import subprocess
import sys

PUSH = Path(__file__).with_name('agentic-push-ticket.py')


def declared_files(rows, names):
    if not isinstance(rows, list):
        raise ValueError('Missing Codex file list')
    changes = {}
    for entry in rows:
        if not isinstance(entry, dict) or not isinstance(entry.get('repo'), str):
            raise ValueError('Missing Codex repository name')
        name, paths = entry['repo'], entry.get('paths')
        if name not in names or name in changes or not isinstance(paths, list):
            raise ValueError('Invalid Codex repository or file list')
        for path in paths:
            if not isinstance(path, str) or not path or path.startswith(('/', ':')) or '\x00' in path or \
                    any(part in ('', '.', '..', '.git') for part in path.split('/')):
                raise ValueError('Invalid Codex file path')
        changes[name] = paths
    return changes


def git(path, *args):
    try:
        return subprocess.check_output(['git', '-C', path, '-c', 'core.fsmonitor=false', *args],
                                       stderr=subprocess.PIPE, timeout=30)
    except (OSError, subprocess.SubprocessError) as error:
        raise ValueError('Could not verify the ticket checkout') from error


def verify(worktree, run, source, branch, paths):
    if worktree.resolve() != worktree or worktree.parent.parent != run or not (worktree / '.git').is_file():
        raise ValueError('Expected a linked checkout of the worker in the run folder')

    common = ('rev-parse', '--path-format=absolute', '--git-common-dir')
    if git(worktree, *common) != git(source, *common):
        raise ValueError('Worktree does not belong to the ticket repository')
    if git(worktree, 'symbolic-ref', '-q', '--short', 'HEAD').decode().strip() != branch:
        raise ValueError('Codex worktree is not on the ticket branch')
    status = git(worktree, 'status', '--porcelain=v1', '-z', '--no-renames', '--untracked-files=all')
    files = [os.fsdecode(row[3:]) for row in status.split(b'\0') if row]
    if sorted(paths) != sorted(files):
        raise ValueError('Codex file list does not match the worktree')


def push(project, ticket, path):
    env = dict(os.environ, AGENTIC_RUN_ID=ticket, AGENTIC_RUN_ROLE='worker', AGENTIC_RUN_PROJECT=project)
    try:
        result = subprocess.run([sys.executable, PUSH, path], env=env, timeout=120, capture_output=True)
    except (OSError, subprocess.SubprocessError) as error:
        raise ValueError('Ticket push incomplete. Check the remote before retrying.') from error
    if result.returncode:
        raise ValueError('Ticket push failed or was refused. Check the remote before retrying. '
                         + ' '.join(result.stderr.decode(errors='replace').split())[-300:])


def finalize(repos, project, ticket, result, commit_files):
    if not re.fullmatch(r'[A-Z]+-[0-9]+', ticket):
        raise ValueError('Invalid ticket ID')
    state = Path(project).resolve() / '.agentic-run'
    branch = 'ticket/' + ticket
    changes = declared_files(result.get('files'), {name for name, _, _ in repos})
    message = result.get('commit')
    if not isinstance(message, str) or not message.strip() or '\x00' in message:
        raise ValueError('Missing Codex commit message')
    for name, cfg, path in repos:
        if name in ('.', '..') or not re.fullmatch(r'[\w.-]+', name):
            raise ValueError('Invalid worktree name')
        source = Path(project) / cfg.get('path', '.')
        verify(Path(path), state / ticket, source, branch, changes.get(name, []))
    for name, _, path in repos:
        if changes.get(name):
            commit_files(path, branch, [':(literal)' + p for p in changes[name]], ticket + ': ' + message)
    for name, cfg, _ in repos:
        if cfg.get('merge') == 'request':
            push(project, ticket, str(state / 'wt' / ticket / name))
