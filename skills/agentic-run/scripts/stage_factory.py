"""Stage or verify the committed files of a trusted local Factory worktree."""

import argparse
from contextlib import ExitStack, contextmanager
import ctypes
import errno
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile
from time import monotonic
from typing import NamedTuple


LINK_NAME = "PRINCIPLES.md"
COMMIT_ID = re.compile(r"[a-f0-9]{40}|[a-f0-9]{64}")
DIRECTORY = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
LIBC = ctypes.CDLL(None, use_errno=True)
if sys.platform == "darwin":
    LIBC.acl_get_fd.restype = ctypes.c_void_p
FILE_MODES = {b"100644": 0o644, b"100755": 0o755}
CONTROL = ".factory-admission"
MOUNTINFO = Path("/proc/self/mountinfo") if sys.platform.startswith("linux") else None
STAGING_PREFIX = ".stage-"


def distribution_files():
    by_directory = {
        ".": f".gitattributes .gitignore .gitleaks.toml AGENTS.md CLAUDE.md LICENSE {LINK_NAME} "
             "README.md RTK.md agentic-run.defaults.json",
        ".github/workflows": "tests.yml",
        "agents": "agentic-acceptance.md agentic-diagnose.md agentic-qa.md agentic-reviewer.md "
                  "agentic-spec-reviewer.md agentic-worker.md",
        "skills": "agentic-adr/SKILL.md agentic-audit/SKILL.md agentic-create/SKILL.md "
                  "agentic-failed-job/SKILL.md agentic-install/SKILL.md agentic-master/SKILL.md "
                  "agentic-master-shell/SKILL.md agentic-milestone-close/SKILL.md "
                  "agentic-milestone-review/SKILL.md agentic-requirements-analyzer/SKILL.md "
                  "agentic-spec-master/SKILL.md agentic-watchdog/SKILL.md",
        "skills/agentic-run": "SKILL.md agentic-ticket-format.md pi-accounts.md",
        "skills/agentic-run/checklists": "backend.md core.md db.md e2e.md frontend.md infra.md manifests.md pipeline.md",
        "skills/agentic-run/launchd": "agentic-software-factory.rotate-gitlab-token.plist",
        "skills/agentic-run/pi": "Dockerfile models.json package-lock.json package.json provider_proxy.mjs settings.json",
        "skills/agentic-run/scripts": "agentic-push-ticket.py agentic-run.py agy_harness.py check_comments.py "
                                      "factory_admission.py failed_job.py gitlab_token.py guard.py migrate_english.py pi_accounts.py "
                                      "pi_harness.py prove_agy.py provider_key.py rotate_token.py run_tests.py "
                                      "session_folder.py stage_factory.py staging.md test-as-runner.sh "
                                      "test_agentic_run.py test_agy_harness.py test_comments.py test_factory_admission.py "
                                      "test_factory_recovery.py "
                                      "test_install.py test_pi_accounts.py test_pi_harness.py test_role_sessions.py "
                                      "test_rotate_token.py test_stage_factory.py",
        "skills/agentic-run/scripts/samples": "claude-session.json gitlab.json pi-session.json",
        "skills/agentic-run/systemd": "agentic-software-factory.rotate-gitlab-token.service "
                                      "agentic-software-factory.rotate-gitlab-token.timer",
        "skills/agentic-systematic-debugging": "LICENSE SKILL.md SOURCE.md condition-based-waiting-example.ts "
                                              "condition-based-waiting.md defense-in-depth.md find-polluter.sh "
                                              "root-cause-tracing.md",
        "skills/agentic-test-driven-development": "LICENSE SKILL.md SOURCE.md writing-good-tests.md",
        "skills/agentic-verification-before-completion": "LICENSE SKILL.md SOURCE.md",
    }
    return {Path(directory) / name for directory, names in by_directory.items() for name in names.split()}


