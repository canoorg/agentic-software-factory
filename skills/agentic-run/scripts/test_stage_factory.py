from contextlib import ExitStack, chdir, contextmanager
import errno
import os
from pathlib import Path
import resource
import select
import shutil
import signal
import socket
import stat
import subprocess
import sys
import tempfile
from time import monotonic
import unittest
from unittest.mock import Mock, patch

from stage_factory import (Commit, DIRECTORY, LINK_NAME, enter_operator, main, open_fd, publish, require_distribution_path,
                           require_link_metadata, require_private_mode, verify)


COMMAND = Path(__file__).with_name("stage_factory.py").resolve()
RUNNER = "skills/agentic-run/scripts/agentic-run.py"
PI = "skills/agentic-run/pi/settings.json"
ROLE = "agents/agentic-worker.md"
FIXTURE_TIMEOUT = 10
REAP_RESERVE = 1


def work_timeout(deadline):
    seconds = deadline - REAP_RESERVE - monotonic()
    if seconds <= 0:
        raise TimeoutError("Fixture work deadline expired")
    return seconds


def remaining(deadline):
    return max(0, deadline - monotonic())


@contextmanager
def fixture_deadline(deadline=None):
    if deadline is None:
        deadline = monotonic() + FIXTURE_TIMEOUT

    class FixtureProcess(subprocess.Popen):
        def __init__(self, *args, **options):
            work_timeout(deadline)
            options.setdefault("process_group", group.pid)
            super().__init__(*args, **options)

        def communicate(self, input=None, timeout=None):
            budget = work_timeout(deadline)
            return super().communicate(input, budget if timeout is None else min(timeout, budget))

        def wait(self, timeout=None):
            budget = remaining(deadline)
            return super().wait(budget if timeout is None else min(timeout, budget))

    work_timeout(deadline)
    group = subprocess.Popen(["/bin/cat"], stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                             env={}, cwd="/", process_group=0)
    try:
        with patch.object(subprocess, "Popen", FixtureProcess):
            yield
    finally:
        try:
            os.killpg(group.pid, signal.SIGKILL)
        finally:
            group.stdin.close()
            group.wait(timeout=remaining(deadline))


@contextmanager
def failed_marker_lookup(directory, number):
    original = os.lstat

    def lstat(path, **kwargs):
        if path == ".git" and Path.cwd() == directory:
            raise OSError(number, os.strerror(number), path)
        return original(path, **kwargs)

    with patch.object(os, "lstat", lstat):
        yield


class ReadOnlyChecks(unittest.TestCase):
    def test_indeterminate_marker_at_the_filesystem_root_stops_traversal(self):
        for number in (errno.EACCES, errno.EIO, errno.ENOTDIR):
            with self.subTest(errno=number), chdir(COMMAND.parent), failed_marker_lookup(Path("/"), number):
                with self.assertRaises(OSError) as refused:
                    enter_operator(Path("/dev"), COMMAND.parents[3])
                self.assertEqual(number, refused.exception.errno)

    def test_tracked_factory_files_and_parent_directories_are_admitted(self):
        root = COMMAND.parents[3]
        records = subprocess.check_output(["git", "--no-optional-locks", "-c", "core.fsmonitor=false",
                                           "-C", root, "ls-files", "--stage", "-z"],
                                          timeout=FIXTURE_TIMEOUT,
                                          env=dict(PATH=os.defpath, GIT_CONFIG_NOSYSTEM="1",
                                                   GIT_CONFIG_GLOBAL=os.devnull, GIT_ALLOW_PROTOCOL=""))
        self.assertIn(os.fsencode(RUNNER) + b"\0", records)
        for record in records.split(b"\0")[:-1]:
            header, raw = record.split(b"\t", 1)
            path = Path(os.fsdecode(raw))
            require_distribution_path(path, header.split()[0])
            for parent in path.parents:
                require_distribution_path(parent, b"040000")

    def test_unlisted_credentials_and_file_directory_substitutions_are_refused(self):
        for name, mode in ((".netrc", b"100644"), ("skills/agentic-run/.NETRC", b"100644"),
                           (".config/gitlab-token", b"100644"), ("agents/.Config", b"040000"),
                           ("skills/agentic-run/scripts/samples/login.json", b"100644"),
                           (PI, b"040000"), ("agents", b"100644")):
            with self.subTest(path=name), self.assertRaises(ValueError):
                require_distribution_path(Path(name), mode)

    def test_only_private_directory_permissions_are_accepted(self):
        require_private_mode(stat.S_IFDIR | 0o700, Path("agents"))
        for mode in (0o755, 0o750, 0o777, 0o1700):
            with self.subTest(mode=oct(mode)), self.assertRaises(ValueError):
                require_private_mode(stat.S_IFDIR | mode, Path("agents"))

    def test_only_an_owned_single_symlink_with_the_staged_host_mode_is_accepted(self):
        permissions = 0o700 if sys.platform == "darwin" else 0o777
        fields = list((COMMAND.parents[3] / LINK_NAME).lstat())
        fields[stat.ST_MODE] = stat.S_IFLNK | permissions
        fields[stat.ST_UID] = os.getuid()
        fields[stat.ST_NLINK] = 1
        require_link_metadata(os.stat_result(fields))
        for field, value in ((stat.ST_UID, os.getuid() + 1), (stat.ST_NLINK, 2),
                             (stat.ST_MODE, stat.S_IFLNK | 0o755), (stat.ST_MODE, stat.S_IFREG | permissions)):
            changed = fields.copy()
            changed[field] = value
            with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                require_link_metadata(os.stat_result(changed))


