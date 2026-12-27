#!/usr/bin/env python3
"""rotate_token.py: rotate the GitLab token of the sessions through GitLab's self-rotate call and store the new one.

Run by the launchd job `agentic-software-factory.rotate-gitlab-token` (../launchd/). The new token ends LIFETIME_DAYS from today;
GitLab revokes the old one at once. A failure is reported to the owner by a desktop notification and the file
~/.claude/state/gitlab-token-rotation-failed.txt, which the next successful run removes. For --rotate, exit 0 rotated,
1 not rotated (the entry in the Keychain or the Secret Service is unchanged), 2 rotated but not stored (the token is lost).
Help exits 0. Missing or invalid arguments exit 64 before credential access.
"""
import datetime
import json
import os
import re
import shutil
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from gitlab_token import KEYCHAIN_SERVICE, on_macos, read_token, write_token  # noqa: E402

LIFETIME_DAYS = 30
STORE_NAME = "Keychain" if on_macos() else "Secret Service"
ROTATE_URL = "https://gitlab.com/api/v4/personal_access_tokens/self/rotate"
TOKEN_SHAPE = re.compile(r"^[A-Za-z0-9_.-]{20,}$")
FAILURE_FILE = os.path.join(os.path.expanduser("~"), ".claude", "state", "gitlab-token-rotation-failed.txt")
NOT_ROTATED = "GitLab token rotation failed, the entry %s of the %s is unchanged: " % (KEYCHAIN_SERVICE, STORE_NAME)
LOST = ("GitLab token rotation failed after GitLab rotated: the token is lost, the owner must make a new one "
        "into the entry %s of the %s: " % (KEYCHAIN_SERVICE, STORE_NAME))


def report(message, code):
    stamp = datetime.datetime.now().isoformat(timespec="seconds")
    print("%s %s" % (stamp, message), file=sys.stderr)
    os.makedirs(os.path.dirname(FAILURE_FILE), exist_ok=True)
    with open(FAILURE_FILE, "a", encoding="utf-8") as f:
        f.write("%s %s\n" % (stamp, message))
    notify(message)
    sys.exit(code)


def notify(message):
    if shutil.which("osascript"):
        subprocess.run(["osascript", "-e", "on run argv", "-e", "display notification (item 1 of argv) with title "
                        "\"agentic-software-factory\" sound name \"Basso\"", "-e", "end run", message], timeout=30)
    elif shutil.which("notify-send"):
        subprocess.run(["notify-send", "--urgency=critical", "agentic-software-factory", message], timeout=30)


def rotate(token, expires):
    r = subprocess.run(["curl", "-sS", "--fail", "--max-time", "30", "-X", "POST", "-H", "@-",
                        "--data", "expires_at=" + expires, ROTATE_URL],
                       input="PRIVATE-TOKEN: %s\n" % token, capture_output=True, text=True)
    if r.returncode != 0:
        report(NOT_ROTATED + (r.stderr.strip()[:300] or "curl exit %d" % r.returncode), 1)
    try:
        new = json.loads(r.stdout).get("token", "")
    except (ValueError, AttributeError):
        new = ""
    if not TOKEN_SHAPE.match(new):
        report(LOST + "GitLab answered without a usable token", 2)
    return new


def store(new):
    try:
        stored = write_token(new)
    except subprocess.TimeoutExpired:
        stored = False
    if not stored:
        report(LOST + "the %s refused the write" % STORE_NAME, 2)


def main():
    if sys.argv[1:] != ["--rotate"]:
        usage = "Usage: rotate_token.py --rotate | -h | --help"
        if sys.argv[1:] in (["-h"], ["--help"]):
            print(usage)
            return
        print(usage, file=sys.stderr)
        sys.exit(os.EX_USAGE)

    try:
        token = read_token()
    except subprocess.TimeoutExpired:
        token = ""
    if not token:
        report(NOT_ROTATED + "the entry cannot be read", 1)
    expires = (datetime.date.today() + datetime.timedelta(days=LIFETIME_DAYS)).isoformat()
    store(rotate(token, expires))
    if os.path.exists(FAILURE_FILE):
        os.remove(FAILURE_FILE)
    print("%s GitLab token rotated, the new one ends %s" % (datetime.datetime.now().isoformat(timespec="seconds"), expires))


if __name__ == "__main__":
    main()