DISTRIBUTION_FILES = distribution_files()
DISTRIBUTION_DIRECTORIES = {parent for path in DISTRIBUTION_FILES for parent in path.parents}


def require_distribution_path(path, mode):
    allowed = DISTRIBUTION_DIRECTORIES if mode == b"040000" else DISTRIBUTION_FILES
    if path not in allowed:
        raise ValueError(f"Unapproved Factory distribution path at {path}")


def require_private_mode(mode, path):
    if stat.S_IMODE(mode) != 0o700:
        raise ValueError(f"Directory mode must be 0700 at {path}")


def require_owner(info, path):
    if info.st_uid != os.getuid():
        raise ValueError(f"Entry must be owned by this user at {path}")


def require_link_metadata(info):
    require_owner(info, LINK_NAME)
    permissions = 0o700 if sys.platform == "darwin" else 0o777
    if info.st_mode != (stat.S_IFLNK | permissions) or info.st_nlink != 1:
        raise ValueError(f"Link type, mode or link count differs at {LINK_NAME}")


@contextmanager
def open_fd(name, flags, parent=None):
    fd = os.open(name, flags, dir_fd=parent)
    try:
        yield fd
    finally:
        os.close(fd)


def require_no_extended_acl(fd):
    if sys.platform != "darwin":
        return
    acl = LIBC.acl_get_fd(fd)
    if acl:
        LIBC.acl_free(ctypes.c_void_p(acl))
        raise ValueError("Use an operator directory and revision without extended ACLs")
    error = ctypes.get_errno()
    if error != errno.ENOENT:
        raise OSError(error, "Could not check the extended ACL")


def require_private_directory(fd, path):
    info = os.fstat(fd)
    require_owner(info, path)
    require_private_mode(info.st_mode, path)
    require_no_extended_acl(fd)


class Commit:
    def __init__(self, source, pin, *, deadline=None):
        self.deadline = deadline
        self.git_dir = source / ".git"
        if not COMMIT_ID.fullmatch(pin):
            raise ValueError("Supply the full lowercase commit ID")
        algorithm = self.git("rev-parse", "--show-object-format").strip()
        if len(pin) != {b"sha1": 40, b"sha256": 64}.get(algorithm) or self.git("cat-file", "-t", pin) != b"commit\n":
            raise ValueError("The pin must identify a commit in the source")

    def git(self, *args):
        env = dict(PATH=os.defpath, LC_ALL="C", GIT_CONFIG_GLOBAL=os.devnull,
                   GIT_CONFIG_NOSYSTEM="1", GIT_ALLOW_PROTOCOL="", GIT_NO_LAZY_FETCH="1",
                   GIT_TERMINAL_PROMPT="0")
        timeout = None if self.deadline is None else self.deadline - monotonic()
        if timeout is not None and timeout <= 0:
            raise TimeoutError("Factory revision verification deadline expired")
        result = subprocess.run(["git", "--no-pager", "--no-replace-objects",
                                 "--git-dir", self.git_dir, *args],
                                env=env, stdin=subprocess.DEVNULL, capture_output=True, timeout=timeout)
        if result.returncode:
            raise ValueError(f"Local git {args[0]} could not read the pinned source")
        return result.stdout

    def entries(self, tree, path):
        entries = {}
        folded = set()
        for row in self.git("ls-tree", "-z", tree).split(b"\0")[:-1]:
            header, raw = row.split(b"\t", 1)
            mode, kind, oid = header.split()
            name = raw.decode("ascii")
            key = name.lower()
            relative = path / name
            if (not re.fullmatch(r"[a-zA-Z0-9_.+@ -]+", name) or name.endswith((".", " "))
                    or key in {".git", "git~1"} or key in folded):
                raise ValueError(f"Unsafe or colliding Git entry under {path}")
            require_distribution_path(relative, mode)
            if (mode, kind) == (b"120000", b"blob"):
                if relative != Path(LINK_NAME) or self.git("cat-file", "blob", oid) != b"AGENTS.md":
                    raise ValueError(f"Unapproved link at {relative}")
            elif (mode, kind) != (b"040000", b"tree") and not (kind == b"blob" and mode in FILE_MODES):
                raise ValueError(f"Unsupported Git entry at {relative}")
            entries[name] = (mode, oid)
            folded.add(key)
        if path == Path(".") and LINK_NAME in entries:
            if entries[LINK_NAME][0] != b"120000" or entries.get("AGENTS.md", (None,))[0] not in FILE_MODES:
                raise ValueError(f"{LINK_NAME} must link to the regular AGENTS.md")
        return entries


