#!/usr/bin/env python3
"""Tests for rotate_token.py. Run: python3 test_rotate_token.py

GitLab is a fake `curl`, the Keychain a fake `security`, the notification a fake `osascript`, all on PATH.
HOME is a temp directory, so the failure file and the log stay there.
"""
import datetime
import importlib.util
import json
import os
import plistlib
import stat
import subprocess
import sys
import tempfile
import shutil
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(HERE, "rotate_token.py")
PLIST = os.path.join(os.path.dirname(HERE), "launchd", "agentic-software-factory.rotate-gitlab-token.plist")
SERVICE, TIMER = (os.path.join(os.path.dirname(HERE), "systemd", "agentic-software-factory.rotate-gitlab-token." + kind)
                  for kind in ("service", "timer"))
DAYS = ("Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat")
OLD = "glpat-old-token-1a2b3c"
NEW = "glpat-new-token-9z8y7x"

RECORD = r"""
import json, os, sys
with open(os.environ["FAKE_CALLS"], "a") as f:
    f.write(json.dumps(sys.argv) + "\n")
with open(os.environ["FAKE_CALLS"] + ".env", "a") as f:
    f.write(json.dumps(dict(os.environ)) + "\n")
"""
FAKE_SECURITY = RECORD + r"""
store = os.environ["FAKE_KEYCHAIN"]
if sys.argv[1:] == ["find-generic-password", "-s", "GITLAB_TOKEN", "-w"]:
    if os.environ.get("FAKE_KEYCHAIN_FAILS"):
        print(open(store).read())
        sys.exit(51)
    if not os.path.exists(store):
        print("security: The specified item could not be found in the keychain.", file=sys.stderr)
        sys.exit(44)
    print(open(store).read())
    sys.exit(0)
if sys.argv[1:] == ["-i"]:
    words = sys.stdin.read().split()
    if os.environ.get("FAKE_KEYCHAIN_REFUSES") or words[:2] != ["add-generic-password", "-U"]:
        print("security: SecKeychainItemCreateFromContent: write refused", file=sys.stderr)
        sys.exit(0)
    service = words[words.index("-s") + 1]
    if service == "GITLAB_TOKEN" and words[words.index("-a") + 1]:
        open(store, "w").write(words[words.index("-w") + 1].strip('"'))
    sys.exit(0)
sys.exit(2)
"""
FAKE_CURL = RECORD + r"""
header = sys.stdin.read().strip()
if "@-" not in sys.argv or header != "PRIVATE-TOKEN: " + open(os.environ["FAKE_KEYCHAIN"]).read():
    print("curl: (22) The requested URL returned error: 401", file=sys.stderr)
    sys.exit(22)
answer = os.environ["FAKE_GITLAB"]
if answer == "timeout":
    print("curl: (28) Operation timed out after 30001 milliseconds with 0 bytes received", file=sys.stderr)
    sys.exit(28)
if answer in ("401", "500", "503"):
    print("curl: (22) The requested URL returned error: " + answer, file=sys.stderr)
    sys.exit(22)
expires = sys.argv[sys.argv.index("--data") + 1].split("=", 1)[1]
print(json.dumps({"id": 7, "name": "claude", "token": os.environ["FAKE_NEW_TOKEN"], "expires_at": expires,
                  "scopes": ["write_repository", "read_api", "self_rotate"]}))
"""
FAKE_OSASCRIPT = RECORD


