"""Stage or verify the committed files of a trusted local Factory worktree."""

import argparse
from contextlib import contextmanager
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


LINK_NAME = "PRINCIPLES.md"
COMMIT_ID = re.compile(r"[a-f0-9]{40}|[a-f0-9]{64}")
DIRECTORY = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
LIBC = ctypes.CDLL(None, use_errno=True)
if sys.platform == "darwin":
    LIBC.acl_get_fd.restype = ctypes.c_void_p
FILE_MODES = {b"100644": 0o644, b"100755": 0o755}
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
                                      "failed_job.py gitlab_token.py guard.py migrate_english.py pi_accounts.py "
                                      "pi_harness.py prove_agy.py provider_key.py rotate_token.py run_tests.py "
                                      "session_folder.py stage_factory.py staging.md test-as-runner.sh "
                                      "test_agentic_run.py test_agy_harness.py test_comments.py test_factory_recovery.py "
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
    def __init__(self, source, pin):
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
        result = subprocess.run(["git", "--no-pager", "--no-replace-objects",
                                 "--git-dir", self.git_dir, *args],
                                env=env, stdin=subprocess.DEVNULL, capture_output=True)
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


def has_worktree_marker():
    try:
        os.lstat(".git")
    except FileNotFoundError:
        return False
    return True


def enter_operator(operator, source):
    if ".." in operator.parts or operator.is_relative_to(source) or source.is_relative_to(operator):
        raise ValueError("Use a separate operator directory outside the source")
    search = os.O_SEARCH if sys.platform == "darwin" else os.O_PATH
    for component in operator.parts:
        with open_fd(component, search | os.O_DIRECTORY | os.O_NOFOLLOW) as dest:
            os.fchdir(dest)
        if component.lower() == ".git" or has_worktree_marker():
            raise ValueError("The operator directory must be outside worktrees")
    if any(name.lower().startswith(STAGING_PREFIX) or COMMIT_ID.fullmatch(name.lower())
           for name in Path.cwd().parts):
        raise ValueError("The operator directory must be outside revision directories")
    with open_fd(".", DIRECTORY) as dest:
        require_private_directory(dest, operator)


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