def export(commit, tree, dest, path):
    for name, (mode, oid) in commit.entries(tree, path).items():
        if mode == b"040000":
            os.mkdir(name, 0o700, dir_fd=dest)
            with open_fd(name, DIRECTORY, dest) as child:
                export(commit, oid, child, path / name)
        elif mode == b"120000":
            os.symlink("AGENTS.md", name, dir_fd=dest)
        else:
            flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
            with os.fdopen(os.open(name, flags, 0o600, dir_fd=dest), "wb") as file:
                file.write(commit.git("cat-file", "blob", oid))
                os.fchmod(file.fileno(), FILE_MODES[mode])


def verify_file(commit, entry, parent, name):
    mode, oid = entry
    info = os.stat(name, dir_fd=parent, follow_symlinks=False)
    if not stat.S_ISREG(info.st_mode):
        return False
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    with os.fdopen(os.open(name, flags, dir_fd=parent), "rb") as file:
        info = os.fstat(file.fileno())
        require_owner(info, name)
        if info.st_mode != (stat.S_IFREG | FILE_MODES[mode]) or info.st_nlink != 1:
            return False
        require_no_extended_acl(file.fileno())
        expected = commit.git("cat-file", "blob", oid)
        return info.st_size == len(expected) and file.read(len(expected) + 1) == expected


def verify_link(parent, name):
    if os.readlink(name, dir_fd=parent) != "AGENTS.md":
        raise ValueError(f"{LINK_NAME} has a different target")
    flags = os.O_SYMLINK | os.O_NONBLOCK if sys.platform == "darwin" else os.O_PATH | os.O_NOFOLLOW
    with open_fd(name, flags, parent) as link:
        require_link_metadata(os.fstat(link))
        require_no_extended_acl(link)


def verify(commit, tree, dest, path):
    require_private_directory(dest, path)
    entries = commit.entries(tree, path)
    if set(os.listdir(dest)) != entries.keys():
        raise ValueError(f"Directory members differ at {path}")
    for name, entry in entries.items():
        mode, oid = entry
        if mode == b"040000":
            with open_fd(name, DIRECTORY, dest) as child:
                verify(commit, oid, child, path / name)
        elif mode == b"120000":
            verify_link(dest, name)
        elif not verify_file(commit, entry, dest, name):
            raise ValueError(f"File type, mode or contents differ at {path / name}")


def publish(temporary, pin):
    names = (os.fsencode(temporary), pin.encode("ascii"))
    if sys.platform == "darwin":
        rename_excl = 0x4
        result = LIBC.renamex_np(*names, rename_excl)
    elif sys.platform.startswith("linux"):
        at_fdcwd, rename_noreplace = -100, 1
        result = LIBC.renameat2(at_fdcwd, names[0], at_fdcwd, names[1], rename_noreplace)
    else:
        raise ValueError("Exclusive directory publication requires macOS or Linux")
    if result != 0:
        error = ctypes.get_errno()
        raise OSError(error, os.strerror(error), pin)


def stage(commit, pin):
    if os.path.lexists(pin):
        raise FileExistsError("The revision path is already occupied")
    temporary = Path(tempfile.mkdtemp(prefix=STAGING_PREFIX, dir=".")).name
    try:
        with open_fd(temporary, DIRECTORY) as dest:
            export(commit, pin, dest, Path("."))
        publish(temporary, pin)
    except BaseException:
        shutil.rmtree(temporary)
        raise