class Rotation(unittest.TestCase):
    store_program, store_read, notifier = "security", ["find-generic-password", "-s", "GITLAB_TOKEN", "-w"], "osascript"
    store_name = "Keychain"

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = os.path.realpath(tmp.name)
        self.home = os.path.join(self.root, "home")
        self.fake = os.path.join(self.root, "fake")
        bin_dir = os.path.join(self.fake, "bin")
        os.makedirs(bin_dir)
        os.makedirs(self.home)
        for name, body in (("security", FAKE_SECURITY), ("curl", FAKE_CURL), ("osascript", FAKE_OSASCRIPT)):
            path = os.path.join(bin_dir, name)
            with open(path, "w") as f:
                f.write("#!" + sys.executable + "\n" + body)
            os.chmod(path, os.stat(path).st_mode | stat.S_IEXEC)
        self.keychain = os.path.join(self.fake, "keychain")
        with open(self.keychain, "w") as f:
            f.write(OLD)
        self.calls = os.path.join(self.fake, "calls.log")
        self.env = {"PATH": bin_dir + os.pathsep + "/usr/bin:/bin", "HOME": self.home, "USER": "owner",
                    "FAKE_CALLS": self.calls, "FAKE_KEYCHAIN": self.keychain, "FAKE_GITLAB": "ok",
                    "FAKE_NEW_TOKEN": NEW}
        self.failure = os.path.join(self.home, ".claude", "state", "gitlab-token-rotation-failed.txt")

    def rotate(self, **env):
        before = datetime.date.today()
        r = subprocess.run([sys.executable, SCRIPT], env=dict(self.env, **env), capture_output=True, text=True,
                           timeout=60)
        self.days = {(d + datetime.timedelta(days=30)).isoformat() for d in (before, datetime.date.today())}
        return r

    def calls_of(self, program):
        if not os.path.exists(self.calls):
            return []
        with open(self.calls) as f:
            return [c[1:] for c in map(json.loads, f) if os.path.basename(c[0]) == program]

    def keychain_value(self):
        with open(self.keychain) as f:
            return f.read()

    def assert_reported(self, r, *words):
        self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)
        notes = [" ".join(c) for c in self.calls_of(self.notifier)]
        self.assertEqual(len(notes), 1, notes)
        self.assertIn("agentic-software-factory", notes[0])
        with open(self.failure) as f:
            text = f.read()
        for word in words:
            self.assertIn(word, notes[0])
            self.assertIn(word, text)
            self.assertIn(word, r.stderr)

    def test_rotates_its_own_token_thirty_days_ahead_and_stores_the_new_one(self):
        r = self.rotate()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        [curl] = self.calls_of("curl")
        self.assertEqual(curl[-1], "https://gitlab.com/api/v4/personal_access_tokens/self/rotate")
        self.assertIn("POST", curl)
        self.assertIn(curl[curl.index("--data") + 1], {"expires_at=" + d for d in self.days})
        self.assertEqual(self.keychain_value(), NEW)
        self.assertIn("ends ", r.stdout)
        self.assertEqual(self.calls_of(self.notifier), [])
        self.assertFalse(os.path.exists(self.failure))

    def test_a_success_clears_an_earlier_failure(self):
        os.makedirs(os.path.dirname(self.failure))
        with open(self.failure, "w") as f:
            f.write("old failure\n")
        self.assertEqual(self.rotate().returncode, 0)
        self.assertFalse(os.path.exists(self.failure))

    def test_neither_token_is_in_an_argument_an_environment_a_file_it_writes_or_a_printed_line(self):
        for gitlab, refuses in (("ok", ""), ("ok", "1"), ("401", ""), ("timeout", "")):
            with open(self.keychain, "w") as f:
                f.write(OLD)
            r = self.rotate(FAKE_GITLAB=gitlab, FAKE_KEYCHAIN_REFUSES=refuses)
            with open(self.calls) as f:
                arguments = f.read()
            with open(self.calls + ".env") as f:
                arguments += json.dumps([{k: v for k, v in json.loads(line).items() if not k.startswith("FAKE_")} for line in f])
            for token in (OLD, NEW):
                self.assertNotIn(token, arguments + r.stdout + r.stderr, (gitlab, refuses))
                for folder, _, names in os.walk(self.home):
                    for name in names:
                        with open(os.path.join(folder, name), "rb") as f:
                            self.assertNotIn(token.encode(), f.read(), (gitlab, refuses, name))

    def test_401_5xx_and_timeout_leave_the_keychain_unchanged_and_report(self):
        for answer in ("401", "500", "503", "timeout"):
            for path in (self.calls, self.failure):
                if os.path.exists(path):
                    os.remove(path)
            r = self.rotate(FAKE_GITLAB=answer)
            self.assertEqual(self.keychain_value(), OLD, answer)
            self.assert_reported(r, "GitLab token rotation failed", "unchanged", "of the %s" % self.store_name)
            [curl] = self.calls_of("curl")
            self.assertIn("--max-time", curl)
            self.assertEqual(self.calls_of(self.store_program), [self.store_read])

    def test_a_refused_keychain_write_after_the_rotation_reports_a_lost_token(self):
        r = self.rotate(FAKE_KEYCHAIN_REFUSES="1")
        self.assertEqual(self.keychain_value(), OLD)
        self.assert_reported(r, "token is lost", "owner must make a new one", "the %s refused" % self.store_name)

    def test_a_missing_keychain_entry_is_reported_without_a_gitlab_call(self):
        os.remove(self.keychain)
        r = self.rotate()
        self.assert_reported(r, "GitLab token rotation failed")
        self.assertEqual(self.calls_of("curl"), [])

    def test_a_failing_or_absent_helper_fails_closed_without_a_plaintext_fallback(self):
        write_plain = {os.path.join(self.home, ".netrc"): "machine gitlab.com login oauth2 password %s\n" % OLD,
                       os.path.join(self.home, ".config", "gitlab-token"): OLD + "\n"}
        for path, text in write_plain.items():
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w") as f:
                f.write(text)
        for helper in ("fails", "absent"):
            with self.subTest(helper=helper):
                for path in (self.calls, self.failure):
                    if os.path.exists(path):
                        os.remove(path)
                if helper == "absent":
                    os.remove(os.path.join(self.fake, "bin", self.store_program))
                r = self.rotate(FAKE_KEYCHAIN_FAILS="1", GITLAB_TOKEN=OLD, PATH=os.path.join(self.fake, "bin"))
                self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
                self.assert_reported(r, "GitLab token rotation failed", "cannot be read")
                self.assertEqual((self.calls_of("curl"), self.keychain_value()), ([], OLD))

    def test_an_answer_without_a_token_reports_a_lost_token(self):
        r = self.rotate(FAKE_NEW_TOKEN="")
        self.assertEqual(self.keychain_value(), OLD)
        self.assert_reported(r, "token is lost")


