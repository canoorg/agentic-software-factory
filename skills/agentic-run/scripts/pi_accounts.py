"""Local operator login and offline OAuth configuration checks for Pi subscriptions."""
from contextlib import ExitStack
import fcntl
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import termios
import time
import uuid

import pi_harness

VOLUMES = {"chatgpt": (pi_harness.PROVIDER, pi_harness.SIGNIN),
           "gemini": ("google-ai-ultra", "agentic-pi-signin-google-ai-ultra")}
SESSION_MARKERS = ("AGENTIC_RUN_ROLE", "AGENTIC_RUN_SESSION", "AGENTIC_RUN_ID", "AGENTIC_RUN_PROJECT",
                   "AGENTIC_PI_SECONDS", "CODEX_SANDBOX", "CODEX_SESSION_ID", "CODEX_THREAD_ID")
DOCKER = ("/usr/local/bin/docker" if sys.platform == "darwin" else "/usr/bin/docker",
          "--config", "/var/empty", "--host", "unix:///var/run/docker.sock")
UNVERIFIED = "Pi account status unverified."
LOGIN_UNVERIFIED = "Pi login completion is unverified. Use status to check the local OAuth configuration."
EXPIRED = "Pi reports expired or stale credentials."
INVALID = "Pi reports invalid credentials."
LOGIN_SECONDS = 600
CLEANUP_RESERVE_SECONDS = 10
VOLUME_UNVERIFIED = "Pi sign-in volume unverified. Check the local daemon and volume configuration."
VERIFIED_TAG = "agentic-pi-harness:c49cd1ae8f0b"
VERIFIED_IMAGE_ID = "sha256:85410520e1bf58e74f1ac411284a9536a6208b79b113d5ef236dc71da059219b"
IMAGE_UNVERIFIED = "Pi image unverified for this checkout. Check the approved build."
FOREGROUND_REQUIRED = "Pi login requires all three streams on the operator's foreground terminal."
COMMAND_INTERRUPTS = (signal.SIGTERM, signal.SIGHUP)
LOGIN_INTERRUPTS = (*COMMAND_INTERRUPTS, signal.SIGINT, signal.SIGTSTP, signal.SIGQUIT)


def docker(argv, timeout):
    return subprocess.run([*DOCKER, *argv], env={}, stdin=subprocess.DEVNULL, capture_output=True, timeout=timeout)


def remaining(deadline, limit):
    seconds = min(limit, deadline - time.monotonic())
    if seconds <= 0:
        raise TimeoutError
    return seconds


class CleanupError(OSError):
    pass


def owns_foreground(fd):
    return os.tcgetpgrp(fd) == os.getpgrp()


def foreground_terminal():
    try:
        return all(stream is not None and stream.isatty() and owns_foreground(stream.fileno())
                   for stream in (sys.stdin, sys.stdout, sys.stderr))
    except (OSError, ValueError):
        return False


def discard_login_input(fd):
    if owns_foreground(fd):
        termios.tcflush(fd, termios.TCIFLUSH)


def return_terminal(fd, settings):
    mask = signal.pthread_sigmask(signal.SIG_BLOCK, LOGIN_INTERRUPTS)
    try:
        if owns_foreground(fd):
            termios.tcsetattr(fd, termios.TCSAFLUSH, settings)
    finally:
        signal.pthread_sigmask(signal.SIG_SETMASK, mask)


def protect_login_terminal(cleanup):
    previous = signal.signal(signal.SIGTTOU, interrupt)
    cleanup.callback(signal.signal, signal.SIGTTOU, previous)
    mask = signal.pthread_sigmask(signal.SIG_BLOCK, ())
    cleanup.callback(signal.pthread_sigmask, signal.SIG_SETMASK, mask)
    signal.pthread_sigmask(signal.SIG_UNBLOCK, (*LOGIN_INTERRUPTS, signal.SIGTTOU))
    fd = sys.stdin.fileno()
    original = termios.tcgetattr(fd)
    private = original.copy()
    private[3] &= ~(termios.ECHO | termios.ECHONL)
    if not owns_foreground(fd):
        raise OSError(FOREGROUND_REQUIRED)
    cleanup.callback(return_terminal, fd, original)
    termios.tcsetattr(fd, termios.TCSANOW, private)