def has_worktree_marker(directory):
    try:
        os.lstat(".git", dir_fd=directory)
    except FileNotFoundError:
        return False
    return True


def require_outside_revisions(path):
    if any(name.lower().startswith(STAGING_PREFIX) or COMMIT_ID.fullmatch(name.lower()) for name in path.parts):
        raise ValueError("The operator directory must be outside revision directories")


def mount_path(field):
    if not field.startswith(b"/") or re.search(rb"\\(?!040|011|012|134)", field):
        raise ValueError("Invalid Linux mount path")
    decoded = re.sub(rb"\\([0-7]{3})", lambda match: bytes([int(match[1], 8)]), field)
    path = Path(os.fsdecode(decoded))
    if b"\0" in decoded or ".." in path.parts or os.fsencode(path) != decoded:
        raise ValueError("Invalid Linux mount path")
    return path


class Mount(NamedTuple):
    parent: int
    device: str
    root: Path
    point: Path


def read_mounts():
    mounts = {}
    with MOUNTINFO.open("rb") as records:
        for record in records:
            fields = record.rstrip(b"\n").split(b" ")
            if (not record.endswith(b"\n") or len(fields) < 10 or b"" in fields or fields[-4] != b"-"
                    or not fields[0].isdigit() or not fields[1].isdigit()
                    or not re.fullmatch(rb"[0-9]+:[0-9]+", fields[2])):
                raise ValueError("Invalid Linux mount record")
            identifier = int(fields[0])
            if identifier in mounts:
                raise ValueError("Ambiguous Linux mount identity")
            mounts[identifier] = Mount(int(fields[1]), fields[2].decode(), mount_path(fields[3]), mount_path(fields[4]))
    return mounts


def descriptor_mount(fd):
    fields = Path(f"/proc/self/fdinfo/{fd}").read_bytes().splitlines()
    ids = [line.split(b":", 1)[1].strip() for line in fields if line.startswith(b"mnt_id:")]
    if len(ids) != 1 or not ids[0].isdigit():
        raise ValueError("Invalid Linux descriptor mount ID")
    canonical = os.readlink(f"/proc/self/fd/{fd}")
    info = os.fstat(fd)
    if not os.path.isabs(canonical) or not os.path.samestat(info, os.stat(canonical)):
        raise ValueError("Linux directory identity changed")
    return int(ids[0]), f"{os.major(info.st_dev)}:{os.minor(info.st_dev)}", canonical


def mount_ancestry(mounts, identifier, path):
    mount = mounts.get(identifier)
    if mount is None:
        raise ValueError("Linux descriptor and mount record disagree")
    end = path
    ancestry = []
    while True:
        if not end.is_relative_to(mount.point):
            raise ValueError("Inconsistent Linux mount ancestry")
        ancestry.append((identifier, mount.root / end.relative_to(mount.point)))
        if mount.point == Path("/"):
            if mount.parent in mounts and mount.parent != identifier:
                raise ValueError("Inconsistent Linux root mount")
            break
        end = mount.point
        identifier = mount.parent
        mount = mounts.get(identifier)
        if mount is None or mount.point not in end.parents:
            raise ValueError("Missing or inconsistent Linux parent mount")
    covering = sum(path.is_relative_to(record.point) for record in mounts.values())
    if covering != len(ancestry):
        raise ValueError("Ambiguous Linux mount ancestry")
    return ancestry[::-1]


def mounted_paths(mounts, evidence, backing_device):
    identifier, device, canonical = evidence
    path = Path(canonical)
    ancestry = mount_ancestry(mounts, identifier, path)
    if backing_device(identifier, path) != device:
        raise ValueError("Linux descriptor and mount record disagree")
    for parent, _ in ancestry[:-1]:
        backing_device(parent, mounts[parent].point)
    return [(mounts[number].device, backing) for number, backing in ancestry]