FAKE_SECRET_TOOL = RECORD + r"""
store = os.environ["FAKE_KEYCHAIN"]
if sys.argv[1:] == ["lookup", "service", "GITLAB_TOKEN"]:
    if os.environ.get("FAKE_KEYCHAIN_FAILS"):
        sys.stdout.write(open(store).read())
        sys.exit(1)
    if not os.path.exists(store):
        sys.exit(1)
    sys.stdout.write(open(store).read())
    sys.exit(0)
if sys.argv[1] == "store" and sys.argv[-2:] == ["service", "GITLAB_TOKEN"]:
    if os.environ.get("FAKE_KEYCHAIN_REFUSES"):
        print("secret-tool: Cannot create an item in a locked collection", file=sys.stderr)
        sys.exit(1)
    open(store, "w").write(sys.stdin.read())
    sys.exit(0)
sys.exit(2)
"""


class RotationOnLinux(Rotation):
    """The same behaviour where the Secret Service holds the token and `security` and `osascript` do not exist."""

    store_program, store_read, notifier = "secret-tool", ["lookup", "service", "GITLAB_TOKEN"], "notify-send"
    store_name = "Secret Service"

    def setUp(self):
        super().setUp()
        bin_dir = os.path.join(self.fake, "bin")
        for name, body in (("secret-tool", FAKE_SECRET_TOOL), ("notify-send", RECORD)):
            path = os.path.join(bin_dir, name)
            with open(path, "w") as f:
                f.write("#!" + sys.executable + "\n" + body)
            os.chmod(path, 0o755)
        for name in ("security", "osascript"):
            os.remove(os.path.join(bin_dir, name))
        self.env["PATH"] = bin_dir


def schedule():
    with open(PLIST, "rb") as f:
        return plistlib.load(f)


def unit(path):
    """{section: {key: [values]}} of a systemd unit file."""
    sections, current = {}, None
    for line in read_text(path).splitlines():
        if line.startswith("["):
            current = sections.setdefault(line.strip("[]"), {})
        elif "=" in line:
            key, _, value = line.partition("=")
            current.setdefault(key, []).append(value)
    return sections


def read_text(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


class Schedule(unittest.TestCase):
    def test_the_schedule_runs_this_script_weekly_and_logs_beside_the_failure_file(self):
        job = schedule()
        self.assertEqual(job["Label"], "agentic-software-factory.rotate-gitlab-token")
        self.assertIn("$HOME/.claude/skills/agentic-run/scripts/rotate_token.py", job["ProgramArguments"][-1])
        self.assertEqual(set(job["StartCalendarInterval"]), {"Weekday", "Hour", "Minute"})
        self.assertIs(job["RunAtLoad"], True)

    def test_one_missed_run_leaves_a_further_run_before_the_token_ends(self):
        interval = 7 if "Weekday" in schedule()["StartCalendarInterval"] else 1
        spec = importlib.util.spec_from_file_location("rotate_token", SCRIPT)
        rotate = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(rotate)
        self.assertLess(2 * interval, rotate.LIFETIME_DAYS)

    def test_the_systemd_timer_of_linux_runs_the_command_of_the_launchd_job_at_its_times(self):
        job, service, timer = schedule(), unit(SERVICE), unit(TIMER)
        self.assertEqual(job["ProgramArguments"][:2], ["/bin/sh", "-c"])
        self.assertEqual(service["Service"], {"Type": ["oneshot"],
                                              "ExecStart": ["/bin/sh -c '%s'" % job["ProgramArguments"][2].replace("$", "$$")]})
        at = job["StartCalendarInterval"]
        self.assertEqual(timer["Timer"], dict({"OnActiveSec": ["0"]} if job["RunAtLoad"] else {},
                                               OnCalendar=["%s *-*-* %02d:%02d:00" % (DAYS[at["Weekday"]], at["Hour"], at["Minute"])]))
        self.assertEqual(timer["Install"], {"WantedBy": ["timers.target"]})

    @unittest.skipUnless(shutil.which("systemd-analyze"), "systemd-analyze is not installed on this machine")
    def test_systemd_accepts_the_units(self):
        r = subprocess.run(["systemd-analyze", "--user", "verify", SERVICE, TIMER], capture_output=True, text=True, timeout=60)
        self.assertEqual((r.returncode, r.stderr.strip()), (0, ""), r.stdout)


if __name__ == "__main__":
    unittest.main()
