"""Offline, installation-wide Factory admission for a trusted local coordinator."""

from contextlib import contextmanager
import ctypes
import fcntl
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import re
import stat
import sys
from time import monotonic
from uuid import uuid4

from stage_factory import (COMMIT_ID, CONTROL, DIRECTORY, LIBC, STAGING_PREFIX, Commit, open_fd, operator_directory,
                           require_journal_directory, require_local_child, require_no_extended_acl, require_owner, require_private_directory, verify)


DIGEST = re.compile(r"[0-9a-f]{64}")
IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
INSTALLATION = re.compile(r"[0-9a-f]{32}")


def matches(pattern, value):
    return isinstance(value, str) and pattern.fullmatch(value) is not None


class State:
    def __init__(self, installation):
        if not matches(INSTALLATION, installation):
            raise ValueError("Invalid Factory installation identity")
        self.installation = installation
        self.version = 0
        self.mode = "off"
        self.pin = None
        self.pending = None
        self.attempts = {}
        self.spent = set()

    @property
    def cursor(self):
        return self.installation, self.version

    def apply(self, cursor, operation, *values):
        if cursor != self.cursor or type(cursor[1]) is not int:
            raise ValueError("Stale Factory installation or transition")
        if operation == "enable" and len(values) == 1:
            if self.mode != "off" or not matches(COMMIT_ID, values[0]):
                raise ValueError("Enable requires an off installation and a full revision pin")
            self.pin, = values
            self.mode = "on"
        elif operation == "shutdown" and not values and self.mode == "on":
            self.mode = "draining" if self.pending else "off"
        elif operation == "claim" and len(values) == 5:
            self._claim(values)
        elif operation in ("settle", "reconcile") and len(values) == 6:
            self._finish(operation, values[:-1], values[-1])
        else:
            raise ValueError("Invalid Factory transition")
        self.version += 1

    def _claim(self, attempt):
        installation, pin, project, ticket, identity = attempt
        if self.mode != "on" or self.pending or (installation, pin) != (self.installation, self.pin):
            raise ValueError("Admission is closed or the installation or revision differs")
        if not all(matches(IDENTIFIER, value) for value in (project, ticket, identity)):
            raise ValueError("Invalid project, ticket or attempt identity")
        if identity in self.spent:
            raise ValueError("The attempt identity has already been spent")
        self.spent.add(identity)
        self.pending = attempt
        self.attempts[attempt] = "pending"

    def _finish(self, operation, attempt, usage):
        if attempt != self.pending:
            raise ValueError("Settlement must identify the outstanding command exactly")
        if not (type(usage) is int and usage >= 0 or operation == "reconcile" and usage == "unknown"):
            raise ValueError("Invalid usage for this settlement")
        self.attempts[attempt] = usage
        self.pending = None
        if self.mode == "draining" or operation == "reconcile":
            self.mode = "off"


def identity(fd):
    entry = os.fstat(fd)
    return [entry.st_dev, entry.st_ino]


@contextmanager
def private_file(parent, name, flags):
    fd = os.open(name, flags | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600, dir_fd=parent)
    try:
        require_local_child(parent, name, fd)
        info = os.fstat(fd)
        require_owner(info, name)
        if info.st_mode != stat.S_IFREG | 0o600 or info.st_nlink != 1:
            raise ValueError("Admission records must be private single-link regular files")
        require_no_extended_acl(fd)
        yield fd
    finally:
        os.close(fd)


def checksum(record):
    return sha256(json.dumps(record, separators=(",", ":"), allow_nan=False).encode("ascii")).hexdigest()


def prepare(fd, data):
    with os.fdopen(fd, "w", encoding="ascii", closefd=False) as output:
        json.dump(data, output, separators=(",", ":"), allow_nan=False)
        output.flush()
        os.fsync(fd)


def write_journal(directory, binding, installation, events, previous=None, deadline=None):
    clear_witnessed_candidate(directory, binding, previous)
    transaction = uuid4().hex
    pending = f"pending-{transaction}"
    following = f"next-{transaction}"
    create = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    with private_file(directory, pending, create) as fd:
        record = [binding, identity(fd), installation, events]
        digest = checksum(record)
        prepare(fd, [digest, record])
    with private_file(directory, following, create) as fd:
        prepare(fd, [previous, digest])
    os.rename(following, "witness", src_dir_fd=directory, dst_dir_fd=directory)
    os.fsync(directory)
    if deadline is not None:
        require_time(deadline)
    os.replace(pending, "journal", src_dir_fd=directory, dst_dir_fd=directory)
    os.fsync(directory)


def validate_witness(pair, digest, events):
    if not isinstance(pair, list) or len(pair) != 2:
        raise ValueError("Malformed admission witness")
    previous, proposed = pair
    if not matches(DIGEST, proposed) or previous == proposed or digest not in pair:
        raise ValueError("Unrecognized admission generation")
    if previous is None:
        if events:
            raise ValueError("Only initialization may omit a predecessor")
    elif not matches(DIGEST, previous) or (not events and digest != previous):
        raise ValueError("Invalid admission predecessor")