def require_operator_names(path, journal_name=None):
    if path.name == journal_name:
        path = path.parent
    if any(name.casefold() == CONTROL for name in path.parts):
        raise ValueError("Reserved admission directory")
    require_outside_revisions(path)
    if any(name.casefold() == ".git" for name in path.parts):
        raise ValueError("The operator directory must be outside worktrees")


def contains_location(outer, locations):
    device, root = outer
    return any(filesystem == device and path.is_relative_to(root) for filesystem, path in locations)


def require_mount_layout(mounts, operator, source, backing_device, missing=(), journal_name=None):
    destinations = mounted_paths(mounts, operator, backing_device)
    require_operator_names(Path(operator[2]), journal_name)
    for location in destinations:
        require_operator_names(location[1], journal_name if location == destinations[-1] else None)
    sources = mounted_paths(mounts, source, backing_device)
    device, checkout = sources[-1]
    sources[-1] = device, checkout.joinpath(*missing)
    if contains_location(sources[-1], destinations):
        raise ValueError("The operator directory must be outside the source")
    if contains_location(destinations[-1], sources):
        raise ValueError("The operator directory must not contain the source")
    return destinations[-1], sources[-1]


@contextmanager
def existing_source_directory(source, flags):
    ancestor = source
    while True:
        try:
            fd = os.open(ancestor, flags)
            break
        except FileNotFoundError:
            if ancestor == ancestor.parent:
                raise
            ancestor = ancestor.parent
    try:
        yield ancestor, fd
    finally:
        os.close(fd)


def require_same_mount(opened, named, evidence):
    if not os.path.samestat(os.fstat(opened), os.fstat(named)) or descriptor_mount(named) != evidence:
        raise ValueError("Linux directory identity changed")


class LinuxMountView:
    def __init__(self, mounts, flags, stack):
        self.mounts = mounts
        self.flags = flags
        self.stack = stack
        self.opened = {}
        self.translations = set()

    def directory(self, path, identifier):
        if path not in self.opened:
            fd = self.stack.enter_context(open_fd(path, self.flags))
            self.opened[path] = fd, descriptor_mount(fd)
        fd, (mount_id, device, canonical) = self.opened[path]
        if identifier != mount_id or os.fspath(path) != canonical:
            raise ValueError("Linux directory and mount path disagree")
        return fd, device

    def backing_device(self, identifier, path):
        mount = self.mounts[identifier]
        _, device = self.directory(mount.point, identifier)
        _, endpoint_device = self.directory(path, identifier)
        if device != endpoint_device:
            raise ValueError("Linux mount root and directory devices disagree")
        pair = mount.device, device
        if pair not in self.translations:
            if any(record == mount.device or opened == device for record, opened in self.translations):
                raise ValueError("Ambiguous Linux backing device translation")
            self.translations.add(pair)
        return device

    def backing_views(self, identifier, path):
        mount = self.mounts[identifier]
        backing = mount.root / path.relative_to(mount.point)
        for other_id, other in self.mounts.items():
            if other_id != identifier and other.device == mount.device and backing.is_relative_to(other.root):
                alias = other.point / backing.relative_to(other.root)
                if alias != path:
                    yield other_id, alias

    def aliases(self, identifier, path):
        fd, device = self.directory(path, identifier)
        for other_id, alias in self.backing_views(identifier, path):
            mount_ancestry(self.mounts, other_id, alias)
            named, _ = self.directory(alias, other_id)
            if self.backing_device(other_id, alias) != device or not os.path.samestat(os.fstat(fd), os.fstat(named)):
                raise ValueError("Linux backing directory identities disagree")
            yield other_id, alias

    def covered_views(self, identifier, point):
        _, device = self.directory(point.parent, identifier)
        identity = None
        for other_id, alias in self.backing_views(identifier, point):
            covers = [number for number, mount in self.mounts.items()
                      if mount.parent == other_id and mount.point == alias]
            if covers:
                mount_ancestry(self.mounts, covers[0], alias)
                continue
            mount_ancestry(self.mounts, other_id, alias)
            fd, _ = self.directory(alias, other_id)
            info = os.fstat(fd)
            if self.backing_device(other_id, alias) != device or (identity is not None and not os.path.samestat(identity, info)):
                raise ValueError("Linux covered directory identities disagree")
            identity = info
            yield other_id, alias

    def ancestry(self, evidence):
        identifier, _, canonical = evidence
        pending = [(identifier, Path(canonical), False)]
        seen = set()
        locations = set()
        directories = {}
        while pending:
            node = pending.pop()
            if node in seen:
                continue
            seen.add(node)
            identifier, path, covered = node
            mount = self.mounts[identifier]
            fd, device = self.directory(path, identifier)
            directories[path] = fd
            locations.update(mounted_paths(self.mounts, (identifier, device, path), self.backing_device))
            if not covered:
                aliases = list(self.aliases(identifier, path))
                pending.extend((number, alias, False) for number, alias in aliases)
                if (path == mount.point and mount.root != Path("/")
                        and not any(self.mounts[number].root in mount.root.parents for number, _ in aliases)):
                    raise ValueError("Incomplete Linux backing ancestry")
            if path != path.parent:
                parent = mount.parent if path == mount.point else identifier
                pending.append((parent, path.parent, False))
                if path == mount.point:
                    pending.extend((number, alias, True) for number, alias in self.covered_views(parent, path))
        return locations, directories

    def recheck(self):
        for path, (fd, evidence) in self.opened.items():
            with open_fd(path, self.flags) as named:
                require_same_mount(fd, named, evidence)