def event_timestamp():
    seconds, nanos = divmod(time.time_ns(), 10**9)
    return f"{seconds}.{nanos:09d}"


class AccountDocker:
    def __init__(self, budget):
        self.deadline = time.monotonic() + budget
        self.work_deadline = self.deadline - CLEANUP_RESERVE_SECONDS

    def run(self, argv, timeout=pi_harness.DOCKER_SECONDS):
        return docker(argv, remaining(self.work_deadline, timeout))

    def attach(self, target):
        try:
            return subprocess.run([*DOCKER, "start", "-a", "-i", target], env={},
                                  timeout=remaining(self.work_deadline, LOGIN_SECONDS + pi_harness.DOCKER_SECONDS))
        finally:
            discard_login_input(sys.stdin.fileno())

    def login_exit_problem(self, target, since):
        event = self.run(["events", "--since", since, "--until", event_timestamp(),
                          "--filter", "type=container", "--filter", "event=die", "--filter", "container=" + target,
                          "--format", '{{.Type}} {{.Action}} {{.Actor.ID}} {{index .Actor.Attributes "exitCode"}}'])
        if event.returncode or event.stderr:
            return LOGIN_UNVERIFIED
        prefix = f"container die {target} ".encode()
        match = re.fullmatch(prefix + rb"(0|[1-9][0-9]{0,2})\n?", event.stdout)
        if not match or int(match[1]) > 255:
            return LOGIN_UNVERIFIED
        return None if match[1] == b"0" else "Pi login did not complete."

    def cleanup(self, argv):
        try:
            return docker(argv, remaining(self.deadline, pi_harness.DOCKER_SECONDS))
        except (OSError, subprocess.TimeoutExpired, KeyboardInterrupt) as error:
            raise CleanupError from error

    def remove(self, target, *options):
        removed = self.cleanup(["rm", *options, target])
        absent = f"Error response from daemon: No such container: {target}".encode()
        if removed.returncode in (0, 1) and removed.stderr.strip() == absent:
            return
        if removed.returncode or removed.stderr:
            raise CleanupError


def limits(label):
    return ["--rm", "--label", label, "--pull", "never", "--log-driver", "none",
            *pi_harness.LOCKED, *pi_harness.PROVIDER_LIMITS]


def pi_command(seconds):
    return ["--entrypoint", "/usr/bin/timeout", VERIFIED_TAG,
            "--foreground", "--kill-after=10", str(seconds), "/usr/local/bin/pi"]