def read_record(directory, name, binding):
    with private_file(directory, name, os.O_RDONLY) as fd:
        with os.fdopen(fd, encoding="ascii", closefd=False) as source:
            envelope = json.load(source)
        if not isinstance(envelope, list) or len(envelope) != 2 or envelope[0] != checksum(envelope[1]):
            raise ValueError("Invalid admission journal checksum")
        record = envelope[1]
        if not isinstance(record, list) or len(record) != 4 or record[:2] != [binding, identity(fd)]:
            raise ValueError("Admission journal belongs to a different file or installation")
    return envelope


def read_witness(directory):
    with private_file(directory, "witness", os.O_RDONLY) as fd:
        with os.fdopen(fd, encoding="ascii", closefd=False) as source:
            return json.load(source)


def clear_witnessed_candidate(directory, binding, previous):
    try:
        os.stat("next", dir_fd=directory, follow_symlinks=False)
    except FileNotFoundError:
        pass
    else:
        raise FileExistsError("Unresolved admission scratch file: next")
    try:
        os.stat("pending", dir_fd=directory, follow_symlinks=False)
    except FileNotFoundError:
        return
    digest, _ = read_record(directory, "pending", binding)
    if previous is None or read_witness(directory) != [previous, digest]:
        raise ValueError("Unwitnessed admission scratch file")
    os.unlink("pending", dir_fd=directory)
    os.fsync(directory)


def read_journal(directory, binding):
    digest, record = read_record(directory, "journal", binding)
    allowed = read_witness(directory)
    _, _, installation, events = record
    if not isinstance(events, list):
        raise ValueError("Invalid admission history")
    validate_witness(allowed, digest, events)
    state = State(installation)
    for event in events:
        if not isinstance(event, list) or len(event) < 2:
            raise ValueError("Malformed admission event")
        version, operation, *values = event
        state.apply((installation, version), operation, *values)
    return state, events, digest


def require_time(deadline):
    if type(deadline) not in (int, float) or not math.isfinite(deadline) or deadline <= monotonic():
        raise TimeoutError("Admission requires a live monotonic deadline")


def publish_control(operator, temporary):
    source = os.fsencode(temporary)
    target = os.fsencode(CONTROL)
    if sys.platform == "darwin":
        rename_excl = 0x4
        result = LIBC.renameatx_np(operator, source, operator, target, rename_excl)
    elif sys.platform.startswith("linux"):
        rename_noreplace = 1
        result = LIBC.renameat2(operator, source, operator, target, rename_noreplace)
    else:
        raise ValueError("Exclusive admission publication requires macOS or Linux")
    if result != 0:
        error = ctypes.get_errno()
        raise OSError(error, os.strerror(error), CONTROL)
    os.fsync(operator)


class Coordinator:
    def __init__(self, source, operator, project):
        if not matches(IDENTIFIER, project):
            raise ValueError("Invalid trusted project identity")
        self.project = project
        if not source.is_absolute() or ".." in source.parts:
            raise ValueError("Use the physical source and a separate operator directory")
        with operator_directory(operator, source):
            pass
        self.source = source
        self.operator = operator

    @contextmanager
    def locked_operator(self, operation):
        with operator_directory(self.operator, self.source) as operator:
            fcntl.flock(operator, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.require_source(operation)
            yield operator

    def require_source(self, operation):
        directory = Path("/")
        for component in self.source.parts[1:]:
            directory /= component
            try:
                mode = directory.lstat().st_mode
            except FileNotFoundError:
                if operation in ("status", "shutdown", "settle", "reconcile"):
                    return
                raise
            if not stat.S_ISDIR(mode):
                raise ValueError("Use physical source directories only")

    @contextmanager
    def control(self, operator, name=CONTROL):
        with open_fd(name, DIRECTORY, operator) as directory:
            require_private_directory(directory, name)
            require_journal_directory(self.operator, self.source, operator, name, directory)
            binding = [str(self.operator), identity(operator), identity(directory), str(self.source)]
            yield directory, binding

    def initialize(self):
        with self.locked_operator("initialize") as operator:
            try:
                os.stat(CONTROL, dir_fd=operator, follow_symlinks=False)
            except FileNotFoundError:
                temporary = STAGING_PREFIX + uuid4().hex
            else:
                raise FileExistsError("Admission state already exists")
            os.mkdir(temporary, mode=0o700, dir_fd=operator)
            with self.control(operator, temporary) as (directory, binding):
                state = State(uuid4().hex)
                write_journal(directory, binding, state.installation, [])
            publish_control(operator, temporary)
            return state

    def status(self):
        with self.locked_operator("status") as operator, self.control(operator) as (directory, binding):
            state, _, _ = read_journal(directory, binding)
            return state

    def apply(self, cursor, operation, *values, deadline):
        require_time(deadline)
        if operation in ("claim", "settle", "reconcile") and values[2:3] != (self.project,):
            raise ValueError("The attempt belongs to a different project")
        with self.locked_operator(operation) as operator, self.control(operator) as (directory, binding):
            state, events, previous = read_journal(directory, binding)
            state.apply(cursor, operation, *values)
            if operation in ("enable", "claim"):
                os.fsync(operator)
                commit = Commit(self.source, state.pin, deadline=deadline)
                with open_fd(state.pin, DIRECTORY, operator) as revision:
                    verify(commit, state.pin, revision, Path("."))
            require_time(deadline)
            events.append([cursor[1], operation, *values])
            write_journal(directory, binding, state.installation, events, previous, deadline)
        require_time(deadline)
        return state
