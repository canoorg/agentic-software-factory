"""Pi 1.10.0 samples from CloudMyself docs/spec-results/m8.md, Pi account probes,
and the MAN-162 coordinator brief, 2026-12-28. The probe returned ready for
expired fabricated OAuth and API keys. Adversarial variations below are synthetic.
The synthetic exit record projects the container die event (ID and exitCode)
in Docker's `docker system events` example, "Filter events by time", 2026-12-28.
https://docs.docker.com/reference/cli/docker/system/events/
ContainerInspect.Image uses the full ID in the 2026-12-28 Pi account probes.
The foreground group fixture follows POSIX.1-2024 tcgetpgrp() for a controlling terminal.
Reconciliation uses the name and label filters in Docker's container ls reference (2026-12-28).
"""
import io
import json
import os
from pathlib import Path
import runpy
import select
import signal
import subprocess
import sys
import termios
import time
import tty
import unittest
from unittest.mock import patch

SCRIPT = Path(__file__).with_name("pi_accounts.py")
CANARY = "fabricated-MAN162-private-7d2a"
CONTAINER_ID = "a" * 64
IMAGE_ID = "sha256:85410520e1bf58e74f1ac411284a9536a6208b79b113d5ef236dc71da059219b"
IMAGE_INSPECT = (0, (IMAGE_ID + "\n").encode(), b"")
CREATED = (0, CONTAINER_ID.encode(), b"")
INITIALIZED = (0, b"", b"")
REMOVED = (0, b"", b"")
EXITED = (0, f"container die {CONTAINER_ID} 0\n".encode(), b"")
MISSING_CHATGPT = (1, b"", b"Error: No such volume: agentic-pi-signin")
ROUTES = (("chatgpt", "openai", "agentic-pi-signin"),
          ("gemini", "google-ai-ultra", "agentic-pi-signin-google-ai-ultra"))


def inspection(volume="agentic-pi-signin", **fields):
    """Docker Engine API v1.47, VolumeInspect (2026-12-28), synthetic local volume."""
    record = {"CreatedAt": "2026-12-28T00:00:00Z", "Driver": "local", "Labels": None,
              "Mountpoint": f"/var/lib/docker/volumes/{volume}/_data", "Name": volume,
              "Options": None, "Scope": "local"}
    record.update(fields)
    return 0, json.dumps([record]).encode(), b""


class LocalVolumeStore:
    """Docker Desktop 4.102.0 Engine 29.10.1, Linux arm64 dockerd, inspected 2026-12-28.
    Moby revision 54cd494d0b39, daemon/volume/service/store.go and daemon/volume/local/{local,local_unix}.go.
    VolumeStore.create returns a matching getNamed result at 0x20e8fcc, before driver.Create at 0x20e926c.
    local.Root.Create calls validateOpts at 0x20de440 and returns its error before mkdirAs at 0x20de69c.
    validateOpts parses size at 0x20e0774. The fixture models the two mount options this command emits.
    """
    def __init__(self, names):
        self.names = set(names)

    def acquire(self, argv):
        mount = argv[argv.index("--mount") + 1].split(",")
        name = next(arg[4:] for arg in mount if arg.startswith("src="))
        if name not in self.names:
            if "volume-driver=local" in mount and "volume-opt=size=existing-only" in mount:
                return 1, b"", b"invalid size"
            self.names.add(name)
        return CREATED


class Terminal(io.StringIO):
    def __init__(self, fd):
        super().__init__()
        self.fd = fd

    def fileno(self):
        return self.fd

    def isatty(self):
        return os.isatty(self.fd)


