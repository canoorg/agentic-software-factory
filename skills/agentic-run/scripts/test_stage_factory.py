from contextlib import ExitStack, chdir, contextmanager
import errno
from io import BytesIO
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

import stage_factory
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
        if path == ".git" and os.path.samestat(os.fstat(kwargs["dir_fd"]), directory.stat()):
            raise OSError(number, os.strerror(number), path)
        return original(path, **kwargs)

    with patch.object(os, "lstat", lstat):
        yield


@contextmanager
def case_alias(parent, alias):
    if alias.exists():
        yield
        return
    lookup = Path.stat

    def case_lookup(path, **options):
        if path.is_relative_to(alias):
            path = parent / path.relative_to(alias)
        return lookup(path, **options)

    open_directory = os.open

    def case_open(path, *args, **options):
        spelling = Path(path)
        if spelling.is_relative_to(alias):
            path = parent / spelling.relative_to(alias)
        elif spelling == Path(alias.name) and options.get("dir_fd") is not None:
            if os.path.samestat(os.fstat(options["dir_fd"]), parent.parent.stat()):
                path = parent.name
        return open_directory(path, *args, **options)

    with patch.object(Path, "stat", case_lookup), patch.object(os, "open", case_open):
        yield


ROOT_MOUNT = b"36 25 8:1 / / rw,relatime shared:1 - ext4 /dev/sda1 rw\n"


@contextmanager
def linux_mounts(data):
    with patch.object(stage_factory, "MOUNTINFO") as mountinfo:
        mountinfo.open.side_effect = lambda mode: BytesIO(data)
        yield mountinfo


LINUX_SAMPLE_2026_12_30 = b"""146 135 0:52 /fixture /fixture ro,nosuid,nodev,relatime - fakeowner redacted redacted
144 135 0:52 /fixture/.factory-admission /alias ro,nosuid,nodev,relatime - fakeowner redacted redacted
147 135 0:52 /fixture/safe /ordinary ro,nosuid,nodev,relatime - fakeowner redacted redacted
149 135 0:52 /fixture/272060eeb1eddeb1487e45e20c058cfe4146a9f1 /retained ro,nosuid,nodev,relatime - fakeowner redacted redacted
148 135 0:52 /fixture/.stage-pending-export /pending ro,nosuid,nodev,relatime - fakeowner redacted redacted
145 135 0:52 /fixture/source/private /disguised ro,nosuid,nodev,relatime - fakeowner redacted redacted
"""
SAMPLE_NAMESPACE = b"135 1 0:51 / / ro - tmpfs redacted ro\n" + LINUX_SAMPLE_2026_12_30


DESCRIPTOR_SAMPLE_2026_12_30 = {
    "/fixture": (177, 50, 10),
    "/alias": (175, 50, 11),
    "/ordinary": (178, 50, 12),
    "/retained": (180, 50, 13),
    "/pending": (179, 50, 14),
    "/disguised": (176, 50, 15),
}


class LinuxDescriptorSample:
    def __init__(self, *, visible_root=True):
        self.records = b"135 1 0:51 / / ro - tmpfs redacted ro\n"
        rows = LINUX_SAMPLE_2026_12_30.splitlines(keepends=True)
        for identifier, row in zip((177, 175, 178, 180, 179, 176), rows, strict=True):
            self.records += str(identifier).encode() + b" " + row.split(b" ", 1)[1]
        self.nodes = {**DESCRIPTOR_SAMPLE_2026_12_30, "/": (135, 51, 1), "/fixture/source": (177, 50, 16),
                      "/fixture/.factory-admission": (177, 50, 11), "/fixture/safe": (177, 50, 12),
                      "/fixture/272060eeb1eddeb1487e45e20c058cfe4146a9f1": (177, 50, 13),
                      "/fixture/.stage-pending-export": (177, 50, 14), "/fixture/source/private": (177, 50, 15)}
        if visible_root:
            self.records += b"190 135 0:52 / /volume ro - fakeowner redacted ro\n"
            self.nodes.update({"/volume" + path: (190, minor, inode)
                               for path, (number, minor, inode) in self.nodes.items() if number == 177})
            self.nodes["/volume"] = 190, 50, 1
        self.git_markers = set()
        self.opened = {}
        self.next_fd = 20

    def open(self, path, flags, dir_fd=None):
        name = os.fspath(path)
        if name not in self.nodes:
            raise FileNotFoundError(name)
        self.next_fd += 1
        self.opened[self.next_fd] = name, self.nodes[name]
        return self.next_fd

    @staticmethod
    def metadata(node):
        _, minor, inode = node
        return os.stat_result((stat.S_IFDIR | 0o700, inode, os.makedev(0, minor), 1, 0, 0, 0, 0, 0, 0))

    def check(self, operator="/ordinary", source="/fixture/source"):
        def link(path):
            return self.opened[int(Path(path).name)][0]

        def fdinfo(path):
            identifier = self.opened[int(path.name)][1][0]
            return f"pos:\t0\nflags:\t0100000\nmnt_id:\t{identifier}\n".encode()

        def marker(name, *, dir_fd):
            if name != ".git":
                raise AssertionError(name)
            if self.opened[dir_fd][0] not in self.git_markers:
                raise FileNotFoundError(name)
            return self.metadata((135, 51, 101))

        with ExitStack() as stack:
            stack.enter_context(patch.object(os, "lstat", marker))
            stack.enter_context(linux_mounts(self.records))
            for name, function in (("open", self.open), ("close", self.opened.pop), ("readlink", link),
                                   ("fstat", lambda fd: self.metadata(self.opened[fd][1])),
                                   ("stat", lambda path: self.metadata(self.nodes[os.fspath(path)]))):
                stack.enter_context(patch.object(os, name, function))
            stack.enter_context(patch.object(Path, "read_bytes", fdinfo))
            with open_fd(operator, DIRECTORY) as fd:
                stage_factory.require_linux_directories(Path(operator), fd, Path(source), DIRECTORY)