class FactoryStaging(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.source = self.root / "source"
        self.operator = self.root / "operator"
        self.home = self.root / "home"
        for path in (self.source, self.operator, self.home):
            path.mkdir(mode=0o700)
        self.env = dict(PATH=os.defpath, HOME=str(self.home), GIT_CONFIG_NOSYSTEM="1",
                        GIT_CONFIG_GLOBAL=os.devnull, GIT_ALLOW_PROTOCOL="")
        self.git("init", "-q", "--template=")
        self.files = {RUNNER: b"committed runner\n", PI: b"{}", ROLE: b"worker",
                      "AGENTS.md": b"policy", "agentic-run.defaults.json": b"{}",
                      ".gitattributes": b"agents export-ignore\n"}
        for name, data in self.files.items():
            dest = self.source / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(data)
        (self.source / RUNNER).chmod(0o755)
        (self.source / LINK_NAME).symlink_to("AGENTS.md")
        self.pin = self.commit()
        self.revision = self.operator / self.pin

    @fixture_deadline()
    def git(self, *args):
        return subprocess.run(["git", "-c", "user.name=Fixture", "-c",
                                       "user.email=fixture@example.invalid", "-c", "maintenance.auto=false", "-c",
                                       "core.hooksPath=/dev/null", *args],
                                      cwd=self.source, env=self.env, check=True, timeout=FIXTURE_TIMEOUT,
                                      capture_output=True, text=True).stdout.strip()

    def commit(self):
        self.git("add", ".")
        self.git("commit", "-qm", "Fixture revision")
        return self.git("rev-parse", "HEAD")

    @contextmanager
    def start(self, action, pin=None, operator=None, *, deadline=None, **options):
        with ExitStack() as reap, fixture_deadline(deadline):
            process = subprocess.Popen([sys.executable, "-IB", COMMAND, action, self.source,
                                        pin or self.pin, operator or self.operator],
                                       cwd=self.home, env=self.env, stdout=subprocess.PIPE,
                                       stderr=subprocess.PIPE, text=True, **options)
            reap.callback(process.wait, timeout=FIXTURE_TIMEOUT)
            reap.enter_context(process.stdout)
            reap.enter_context(process.stderr)
            yield process

    def invoke(self, action, pin=None, operator=None, **options):
        with self.start(action, pin, operator, **options) as process:
            _, error = process.communicate(timeout=FIXTURE_TIMEOUT)
            return process.returncode, error

    def stage(self, pin=None):
        code, error = self.invoke("stage", pin)
        self.assertEqual(0, code, error)

    def verify(self, pin=None):
        code, error = self.invoke("verify", pin)
        self.assertEqual(0, code, error)

    def test_only_commit_contents_and_modes_reach_the_revision(self):
        (self.source / RUNNER).write_text("dirty")
        (self.source / PI).unlink()
        for name in ("settings.json", ".credentials.json", "agentic-run.local.json"):
            (self.source / name).write_text("local fixture")
        (self.home / "auth.json").write_text("disposable")
        self.stage()
        files = {str(p.relative_to(self.revision)) for p in self.revision.rglob("*")
                 if not p.is_dir()}
        self.assertEqual(set(self.files) | {LINK_NAME}, files)
        for name, data in self.files.items():
            path = self.revision / name
            self.assertEqual(data, path.read_bytes())
            self.assertEqual(0o755 if name == RUNNER else 0o644, path.stat().st_mode & 0o7777)
        self.assertEqual("AGENTS.md", os.readlink(self.revision / LINK_NAME))
        self.verify()
        self.assertEqual(["auth.json"], os.listdir(self.home))

    def test_verifier_rejects_each_change_against_the_original_pin(self):
        self.stage()
        runner = self.revision / RUNNER
        role = self.revision / ROLE
        saved = self.root / "role"
        policy = self.revision / LINK_NAME
        forged = self.revision / "manifest.json"
        changes = [
            (lambda: runner.write_bytes(b"modified runner!\n"), lambda: runner.write_bytes(self.files[RUNNER])),
            (lambda: role.rename(saved), lambda: saved.rename(role)),
            (lambda: forged.write_text("{}"), forged.unlink),
            (lambda: runner.chmod(0o644), lambda: runner.chmod(0o755)),
        ]
        for change, restore in changes:
            change()
            self.assertNotEqual(0, self.invoke("verify")[0])
            restore()
            self.verify()
        role.rename(saved)
        role.symlink_to(saved)
        self.assertNotEqual(0, self.invoke("verify")[0])
        role.unlink()
        saved.rename(role)
        self.verify()
        policy.unlink()
        policy.symlink_to(self.source / "AGENTS.md")
        self.assertNotEqual(0, self.invoke("verify")[0])
        self.assertTrue(policy.is_symlink())

    def test_redirected_parent_revision_and_nested_directory_are_refused(self):
        redirect = self.root / "redirect"
        redirect.symlink_to(self.root)
        self.assertNotEqual(0, self.invoke("stage", operator=redirect / "operator")[0])
        self.revision.symlink_to(self.source)
        for action in ("stage", "verify"):
            self.assertNotEqual(0, self.invoke(action)[0])
        self.assertTrue(self.revision.is_symlink())
        self.revision.unlink()
        self.stage()
        roles = self.revision / "agents"
        roles.rename(self.root / "roles")
        roles.symlink_to(self.root / "roles")
        self.assertNotEqual(0, self.invoke("verify")[0])
        self.assertEqual(self.files[ROLE], (self.root / "roles" / Path(ROLE).name).read_bytes())

    def test_external_hard_link_to_the_unchanged_role_invalidates_verification(self):
        self.stage()
        self.verify()
        external = self.root / "external-role"
        os.link(self.revision / ROLE, external)
        self.assertNotEqual(0, self.invoke("verify")[0])
        external.unlink()
        self.verify()

    @fixture_deadline()
    def test_foreign_owner_is_refused_on_each_kind_of_verified_entry(self):
        self.stage()
        commit = Commit(self.source, self.pin)
        actual_fstat = os.fstat
        with open_fd(self.revision, DIRECTORY) as dest:
            for name in (".", "agents", ROLE, RUNNER, LINK_NAME):
                entry = (self.revision / name).lstat()

                def foreign_owner(fd):
                    info = actual_fstat(fd)
                    if not os.path.samestat(info, entry):
                        return info
                    fields = list(info)
                    fields[stat.ST_UID] = os.getuid() + 1
                    return os.stat_result(fields)

                with self.subTest(path=name), patch.object(os, "fstat", foreign_owner), self.assertRaises(ValueError):
                    verify(commit, self.pin, dest, Path("."))
        self.verify()

    def test_compatibility_link_must_have_only_one_name(self):
        self.stage()
        link = self.revision / LINK_NAME
        alias = self.root / "external-link"
        os.link(link, alias, follow_symlinks=False)
        try:
            self.assertEqual(link.lstat().st_nlink, 2)
            self.assertNotEqual(0, self.invoke("verify")[0])
        finally:
            alias.unlink()
        self.verify()

    @unittest.skipUnless(sys.platform == "darwin", "macOS supports changing symlink permissions")
    def test_compatibility_link_mode_is_verified_independently_of_its_target(self):
        self.stage()
        link = self.revision / LINK_NAME
        self.assertEqual(stat.S_IMODE(link.lstat().st_mode), 0o700)
        os.chmod(link, 0o755, follow_symlinks=False)
        try:
            self.assertEqual(stat.S_IMODE(link.stat().st_mode), 0o644)
            self.assertNotEqual(0, self.invoke("verify")[0])
        finally:
            os.chmod(link, 0o700, follow_symlinks=False)
        self.verify()

    def assert_directory_mode_checked(self, directory):
        self.stage()
        directory.chmod(0o755)
        try:
            self.assertNotEqual(0, self.invoke("verify")[0])
        finally:
            directory.chmod(0o700)
        self.verify()

    def test_revision_mode_is_verified(self):
        self.assert_directory_mode_checked(self.revision)

    def test_nested_directory_mode_is_verified(self):
        self.assert_directory_mode_checked(self.revision / "agents")

    @unittest.skipIf(os.geteuid() == 0, "root bypasses directory read permissions")
    def test_stage_and_verify_through_a_search_only_ancestor(self):
        private = self.operator / "revisions"
        private.mkdir(mode=0o700)
        self.addCleanup(self.operator.chmod, 0o700)
        self.operator.chmod(0o111)
        with self.assertRaises(PermissionError):
            os.listdir(self.operator)
        for action in ("stage", "verify"):
            code, error = self.invoke(action, operator=private)
            self.assertEqual(0, code, error)

    def test_operator_must_be_private_and_outside_worktrees(self):
        self.operator.chmod(0o755)
        nested = self.source / "operator"
        nested.mkdir(mode=0o700)
        sibling = self.root / "other-project"
        self.git("init", "-q", "--template=", str(sibling))
        private = sibling / "operator"
        private.mkdir(mode=0o700)
        for target in (self.operator, nested, private):
            self.assertNotEqual(0, self.invoke("stage", operator=target)[0])
            self.assertEqual([], os.listdir(target))

    @fixture_deadline()
    def test_stage_and_verify_refuse_an_indeterminate_ancestor_marker(self):
        self.stage()
        fresh = self.root / "fresh"
        fresh.mkdir(mode=0o700)
        self.addCleanup(os.umask, os.umask(0o077))
        for action, target, number in (("stage", fresh, errno.EACCES), ("verify", self.operator, errno.EIO)):
            argv = [str(COMMAND), action, str(self.source), self.pin, str(target)]
            with self.subTest(action=action), chdir(self.home), patch.object(sys, "argv", argv):
                with failed_marker_lookup(self.root, number), self.assertRaises(OSError) as refused:
                    main()
                self.assertEqual(number, refused.exception.errno)
        self.assertEqual([], os.listdir(fresh))
        self.verify()

    def test_dangling_ancestor_marker_blocks_both_commands(self):
        self.stage()
        marker = self.root / ".git"
        marker.symlink_to("missing")
        for action in ("stage", "verify"):
            code, error = self.invoke(action)
            self.assertNotEqual(0, code)
            self.assertIn("outside worktrees", error)
        marker.unlink()
        self.verify()

    @contextmanager
    def macos_acl(self, path, rights):
        chmod = ["/bin/chmod", "-h"]
        subprocess.run([*chmod, "+a", "everyone allow " + rights, path], env=self.env, check=True,
                       timeout=FIXTURE_TIMEOUT)
        try:
            yield
        finally:
            subprocess.run([*chmod, "-N", path], env=self.env, check=True, timeout=FIXTURE_TIMEOUT)

    @unittest.skipUnless(sys.platform == "darwin", "macOS extended ACLs")
    def test_operator_acl_refuses_stage_and_verify_despite_private_mode(self):
        self.stage()
        (self.source / ROLE).write_text("new role")
        second = self.commit()
        with self.macos_acl(self.operator, "list,search,add_file"):
            self.assertEqual(0o700, self.operator.stat().st_mode & 0o7777)
            for action, pin in (("stage", second), ("verify", self.pin)):
                with self.subTest(action=action):
                    self.assertNotEqual(0, self.invoke(action, pin)[0])
        self.assertEqual([self.pin], os.listdir(self.operator))
        self.stage(second)
        self.verify(second)
        self.verify()

    @unittest.skipUnless(sys.platform == "darwin", "macOS extended ACLs")
    def test_verifier_refuses_acls_on_revision_and_payload(self):
        self.stage()
        for path, rights in ((self.revision, "add_file"), (self.revision / "agents", "add_file"),
                             (self.revision / ROLE, "write"), (self.revision / LINK_NAME, "writesecurity")):
            with self.subTest(path=path):
                with self.macos_acl(path, rights):
                    self.assertNotEqual(0, self.invoke("verify")[0])
                self.verify()

    def test_pending_export_cannot_receive_another_revision(self):
        self.stage()
        pending = self.operator / ".stage-pending"
        self.revision.rename(pending)
        for target in (pending, pending / "agents"):
            with self.subTest(target=target):
                self.assertNotEqual(0, self.invoke("stage", operator=target)[0])
        with chdir(self.operator):
            publish(pending.name, self.pin)
        self.verify()

    def test_retained_revision_and_its_children_cannot_be_operator_directories(self):
        with self.start("stage") as process:
            output, error = process.communicate(timeout=FIXTURE_TIMEOUT)
            self.assertEqual(0, process.returncode, error)
        retained = Path(output.strip())
        self.assertEqual(self.revision, retained)
        (self.source / ROLE).write_text("second revision")
        second = self.commit()
        for target in (retained, retained / "agents"):
            with self.subTest(target=target):
                self.assertNotEqual(0, self.invoke("stage", second, operator=target)[0])
                self.verify()
        self.stage(second)
        self.verify(second)
        self.verify()

    def test_rejects_refs_abbreviations_and_full_noncommit_ids(self):
        for value in ("HEAD", self.pin[:12], self.git("rev-parse", "HEAD^{tree}")):
            for action in ("stage", "verify"):
                self.assertNotEqual(0, self.invoke(action, value)[0])
        self.assertEqual([], os.listdir(self.operator))

    def test_replacement_ref_cannot_change_the_selected_revision(self):
        (self.source / ROLE).write_text("replacement")
        second = self.commit()
        self.git("replace", self.pin, second)
        self.stage()
        self.assertEqual(self.files[ROLE], (self.revision / ROLE).read_bytes())
        self.verify()

    def test_committed_operator_settings_cannot_enter_the_artifact(self):
        for name in ("settings.json", "agentic-run.local.json", ".credentials.json", ".pi/agent/auth.json",
                     "history.jsonl", "projects/sample/transcript.jsonl", "sessions/session.json",
                     "file-history/entry", "plugins/installed.json", "cache/entry", "state/run.log",
                     "scheduled-tasks/job.json", ".claude.json"):
            with self.subTest(path=name):
                local = self.source / name
                local.parent.mkdir(exist_ok=True, parents=True)
                local.write_text("fixture")
                self.assertNotEqual(0, self.invoke("stage", self.commit())[0])
                local.unlink()
        self.assertEqual([], os.listdir(self.operator))

    def test_sign_in_files_beside_pi_settings_are_refused(self):
        self.assert_operator_files_refused([Path(PI).with_name(name) for name in ("auth.json", ".credentials.json")])

    def test_nested_operator_settings_and_state_are_refused(self):
        self.assert_operator_files_refused([
            "skills/agentic-run/.claude/settings.local.json",
            "agents/settings.local.json",
            "agents/settings.json",
            "skills/agentic-run/pi/SETTINGS.local.JSON",
            "skills/agentic-run/pi/agentic-run.local.json",
            "agents/.claude.json",
            "agents/.codex/config.toml",
            "agents/state/run.log",
        ])

    def test_gemini_profiles_are_refused_at_root_and_nested_with_mixed_case(self):
        self.assert_operator_files_refused([
            ".gemini/config/hooks.json",
            "skills/agentic-run/.GeMiNi/antigravity-cli/last_check.timestamp",
        ])

    def test_committed_credential_locations_are_refused(self):
        self.assert_operator_files_refused([
            ".netrc",
            ".config/gitlab-token",
            "skills/agentic-run/.NeTrC",
            "skills/agentic-run/scripts/.CoNfIg/GitLab-ToKen",
            "skills/agentic-run/pi/.ssh/id_ed25519",
            "skills/agentic-run/scripts/samples/account-backup.json",
        ])

    def assert_operator_files_refused(self, paths):
        self.stage()
        for relative in paths:
            with self.subTest(path=relative):
                local = self.source / relative
                local.parent.mkdir(exist_ok=True, parents=True)
                local.write_text("{}")
                pin = self.commit()
                local.unlink()
                candidate = self.operator / pin
                with self.subTest(action="verify"):
                    shutil.copytree(self.revision, candidate, symlinks=True)
                    entry = candidate / relative
                    for parent in reversed(Path(relative).parents):
                        (candidate / parent).mkdir(mode=0o700, exist_ok=True)
                    entry.write_text("{}")
                    entry.chmod(0o644)
                    self.assertNotEqual(0, self.invoke("verify", pin)[0])
                shutil.rmtree(candidate)
                self.verify()
                with self.subTest(action="stage"):
                    self.assertNotEqual(0, self.invoke("stage", pin)[0])
                    self.assertFalse(candidate.exists())

    def test_pi_settings_exception_requires_a_regular_file(self):
        settings = self.source / PI
        settings.unlink()
        settings.mkdir()
        (settings / "entry").write_text("{}")
        self.assertNotEqual(0, self.invoke("stage", self.commit())[0])
        self.assertEqual([], os.listdir(self.operator))

    def test_additional_source_link_to_the_approved_target_is_refused(self):
        for alias in (self.source / "README.md", self.source / "policy-alias", self.source / "agents" / LINK_NAME):
            with self.subTest(alias=alias):
                (alias.parent / "AGENTS.md").write_bytes(self.files["AGENTS.md"])
                alias.symlink_to("AGENTS.md")
                self.assertNotEqual(0, self.invoke("stage", self.commit())[0])
                self.assertEqual([], os.listdir(self.operator))
                alias.unlink()

    def test_unapproved_source_entries_never_publish(self):
        link = self.source / LINK_NAME
        link.unlink()
        link.symlink_to("../source/AGENTS.md")
        self.assertNotEqual(0, self.invoke("stage", self.commit())[0])
        link.unlink()
        link.symlink_to("AGENTS.md")
        policy = self.source / "AGENTS.md"
        policy.unlink()
        policy.symlink_to(ROLE)
        self.assertNotEqual(0, self.invoke("stage", self.commit())[0])
        policy.unlink()
        policy.write_bytes(self.files["AGENTS.md"])
        self.git("add", ".")
        self.git("update-index", "--add", "--cacheinfo", "160000," + self.pin + ",README.md")
        self.git("commit", "-qm", "Gitlink fixture")
        self.assertNotEqual(0, self.invoke("stage", self.git("rev-parse", "HEAD"))[0])
        self.assertEqual([], os.listdir(self.operator))

    def test_collision_preserves_even_an_empty_existing_destination(self):
        self.revision.mkdir()
        inode = self.revision.stat().st_ino
        self.assertNotEqual(0, self.invoke("stage")[0])
        self.assertEqual(inode, self.revision.stat().st_ino)
        self.assertEqual([], os.listdir(self.revision))

    def test_publish_preserves_an_empty_destination_created_after_export(self):
        completed = self.operator / ".stage-completed"
        completed.mkdir()
        (completed / "AGENTS.md").write_bytes(self.files["AGENTS.md"])
        self.revision.mkdir()
        inode = self.revision.stat().st_ino
        with chdir(self.operator), self.assertRaises(FileExistsError):
            publish(completed.name, self.pin)
        self.assertEqual(inode, self.revision.stat().st_ino)
        self.assertEqual([], os.listdir(self.revision))
        self.assertEqual(self.files["AGENTS.md"], (completed / "AGENTS.md").read_bytes())

    def test_interrupted_and_competing_exports_preserve_both_revisions(self):
        self.stage()
        (self.source / "README.md").write_bytes(b"x" * 8192)
        second = self.commit()

        def interrupt_write():
            resource.setrlimit(resource.RLIMIT_FSIZE, (4096, 4096))

        self.assertNotEqual(0, self.invoke("stage", second, preexec_fn=interrupt_write)[0])
        self.assertFalse((self.operator / second).exists())
        self.verify()
        self.assert_competing_stages(second)
        self.verify(second)
        self.verify()
        self.assertEqual({self.pin, second}, set(os.listdir(self.operator)))

    def assert_competing_stages(self, pin):
        deadline = monotonic() + FIXTURE_TIMEOUT
        with self.start("stage", pin, deadline=deadline) as first, self.start("stage", pin, deadline=deadline) as rival:
            for process in (first, rival):
                process.communicate(timeout=FIXTURE_TIMEOUT)
            self.assertEqual([0, 1], sorted([first.returncode, rival.returncode]))

    def test_timeout_stops_waiting_git_even_after_the_cli_exits(self):
        deadline = monotonic() + FIXTURE_TIMEOUT
        helper = self.home / "wait_for_git.py"
        helper.write_text(
            "import os, subprocess, sys, time\n"
            "fd = int(sys.argv[3])\n"
            "git = subprocess.Popen(['git', 'cat-file', '--batch-check'], cwd=sys.argv[2], stdin=fd, stdout=fd)\n"
            "os.close(fd)\n"
            "if sys.argv[1] == 'wait':\n"
            "    git.wait(timeout=max(0, float(sys.argv[4]) - time.monotonic()))\n"
        )
        for leader in ("wait", "exit"):
            client, peer = socket.socketpair()
            with self.subTest(leader=leader), client, peer, client.makefile("rb", buffering=0) as replies:
                fd = peer.fileno()
                with patch(__name__ + ".COMMAND", helper), self.assertRaises(subprocess.TimeoutExpired) as caught:
                    with self.start(leader, str(fd), str(deadline - REAP_RESERVE), deadline=deadline,
                                    pass_fds=(fd,)) as process:
                        peer.close()
                        client.settimeout(work_timeout(deadline))
                        client.sendall(b"unknown\n")
                        expected = b"unknown missing\n"
                        answer = bytearray()
                        while len(answer) < len(expected):
                            client.settimeout(work_timeout(deadline))
                            fragment = replies.read(len(expected) - len(answer))
                            self.assertTrue(fragment, "Git closed the socket during the handshake")
                            answer.extend(fragment)
                        self.assertEqual(expected, answer)
                        if leader == "exit":
                            self.assertEqual(0, process.wait(timeout=work_timeout(deadline)))
                        process.communicate(timeout=0)
                self.assertEqual(process.args, caught.exception.cmd)
                self.assertEqual(0, caught.exception.timeout)
                if not select.select([client], [], [], min(REAP_RESERVE, remaining(deadline)))[0]:
                    client.shutdown(socket.SHUT_WR)
                    self.fail("Git survived the staging timeout")
                client.settimeout(remaining(deadline))
                self.assertEqual(b"", replies.read(1))

    def test_competition_reaps_started_children_and_propagates_failures(self):
        timeout = subprocess.TimeoutExpired("stage", 10)
        initialize = subprocess.Popen.__init__
        wait = subprocess.Popen.wait
        for failure in (OSError("cannot start rival"), timeout, ValueError("cannot read output"), KeyboardInterrupt()):
            with self.subTest(failure=failure), ExitStack() as cleanup:
                partial_start = isinstance(failure, OSError)
                started = []
                reaped = []

                def launch(child, args, **options):
                    if args[0] != sys.executable:
                        return initialize(child, args, **options)
                    if started and partial_start:
                        raise failure
                    initialize(child, ["/bin/cat"], stdin=subprocess.PIPE, **options)
                    cleanup.callback(child.wait, timeout=FIXTURE_TIMEOUT)
                    cleanup.enter_context(child.stdin)
                    started.append(child)

                def observe(child, input=None, timeout=None):
                    self.assertEqual(2, len(started))
                    self.assertIs(started[0], child)
                    self.assertTrue(timeout is not None and 0 < timeout <= FIXTURE_TIMEOUT)
                    raise failure

                def collect(child, timeout=None):
                    if child in started:
                        self.assertTrue(timeout is not None and 0 < timeout <= FIXTURE_TIMEOUT)
                        reaped.append(child)
                    return wait(child, timeout)

                with patch.object(subprocess.Popen, "__init__", launch), patch.object(subprocess.Popen, "wait", collect), \
                        patch.object(subprocess.Popen, "communicate", observe):
                    with self.assertRaises(type(failure)) as caught:
                        self.assert_competing_stages(self.pin)
                self.assertIs(failure, caught.exception)
                self.assertEqual(1 if partial_start else 2, len(started))
                self.assertCountEqual(started, reaped)
                for child in started:
                    self.assertEqual(-signal.SIGKILL, child.returncode)
                    self.assertTrue(child.stdout.closed and child.stderr.closed)


class FixtureDeadlines(unittest.TestCase):
    def test_stalled_handshake_preserves_the_cleanup_second_and_reaps_both_children(self):
        case = FactoryStaging("test_timeout_stops_waiting_git_even_after_the_cli_exits")
        self.addCleanup(case.doCleanups)
        case.setUp()
        clock = Mock(return_value=monotonic())
        started = []
        reaped = []
        send_budgets = []
        initialize = subprocess.Popen.__init__
        wait = subprocess.Popen.wait
        sendall = socket.socket.sendall
        recv_into = socket.socket.recv_into
        stalled = TimeoutError("Git did not answer the handshake")

        def launch(child, *args, **options):
            initialize(child, *args, **options)
            started.append(child)
            clock.return_value += 1

        def send(client, query):
            send_budgets.append(client.gettimeout())
            sendall(client, query)
            clock.return_value += 1

        def stall(client, buffer):
            if len(buffer) == len(b"unknown missing\n"):
                self.assertEqual(6, client.gettimeout())
                received = recv_into(client, buffer, 1)
                clock.return_value += 1
                return received
            self.assertEqual(5, client.gettimeout())
            clock.return_value += client.gettimeout()
            raise stalled

        def reap(child, timeout=None):
            reaped.append((child, timeout))
            return wait(child, timeout)

        with patch(__name__ + ".monotonic", clock), patch.object(subprocess.Popen, "__init__", launch), \
                patch.object(subprocess.Popen, "wait", reap), \
                patch.object(socket.socket, "sendall", send), patch.object(socket.socket, "recv_into", stall):
            with self.assertRaises(TimeoutError) as caught:
                case.test_timeout_stops_waiting_git_even_after_the_cli_exits()
        self.assertIs(stalled, caught.exception)
        self.assertEqual([7], send_budgets)
        self.assertEqual(2, len(started))
        self.assertCountEqual([(child, 1) for child in started], reaped)
        for child in started:
            self.assertIsNotNone(child.returncode)

    def test_nested_git_timeout_fails_each_case_and_reaps_with_the_remaining_budget(self):
        communicate = subprocess.Popen.communicate
        wait = subprocess.Popen.wait
        for name in ("test_foreign_owner_is_refused_on_each_kind_of_verified_entry",
                     "test_stage_and_verify_refuse_an_indeterminate_ancestor_marker"):
            with self.subTest(case=name):
                case = FactoryStaging(name)
                self.addCleanup(case.doCleanups)
                case.setUp()
                clock = Mock(return_value=0)
                budgets = []
                reap_budgets = []
                expired = subprocess.TimeoutExpired("git", FIXTURE_TIMEOUT)
                stalled = None

                def stall_second_git(child, input=None, timeout=None):
                    nonlocal stalled
                    if "--git-dir" in child.args:
                        budgets.append(timeout)
                        if len(budgets) == 2:
                            stalled = child
                            clock.return_value = FIXTURE_TIMEOUT - 0.5
                            raise expired
                        clock.return_value += 2
                    return communicate(child, input, timeout)

                def observe_reap(child, timeout=None):
                    if child is stalled:
                        reap_budgets.append(timeout)
                    return wait(child, timeout)

                with patch(__name__ + ".monotonic", clock), patch.object(subprocess.Popen, "wait", observe_reap), \
                        patch.object(subprocess.Popen, "communicate", stall_second_git):
                    with self.assertRaises(subprocess.TimeoutExpired) as caught:
                        getattr(case, name)()
                self.assertIs(expired, caught.exception)
                self.assertIsNotNone(budgets[0], "first nested Git call has no deadline")
                self.assertGreater(budgets[0], 2)
                self.assertLess(budgets[0], FIXTURE_TIMEOUT, "cleanup needs time inside the deadline")
                self.assertEqual(budgets[0] - 2, budgets[1])
                self.assertTrue(reap_budgets)
                self.assertTrue(all(budget is not None and 0 < budget <= 0.5 for budget in reap_budgets))
                self.assertIsNotNone(stalled.returncode)
                self.assertTrue(stalled.stdout.closed and stalled.stderr.closed)


if __name__ == "__main__":
    unittest.main()
