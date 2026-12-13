import json
import os
from pathlib import Path
import re
import subprocess
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from guard import blocked, token_misuse

CLI_VERSION = 'codex-cli 0.177.4'
HOOK = """hooks.PreToolUse=[{matcher="Bash",hooks=[{type="command",command='exec "$AGENTIC_RUN_PYTHON" -I "$AGENTIC_RUN_GUARD"',timeout=10,onFailure="block"}]}]"""
TRUST = ('hooks.state={"/<session-flags>/config.toml:pre_tool_use:0:0"='
         '{trusted_hash="sha256:e85101b71866817e333bb778f5b83d156d699cd955f3376c71a56792320d2353"}}')
DENIED = [r'^(?:claude|security|codex)\b', r'\bagentic-push-ticket\.py\b', r'\bgit\s+push\b']


def policy(env):
    patterns = json.loads(env['AGENTIC_RUN_FORBIDDEN'])
    if not isinstance(patterns, list) or not patterns or not all(isinstance(p, str) for p in patterns):
        raise ValueError('Codex requires a nonempty command policy')
    return patterns + DENIED


def configure(env, cwd, cli):
    policy(env)
    env.pop('CLAUDE_CONFIG_DIR', None)
    env.pop('ENABLE_CLAUDEAI_MCP_SERVERS', None)
    env.update(AGENTIC_RUN_PYTHON=sys.executable, AGENTIC_RUN_GUARD=str(HERE / 'codex_guard.py'))
    version = subprocess.run([cli, '--version'], env=env, cwd=cwd, capture_output=True, text=True, timeout=10)
    if version.returncode or version.stdout.strip() != CLI_VERSION:
        raise ValueError('The command guard requires ' + CLI_VERSION)
    return ['--ignore-user-config', '--enable', 'hooks', '-c', 'approval_policy="never"', '-c', HOOK, '-c', TRUST,
            '-c', 'sandbox_workspace_write.network_access=false', '-c', 'web_search="disabled"',
            '-c', 'allow_login_shell=false', '-c', 'shell_environment_policy.inherit="core"']


def main():
    try:
        command = json.load(sys.stdin)['tool_input']['command']
        if not isinstance(command, str) or not command.strip():
            raise ValueError('Missing command')
        if not blocked(command, policy(os.environ)) and not token_misuse(
                command, json.loads(os.environ['AGENTIC_RUN_GITLAB_HOSTS'])):
            return 0
    except (ValueError, KeyError, TypeError, re.error):
        print('agentic-run: invalid command or policy', file=sys.stderr)
        return 2
    print('agentic-run: forbidden command. Report blocked if required.', file=sys.stderr)
    return 2


if __name__ == '__main__':
    sys.exit(main())