def check_layout(records, operator, source=(146, "0:52", "/fixture/source")):
    with linux_mounts(records):
        mounts = stage_factory.read_mounts()
        stage_factory.require_mount_layout(mounts, operator, source, lambda identifier, path: mounts[identifier].device)


@contextmanager
def bound_directory(target, backing, alias=None, *, device="8:1", storage=None):
    backing_names = {}

    @contextmanager
    def open_bound_view(name, flags, parent=None):
        path = Path(name)
        views = [(target, 41), (backing, 36)]
        if alias is not None:
            views.append((alias, 42))
        for view, identifier in views:
            if parent is not None or not path.is_relative_to(view):
                continue
            with open_fd((storage or target) / path.relative_to(view), flags) as fd:
                backing_names[fd] = identifier, device, os.fspath(path)
                try:
                    yield fd
                finally:
                    del backing_names[fd]
            return
        with open_fd(name, flags, parent) as fd:
            yield fd

    def escaped(path):
        return os.fsencode(path).replace(b"\\", br"\134").replace(b" ", br"\040")

    def evidence(fd):
        if fd in backing_names:
            return backing_names[fd]
        if sys.platform == "darwin":
            import fcntl
            path = os.fsdecode(fcntl.fcntl(fd, fcntl.F_GETPATH, bytes(1024)).split(b"\0")[0])
        else:
            path = os.readlink(f"/proc/self/fd/{fd}")
        return (41, device, path) if Path(path).is_relative_to(target) else (36, "8:1", path)

    record = b"41 36 " + device.encode() + b" " + escaped(backing) + b" " + escaped(target) + b" rw - ext4 /dev/sda1 rw\n"
    if alias is not None:
        record += b"42 36 8:1 " + escaped(backing) + b" " + escaped(alias) + b" rw - ext4 /dev/sda1 rw\n"
    with (linux_mounts(ROOT_MOUNT + record) as mountinfo, patch.object(stage_factory, "descriptor_mount", evidence),
          patch.object(stage_factory, "open_fd", open_bound_view)):
        yield mountinfo


