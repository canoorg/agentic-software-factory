#!/usr/bin/env python3
"""Tests of the schedules of the token rotation and the setup pull: the launchd jobs of macOS and the systemd user timers of
Linux run the same command at the same times and at login. Run: python3 test_schedules.py

The files are read as text; nothing is loaded into launchd or systemd. `systemd-analyze verify` runs where it is installed."""
import os
import plistlib
import re
import shutil
import subprocess
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
LAUNCHD = os.path.join(os.path.dirname(HERE), "launchd")
SYSTEMD = os.path.join(os.path.dirname(HERE), "systemd")
JOBS = ("pull-setup", "rotate-gitlab-token")
DAYS = ("Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat")
SECRET_WORDS = re.compile(r"glpat-|ghp_|github_pat_|PRIVATE-TOKEN|password|Bearer|^Environment|^PassEnvironment", re.I | re.M)


def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def unit(text):
    """{section: {key: [values]}} of a unit file."""
    sections, current = {}, None
    for line in text.splitlines():
        if not line.strip() or line.startswith(("#", ";")):
            continue
        header = re.fullmatch(r"\[(\w+)\]", line)
        if header:
            current = sections.setdefault(header.group(1), {})
            continue
        key, _, value = line.partition("=")
        current.setdefault(key.strip(), []).append(value.strip())
    return sections


def files(job):
    name = "agentic-software-factory." + job
    with open(os.path.join(LAUNCHD, name + ".plist"), "rb") as f:
        plist = plistlib.load(f)
    return plist, read(os.path.join(SYSTEMD, name + ".service")), read(os.path.join(SYSTEMD, name + ".timer"))


def times_of(plist):
    """The systemd timer keys that mean the times of a launchd job."""
    times = {}
    if plist.get("RunAtLoad") is True:
        times["OnActiveSec"] = ["0"]
    if "StartInterval" in plist:
        times["OnUnitActiveSec"] = ["%ds" % plist["StartInterval"]]
    calendar = plist.get("StartCalendarInterval")
    if calendar:
        times["OnCalendar"] = ["%s *-*-* %02d:%02d:00" % (DAYS[calendar["Weekday"]], calendar["Hour"], calendar["Minute"])]
    return times


def schedule_problems(plist, service_text, timer_text):
    """Where the systemd user timer of a job does not do what its launchd job does."""
    service, timer = unit(service_text), unit(timer_text)
    problems = []
    if service.get("Service", {}).get("Type") != ["oneshot"]:
        problems.append("the service is not a oneshot")
    command = service.get("Service", {}).get("ExecStart", [""])
    shell = re.fullmatch(r"/bin/sh -c '(.*)'", command[0]) if len(command) == 1 else None
    if plist["ProgramArguments"][:2] != ["/bin/sh", "-c"] or not shell \
            or shell.group(1).replace("$$", "$") != plist["ProgramArguments"][2]:
        problems.append("the service runs another command than the launchd job")
    if {k: v for k, v in timer.get("Timer", {}).items() if k.startswith("On")} != times_of(plist):
        problems.append("the timer runs at other times than the launchd job")
    if timer.get("Install", {}).get("WantedBy") != ["timers.target"]:
        problems.append("the timer does not start at login")
    if SECRET_WORDS.search(service_text + timer_text):
        problems.append("a unit holds a secret or an environment")
    return problems


class Schedules(unittest.TestCase):
    def test_each_timer_runs_the_command_of_its_launchd_job_at_the_same_times_and_at_login(self):
        for job in JOBS:
            with self.subTest(job=job):
                self.assertEqual(schedule_problems(*files(job)), [])

    def test_the_pull_runs_every_quarter_hour_and_the_rotation_on_sundays_at_3_17(self):
        self.assertEqual(unit(files("pull-setup")[2])["Timer"]["OnUnitActiveSec"], ["900s"])
        self.assertEqual(unit(files("rotate-gitlab-token")[2])["Timer"]["OnCalendar"], ["Sun *-*-* 03:17:00"])

    def test_another_time_another_command_no_start_at_login_and_an_environment_are_found(self):
        plist, service, timer = files("rotate-gitlab-token")
        self.assertEqual(schedule_problems(plist, service, timer.replace("03:17", "04:17")),
                         ["the timer runs at other times than the launchd job"])
        self.assertEqual(schedule_problems(plist, service, timer.replace("OnActiveSec=0\n", "")),
                         ["the timer runs at other times than the launchd job"])
        self.assertEqual(schedule_problems(plist, service.replace("rotate_token.py", "pull_setup.py"), timer),
                         ["the service runs another command than the launchd job"])
        self.assertEqual(schedule_problems(plist, service, timer.replace("WantedBy=timers.target", "WantedBy=default.target")),
                         ["the timer does not start at login"])
        self.assertEqual(schedule_problems(plist, service.replace("[Service]\n", "[Service]\nEnvironment=GITLAB_TOKEN=x\n"), timer),
                         ["a unit holds a secret or an environment"])

    def test_every_unit_file_belongs_to_a_job(self):
        self.assertEqual(sorted(os.listdir(SYSTEMD)),
                         sorted("agentic-software-factory.%s.%s" % (job, kind) for job in JOBS for kind in ("service", "timer")))


@unittest.skipUnless(shutil.which("systemd-analyze"), "systemd-analyze is not installed on this machine")
class SystemdVerify(unittest.TestCase):
    def test_systemd_accepts_the_units(self):
        folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, folder)
        for name in os.listdir(SYSTEMD):
            shutil.copy(os.path.join(SYSTEMD, name), folder)
        r = subprocess.run(["systemd-analyze", "--user", "verify"] + sorted(os.path.join(folder, n) for n in os.listdir(folder)),
                           capture_output=True, text=True, timeout=60)
        self.assertEqual((r.returncode, r.stderr.strip()), (0, ""), r.stdout)


if __name__ == "__main__":
    unittest.main()