def require_journal_mounts(mounts, journal):
    device, root = journal
    for mount in mounts.values():
        if mount.device == device and root in mount.root.parents:
            raise ValueError("Admission record has an independent mount")
        parent = mounts.get(mount.parent)
        if mount.point != Path("/") and parent is not None and parent.device == device:
            attachment = parent.root / mount.point.relative_to(parent.point)
            if attachment.is_relative_to(root):
                raise ValueError("Admission journal contains a mount")


def require_verified_ancestry(view, destination, origin, missing, journal_name=None):
    operator, checkout = require_mount_layout(view.mounts, destination, origin, view.backing_device, missing, journal_name)
    if journal_name is not None:
        require_journal_mounts(view.mounts, operator)
    destinations, operator_dirs = view.ancestry(destination)
    sources, source_dirs = view.ancestry(origin)
    source_fd = source_dirs[Path(origin[2])]
    operator_fd = operator_dirs[Path(destination[2])]
    if (contains_location(checkout, destinations)
            or not missing and any(os.path.samestat(os.fstat(source_fd), os.fstat(fd)) for fd in operator_dirs.values())):
        raise ValueError("The operator directory must be outside the source")
    if (contains_location(operator, sources)
            or any(os.path.samestat(os.fstat(operator_fd), os.fstat(fd)) for fd in source_dirs.values())):
        raise ValueError("The operator directory must not contain the source")
    for location in destinations:
        require_operator_names(location[1], journal_name if location == operator else None)
    for path, fd in operator_dirs.items():
        same = os.path.samestat(os.fstat(operator_fd), os.fstat(fd))
        require_operator_names(path, journal_name if same else None)
        if has_worktree_marker(fd):
            raise ValueError("The operator directory must be outside worktrees")