class ReadOnlyChecks(unittest.TestCase):
    def test_partial_backing_filesystem_requires_a_verified_parent_view(self):
        for filesystem in (b"ext4", b"tmpfs", b"overlay"):
            sample = LinuxDescriptorSample(visible_root=False)
            sample.records = sample.records.replace(b"fakeowner", filesystem)
            with self.subTest(filesystem=filesystem), self.assertRaisesRegex(ValueError, "backing ancestry"):
                sample.check()

    def test_an_alias_with_a_hidden_backing_parent_closes_an_otherwise_visible_sibling(self):
        sample = LinuxDescriptorSample()
        sample.check()
        sample.records += (b"181 135 0:53 /inner /bridge ro - tmpfs redacted ro\n"
                           b"183 181 0:52 /fixture/safe /bridge/slot ro - fakeowner redacted ro\n")
        sample.nodes.update({"/bridge": (181, 54, 20), "/bridge/slot": (183, 50, 12)})
        with self.assertRaisesRegex(ValueError, "backing ancestry"):
            sample.check()

    def test_measured_stacked_sibling_and_missing_checkout_are_disjoint(self):
        sample = LinuxDescriptorSample()
        sample.check()
        sample.check(source="/fixture/missing")
        with self.assertRaisesRegex(ValueError, "contain the source"):
            sample.check(source="/fixture/safe/missing")

    def test_measured_aliases_keep_their_backing_ancestry(self):
        sample = LinuxDescriptorSample()
        for operator, diagnostic in (("/alias", "Reserved admission"), ("/retained", "outside revision"),
                                     ("/pending", "outside revision"), ("/disguised", "outside the source")):
            with self.subTest(operator=operator), self.assertRaisesRegex(ValueError, diagnostic):
                sample.check(operator)
        with self.assertRaisesRegex(ValueError, "contain the source"):
            sample.check("/fixture/source", "/disguised")

    def test_reciprocal_mount_under_checkout_refuses_both_directions(self):
        sample = LinuxDescriptorSample()
        sample.records += b"181 177 0:52 /fixture/safe /fixture/source/slot ro - fakeowner redacted ro\n"
        sample.nodes["/fixture/source/slot"] = 181, 50, 12
        sample.nodes["/volume/fixture/source/slot"] = 190, 50, 17
        with self.assertRaisesRegex(ValueError, "outside the source"):
            sample.check()
        with self.assertRaisesRegex(ValueError, "contain the source"):
            sample.check("/fixture/source", "/ordinary")
        with self.assertRaisesRegex(ValueError, "contain the source"):
            sample.check("/fixture/source", "/ordinary/absent")
        sample.check(source="/fixture/missing")

    def test_git_marker_on_an_alias_of_a_masked_parent_stops_access(self):
        sample = LinuxDescriptorSample()
        sample.records += (b"181 135 0:53 /inner /bridge ro - tmpfs redacted ro\n"
                           b"182 135 0:53 / /project ro - tmpfs redacted ro\n"
                           b"183 181 0:52 /fixture/safe /bridge/slot ro - fakeowner redacted ro\n")
        sample.nodes.update({"/bridge": (181, 54, 20), "/project": (182, 54, 21),
                             "/project/inner": (182, 54, 20), "/project/inner/slot": (182, 54, 22),
                             "/bridge/slot": (183, 50, 12)})
        sample.check()
        for marker in ("/project", "/project/inner/slot"):
            sample.git_markers = {marker}
            with self.subTest(marker=marker), self.assertRaisesRegex(ValueError, "outside worktrees"):
                sample.check()

    def test_contradictory_backing_path_or_device_translation_stops_the_sibling(self):
        for witness in ((177, 50, 99), (178, 50, 12), (177, 49, 12)):
            sample = LinuxDescriptorSample()
            sample.nodes["/fixture/safe"] = witness
            with self.subTest(witness=witness), self.assertRaises(ValueError):
                sample.check()
        for record in (b"178 135 0:53 ", b"178 135 0:51 "):
            sample = LinuxDescriptorSample()
            sample.records = sample.records.replace(b"178 135 0:52 ", record)
            with self.subTest(record=record), self.assertRaises(ValueError):
                sample.check()

    def test_equal_device_numbers_still_require_the_same_backing_directory(self):
        sample = LinuxDescriptorSample()
        sample.records = sample.records.replace(b" 0:52 ", b" 0:50 ")
        sample.nodes["/fixture/safe"] = 177, 50, 99
        with self.assertRaises(ValueError):
            sample.check()

    def test_a_covering_mount_contradicts_the_backing_path_witness(self):
        sample = LinuxDescriptorSample()
        sample.records += b"181 177 0:53 / /fixture/safe ro - tmpfs redacted ro\n"
        with self.assertRaises(ValueError):
            sample.check()

    def test_one_mountinfo_device_cannot_identify_two_backing_devices(self):
        sample = LinuxDescriptorSample()
        sample.records += b"181 135 0:52 /elsewhere /checkout ro - fakeowner redacted ro\n"
        sample.nodes["/checkout"] = 181, 49, 17
        with self.assertRaisesRegex(ValueError, "Ambiguous"):
            sample.check(source="/checkout")

    def test_replaced_backing_witness_is_refused_before_return(self):
        sample = LinuxDescriptorSample()
        open_directory = sample.open
        def reopen_replacement(path, flags, dir_fd=None):
            held_paths = [name for name, node in sample.opened.values()]
            if os.fspath(path) == "/fixture/safe" and "/fixture/safe" in held_paths:
                sample.nodes["/fixture/safe"] = 177, 50, 99
            return open_directory(path, flags, dir_fd)

        with patch.object(sample, "open", reopen_replacement), self.assertRaises(ValueError):
            sample.check()

    def test_recorded_linux_mounts_refuse_protected_roots_and_allow_sibling(self):
        for mount, point, diagnostic in ((144, "/alias", "Reserved admission"),
                                         (149, "/retained", "outside revision"),
                                         (148, "/pending", "outside revision"),
                                         (145, "/disguised", "outside the source")):
            for suffix in ("", "/child"):
                with self.subTest(point=point, suffix=suffix), self.assertRaisesRegex(ValueError, diagnostic):
                    check_layout(SAMPLE_NAMESPACE, (mount, "0:52", point + suffix))
        check_layout(SAMPLE_NAMESPACE, (147, "0:52", "/ordinary"))
        with self.assertRaisesRegex(ValueError, "contain the source"):
            check_layout(SAMPLE_NAMESPACE, (146, "0:52", "/fixture/source"), (145, "0:52", "/disguised"))

    def test_nested_mount_keeps_covered_ancestry_in_both_directions(self):
        for parent, point, diagnostic in ((148, "/pending", "outside revision"),
                                          (145, "/disguised", "outside the source")):
            nested = point + "/neutral"
            records = SAMPLE_NAMESPACE + f"150 {parent} 0:53 / {nested} ro - tmpfs redacted ro\n".encode()
            with self.subTest(point=point), self.assertRaisesRegex(ValueError, diagnostic):
                check_layout(records, (150, "0:53", nested + "/child"))
            if parent == 145:
                with self.assertRaisesRegex(ValueError, "contain the source"):
                    check_layout(records, (146, "0:52", "/fixture/source"), (150, "0:53", nested))

    def test_mount_id_device_and_canonical_path_must_agree(self):
        ordinary = (147, "0:52", "/ordinary")
        for evidence in ((144, "0:52", "/ordinary"), (147, "0:99", "/ordinary"),
                         (404, "0:52", "/ordinary"), (147, "0:52", "/Ordinary")):
            with self.subTest(evidence=evidence), self.assertRaises(ValueError):
                check_layout(SAMPLE_NAMESPACE, evidence)
        for record in (b"147 135 0:52 /other /elsewhere ro - tmpfs redacted ro\n",
                       b"150 135 0:52 /other /ordinary ro - tmpfs redacted ro\n"):
            with self.subTest(record=record), self.assertRaises(ValueError):
                check_layout(SAMPLE_NAMESPACE + record, ordinary)
        for original, mixed in ((b".stage-pending", b".StAgE-Pending"),
                                (b"272060eeb1", b"272060EEB1")):
            with self.assertRaisesRegex(ValueError, "outside revision"):
                check_layout(SAMPLE_NAMESPACE.replace(original, mixed),
                             (148, "0:52", "/pending") if original.startswith(b".") else (149, "0:52", "/retained"))

    def test_hidden_git_directory_is_protected_like_the_visible_name(self):
        records = SAMPLE_NAMESPACE.replace(b"/fixture/safe ", b"/other/.GIT/private ")
        with self.assertRaisesRegex(ValueError, "outside worktrees"):
            check_layout(records, (147, "0:52", "/ordinary"))

    def test_descriptor_requires_one_mount_id_and_the_same_canonical_directory(self):
        with open_fd(COMMAND.parent, DIRECTORY) as fd:
            info = os.fstat(fd)
            device = f"{os.major(info.st_dev)}:{os.minor(info.st_dev)}"
            with patch.object(os, "readlink", return_value=str(COMMAND.parent)):
                for record in (b"", b"mnt_id: missing\n", b"mnt_id: 147\nmnt_id: 147\n"):
                    with self.subTest(record=record), patch.object(Path, "read_bytes", return_value=record):
                        with self.assertRaises(ValueError):
                            stage_factory.descriptor_mount(fd)
                with patch.object(Path, "read_bytes", return_value=b"pos:\t0\nflags:\t0100000\nmnt_id:\t147\n"):
                    self.assertEqual((147, device, str(COMMAND.parent)), stage_factory.descriptor_mount(fd))
            with patch.object(os, "readlink", return_value=str(COMMAND.parent.parent)):
                with patch.object(Path, "read_bytes", return_value=b"mnt_id: 147\n"), self.assertRaises(ValueError):
                    stage_factory.descriptor_mount(fd)

    def test_mount_record_cannot_claim_a_descendant_as_its_parent(self):
        with self.assertRaises(ValueError):
            check_layout(SAMPLE_NAMESPACE.replace(b"135 1 ", b"135 147 "), (147, "0:52", "/ordinary"))

    def test_linux_mount_roots_expose_hidden_control_components(self):
        operator = Path(r"/state space/back\slash")
        point = br" /state\040space/back\134slash rw - ext4 /dev/sda1 rw" + b"\n"
        for root in (b"/other/.factory-admission", br"/a\040b/.FACTORY-admission/private"):
            with self.subTest(root=root):
                data = ROOT_MOUNT + b"41 36 8:1 " + root + point
                source = (36, "8:1", "/source")
                with self.assertRaisesRegex(ValueError, "Reserved admission"):
                    check_layout(data, (41, "8:1", operator / "child"), source)
                check_layout(data, (36, "8:1", operator.parent / r"back\slash-old"), source)

    def test_linux_requires_unambiguous_mount_ancestry(self):
        bind = b"41 36 8:1 /ordinary /state rw - ext4 /dev/sda1 rw\n"
        source = (36, "8:1", "/source")
        check_layout(ROOT_MOUNT + bind, (41, "8:1", "/state/private"), source)
        nested = b"45 41 8:1 /safe /state/private rw - ext4 /dev/sda1 rw\n"
        check_layout(ROOT_MOUNT + bind + nested, (45, "8:1", "/state/private"), source)
        for data in (b"", bind, ROOT_MOUNT + bind + bind, ROOT_MOUNT + b"broken\n",
                     ROOT_MOUNT + bind.replace(b"41 36", b"41 99"),
                     ROOT_MOUNT + bind.replace(b"/state", br"/st\999ate")):
            with self.subTest(data=data), self.assertRaises(ValueError):
                check_layout(data, (41, "8:1", "/state/private"), source)

    def test_unavailable_linux_mounts_stop_access_but_macos_needs_no_proc(self):
        with patch.object(stage_factory, "MOUNTINFO") as mountinfo:
            mountinfo.open.side_effect = PermissionError
            with self.assertRaises(PermissionError):
                with open_fd(COMMAND.parent, DIRECTORY) as fd:
                    stage_factory.require_linux_directories(COMMAND.parent, fd, Path("/"), DIRECTORY)
        with patch.object(stage_factory, "MOUNTINFO", None):
            stage_factory.require_separate_operator(Path("/state"))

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

    def test_admission_distribution_requires_both_exact_regular_file_paths(self):
        scripts = Path("skills/agentic-run/scripts")
        for name in ("factory_admission.py", "test_factory_admission.py"):
            require_distribution_path(scripts / name, b"100644")
            for path, mode in ((scripts / name, b"040000"), (scripts / name.upper(), b"100644"),
                               (scripts / (name + ".bak"), b"100644"), (scripts.parent / name, b"100644")):
                with self.subTest(path=path, mode=mode), self.assertRaises(ValueError):
                    require_distribution_path(path, mode)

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

    def test_only_exact_admission_modules_stage_and_verify_as_files(self):
        scripts = Path(RUNNER).parent
        names = [scripts / name for name in ("factory_admission.py", "test_factory_admission.py")]
        for name in names:
            (self.source / name).write_bytes(b"fixture module")
        pin = self.commit()
        self.stage(pin)
        self.verify(pin)
        for name in names:
            entry = self.source / name
            self.assertEqual(b"fixture module", (self.operator / pin / name).read_bytes())
            near = entry.with_suffix(".py.bak")
            entry.rename(near)
            self.assertNotEqual(0, self.invoke("stage", self.commit())[0])
            near.rename(entry)
            entry.unlink()
            entry.mkdir()
            member = entry / "README.md"
            member.write_text("fixture")
            self.assertNotEqual(0, self.invoke("stage", self.commit())[0])
            member.unlink()
            entry.rmdir()
            entry.write_bytes(b"fixture module")
        self.verify(pin)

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

    def run_with_mount(self, action, name, target, backing, alias=None):
        argv = [str(COMMAND), action, str(self.source), self.pin, str(name)]
        with chdir(self.home), bound_directory(target, backing, alias), patch.object(sys, "argv", argv):
            with fixture_deadline(), patch("builtins.print"):
                main()

    def test_stage_and_verify_refuse_control_bound_under_another_parent(self):
        self.stage()
        fresh = self.root / "state"
        fresh.mkdir(mode=0o700)
        for action, target in (("stage", fresh), ("verify", self.operator)):
            with self.subTest(action=action), self.assertRaisesRegex(ValueError, "Reserved admission"):
                self.run_with_mount(action, target, target, self.root / ".factory-admission")
        self.assertEqual([], list(fresh.iterdir()))
        self.verify()

    def test_stage_and_verify_check_backing_directories_before_access(self):
        self.stage()
        target = self.root / "MountPoint"
        target.mkdir(mode=0o700)
        alternate = target.with_name("mountpoint")
        self.addCleanup(os.umask, os.umask(0o077))
        with case_alias(target, alternate):
            for backing, diagnostic in ((self.revision, "outside revision"),
                                        (self.operator / ".stage-pending-export", "outside revision"),
                                        (self.source / "private", "outside the source")):
                for name in (target, alternate):
                    for action in ("stage", "verify"):
                        with self.subTest(backing=backing, name=name, action=action):
                            with self.assertRaisesRegex(ValueError, diagnostic):
                                self.run_with_mount(action, name, target, backing)
            self.assertEqual([], list(target.iterdir()))
            self.verify()
            for action in ("stage", "verify"):
                self.run_with_mount(action, alternate, target, self.root / "safe")

    def test_partial_backing_tree_refuses_stage_and_verify_before_access(self):
        self.addCleanup(os.umask, os.umask(0o077))
        self.stage()
        fresh = self.root / "fresh"
        fresh.mkdir(mode=0o700)
        for action, target in (("stage", fresh), ("verify", self.operator)):
            argv = [str(COMMAND), action, str(self.source), self.pin, str(target)]
            with (chdir(self.home), bound_directory(target, self.root / "hidden" / "child", device="8:2"),
                  patch.object(sys, "argv", argv), fixture_deadline(), patch("builtins.print")):
                with self.assertRaisesRegex(ValueError, "backing ancestry"):
                    main()
        self.assertEqual([], list(fresh.iterdir()))
        self.verify()

    def test_stage_and_verify_check_git_markers_of_other_backing_worktrees(self):
        self.stage()
        fresh = self.root / "fresh"
        fresh.mkdir(mode=0o700)
        worktree = self.root / "other-project"
        worktree.mkdir()
        (worktree / ".git").touch()
        for action, target in (("stage", fresh), ("verify", self.operator)):
            with self.subTest(action=action), self.assertRaisesRegex(ValueError, "outside worktrees"):
                self.run_with_mount(action, target, target, worktree / "ordinary")
            with self.subTest(action=action), self.assertRaisesRegex(ValueError, "outside the source"):
                self.run_with_mount(action, target, target, self.root / "safe", self.source / "slot")
        self.assertEqual([], list(fresh.iterdir()))
        self.verify()

    def test_reserved_operator_components_block_stage_and_verify(self):
        for name in (".factory-admission", ".FACTORY-Admission"):
            control = self.root / name
            control.mkdir(mode=0o700, exist_ok=True)
            nested = control / "private"
            nested.mkdir(mode=0o700, exist_ok=True)
            for target in (control, nested):
                for action in ("stage", "verify"):
                    with self.subTest(target=target, action=action):
                        code, error = self.invoke(action, operator=target)
                        self.assertNotEqual(0, code)
                        self.assertIn("Reserved admission directory", error)
            self.assertEqual([nested], list(control.iterdir()))
            self.assertEqual([], list(nested.iterdir()))
        sibling = self.root / ".factory-admission-old"
        sibling.mkdir(mode=0o700)
        for action in ("stage", "verify"):
            code, error = self.invoke(action, operator=sibling)
            self.assertEqual(0, code, error)

    def test_case_alias_of_operator_cannot_contain_checkout(self):
        parent = self.root / "Factory"
        parent.mkdir(mode=0o700)
        checkout = self.source.rename(parent / "checkout")
        alias = self.root / "factory"
        sibling = self.root / "Factory-other"
        sibling.mkdir(mode=0o700)
        with chdir(self.home), case_alias(parent, alias):
            with self.assertRaises(ValueError):
                enter_operator(parent, alias / checkout.name)
            with self.assertRaises(ValueError):
                enter_operator(parent, alias)
            enter_operator(sibling, alias / checkout.name)
            self.assertTrue(Path.cwd().samefile(sibling))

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