class AccountCommand(unittest.TestCase):
    def setUp(self):
        self.terminal_master, slave = os.openpty()
        self.addCleanup(os.close, self.terminal_master)
        self.terminals = {"stdin": slave, "stdout": os.dup(slave), "stderr": os.dup(slave)}
        for fd in self.terminals.values():
            self.addCleanup(os.close, fd)
        self.foreground = {fd: os.getpgrp() for fd in self.terminals.values()}
        kernel_foreground = os.tcgetpgrp

        def terminal_group(fd):
            return self.foreground[fd] if fd in self.foreground else kernel_foreground(fd)

        job_control = patch.object(os, "tcgetpgrp", terminal_group)
        job_control.start()
        self.addCleanup(job_control.stop)
        self.operator_home = "/fabricated-MAN-162-home"
        lock_path = Path(self.operator_home, ".local/state/agentic-pi-accounts")
        real_open = os.open
        directories = set()

        def mkdir(path, mode, parents, exist_ok):
            self.assertEqual((path, mode, parents, exist_ok), (lock_path, 0o700, True, True))
            directories.add(path)

        def open_lock(path, flags):
            self.assertIn(path, directories)
            self.assertEqual(flags, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            return real_open(os.ttyname(self.terminals["stdin"]), os.O_RDONLY | os.O_NOCTTY)

        for boundary in (patch.object(Path, "mkdir", mkdir), patch.object(os, "open", open_lock)):
            boundary.start()
            self.addCleanup(boundary.stop)

    def invoke(self, args, responses=(), env=None, redirected=None, recovery=(0, b"", b""), events=EXITED,
               image=IMAGE_INSPECT, reconcile=(0, b"", b"")):
        self.assertTrue(SCRIPT.is_file(), "Local Pi account command is missing")
        streams = {name: io.StringIO() if name == redirected else Terminal(fd)
                   for name, fd in self.terminals.items()}
        self.calls = []
        self.recovery_calls = []
        self.event_calls = []
        self.image_calls = []
        replies = iter(responses)

        def run(argv, **kwargs):
            if "ps" in argv:
                reply = reconcile if self.recovery_calls else recovery
                self.recovery_calls.append(argv)
            elif "container" in argv and "inspect" in argv:
                self.image_calls.append(argv)
                reply = image
            elif "events" in argv:
                self.event_calls.append((argv, kwargs))
                reply = events
            else:
                self.calls.append((argv, kwargs))
                reply = next(replies, None)
            self.assertIsNotNone(reply, "Unexpected external command")
            if callable(reply):
                reply = reply(argv)
            if isinstance(reply, BaseException):
                raise reply
            return subprocess.CompletedProcess(argv, *reply)

        with patch.dict(os.environ, {"HOME": self.operator_home, **(env or {})}, clear=True), patch.multiple(sys, **streams), \
                patch.object(sys, "argv", [str(SCRIPT), *args]), patch.object(subprocess, "run", run):
            try:
                runpy.run_path(str(SCRIPT), run_name="__main__")
            except SystemExit as error:
                code = error.code
            else:
                code = 0
        self.assertEqual(list(replies), [], "Unused transport replies")
        message = streams["stdout"].getvalue() + streams["stderr"].getvalue()
        self.assertNotIn(CANARY, message)
        return code, message.lower()

    def test_bad_arguments_are_refused_before_transport(self):
        for args in ([], ["login"], ["status", "openai"], ["infer", "chatgpt"],
                     ["login", "gemini", "--api-key", CANARY], ["login", CANARY],
                     ["status", "chatgpt", "--credentials", CANARY]):
            with self.subTest(args=args[:1]):
                self.assertNotEqual(self.invoke(args)[0], 0)
                self.assertFalse(self.calls or self.recovery_calls)

    def test_any_ticket_marker_blocks_both_commands(self):
        for marker in ("AGENTIC_RUN_ROLE", "AGENTIC_RUN_SESSION", "AGENTIC_RUN_ID", "AGENTIC_RUN_PROJECT"):
            for action in ("login", "status"):
                for value in ("", "worker", "checker"):
                    with self.subTest(marker=marker, action=action, value=value):
                        code, message = self.invoke([action, "gemini"], env={marker: value})
                        self.assertNotEqual(code, 0)
                        self.assertIn("operator", message)
                        self.assertFalse(self.calls or self.recovery_calls)

    def test_pi_reviewer_cannot_reach_transport(self):
        for action in ("login", "status"):
            with self.subTest(action=action):
                code, message = self.invoke([action, "chatgpt"],
                                            env={"AGENTIC_PI_SECONDS": "3600"})
                self.assertNotEqual(code, 0)
                self.assertIn("operator", message)
                self.assertFalse(self.calls or self.recovery_calls)

    def test_codex_session_without_factory_markers_is_refused(self):
        for marker in ("CODEX_SANDBOX", "CODEX_SESSION_ID", "CODEX_THREAD_ID"):
            with self.subTest(marker=marker):
                code, message = self.invoke(["status", "chatgpt"], env={marker: "fabricated"})
                self.assertNotEqual(code, 0)
                self.assertIn("operator", message)
                self.assertFalse(self.calls or self.recovery_calls)

    def test_login_refuses_each_redirected_stream(self):
        for stream in ("stdin", "stdout", "stderr"):
            with self.subTest(stream=stream):
                code, message = self.invoke(["login", "chatgpt"], redirected=stream)
                self.assertNotEqual(code, 0)
                self.assertIn("terminal", message)
                self.assertFalse(self.calls or self.recovery_calls)

    def test_background_login_never_contacts_docker(self):
        for fd in self.terminals.values():
            self.foreground[fd] = os.getpgrp() + 1
        code, message = self.invoke(["login", "chatgpt"])
        self.assertNotEqual(code, 0)
        self.assertIn("foreground", message)
        self.assertFalse(self.calls or self.recovery_calls or self.image_calls or self.event_calls)

    def test_login_refuses_a_tty_outside_its_controlling_terminal(self):
        master, other_tty = os.openpty()
        self.addCleanup(os.close, master)
        self.addCleanup(os.close, other_tty)
        for stream in ("stdin", "stdout", "stderr"):
            with self.subTest(stream=stream), patch.dict(self.terminals, {stream: other_tty}):
                code, message = self.invoke(["login", "gemini"])
                self.assertNotEqual(code, 0)
                self.assertIn("terminal", message)
                self.assertFalse(self.calls or self.recovery_calls or self.image_calls or self.event_calls)

    def test_login_that_loses_foreground_during_setup_never_attaches(self):
        def initialize(argv):
            self.foreground[self.terminals["stdin"]] = os.getpgrp() + 1
            return INITIALIZED

        code, message = self.invoke(["login", "chatgpt"], [inspection(), CREATED, inspection(), initialize, REMOVED])
        self.assertNotEqual(code, 0)
        self.assertIn("foreground", message)
        self.assertFalse(any("start" in argv for argv, _ in self.calls))
        self.assertEqual(self.calls[-1][0][-3:], ["rm", "--force", CONTAINER_ID])

    def check_container(self, call, volume, readonly):
        import pi_harness
        argv, options = call
        self.assertTrue(os.path.isabs(argv[0]))
        self.assertIn("unix:///var/run/docker.sock", argv)
        self.assertIn("--config", argv[:argv.index("create")])
        self.assertEqual(options["env"], {})
        self.assertFalse(options.get("shell"))
        self.assertIn("--rm", argv)
        self.assertEqual(argv[argv.index("--pull") + 1], "never")
        self.assertEqual(argv[argv.index("--log-driver") + 1], "none")
        mount = f"type=volume,volume-driver=local,src={volume},dst=/signin"
        if readonly:
            mount += ",readonly"
        mount += ",volume-nocopy"
        if readonly:
            mount += ",volume-opt=size=existing-only"
        self.assertEqual([argv[i+1] for i, arg in enumerate(argv) if arg == "--mount"], [mount])
        for option in ("-v", "--volume", "--volumes-from", "--env-file", "--privileged"):
            self.assertNotIn(option, argv)
        self.assertIn("--read-only", argv)
        self.assertEqual(argv[argv.index("--user") + 1], "1000:1000")
        self.assertNotIn(CANARY, str(argv))
        image = argv.index(pi_harness.image())
        self.assertEqual(argv[argv.index("--entrypoint") + 1], "/usr/bin/timeout")
        lifetime = int(argv[argv.index("/usr/local/bin/pi") - 1])
        self.assertGreater(lifetime, 0)
        self.assertLess(lifetime + 10, self.calls[3 if readonly else 4][1]["timeout"])
        if not readonly:
            self.assertLessEqual(lifetime, 600)
        self.assertGreater(argv.index("/usr/local/bin/pi"), image)
        return argv[argv.index("/usr/local/bin/pi") + 1:]

    def test_login_gives_only_selected_signin_and_terminal_to_pi(self):
        for route, provider, volume in ROUTES:
            with self.subTest(route=route):
                before = MISSING_CHATGPT if route == "chatgpt" else inspection(volume)
                replies = [before, CREATED, inspection(volume), INITIALIZED, (0, None, None), REMOVED]
                env = {"OPENAI_API_KEY": CANARY, "DOCKER_HOST": CANARY, "PATH": CANARY}
                code, _ = self.invoke(["login", route], replies, env)
                self.assertEqual(code, 0)
                self.assertEqual(len(self.calls), 6)
                self.assertEqual(self.calls[0][0][-1], volume)
                argv = self.calls[1][0]
                start, options = self.calls[4]
                self.assertEqual(start[-4:], ["start", "-a", "-i", CONTAINER_ID])
                self.assertEqual(options["env"], {})
                self.assertEqual(self.check_container(self.calls[1], volume, False), ["auth", "login", provider])
                self.assertIn("-it", argv)
                env = [argv[i+1] for i, arg in enumerate(argv) if arg in ("-e", "--env")]
                ports = [argv[i+1] for i, arg in enumerate(argv) if arg in ("-p", "--publish")]
                self.assertEqual(ports, [])
                self.assertCountEqual(env, ["PI_CODING_AGENT_DIR=/signin"] +
                                      (["PI_OAUTH_CALLBACK_HOST=127.0.0.1"] if route == "chatgpt" else []))
                for stream in ("stdin", "stdout", "stderr"):
                    self.assertIsNone(options.get(stream))
                self.assertFalse(options.get("capture_output"))

    def test_login_failure_or_timeout_exposes_no_diagnostics(self):
        for reply in ((1, None, None), subprocess.TimeoutExpired(CANARY, 1, output=CANARY)):
            replies = [MISSING_CHATGPT, CREATED, inspection(), INITIALIZED, reply, REMOVED]
            code, _ = self.invoke(["login", "chatgpt"], replies)
            self.assertNotEqual(code, 0)
            interactive_id = self.calls[-2][0][-1]
            self.assertEqual(self.calls[-2][0][-4:], ["start", "-a", "-i", CONTAINER_ID])
            self.assertEqual(self.calls[-1][0][-3:], ["rm", "--force", interactive_id])

    def login_through_terminal(self, attach, events=EXITED, cleanup=REMOVED):
        replies = [inspection(), CREATED, inspection(), INITIALIZED, attach, cleanup]
        return self.invoke(["login", "chatgpt"], replies, events=events)

    def test_attached_docker_inherits_kernel_foreground_protection_at_exec(self):
        """POSIX.1-2024 exec preserves the mask and SIG_IGN, and resets caught signals to default."""
        sig = signal.SIGTTOU
        old_handler = signal.signal(sig, signal.SIG_IGN)
        self.addCleanup(signal.signal, sig, old_handler)
        old_mask = signal.pthread_sigmask(signal.SIG_BLOCK, {sig})
        self.addCleanup(signal.pthread_sigmask, signal.SIG_SETMASK, old_mask)
        inherited = []

        def attach(argv):
            inherited.append((signal.getsignal(sig) == signal.SIG_IGN,
                              sig in signal.pthread_sigmask(signal.SIG_BLOCK, ())))
            return 0, None, None

        self.assertEqual(self.login_through_terminal(attach)[0], 0)
        self.assertEqual(inherited, [(False, False)], "Docker could modify a background terminal")
        self.assertEqual(signal.getsignal(sig), signal.SIG_IGN)
        self.assertIn(sig, signal.pthread_sigmask(signal.SIG_BLOCK, ()))

    def test_echo_stays_off_from_setup_through_login_result(self):
        fd = self.terminals["stdin"]
        original = termios.tcgetattr(fd)
        original[3] |= termios.ECHO | termios.ECHONL
        termios.tcsetattr(fd, termios.TCSANOW, original)
        for outcome in ("success", "setup failure", "attach timeout", "event failure", "cleanup interruption"):
            with self.subTest(outcome=outcome):
                samples = {}

                def sample(phase):
                    samples[phase] = termios.tcgetattr(fd)[3] & (termios.ECHO | termios.ECHONL)

                def setup(argv):
                    sample("setup")
                    return (1, b"", b"") if outcome == "setup failure" else INITIALIZED

                def attach(argv):
                    sample("attach")
                    saved = termios.tcgetattr(fd)
                    tty.setraw(fd)
                    if outcome == "attach timeout":
                        return subprocess.TimeoutExpired("docker", 1)
                    termios.tcsetattr(fd, termios.TCSANOW, saved)
                    return 0, None, None

                def events(argv):
                    sample("exit verification")
                    return (1, b"", b"") if outcome == "event failure" else EXITED

                def cleanup(argv):
                    sample("removal")
                    return KeyboardInterrupt() if outcome == "cleanup interruption" else REMOVED

                def write_result(stream, message):
                    sample("result")
                    return io.StringIO.write(stream, message)

                responses = [inspection(), CREATED, inspection(), setup]
                phases = ["setup", "removal", "result"]
                if outcome != "setup failure":
                    responses.append(attach)
                    phases.append("attach")
                    if outcome != "attach timeout":
                        phases.append("exit verification")
                with patch.object(Terminal, "write", write_result):
                    code, _ = self.invoke(["login", "chatgpt"], [*responses, cleanup], events=events)
                self.assertEqual(code == 0, outcome == "success")
                self.assertEqual(samples, dict.fromkeys(phases, 0), "Login enabled echo before shell return")
                self.assertEqual(termios.tcgetattr(fd), original)

    def test_input_arriving_as_echo_is_restored_is_discarded(self):
        fd = self.terminals["stdin"]
        callback = (CANARY + "\n").encode()
        original = termios.tcgetattr(fd)
        restore = termios.tcsetattr
        at_restore = []

        def paste_before_restore(stream_fd, when, settings):
            if settings == original:
                at_restore.append(termios.tcgetattr(fd)[3] & termios.ECHO)
                os.write(self.terminal_master, callback)
                self.assertEqual(select.select([fd], [], [], 1)[0], [fd])
            restore(stream_fd, when, settings)

        with patch.object(termios, "tcsetattr", paste_before_restore):
            self.assertEqual(self.login_through_terminal((0, None, None))[0], 0)
        self.assertEqual(at_restore, [0], "Echo was already enabled before final restoration")
        self.assertFalse(select.select([fd], [], [], 0)[0], "A late paste reached the shell")
        self.assertEqual(termios.tcgetattr(fd), original)

    def test_interruption_during_final_restore_returns_directly_to_shell(self):
        fd = self.terminals["stdin"]
        original = termios.tcgetattr(fd)
        restore = termios.tcsetattr
        for sig in (signal.SIGTERM, signal.SIGTSTP, signal.SIGQUIT):
            with self.subTest(sig=sig):
                old_handler = signal.signal(sig, signal.SIG_IGN)
                self.addCleanup(signal.signal, sig, old_handler)
                writes_with_echo = []

                def interrupt_at_restore(stream_fd, when, settings):
                    if settings == original:
                        signal.raise_signal(sig)
                    restore(stream_fd, when, settings)

                def write_result(stream, message):
                    writes_with_echo.append(bool(termios.tcgetattr(fd)[3] & termios.ECHO))
                    return io.StringIO.write(stream, message)

                with patch.object(termios, "tcsetattr", interrupt_at_restore), patch.object(Terminal, "write", write_result):
                    code, _ = self.login_through_terminal((0, None, None))
                self.assertNotEqual(code, 0)
                self.assertEqual(termios.tcgetattr(fd), original)
                self.assertFalse(any(writes_with_echo), "Login wrote to the terminal after restoring echo")

    def test_detach_or_missing_exit_evidence_cannot_report_success(self):
        for events in ((0, b"", b""), (0, f"container die {CONTAINER_ID} 1".encode(), b""),
                       (0, f"container die {'b' * 64} 0".encode(), b""),
                       (0, f"container start {CONTAINER_ID} 0".encode(), b""),
                       (0, EXITED[1] * 2, b""), (1, EXITED[1], b""),
                       (0, EXITED[1], CANARY.encode()), subprocess.TimeoutExpired(CANARY, 1)):
            with self.subTest(events=type(events).__name__):
                code, message = self.login_through_terminal((0, None, None), events)
                self.assertNotEqual(code, 0, "Detached client success cannot confirm Pi exit")
                self.assertNotIn("login completed", message)
                if events == (0, f"container die {CONTAINER_ID} 1".encode(), b""):
                    self.assertIn("did not complete", message)
                else:
                    self.assertIn("completion is unverified", message)
                    self.assertIn("status", message)
                self.assertEqual(self.calls[-1][0][-3:], ["rm", "--force", CONTAINER_ID])

    def test_login_requires_an_exit_record_from_the_local_daemon_before_cleanup(self):
        started = 1_798_451_200_123_456_789

        def attach(argv):
            clock.return_value += 5_000_000_000
            return 0, None, None

        def cleanup(argv):
            self.assertEqual(len(self.event_calls), 1, "Pi exit must be checked before force removal")
            return REMOVED

        with patch.object(time, "time_ns", return_value=started) as clock:
            self.assertEqual(self.login_through_terminal(attach, cleanup=cleanup)[0], 0)
        argv, options = self.event_calls[0]
        self.assertEqual(argv[:argv.index("events")], self.calls[4][0][:-4])
        filters = [argv[i+1] for i, arg in enumerate(argv) if arg == "--filter"]
        self.assertCountEqual(filters, ["container=" + CONTAINER_ID, "event=die", "type=container"])
        self.assertEqual(argv[argv.index("--format") + 1],
                         '{{.Type}} {{.Action}} {{.Actor.ID}} {{index .Actor.Attributes "exitCode"}}')
        self.assertEqual(argv[argv.index("--since") + 1], "1798451200.123456789")
        self.assertEqual(argv[argv.index("--until") + 1], "1798451205.123456789")
        self.assertEqual(options["env"], {})
        self.assertGreater(options["timeout"], 0)

    def test_autoremoval_of_this_exact_container_confirms_cleanup(self):
        for rc in (0, 1):
            for container in (CONTAINER_ID, "b" * 64):
                with self.subTest(rc=rc, container=container[:1]):
                    absent = (rc, b"", f"Error response from daemon: No such container: {container}".encode())
                    code, _ = self.login_through_terminal((0, None, None), cleanup=absent)
                    self.assertEqual(code == 0, container == CONTAINER_ID)

    def test_terminal_attributes_survive_every_attach_outcome(self):
        for result, events, success in (((0, None, None), EXITED, True),
                                        ((0, None, None), (0, b"", b""), False),
                                        ((1, None, None), EXITED, False),
                                        (subprocess.TimeoutExpired(CANARY, 1), EXITED, False),
                                        (KeyboardInterrupt(), EXITED, False), (OSError(CANARY), EXITED, False)):
            with self.subTest(outcome=type(result).__name__, success=success):
                before = [termios.tcgetattr(fd) for fd in self.terminals.values()]

                def attach(argv):
                    for fd in self.terminals.values():
                        tty.setraw(fd)
                    return result

                try:
                    code, _ = self.login_through_terminal(attach, events)
                    self.assertEqual([termios.tcgetattr(fd) for fd in self.terminals.values()], before,
                                     "Operator terminal was left in raw mode")
                    self.assertEqual(code == 0, success)
                finally:
                    for fd, settings in zip(self.terminals.values(), before):
                        termios.tcsetattr(fd, termios.TCSANOW, settings)

    def test_termination_and_hangup_restore_terminal_and_release_exact_container(self):
        for sig in (signal.SIGTERM, signal.SIGHUP):
            with self.subTest(sig=sig):
                old_handler = signal.signal(sig, signal.SIG_IGN)
                fd = self.terminals["stdin"]
                before = termios.tcgetattr(fd)

                def attach(argv):
                    tty.setraw(fd)
                    signal.raise_signal(sig)
                    return 0, None, None

                try:
                    code, _ = self.login_through_terminal(attach)
                    self.assertNotEqual(code, 0)
                    self.assertEqual(termios.tcgetattr(fd), before)
                    self.assertEqual(self.calls[-1][0][-3:], ["rm", "--force", CONTAINER_ID])
                    self.assertEqual(signal.getsignal(sig), signal.SIG_IGN)
                finally:
                    termios.tcsetattr(fd, termios.TCSANOW, before)
                    signal.signal(sig, old_handler)

    def test_attach_timeout_discards_callback_input_before_returning_to_shell(self):
        fd = self.terminals["stdin"]
        callback = (CANARY + "\n").encode()

        def attach(argv):
            os.write(self.terminal_master, callback)
            self.assertEqual(select.select([fd], [], [], 1)[0], [fd])
            return subprocess.TimeoutExpired("docker", 1)

        def cleanup(argv):
            self.assertFalse(select.select([fd], [], [], 0)[0], "Callback remained queued after detach")
            return REMOVED

        self.assertNotEqual(self.login_through_terminal(attach, cleanup=cleanup)[0], 0)
        os.set_blocking(fd, False)
        with self.assertRaises(BlockingIOError, msg="Pending callback reached the operator shell"):
            os.read(fd, len(callback))

    def test_suspend_and_quit_cancel_setup_or_exit_verification_and_release_the_lock(self):
        fd = self.terminals["stdin"]
        original = termios.tcgetattr(fd)
        for sig in (signal.SIGTSTP, signal.SIGQUIT):
            old_handler = signal.signal(sig, signal.SIG_IGN)
            self.addCleanup(signal.signal, sig, old_handler)
            old_mask = signal.pthread_sigmask(signal.SIG_BLOCK, {sig})
            self.addCleanup(signal.pthread_sigmask, signal.SIG_SETMASK, old_mask)
            for phase in ("setup", "exit verification"):
                with self.subTest(sig=sig, phase=phase):
                    def cancel(argv):
                        os.write(self.terminal_master, (CANARY + "\n").encode())
                        self.assertEqual(select.select([fd], [], [], 1)[0], [fd])
                        signal.raise_signal(sig)
                        self.fail("Login continued after terminal cancellation")

                    replies = [inspection(), CREATED, inspection()]
                    if phase == "setup":
                        replies.extend([cancel, REMOVED, REMOVED])
                    else:
                        replies.extend([INITIALIZED, (0, None, None), REMOVED])
                    code, _ = self.invoke(["login", "chatgpt"], replies, events=cancel)
                    self.assertNotEqual(code, 0)
                    self.assertEqual(self.calls[-1][0][-3:], ["rm", "--force", CONTAINER_ID])
                    if phase == "setup":
                        helper = self.calls[3][0]
                        self.assertEqual(self.calls[-2][0][-3:], ["rm", "--force", helper[helper.index("--name") + 1]])
                    self.assertEqual(termios.tcgetattr(fd), original)
                    self.assertFalse(select.select([fd], [], [], 0)[0], "Cancelled login left input for the shell")
                    self.assertEqual(signal.getsignal(sig), signal.SIG_IGN)
                    self.assertIn(sig, signal.pthread_sigmask(signal.SIG_BLOCK, ()))
                    _, message = self.invoke(["status", "chatgpt"], [MISSING_CHATGPT])
                    self.assertIn("missing", message)

    def test_callback_pasted_during_removal_never_reaches_the_shell(self):
        fd = self.terminals["stdin"]
        callback = (CANARY + "\n").encode()
        timeout = subprocess.TimeoutExpired("docker", 1)
        for attach, events, removal, success in (((0, None, None), EXITED, REMOVED, True),
                                                  (timeout, EXITED, REMOVED, False),
                                                  ((0, None, None), timeout, timeout, False)):
            with self.subTest(attach=attach, events=events, removal=removal):
                def cleanup(argv):
                    self.assertEqual(argv[-3:], ["rm", "--force", CONTAINER_ID])
                    os.write(self.terminal_master, callback)
                    self.assertEqual(select.select([fd], [], [], 1)[0], [fd])
                    return removal

                code, _ = self.login_through_terminal(attach, events, cleanup)
                self.assertEqual(code == 0, success)
                os.set_blocking(fd, False)
                with self.assertRaises(BlockingIOError, msg="Cleanup left callback input for the shell"):
                    os.read(fd, len(callback))

    def test_cleanup_preserves_input_for_a_new_foreground_job(self):
        fd = self.terminals["stdin"]
        line = b"new job input\n"

        def cleanup(argv):
            self.foreground[fd] = os.getpgrp() + 1
            os.write(self.terminal_master, line)
            self.assertEqual(select.select([fd], [], [], 1)[0], [fd])
            return REMOVED

        self.login_through_terminal((0, None, None), cleanup=cleanup)
        os.set_blocking(fd, False)
        self.assertEqual(os.read(fd, len(line)), line)

    def test_foreground_handoff_during_attach_preserves_new_job_mode_and_input(self):
        fd = self.terminals["stdin"]
        line = b"new job input\n"

        def attach(argv):
            for stream_fd in self.terminals.values():
                self.foreground[stream_fd] = os.getpgrp() + 1
            tty.setraw(fd)
            os.write(self.terminal_master, line)
            self.assertEqual(select.select([fd], [], [], 1)[0], [fd])
            return subprocess.TimeoutExpired("docker", 1)

        code, _ = self.login_through_terminal(attach)
        self.assertNotEqual(code, 0)
        self.assertEqual(self.calls[-1][0][-3:], ["rm", "--force", CONTAINER_ID])
        self.assertFalse(termios.tcgetattr(fd)[3] & termios.ICANON, "Login replaced the new job's mode")
        self.assertEqual(select.select([fd], [], [], 0)[0], [fd], "Login flushed the new job's input")
        self.assertEqual(os.read(fd, len(line)), line)

    def test_foreground_handoff_after_restoring_attributes_preserves_new_job_input(self):
        fd = self.terminals["stdin"]
        line = b"new job input\n"
        restore = termios.tcsetattr
        original = termios.tcgetattr(fd)

        def restore_then_handoff(stream_fd, when, settings):
            restore(stream_fd, when, settings)
            if settings == original and self.foreground[fd] == os.getpgrp():
                for stream_fd in self.terminals.values():
                    self.foreground[stream_fd] = os.getpgrp() + 1
                os.write(self.terminal_master, line)
                self.assertEqual(select.select([fd], [], [], 1)[0], [fd])

        with patch.object(termios, "tcsetattr", restore_then_handoff):
            self.assertEqual(self.login_through_terminal((0, None, None))[0], 0)
        self.assertEqual(self.calls[-1][0][-3:], ["rm", "--force", CONTAINER_ID])
        self.assertEqual(select.select([fd], [], [], 0)[0], [fd], "Login flushed the new job's input")
        self.assertEqual(os.read(fd, len(line)), line)

    def test_handoff_at_the_final_flush_honors_kernel_job_control(self):
        """POSIX.1-2024 tcflush and tcsetattr permit a background change when SIGTTOU is blocked or ignored."""
        fd = self.terminals["stdin"]
        line = b"new job input\n"
        removed = False
        flush = termios.tcflush
        set_attributes = termios.tcsetattr
        sig = signal.SIGTTOU
        old_handler = signal.signal(sig, signal.SIG_IGN)
        self.addCleanup(signal.signal, sig, old_handler)
        old_mask = signal.pthread_sigmask(signal.SIG_BLOCK, {sig})
        self.addCleanup(signal.pthread_sigmask, signal.SIG_SETMASK, old_mask)

        def cleanup(argv):
            nonlocal removed
            removed = True
            return REMOVED

        def handoff():
            if removed:
                self.foreground[fd] = os.getpgrp() + 1
                os.write(self.terminal_master, line)
                self.assertEqual(select.select([fd], [], [], 1)[0], [fd])
                if sig not in signal.pthread_sigmask(signal.SIG_BLOCK, set()) and signal.getsignal(sig) != signal.SIG_IGN:
                    self.assertNotEqual(signal.getsignal(sig), signal.SIG_DFL, "The kernel would stop login")
                    signal.raise_signal(sig)

        def flush_at_handoff(stream_fd, queue):
            handoff()
            flush(stream_fd, queue)

        def set_at_handoff(stream_fd, when, settings):
            handoff()
            set_attributes(stream_fd, when, settings)

        with patch.object(termios, "tcflush", flush_at_handoff), patch.object(termios, "tcsetattr", set_at_handoff):
            self.login_through_terminal((0, None, None), cleanup=cleanup)
        self.assertEqual(select.select([fd], [], [], 0)[0], [fd], "Login bypassed the kernel foreground check")
        self.assertEqual(os.read(fd, len(line)), line)
        self.assertEqual(signal.getsignal(sig), signal.SIG_IGN)
        self.assertIn(sig, signal.pthread_sigmask(signal.SIG_BLOCK, set()))

    def test_interactive_deadline_includes_setup_and_reserves_time_for_removal(self):
        with patch.object(time, "monotonic", return_value=1000) as clock:
            def initialize(argv):
                clock.return_value += 95
                return INITIALIZED

            def timeout(argv):
                duration = self.calls[-1][1]["timeout"]
                clock.return_value += duration
                return subprocess.TimeoutExpired(CANARY, duration)

            replies = [inspection(), CREATED, inspection(), initialize, timeout, REMOVED]
            self.assertNotEqual(self.invoke(["login", "chatgpt"], replies)[0], 0)
            cleanup, options = self.calls[-1]
            self.assertEqual(cleanup[-3:], ["rm", "--force", CONTAINER_ID])
            self.assertGreater(options["timeout"], 0)
            self.assertLessEqual(clock.return_value + options["timeout"], 1660)

    def test_login_checks_held_volume_before_docker_initializes_its_directory(self):
        unsafe = inspection(Options={"type": "none", "device": "/private", "o": "bind"})
        code, message = self.invoke(["login", "chatgpt"], [MISSING_CHATGPT, CREATED, unsafe, REMOVED])
        self.assertNotEqual(code, 0)
        self.assertIn("unverified", message)
        argv = self.calls[1][0]
        self.assertIn("volume-nocopy", argv[argv.index("--mount") + 1].split(","))
        self.assertEqual(self.calls[-1][0][-3:], ["rm", "--force", CONTAINER_ID])

    def test_lost_login_container_cannot_reopen_replacement_volume(self):
        volume = "agentic-pi-signin"
        replacement_access = []

        def resume_after_replacement(argv):
            if any(volume in arg for arg in argv):
                replacement_access.append(volume)
                return 0, None, None
            self.assertEqual(argv[-4:], ["start", "-a", "-i", CONTAINER_ID])
            return 1, None, None

        replies = [inspection(), CREATED, inspection(), INITIALIZED, resume_after_replacement, REMOVED]
        code, _ = self.invoke(["login", "chatgpt"], replies)
        self.assertNotEqual(code, 0)
        self.assertEqual(replacement_access, [])
        initializer = self.calls[3][0]
        self.assertEqual(initializer[initializer.index("--volumes-from") + 1], CONTAINER_ID)
        self.assertFalse({"--mount", "--volume", "-v", "--privileged", "-e", "--publish"} & set(initializer))
        self.assertEqual(initializer[initializer.index("--network") + 1], "none")
        self.assertEqual(initializer[initializer.index("--cap-drop") + 1], "ALL")
        self.assertCountEqual([initializer[i+1] for i, arg in enumerate(initializer) if arg == "--cap-add"],
                              ["CHOWN", "FOWNER"])
        self.assertIn("no-new-privileges", initializer)
        self.assertIn("--rm", initializer)
        self.assertIn("--read-only", initializer)
        self.assertIn("/usr/bin/timeout", initializer)
        self.assertEqual(initializer[-9:],
                         ["/usr/bin/install", "-d", "-m", "0700", "-o", "1000", "-g", "1000", "/signin"])
        self.assertEqual(self.calls[-1][0][-3:], ["rm", "--force", CONTAINER_ID])

    def test_initializer_uses_the_created_container_image_after_a_tag_change(self):
        import pi_harness
        tag = pi_harness.image()
        images = {tag: IMAGE_ID, IMAGE_ID: IMAGE_ID}
        helper_images = []

        def create_then_retag(argv):
            self.assertIn(tag, argv)
            images[tag] = "sha256:" + "d" * 64
            return CREATED

        def initialize(argv):
            image = argv[argv.index("/usr/bin/timeout") + 1]
            helper_images.append(images.get(image))
            return INITIALIZED

        replies = [inspection(), create_then_retag, inspection(), initialize, (0, None, None), REMOVED]
        self.assertEqual(self.invoke(["login", "chatgpt"], replies)[0], 0)
        self.assertEqual(helper_images, [IMAGE_ID], "The helper resolved the replaced image tag")
        self.assertEqual(len(self.image_calls), 1)
        self.assertEqual(self.image_calls[0][-5:], ["container", "inspect", "--format", "{{.Image}}", CONTAINER_ID])

    def test_unverified_container_image_keeps_the_helper_away_from_credentials(self):
        for reply in ((1, IMAGE_INSPECT[1], b""), (0, IMAGE_INSPECT[1], CANARY.encode()),
                      (0, b"sha256:abc\n", b""), (0, b"agentic:tag", b""), (0, IMAGE_INSPECT[1] * 2, b"")):
            with self.subTest(reply=reply[:1]):
                code, message = self.invoke(["login", "gemini"],
                                            [inspection(ROUTES[1][2]), CREATED, inspection(ROUTES[1][2]), REMOVED],
                                            image=reply)
                self.assertNotEqual(code, 0)
                self.assertIn("unverified", message)
                self.assertFalse(any("run" in argv or "start" in argv for argv, _ in self.calls))
                self.assertEqual(self.calls[-1][0][-3:], ["rm", "--force", CONTAINER_ID])

    def test_tag_replaced_before_create_cannot_start_login_setup_or_status(self):
        import pi_harness
        tag = pi_harness.image()
        replacement = "sha256:" + "d" * 64
        for action in ("login", "status"):
            for route, _, volume in ROUTES:
                with self.subTest(action=action, route=route):
                    def create(argv):
                        self.assertEqual(argv[argv.index("/usr/bin/timeout") + 1], tag)
                        return CREATED

                    replies = [inspection(volume), create, inspection(volume), REMOVED]
                    code, message = self.invoke([action, route], replies,
                                                image=(0, (replacement + "\n").encode(), b""))
                    self.assertNotEqual(code, 0)
                    self.assertIn("image", message)
                    self.assertFalse(any("run" in argv or "start" in argv for argv, _ in self.calls))
                    self.assertEqual(self.calls[-1][0][-3:], ["rm", "--force", CONTAINER_ID])

    def test_changed_checkout_requires_its_own_verified_image(self):
        import pi_harness
        with patch.object(pi_harness, "FILES", SCRIPT.parent / "samples"):
            code, message = self.invoke(["status", "chatgpt"], [inspection()])
        self.assertNotEqual(code, 0)
        self.assertIn("image", message)
        self.assertFalse(any("create" in argv for argv, _ in self.calls))

    def test_failed_directory_setup_releases_login_without_starting_it(self):
        for failure in ((1, b"", CANARY.encode()), subprocess.TimeoutExpired(CANARY, 1)):
            with self.subTest(failure=type(failure).__name__):
                replies = [inspection(), CREATED, inspection(), failure]
                if isinstance(failure, subprocess.TimeoutExpired):
                    replies.append(REMOVED)
                code, _ = self.invoke(["login", "chatgpt"], [*replies, REMOVED])
                self.assertNotEqual(code, 0)
                self.assertFalse(any("start" in argv for argv, _ in self.calls))
                if isinstance(failure, subprocess.TimeoutExpired):
                    initializer = self.calls[3][0]
                    name = initializer[initializer.index("--name") + 1]
                    self.assertEqual(self.calls[-2][0][-3:], ["rm", "--force", name])
                self.assertEqual(self.calls[-1][0][-3:], ["rm", "--force", CONTAINER_ID])

    def test_next_invocation_removes_its_abandoned_create_by_id(self):
        code, _ = self.invoke(["login", "chatgpt"], [inspection(), SystemExit(99)])
        self.assertEqual(code, 99)
        created = self.calls[-1][0]
        self.assertIn("--label", created)
        label = created[created.index("--label") + 1]
        listing = (0, f"{CONTAINER_ID} created".encode(), b"")
        code, message = self.invoke(["status", "chatgpt"], [REMOVED, MISSING_CHATGPT], recovery=listing)
        self.assertNotEqual(code, 0)
        self.assertIn("missing", message)
        self.assertIn("label=" + label, self.recovery_calls[0])
        scan = self.recovery_calls[0]
        self.assertIn("-a", scan)
        self.assertIn("--no-trunc", scan)
        self.assertEqual(scan[scan.index("--format") + 1], "{{.ID}} {{.State}}")
        self.assertEqual(self.calls[0][0][-2:], ["rm", CONTAINER_ID])

    def test_lost_create_reply_reconciles_only_the_owned_inactive_container(self):
        for action in ("login", "status"):
            for lost in ((1, b"", CANARY.encode()), (0, b"truncated", b""),
                         subprocess.TimeoutExpired(CANARY, 1), KeyboardInterrupt(), OSError(CANARY)):
                with self.subTest(action=action, lost=type(lost).__name__):
                    def lookup(argv):
                        create = self.calls[1][0]
                        name = create[create.index("--name") + 1]
                        label = create[create.index("--label") + 1]
                        filters = [argv[i+1] for i, arg in enumerate(argv) if arg == "--filter"]
                        self.assertCountEqual(filters, ["name=^/" + name + "$", "label=" + label])
                        self.assertIn("-a", argv)
                        self.assertIn("--no-trunc", argv)
                        self.assertEqual(argv[argv.index("--format") + 1], "{{.ID}} {{.State}}")
                        return 0, f"{CONTAINER_ID} created\n".encode(), b""

                    code, _ = self.invoke([action, "chatgpt"], [inspection(), lost, REMOVED], reconcile=lookup)
                    self.assertNotEqual(code, 0)
                    self.assertEqual(len(self.recovery_calls), 2)
                    self.assertEqual(self.calls[-1][0][-2:], ["rm", CONTAINER_ID])
                    self.assertFalse(any("start" in argv for argv, _ in self.calls))

    def test_ambiguous_create_reports_unverified_cleanup_if_reconciliation_fails(self):
        for listing in ((1, b"", CANARY.encode()), (0, b"truncated created", b""),
                        (0, f"{CONTAINER_ID} running".encode(), b""), subprocess.TimeoutExpired(CANARY, 1)):
            with self.subTest(listing=type(listing).__name__):
                code, message = self.invoke(["login", "chatgpt"], [inspection(), (1, b"", CANARY.encode())],
                                            reconcile=listing)
                self.assertNotEqual(code, 0)
                self.assertIn("cleanup unverified", message)
                self.assertEqual(len(self.calls), 2)

    def test_create_timeout_can_reconcile_with_the_reserved_cleanup_time(self):
        with patch.object(time, "monotonic", return_value=1000) as clock:
            def lost_reply(argv):
                clock.return_value = 1110
                return subprocess.TimeoutExpired(CANARY, 60)

            listing = (0, f"{CONTAINER_ID} created".encode(), b"")
            code, _ = self.invoke(["status", "chatgpt"], [inspection(), lost_reply, REMOVED], reconcile=listing)
            self.assertNotEqual(code, 0)
            self.assertEqual(len(self.recovery_calls), 2)
            self.assertEqual(self.calls[-1][0][-2:], ["rm", CONTAINER_ID])
            self.assertEqual(self.calls[-1][1]["timeout"], 10)

    def test_lost_initializer_reply_releases_both_containers(self):
        helper_id = "e" * 64

        def find_helper(argv):
            helper = self.calls[3][0]
            self.assertIn("name=^/" + helper[helper.index("--name") + 1] + "$", argv)
            self.assertIn("label=" + helper[helper.index("--label") + 1], argv)
            return 0, f"{helper_id} created".encode(), b""

        replies = [inspection(), CREATED, inspection(), (1, b"", CANARY.encode()), REMOVED, REMOVED]
        code, _ = self.invoke(["login", "chatgpt"], replies, reconcile=find_helper)
        self.assertNotEqual(code, 0)
        self.assertEqual(self.calls[-2][0][-2:], ["rm", helper_id])
        self.assertEqual(self.calls[-1][0][-3:], ["rm", "--force", CONTAINER_ID])

    def test_recovery_leaves_an_active_login_alone(self):
        listing = (0, f"{CONTAINER_ID} running".encode(), b"")
        code, message = self.invoke(["login", "gemini"], recovery=listing)
        self.assertNotEqual(code, 0)
        self.assertIn("active", message)
        self.assertFalse(self.calls)

    def test_dead_container_is_removed_without_force_before_the_next_check(self):
        listing = (0, f"{CONTAINER_ID} dead".encode(), b"")
        code, message = self.invoke(["status", "chatgpt"], [REMOVED, MISSING_CHATGPT], recovery=listing)
        self.assertNotEqual(code, 0)
        self.assertIn("missing", message)
        self.assertEqual(self.calls[0][0][-2:], ["rm", CONTAINER_ID])

    def test_failed_dead_container_removal_reports_cleanup_and_keeps_volumes_closed(self):
        listing = (0, f"{CONTAINER_ID} dead".encode(), b"")
        failure = (1, b"", CANARY.encode())
        code, message = self.invoke(["login", "gemini"], [failure], recovery=listing)
        self.assertNotEqual(code, 0)
        self.assertIn("cleanup", message)
        self.assertEqual(self.calls[0][0][-2:], ["rm", CONTAINER_ID])

    def test_second_operator_command_cannot_reap_an_active_create(self):
        def concurrent_call(argv):
            calls, recovery = self.calls, self.recovery_calls
            code, message = self.invoke(["status", "chatgpt"])
            self.assertNotEqual(code, 0)
            self.assertIn("active", message)
            self.assertFalse(self.calls or self.recovery_calls)
            self.calls, self.recovery_calls = calls, recovery
            return CREATED

        replies = [inspection(), concurrent_call, inspection(), INITIALIZED, (0, None, None), REMOVED]
        self.assertEqual(self.invoke(["login", "chatgpt"], replies)[0], 0)

    def test_competing_login_preserves_the_attached_login_input_and_mode(self):
        fd = self.terminals["stdin"]
        callback = (CANARY + "\n").encode()

        def attach(argv):
            tty.setraw(fd)
            active_mode = termios.tcgetattr(fd)
            os.write(self.terminal_master, callback)
            self.assertEqual(select.select([fd], [], [], 1)[0], [fd])
            code, message = self.invoke(["login", "gemini"])
            self.assertNotEqual(code, 0)
            self.assertIn("active", message)
            self.assertFalse(self.calls or self.recovery_calls)
            self.assertEqual(termios.tcgetattr(fd), active_mode)
            self.assertEqual(select.select([fd], [], [], 0)[0], [fd], "Rejected login flushed active input")
            self.assertEqual(os.read(fd, len(callback)), callback)
            return 0, None, None

        self.assertEqual(self.login_through_terminal(attach)[0], 0)

    def test_account_lock_is_held_through_final_terminal_restoration(self):
        fd = self.terminals["stdin"]
        original = termios.tcgetattr(fd)
        restore = termios.tcsetattr
        contenders = []

        def compete_before_restore(stream_fd, when, settings):
            if settings == original:
                contenders.append(self.invoke(["status", "chatgpt"], recovery=(1, b"", b"")))
            restore(stream_fd, when, settings)

        with patch.object(termios, "tcsetattr", compete_before_restore):
            self.assertEqual(self.login_through_terminal((0, None, None))[0], 0)
        self.assertEqual(len(contenders), 1)
        code, message = contenders[0]
        self.assertNotEqual(code, 0)
        self.assertIn("active", message)

    def test_existing_oauth_is_checked_offline_and_reports_only_configuration(self):
        for route, provider, volume in ROUTES:
            with self.subTest(route=route):
                ready = {"status": "ready", "provider": provider, "authType": "oauth"}
                store = LocalVolumeStore([volume])
                replies = [inspection(volume), store.acquire, inspection(volume), (0, json.dumps(ready).encode(), b""), REMOVED]
                code, message = self.invoke(["status", route], replies)
                self.assertEqual(store.names, {volume})
                self.assertEqual(code, 0)
                for word in ("oauth", "configured", "validity", "expiry", "entitlement", "billing", "unverified"):
                    self.assertIn(word, message)
                (inspect, opts), run, pinned, start, cleanup = self.calls
                self.assertEqual(pinned[0], inspect)
                self.assertEqual(start[0][-3:], ["start", "-a", CONTAINER_ID])
                self.assertIn(CONTAINER_ID, cleanup[0])
                self.assertEqual(inspect[-1], volume)
                self.assertIn("volume", inspect)
                self.assertIn("inspect", inspect)
                self.assertGreater(opts["timeout"], 0)
                self.assertEqual(self.check_container(run, volume, True),
                                 ["auth", "check", "--provider", provider, "--no-refresh", "--json"])
                argv, options = run
                self.assertEqual(argv[argv.index("--network") + 1], "none")
                self.assertIn("PI_CODING_AGENT_DIR=/signin", argv)
                self.assertNotIn("-it", argv)
                self.assertNotIn("-p", argv)
                self.assertEqual(options["stdin"], subprocess.DEVNULL)

    def test_failed_volume_inspection_never_mounts_or_creates(self):
        for reply, word in (((1, b"", b"Error: No such volume: agentic-pi-signin"), "missing"),
                            ((1, b"", CANARY.encode()), "unverified"),
                            (OSError(CANARY), "unverified")):
            code, message = self.invoke(["status", "chatgpt"], [reply])
            self.assertNotEqual(code, 0)
            self.assertIn(word, message)
            self.assertEqual(len(self.calls), 1)

    def test_untrusted_volume_or_unavailable_daemon_is_never_mounted(self):
        for action in ("login", "status"):
            for reply in ((0, b"\n", b""), (1, b"", CANARY.encode()),
                          (1, b"", b"Error: No such volume: another-volume")):
                with self.subTest(action=action):
                    code, _ = self.invoke([action, "chatgpt"], [reply])
                    self.assertNotEqual(code, 0)
                    self.assertEqual(len(self.calls), 1)
                    inspect = self.calls[0][0]
                    self.assertIn("inspect", inspect)

    def test_each_unsafe_volume_property_prevents_container_creation(self):
        for fields in ({"Driver": "nfs"}, {"Scope": "global"},
                       {"Options": {"type": "none", "o": "bind", "device": "/private"}},
                       {"Name": "other"}, {"Options": False}):
            for action in ("login", "status"):
                with self.subTest(action=action, fields=fields):
                    code, message = self.invoke([action, "chatgpt"], [inspection(**fields)])
                    self.assertNotEqual(code, 0)
                    self.assertIn("unverified", message)
                    self.assertEqual(len(self.calls), 1)
                    self.assertNotIn("--format", self.calls[0][0])

    def test_volume_removed_before_container_creation_is_never_recreated(self):
        store = LocalVolumeStore([])
        code, _ = self.invoke(["status", "chatgpt"], [inspection(), store.acquire])
        self.assertNotEqual(code, 0)
        self.assertEqual(store.names, set())

    def test_replacement_is_validated_while_container_holds_a_reference(self):
        for action in ("login", "status"):
            with self.subTest(action=action):
                unsafe = inspection(Options={"type": "none", "o": "bind", "device": "/private"})
                code, message = self.invoke([action, "chatgpt"], [inspection(), CREATED, unsafe, REMOVED])
                self.assertNotEqual(code, 0)
                self.assertIn("unverified", message)
                self.assertEqual([call[0][-1] for call in self.calls[2:]], ["agentic-pi-signin", CONTAINER_ID])
                self.assertNotIn("start", [arg for argv, _ in self.calls for arg in argv])

    def test_only_unambiguous_requested_oauth_evidence_is_accepted(self):
        ready = {"provider": "openai", "status": "ready", "authType": "oauth"}
        for sample, rc, word in ((dict(ready, authType="api_key"), 0, "api key"),
                                 (dict(ready, provider="google-ai-ultra"), 0, "unverified"),
                                 (dict(ready, status="expired"), 1, "expired"),
                                 (dict(ready, expired=True), 0, "expired"),
                                 (dict(ready, reason="credentials_expired"), 0, "expired"),
                                 (dict(ready, stale=True), 0, "expired"),
                                 (dict(ready, status="invalid"), 1, "invalid"),
                                 ({"provider": "openai", "status": "not_ready", "reason": "credentials_invalid"},
                                  1, "invalid"),
                                 ({"provider": "openai", "status": "credentials_expired", "reason": "not_ready"},
                                  1, "unverified"),
                                 ({"provider": "openai", "status": "credentials_invalid", "code": "not_ready"},
                                  1, "unverified"),
                                 (dict(ready, reason="invalid"), 0, "unverified"),
                                 (dict(ready, code="stale"), 0, "unverified"),
                                 (dict(ready, expired=1), 0, "unverified"),
                                 (dict(ready, reason="credentials_invalid", expired=True), 0, "unverified"),
                                 ({"provider": "openai", "status": "not_ready",
                                   "reason": "credentials_not_configured"}, 1, "missing"),
                                 ({"provider": "openai", "status": "not_ready",
                                   "reason": "credentials_not_configured"}, 0, "unverified"),
                                 ({"provider": "openai", "reason": "not_ready",
                                   "status": "credentials_not_configured"}, 1, "unverified"),
                                 ({"provider": "openai", "status": "not_ready",
                                   "reason": "credentials_not_configured", "authType": "oauth"}, 1, "unverified"),
                                 (dict(ready, extra=CANARY), 0, "unverified"),
                                 (ready, 1, "unverified"), (None, 0, "unverified")):
            with self.subTest(word=word):
                code, message = self.status((rc, json.dumps(sample).encode(), b""))
                self.assertNotEqual(code, 0)
                self.assertIn(word, message)

    def status(self, reply):
        return self.invoke(["status", "chatgpt"], [inspection(), CREATED, inspection(), reply, REMOVED])

    def test_corrupt_output_and_transport_errors_stay_private(self):
        for reply in ((0, CANARY.encode(), CANARY.encode()), (0, b"\xff", b""),
                      (0, b'{"provider":"openai","status":"expired","status":"ready","authType":"oauth"}', b""),
                      (0, b'{"provider":"openai","status":"ready","authType":"oauth"}', CANARY.encode()),
                      subprocess.TimeoutExpired(CANARY, 1, output=CANARY, stderr=CANARY)):
            code, message = self.status(reply)
            self.assertNotEqual(code, 0)
            self.assertIn("unverified", message)


if __name__ == "__main__":
    unittest.main()
