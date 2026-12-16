#!/bin/sh
IMAGE=ubuntu:24.04@sha256:168a88cc61bdd95c8f871e3903d4e0a525e340c2b28a70dadd6d1503ecc7c391
RELEASE=${IMAGE#ubuntu:}
RELEASE=${RELEASE%%@*}
NAME=test-as-runner-$$
trap 'docker rm -f "$NAME" >/dev/null 2>&1' EXIT INT TERM
git -C "$(git -C "$(dirname "$0")" rev-parse --show-toplevel)" archive HEAD | docker run --rm -i --name "$NAME" -e RELEASE="$RELEASE" "$IMAGE" sh -c '
set -e
. /etc/os-release
test "$VERSION_ID" = "$RELEASE" || { echo "image runs Ubuntu $VERSION_ID, expected $RELEASE" >&2; exit 1; }
mkdir /workspace
tar -x -C /workspace
apt-get update -qq >/dev/null
apt-get install -y -qq git=1:2.43.0-1ubuntu7.5 python3=3.12.3-0ubuntu2.1 python3.12=3.12.3-1ubuntu0.18 curl=8.5.0-2ubuntu10.16 >/dev/null
git -C /workspace init -q
git -C /workspace add -A
ln -s /workspace "$HOME/.claude"
cd /workspace
python3 --version
status=0
python3 skills/agentic-run/scripts/test_agentic_run.py || status=1
python3 skills/agentic-run/scripts/test_mixed_run.py || status=1
python3 skills/agentic-run/scripts/test_codex_run.py || status=1
python3 skills/agentic-run/scripts/test_codex_safety.py || status=1
python3 skills/agentic-run/scripts/test_factory_recovery.py || status=1
python3 skills/agentic-run/scripts/test_rotate_token.py || status=1
python3 skills/agentic-run/scripts/test_pull_setup.py || status=1
python3 skills/agentic-run/scripts/test_skill_inventory.py || status=1
python3 skills/agentic-run/scripts/test_comments.py || status=1
exit $status
'