def require_linux_directories(operator, dest, source, flags, journal_name=None):
    mounts = read_mounts()
    with existing_source_directory(source, flags) as (ancestor, checkout), ExitStack() as stack:
        view = LinuxMountView(mounts, flags, stack)
        origin = descriptor_mount(checkout)
        destination = descriptor_mount(dest)
        missing = source.relative_to(ancestor).parts
        require_verified_ancestry(view, destination, origin, missing, journal_name)
        view.recheck()
        with open_fd(operator, flags) as named_dest:
            require_same_mount(dest, named_dest, destination)
        with existing_source_directory(source, flags) as (current, named_source):
            if current != ancestor:
                raise ValueError("Linux source ancestry changed")
            require_same_mount(checkout, named_source, origin)
    if mounts != read_mounts():
        raise ValueError("Linux mount ancestry changed")


def require_local_child(parent, name, child):
    if os.fstat(parent).st_dev != os.fstat(child).st_dev:
        raise ValueError("Admission entries must share their parent filesystem")
    if MOUNTINFO is not None:
        mount, device, canonical = descriptor_mount(parent)
        if descriptor_mount(child) != (mount, device, os.fspath(Path(canonical) / name)):
            raise ValueError("Admission entry must be a direct child on its parent mount")


def require_journal_directory(operator, source, parent, name, directory):
    require_local_child(parent, name, directory)
    if has_worktree_marker(directory):
        raise ValueError("The admission journal must be outside worktrees")
    if MOUNTINFO is not None:
        require_linux_directories(operator / name, directory, source, search_flags(), name)


def search_flags():
    search = os.O_SEARCH if sys.platform == "darwin" else os.O_PATH
    return search | os.O_DIRECTORY | os.O_NOFOLLOW


def require_separate_operator(path):
    require_operator_names(path)
    for component in (path, *path.parents):
        try:
            control = (component.parent / CONTROL).lstat()
        except FileNotFoundError:
            continue
        if os.path.samestat(control, component.lstat()):
            raise ValueError("Operator nested in admission state")


def existing_identity(path):
    try:
        return path.stat()
    except FileNotFoundError:
        return None


@contextmanager
def operator_directory(operator, source):
    if (not operator.is_absolute() or ".." in operator.parts
            or operator.is_relative_to(source) or source.is_relative_to(operator)):
        raise ValueError("Use a separate absolute operator directory outside the source")
    require_separate_operator(operator)
    checkout = existing_identity(source)
    flags = search_flags()
    directory = os.open("/", flags)
    try:
        for component in operator.parts:
            if component != "/":
                child = os.open(component, flags, dir_fd=directory)
                os.close(directory)
                directory = child
            if checkout is not None and os.path.samestat(checkout, os.fstat(directory)):
                raise ValueError("The operator directory must be outside the source")
            if has_worktree_marker(directory):
                raise ValueError("The operator directory must be outside worktrees")
        with open_fd(".", DIRECTORY, directory) as dest:
            require_private_directory(dest, operator)
            opened = os.fstat(dest)
            for ancestor in source.parents:
                info = existing_identity(ancestor)
                if info is not None and os.path.samestat(opened, info):
                    raise ValueError("The operator directory must not contain the source")
            if MOUNTINFO is not None:
                require_linux_directories(operator, dest, source, flags)
            yield dest
    finally:
        os.close(directory)


def enter_operator(operator, source):
    with operator_directory(operator, source) as directory:
        os.fchdir(directory)
        require_outside_revisions(Path.cwd())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["stage", "verify"])
    parser.add_argument("source", type=Path)
    parser.add_argument("commit")
    parser.add_argument("operator", type=Path)
    args = parser.parse_args()
    source = args.source.resolve(strict=True)
    operator = args.operator.absolute()
    commit = Commit(source, args.commit)
    enter_operator(operator, source)
    if args.command == "stage":
        os.umask(0o077)
        stage(commit, args.commit)
    else:
        with open_fd(args.commit, DIRECTORY) as dest:
            verify(commit, args.commit, dest, Path("."))
    print(operator / args.commit)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError) as error:
        sys.exit(f"Factory revision refused: {error}")
