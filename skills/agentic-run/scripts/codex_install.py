import argparse
import json
import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
SMALL = 'gpt-6-luna'
STANDARD = 'gpt-6.2-sol'
REVIEW = 'gpt-6.2-astra'


def profile(defaults):
    checklists = {area: {key: value for key, value in settings.items() if key not in ('plugins', 'plugin_skills')}
                  for area, settings in defaults['checklists'].items()}
    return dict(defaults, checklists=checklists, providers={'codex': {'cli': 'codex'}}, models={
        SMALL: {'provider': 'codex', 'cost': 1, 'for': 'small, mechanical checks'},
        STANDARD: {'provider': 'codex', 'cost': 2, 'for': 'implementation and acceptance checks'},
        REVIEW: {'provider': 'codex', 'cost': 3, 'for': 'review and complex implementation'},
    }, model_defaults={
        'S': [[STANDARD, 'low'], [SMALL, 'medium'], [REVIEW, 'medium']],
        'M': [[STANDARD, 'medium'], [STANDARD, 'medium'], [REVIEW, 'high']],
        'L': [[REVIEW, 'high'], [STANDARD, 'high'], [REVIEW, 'high']],
    })


def native_text(text):
    return (text.replace('~/.claude/skills/', '~/.codex/skills/')
            .replace('~/.claude/PRINCIPLES.md', '~/.codex/AGENTS.md')
            .replace('~/.claude/agentic-run.defaults.json', '~/.codex/agentic-run.defaults.json'))


def stage(target):
    paths = subprocess.check_output(['git', 'ls-files', '-z', '--', 'skills', 'agents/agentic-*.md'],
                                    cwd=ROOT, timeout=15).decode().split('\0')
    defaults = profile(json.loads((ROOT / 'agentic-run.defaults.json').read_text(encoding='utf-8')))
    target.mkdir(mode=0o700)
    rules = native_text((ROOT / 'PRINCIPLES.md').read_text(encoding='utf-8'))
    rules = rules.replace('Claude Code through the global `CLAUDE.md`, ', '').replace('Claude', 'Codex')
    (target / 'AGENTS.md').write_text(rules, encoding='utf-8')
    (target / 'agentic-run.defaults.json').write_text(json.dumps(defaults, indent=2) + '\n', encoding='utf-8')
    for path in filter(None, paths):
        source, dest = ROOT / path, target / path
        dest.parent.mkdir(parents=True, exist_ok=True)
        if source.name in ('rotate_token.py', 'test_rotate_token.py', 'agentic-software-factory.rotate-gitlab-token.plist'):
            dest.write_text(source.read_text(encoding='utf-8').replace('.claude', '.codex'), encoding='utf-8')
        elif source.name in ('SKILL.md', 'agentic-ticket-format.md') or source.parent == ROOT / 'agents':
            dest.write_text(native_text(source.read_text(encoding='utf-8')), encoding='utf-8')
        else:
            shutil.copyfile(source, dest)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='Stage the Codex installation in a new directory.')
    parser.add_argument('destination', type=Path)
    stage(parser.parse_args().destination)