def unique_fields(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate status field")
        result[key] = value
    return result


def credential_problem(status, fields):
    if status in ("expired", "stale", "invalid") and not fields:
        return INVALID if status == "invalid" else EXPIRED
    if status not in ("ready", "not_ready") or len(fields) != 1:
        return UNVERIFIED
    if (fields.get("reason") == "credentials_expired" or fields.get("expired") is True
            or fields.get("stale") is True):
        return EXPIRED
    if fields.get("reason") == "credentials_invalid":
        return INVALID
    return UNVERIFIED


def configuration(provider, done):
    if done.stderr or done.returncode not in (0, 1):
        return UNVERIFIED
    try:
        report = json.loads(done.stdout, object_pairs_hook=unique_fields)
    except (ValueError, RecursionError):
        return UNVERIFIED
    if not isinstance(report, dict) or report.pop("provider", None) != provider:
        return UNVERIFIED
    status = report.pop("status", None)
    if (status == "ready") != (done.returncode == 0):
        return UNVERIFIED
    if status == "ready":
        if report == {"authType": "api_key"}:
            return "Pi reports an API key. Subscription OAuth is required."
        if report.pop("authType", None) != "oauth":
            return UNVERIFIED
        if not report:
            return None
    elif status == "not_ready" and report == {"reason": "credentials_not_configured"}:
        return "Pi subscription credentials are missing."
    elif "authType" in report and report.pop("authType") != "oauth":
        return UNVERIFIED
    return credential_problem(status, report)


def volume_state(client, volume):
    inspected = client.run(["volume", "inspect", volume])
    if inspected.returncode == 0 and not inspected.stderr:
        try:
            records = json.loads(inspected.stdout, object_pairs_hook=unique_fields)
        except (ValueError, RecursionError):
            return "unverified"
        if isinstance(records, list) and len(records) == 1 and isinstance(records[0], dict):
            record = records[0]
            if (record.get("Name") == volume and record.get("Driver") == "local"
                    and record.get("Scope") == "local" and "Options" in record
                    and record["Options"] in (None, {})):
                return "available"
    absent = (f"Error: No such volume: {volume}".encode(),
              f"Error response from daemon: get {volume}: no such volume".encode())
    if inspected.returncode == 1 and inspected.stderr.strip() in absent:
        return "missing"
    return "unverified"


def login(client, target, label):
    uid, gid = pi_harness.IMAGE_USER.split(":")
    name = "agentic-pi-init-" + uuid.uuid4().hex
    try:
        initialized = client.run(["run", "--name", name, *limits(label), "--network", "none",
                                  "--volumes-from", target, "--user", "0:0", "--cap-add", "CHOWN",
                                  "--cap-add", "FOWNER", "--entrypoint", "/usr/bin/timeout", VERIFIED_IMAGE_ID,
                                  "--kill-after=10", str(pi_harness.DOCKER_SECONDS), "/usr/bin/install",
                                  "-d", "-m", "0700", "-o", uid, "-g", gid, "/signin"],
                                 timeout=2 * pi_harness.DOCKER_SECONDS)
    except (subprocess.TimeoutExpired, KeyboardInterrupt):
        client.remove(name, "--force")
        raise
    if initialized.returncode:
        recover_containers(client, label, name)
        return VOLUME_UNVERIFIED
    if initialized.stderr:
        return VOLUME_UNVERIFIED
    if not foreground_terminal():
        return FOREGROUND_REQUIRED
    since = event_timestamp()
    done = client.attach(target)
    if done.returncode:
        return LOGIN_UNVERIFIED
    return client.login_exit_problem(target, since)


def prepare_container(action, provider, volume, name, label):
    mount = f"type=volume,volume-driver=local,src={volume},dst=/signin"
    argv = ["create", "--name", name, *limits(label), "--user", pi_harness.IMAGE_USER,
            *pi_harness.tmpfs(pi_harness.IMAGE_USER), "-e", "PI_CODING_AGENT_DIR=/signin"]
    if action == "login":
        if provider == pi_harness.PROVIDER:
            argv.extend(["-e", "PI_OAUTH_CALLBACK_HOST=127.0.0.1"])
        return [*argv, "-it", "--mount", mount + ",volume-nocopy", *pi_command(LOGIN_SECONDS),
                "auth", "login", provider]
    return [*argv, "--network", "none", "--mount", mount + ",readonly,volume-nocopy,volume-opt=size=existing-only",
            *pi_command(pi_harness.DOCKER_SECONDS), "auth", "check", "--provider", provider, "--no-refresh", "--json"]


def run_with_volume(client, action, provider, volume, label):
    if pi_harness.image() != VERIFIED_TAG:
        return IMAGE_UNVERIFIED
    name = "agentic-pi-account-" + uuid.uuid4().hex
    argv = prepare_container(action, provider, volume, name, label)
    try:
        created = client.run(argv)
        container_id = created.stdout.strip()
        if created.returncode or not re.fullmatch(rb"[0-9a-f]{64}", container_id):
            raise OSError("Unverified container creation")
    except (OSError, subprocess.TimeoutExpired, KeyboardInterrupt):
        recover_containers(client, label, name)
        raise
    target = container_id.decode("ascii")
    try:
        if created.stderr or volume_state(client, volume) != "available":
            return VOLUME_UNVERIFIED
        inspected = client.run(["container", "inspect", "--format", "{{.Image}}", target])
        image_id = inspected.stdout.removesuffix(b"\n")
        if inspected.returncode or inspected.stderr or image_id != VERIFIED_IMAGE_ID.encode("ascii"):
            return IMAGE_UNVERIFIED
        if action == "login":
            return login(client, target, label)
        done = client.run(["start", "-a", target], timeout=2 * pi_harness.DOCKER_SECONDS)
        return configuration(provider, done)
    finally:
        client.remove(target, "--force")


def recover_containers(client, label, name=None):
    filters = ["--filter", "label=" + label]
    if name:
        filters.extend(["--filter", f"name=^/{name}$"])
    argv = ["ps", "-a", "--no-trunc", *filters, "--format", "{{.ID}} {{.State}}"]
    listing = client.cleanup(argv) if name else client.run(argv)
    if listing.returncode or listing.stderr:
        raise CleanupError
    for line in listing.stdout.splitlines():
        match = re.fullmatch(rb"([0-9a-f]{64}) (created|exited|running|paused|restarting|removing|dead)", line)
        if not match:
            raise CleanupError
        if match[2] not in (b"created", b"exited", b"dead"):
            if name:
                raise CleanupError
            return "A Pi account container is still active. Check the local daemon."
        client.remove(match[1].decode("ascii"))
    return None


def account_command(action, provider, volume, cleanup):
    runtime = LOGIN_SECONDS if action == "login" else pi_harness.DOCKER_SECONDS
    client = AccountDocker(runtime + pi_harness.DOCKER_SECONDS)
    directory = Path.home() / ".local" / "state" / "agentic-pi-accounts"
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    cleanup.callback(os.close, fd)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return "A Pi account command is active."
    if action == "login":
        protect_login_terminal(cleanup)
    identity = os.fstat(fd)
    label = f"agentic.pi.accounts={os.getuid()}-{identity.st_dev}-{identity.st_ino}"
    problem = recover_containers(client, label)
    if problem:
        return problem
    state = volume_state(client, volume)
    if state == "unverified":
        return VOLUME_UNVERIFIED
    if action == "status" and state == "missing":
        return "Pi sign-in volume is missing."
    return run_with_volume(client, action, provider, volume, label)


def interrupt(signum, frame):
    raise KeyboardInterrupt


def account_result(args, cleanup):
    if any(marker in os.environ for marker in SESSION_MARKERS):
        return "Pi accounts require a local operator shell outside a ticket session."
    if len(args) != 2 or args[0] not in ("login", "status") or args[1] not in VOLUMES:
        return "Usage: pi_accounts.py {login,status} {chatgpt,gemini}"
    provider, volume = VOLUMES[args[1]]
    action = args[0]
    if action == "login" and not foreground_terminal():
        return FOREGROUND_REQUIRED
    try:
        for signum in LOGIN_INTERRUPTS if action == "login" else COMMAND_INTERRUPTS:
            previous = signal.signal(signum, interrupt)
            cleanup.callback(signal.signal, signum, previous)
        problem = account_command(action, provider, volume, cleanup)
        if problem:
            return problem
        if action == "login":
            print("Pi login completed. Use status to check the local OAuth configuration.", flush=True)
        else:
            print("OAuth configured locally. Validity, expiry, entitlement and billing remain unverified.", flush=True)
    except CleanupError:
        return "Pi account container cleanup unverified. Check the local daemon."
    except (OSError, termios.error, subprocess.TimeoutExpired, KeyboardInterrupt):
        return LOGIN_UNVERIFIED if action == "login" else UNVERIFIED


def main(args):
    try:
        with ExitStack() as cleanup:
            problem = account_result(args, cleanup)
            if problem:
                print(problem, file=sys.stderr, flush=True)
                return 1
            return 0
    except KeyboardInterrupt:
        return 1
    except (OSError, termios.error):
        print("Could not verify the operator terminal handoff.", file=sys.stderr, flush=True)
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
