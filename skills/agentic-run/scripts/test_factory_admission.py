from contextlib import ExitStack, contextmanager
from hashlib import sha256
from io import BytesIO, StringIO
import json
import os
from pathlib import Path
import select
import signal
import subprocess
import sys
from time import monotonic
import unittest
from unittest.mock import patch
from uuid import UUID

import factory_admission as admission
import test_stage_factory as staging
from factory_admission import Coordinator, State


FIRST = "a" * 40
SECOND = "b" * 40
INSTALL = UUID(int=1).hex
A = (INSTALL, FIRST, "alpha", "MAN-8", "attempt-1")
B = (INSTALL, FIRST, "beta", "MAN-8", "attempt-2")


class ReadOnlyChecks(unittest.TestCase):
    def setUp(self):
        self.state = State(INSTALL)

    def apply(self, operation, *args):
        self.state.apply(self.state.cursor, operation, *args)

    def refused(self, operation, *args):
        before = self.state.cursor
        with self.assertRaises(ValueError):
            self.apply(operation, *args)
        self.assertEqual(before, self.state.cursor)

    def test_spent_identity_lookup_does_not_scan_prior_receipts(self):
        class AttemptId(str):
            comparisons = 0
            __hash__ = str.__hash__

            def __eq__(self, other):
                AttemptId.comparisons += 1
                return super().__eq__(other)

        self.apply("enable", FIRST)
        for index in range(100):
            attempt = (*A[:-1], AttemptId(str(index)))
            self.apply("claim", *attempt)
            self.apply("settle", *attempt, index)
        self.apply("shutdown")
        self.apply("enable", SECOND)
        self.refused("claim", INSTALL, SECOND, "beta", "MAN-9", "0")
        self.assertLessEqual(AttemptId.comparisons, len(self.state.attempts))

    def test_reserved_component_has_no_case_alias(self):
        with self.assertRaises(ValueError):
            Coordinator(Path.cwd(), Path("/private/.FACTORY-Admission/nested"), "alpha")

    def test_invalid_witness_pairs_refuse_even_one_matching_digest(self):
        def refused(events, pairs):
            record = [[], [1, 2], INSTALL, events]
            digest = admission.checksum(record)
            for pair in pairs(digest):
                files = [StringIO(json.dumps([digest, record])), StringIO(json.dumps(pair))]
                with self.subTest(pair=pair), patch.object(os, "fdopen", side_effect=files):
                    with self.assertRaises(ValueError):
                        admission.read_journal(0, [])

        def invalid_pairs(digest):
            for other in ({}, None, "A" * 64, "a" * 63, digest, 1):
                yield [other, digest]
                yield [digest, other]

        with patch.object(admission, "private_file"), patch.object(admission, "identity", return_value=[1, 2]):
            refused([[0, "enable", FIRST]], invalid_pairs)
            refused([], lambda digest: [["b" * 64, digest], [None, "b" * 64]])

    def test_only_explicit_enable_and_a_matching_fresh_attempt_can_enter(self):
        self.assertEqual("off", self.state.mode)
        self.refused("claim", *A)
        old = self.state.cursor
        self.apply("enable", FIRST)
        with self.assertRaises(ValueError):
            self.state.apply(old, "shutdown")
        for index, wrong in enumerate((UUID(int=2).hex, SECOND, "../alpha", "", {})):
            attempt = list(A)
            attempt[index] = wrong
            self.refused("claim", *attempt)
        self.apply("claim", *A)
        self.refused("claim", *A)
        self.refused("claim", *B)

    def test_drain_keeps_exact_attempt_and_history_through_deliberate_rollback(self):
        self.apply("enable", FIRST)
        self.apply("claim", *A)
        self.apply("shutdown")
        self.assertEqual("draining", self.state.mode)
        self.refused("claim", *B)
        for pin in (FIRST, SECOND):
            self.refused("enable", pin)
        for index, wrong in enumerate((UUID(int=2).hex, SECOND, "beta", "MAN-9", "other")):
            attempt = list(A)
            attempt[index] = wrong
            self.refused("settle", *attempt, 0)
        for usage in (None, -1, True, 0.5):
            self.refused("settle", *A, usage)
        self.apply("settle", *A, 42)
        self.assertEqual("off", self.state.mode)
        self.refused("settle", *A, 0)
        self.apply("enable", SECOND)
        self.apply("shutdown")
        self.apply("enable", FIRST)
        self.refused("claim", *A)
        self.assertEqual(42, self.state.attempts[A])
        self.apply("claim", *B)

    def test_reconciled_unknown_stays_spent_before_and_after_shutdown(self):
        self.apply("enable", FIRST)
        for attempt in (A, B):
            self.apply("claim", *attempt)
            if attempt == B:
                self.apply("shutdown")
            self.assertEqual("pending", self.state.attempts[attempt])
            self.refused("settle", *attempt, "unknown")
            self.apply("reconcile", *attempt, "unknown")
            self.assertEqual("off", self.state.mode)
            self.refused("reconcile", *attempt, 1)
            self.apply("enable", FIRST)
            self.refused("claim", *attempt)
            self.assertEqual("unknown", self.state.attempts[attempt])


def child(request):
    source, operator, deadline, barrier, command, *args = request
    replace = os.replace

    def stop():
        os.write(1, b"!")
        if not select.select([0], [], [], staging.work_timeout(deadline))[0] or os.read(0, 1) != b"+":
            raise TimeoutError("Transaction barrier expired")

    def publish(*paths, **options):
        if barrier == "before":
            stop()
        replace(*paths, **options)
        if barrier == "after":
            stop()

    with patch.object(os, "replace", publish):
        try:
            coordinator = Coordinator(Path(source), Path(operator), Path.cwd().name)
            if command == "init":
                state = coordinator.initialize()
            elif command == "status":
                state = coordinator.status()
            else:
                cursor, *values = args
                state = coordinator.apply(tuple(cursor), command, *values, deadline=deadline)
        except BlockingIOError:
            return 4
        except (ValueError, OSError):
            return 3
    print(json.dumps([state.cursor, state.mode, state.pin, list(state.attempts.items())]))
    return 0


class PersistentChecks(unittest.TestCase):
    def setUp(self):
        fixture = staging.FactoryStaging()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        self.fixture = fixture
        for project in ("alpha", "beta"):
            (fixture.root / project).mkdir(mode=0o700)
        self.operator = fixture.operator
        self.pin = fixture.pin
        fixture.stage()
        (fixture.source / "AGENTS.md").write_text("second policy")
        self.second = fixture.commit()
        fixture.stage(self.second)
        self.snapshot = self.invoke("init")
        self.a = [self.snapshot[0][0], self.pin, "alpha", "MAN-8", "attempt-1"]
        self.b = [*self.a[:2], "beta", "MAN-8", "attempt-2"]

    @contextmanager
    def process(self, command, *args, barrier=None, project="alpha"):
        deadline = monotonic() + staging.FIXTURE_TIMEOUT
        request = [str(self.fixture.source), str(self.operator), deadline, barrier, command, *args]
        with ExitStack() as reap, staging.fixture_deadline(deadline):
            process = subprocess.Popen([sys.executable, "-B", __file__, "--fixture", json.dumps(request)],
                                       cwd=self.fixture.root / project, env=self.fixture.env,
                                       stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            reap.callback(process.wait, timeout=staging.FIXTURE_TIMEOUT)
            for stream in (process.stdin, process.stdout, process.stderr):
                reap.enter_context(stream)
            if barrier:
                self.assertTrue(select.select([process.stdout], [], [], staging.work_timeout(deadline))[0])
                self.assertEqual(b"!", os.read(process.stdout.fileno(), 1))
            yield process

    def invoke(self, command, *args, code=0, project="alpha"):
        with self.process(command, *args, project=project) as process:
            out, err = process.communicate(timeout=staging.FIXTURE_TIMEOUT)
            self.assertEqual(code, process.returncode, err)
            if code == 0:
                return json.loads(out)

    def apply(self, operation, *values, project="alpha"):
        self.snapshot = self.invoke(operation, self.snapshot[0], *values, project=project)

    def test_fresh_process_recovers_only_recorded_work_without_source(self):
        source = self.fixture.source
        moved = source.rename(self.fixture.root / "moved")
        fresh = self.fixture.root / "fresh"
        fresh.mkdir(mode=0o700)
        with self.assertRaises(FileNotFoundError):
            Coordinator(source, fresh, "alpha").initialize()
        moved.rename(source)
        self.apply("enable", self.pin)
        self.apply("claim", *self.a)
        source.rename(moved)
        self.assertEqual(self.snapshot, self.invoke("status"))
        self.apply("shutdown")
        self.assertEqual("draining", self.snapshot[1])
        self.invoke("reconcile", self.snapshot[0], *self.a, "unknown", project="beta", code=3)
        self.apply("reconcile", *self.a, "unknown")
        self.assertEqual(["off", self.pin, [[self.a, "unknown"]]], self.snapshot[1:])
        self.invoke("reconcile", self.snapshot[0], *self.a, "unknown", code=3)
        for pin in (self.pin, self.second):
            self.invoke("enable", self.snapshot[0], pin, code=3)
        self.assertEqual(self.snapshot, self.invoke("status"))
        moved.rename(source)
        self.apply("enable", self.pin)
        source.rename(moved)
        self.invoke("claim", self.snapshot[0], *self.b, project="beta", code=3)
        self.assertEqual(self.snapshot, self.invoke("status"))
        moved.rename(source)
        self.invoke("claim", self.snapshot[0], *self.a, code=3)
        self.apply("claim", *self.b, project="beta")
        source.rename(moved)
        self.apply("shutdown")
        self.apply("settle", *self.b, 7, project="beta")
        self.assertEqual(["off", self.pin, [[self.a, "unknown"], [self.b, 7]]], self.invoke("status")[1:])

    def test_recovery_rejects_substitute_and_dangling_source_paths(self):
        source = self.fixture.source
        moved = source.rename(self.fixture.root / "moved")
        for substitute in (moved, self.fixture.root / "absent", self.operator / "missing"):
            with self.assertRaises((ValueError, OSError)):
                Coordinator(substitute, self.operator, "alpha").status()
        source.symlink_to(moved)
        self.invoke("status", code=3)
        moved.rename(self.fixture.root / "elsewhere")
        self.invoke("status", code=3)

    def test_initialization_refuses_an_operator_containing_the_aliased_source(self):
        parent = self.fixture.root / "Factory"
        parent.mkdir(mode=0o700)
        alias = self.fixture.root / "factory"
        checkout = self.fixture.source.rename(parent / "checkout")
        with staging.case_alias(parent, alias):
            with self.assertRaises(ValueError):
                Coordinator(alias / checkout.name, parent, "alpha").initialize()
        self.assertEqual([checkout], list(parent.iterdir()))
        sibling = self.fixture.root / "Factory-other"
        sibling.mkdir(mode=0o700)
        self.assertEqual("off", Coordinator(checkout, sibling, "alpha").initialize().mode)

    def test_existing_installation_keeps_its_control_directory_private(self):
        control = self.operator / ".factory-admission"
        original = {entry: entry.read_bytes() for entry in control.iterdir()}
        for action in ("stage", "verify"):
            with self.subTest(action=action):
                code, error = self.fixture.invoke(action, operator=control)
                self.assertNotEqual(0, code, error)
                self.assertIn("Reserved admission directory", error)
        self.assertEqual(set(original), set(control.iterdir()))
        for entry, content in original.items():
            self.assertEqual(content, entry.read_bytes())
        self.assertEqual(self.snapshot, self.invoke("status"))

    def test_interruption_rejects_normal_completion_and_barrier_failure(self):
        self.apply("enable", self.pin)
        with patch.object(subprocess.Popen, "kill", lambda child: None):
            with self.assertRaises(AssertionError):
                self.interrupt("before", "claim", *self.a)
        with patch.object(subprocess.Popen, "kill", lambda child: self.release(child)):
            with self.assertRaises(AssertionError):
                self.interrupt("after", "claim", *self.a)

    def test_bound_control_cannot_start_a_second_history_or_redirect_a_reader(self):
        control = self.operator / ".factory-admission"
        journal = control / "journal"
        before = journal.read_bytes()
        alias = self.fixture.root / "state"
        alias.mkdir(mode=0o700)
        coordinator = Coordinator(self.fixture.source, alias, "alpha")
        with staging.bound_directory(alias, control, storage=control):
            with self.assertRaisesRegex(ValueError, "Reserved admission"):
                coordinator.initialize()
            with self.assertRaisesRegex(ValueError, "Reserved admission"):
                Coordinator(self.fixture.source, alias, "alpha")
            with self.assertRaisesRegex(ValueError, "Reserved admission"):
                coordinator.status()
            self.assertEqual(self.snapshot[0][0], Coordinator(self.fixture.source, self.operator, "alpha").status().installation)
        self.assertEqual([], list(alias.iterdir()))
        self.assertEqual(before, journal.read_bytes())

    def test_initialize_checks_mount_ancestry_again_before_publication(self):
        target = self.fixture.root / "state"
        target.mkdir(mode=0o700)
        coordinator = Coordinator(self.fixture.source, target, "alpha")
        for backing, diagnostic in ((self.fixture.revision, "outside revision"),
                                    (self.operator / ".stage-pending-export", "outside revision"),
                                    (self.fixture.source / "private", "outside the source")):
            with self.subTest(backing=backing), staging.bound_directory(target, backing):
                with self.assertRaisesRegex(ValueError, diagnostic):
                    coordinator.initialize()
                self.assertEqual([], list(target.iterdir()))
        with staging.bound_directory(self.fixture.source, target / "checkout"):
            with self.assertRaisesRegex(ValueError, "contain the source"):
                coordinator.initialize()
        self.assertEqual([], list(target.iterdir()))
        self.fixture.verify()
        with staging.bound_directory(target, self.fixture.root / "safe"):
            self.assertEqual("off", coordinator.initialize().mode)
            self.assertEqual("off", Coordinator(self.fixture.source, target, "alpha").status().mode)

    def test_changed_or_unreadable_mount_evidence_stops_initialization(self):
        target = self.fixture.root / "private"
        target.mkdir(mode=0o700)
        coordinator = Coordinator(self.fixture.source, target, "alpha")
        with staging.bound_directory(target, self.fixture.root / "safe") as mountinfo:
            records = mountinfo.open("rb").read()
            changed = records.replace(b"/safe ", b"/other ")
            mountinfo.open.side_effect = [BytesIO(records), BytesIO(changed)]
            with self.assertRaisesRegex(ValueError, "mount ancestry changed"):
                coordinator.initialize()
            mountinfo.open.side_effect = PermissionError
            with self.assertRaises(PermissionError):
                coordinator.initialize()
        self.assertEqual([], list(target.iterdir()))

    def test_journal_and_record_mounts_close_claim_and_recovery_before_writes(self):
        self.apply("enable", self.pin)
        control = self.operator / ".factory-admission"
        prior = {entry: entry.read_bytes() for entry in control.iterdir()}
        for entry in (control, control / "journal", control / "witness"):
            with (self.subTest(entry=entry.name),
                  staging.bound_directory(self.fixture.source / "slot", entry, storage=entry)):
                fresh = Coordinator(self.fixture.source, self.operator, "alpha")
                with self.assertRaises(ValueError):
                    fresh.apply(tuple(self.snapshot[0]), "claim", *self.a, deadline=monotonic() + staging.FIXTURE_TIMEOUT)
                with self.assertRaises(ValueError):
                    fresh.status()
            self.assertEqual(prior, {entry: entry.read_bytes() for entry in control.iterdir()})
        self.assertEqual(self.snapshot, self.invoke("status"))

    def test_mounted_scratch_stops_reconciliation_and_preserves_pending_usage(self):
        self.apply("enable", self.pin)
        self.apply("claim", *self.a)
        control = self.operator / ".factory-admission"
        prior = {entry: entry.read_bytes() for entry in control.iterdir()}
        sentinel = self.fixture.root / "sentinel"
        sentinel.write_bytes(b"fixture")
        with staging.bound_directory(control / "pending", sentinel, storage=sentinel):
            fresh = Coordinator(self.fixture.source, self.operator, "alpha")
            with self.assertRaisesRegex(ValueError, "journal contains a mount"):
                fresh.apply(tuple(self.snapshot[0]), "reconcile", *self.a, "unknown",
                            deadline=monotonic() + staging.FIXTURE_TIMEOUT)
        self.assertEqual(prior, {entry: entry.read_bytes() for entry in control.iterdir()})
        self.assertEqual(b"fixture", sentinel.read_bytes())
        self.assertEqual(self.snapshot, self.invoke("status"))
        self.apply("reconcile", *self.a, "unknown")

    def test_initialization_checks_the_opened_temporary_journal_before_writing(self):
        operator = self.fixture.root / "fresh"
        operator.mkdir(mode=0o700)
        temporary = operator / (".stage-" + INSTALL)
        coordinator = Coordinator(self.fixture.source, operator, "alpha")
        with (patch.object(admission, "uuid4", return_value=UUID(hex=INSTALL)),
              staging.bound_directory(self.fixture.source / "slot", temporary, storage=temporary)):
            with self.assertRaises(ValueError):
                coordinator.initialize()
        self.assertFalse((operator / ".factory-admission").exists())
        self.assertEqual([], list(temporary.iterdir()))

    def test_unobservable_operator_ancestry_blocks_initialization(self):
        operator = self.fixture.root / "fresh"
        operator.mkdir(mode=0o700)
        coordinator = Coordinator(self.fixture.source, operator, "alpha")
        with staging.bound_directory(operator, self.fixture.root / "hidden" / "child", device="8:2"):
            with self.assertRaisesRegex(ValueError, "backing ancestry"):
                coordinator.initialize()
        self.assertEqual([], list(operator.iterdir()))

    def test_existing_coordinator_rechecks_physical_control_alias_on_use(self):
        coordinator = Coordinator(self.fixture.source, self.operator, "alpha")
        alias = self.operator.parent / ".factory-admission"
        lookup = Path.lstat

        def aliased_lookup(path):
            return lookup(self.operator if path == alias else path)

        with patch.object(Path, "lstat", aliased_lookup):
            with self.assertRaisesRegex(ValueError, "Operator nested in admission state"):
                coordinator.status()
        self.assertEqual(self.snapshot, self.invoke("status"))

    def test_interrupted_initialization_allows_retry_only_before_publication(self):
        self.operator = self.fixture.root / "fresh"
        self.operator.mkdir(mode=0o700)
        with self.process("init", barrier="before") as holder:
            self.kill_at_barrier(holder)
        self.invoke("status", code=3)
        coordinator = Coordinator(self.fixture.source, self.operator, "alpha")
        sync = os.fsync

        def interrupt_parent_sync(fd):
            sync(fd)
            if os.path.samestat(os.fstat(fd), self.operator.stat()):
                raise InterruptedError

        with patch.object(os, "fsync", interrupt_parent_sync), self.assertRaises(InterruptedError):
            coordinator.initialize()
        result = self.invoke("status")
        self.assertEqual(["off", None, []], result[1:])
        entries = set(self.operator.iterdir())
        self.invoke("init", code=3)
        self.assertEqual(entries, set(self.operator.iterdir()))
        self.assertEqual(result, self.invoke("status"))

    def test_failed_parent_sync_blocks_reopened_enable_and_claim_until_synced(self):
        self.operator = self.fixture.root / "unsynced"
        self.operator.mkdir(mode=0o700)
        code, error = self.fixture.invoke("stage", operator=self.operator)
        self.assertEqual(0, code, error)
        coordinator = Coordinator(self.fixture.source, self.operator, "alpha")
        sync = os.fsync

        def interrupt_parent_sync(fd):
            if os.path.samestat(os.fstat(fd), self.operator.stat()):
                raise InterruptedError
            sync(fd)

        with patch.object(os, "fsync", interrupt_parent_sync), self.assertRaises(InterruptedError):
            coordinator.initialize()
        result = self.invoke("status")
        self.assertEqual(["off", None, []], result[1:])
        fresh = Coordinator(self.fixture.source, self.operator, "alpha")
        with patch.object(os, "fsync", interrupt_parent_sync), self.assertRaises(InterruptedError):
            fresh.apply(tuple(result[0]), "enable", self.pin, deadline=monotonic() + staging.FIXTURE_TIMEOUT)
        self.assertEqual(result, self.invoke("status"))
        self.snapshot = result
        self.a[0] = result[0][0]
        self.apply("enable", self.pin)
        reopened = Coordinator(self.fixture.source, self.operator, "alpha")
        with patch.object(os, "fsync", interrupt_parent_sync), self.assertRaises(InterruptedError):
            reopened.apply(tuple(self.snapshot[0]), "claim", *self.a, deadline=monotonic() + staging.FIXTURE_TIMEOUT)
        self.assertEqual(self.snapshot, self.invoke("status"))
        self.apply("claim", *self.a)
        self.assertEqual([[self.a, "pending"]], self.invoke("status")[3])

    def test_invalid_other_witness_slot_preserves_evidence_and_blocks_claim(self):
        self.apply("enable", self.pin)
        control = self.operator / ".factory-admission"
        journal = control / "journal"
        witness = control / "witness"
        original = journal.read_bytes()
        digest = json.loads(original)[0]
        for pair in ([{}, digest], [digest, {}], [None, digest], [digest, digest]):
            witness.write_text(json.dumps(pair))
            damaged = witness.read_bytes()
            self.invoke("status", code=3)
            self.invoke("claim", self.snapshot[0], *self.a, code=3)
            self.assertEqual(original, journal.read_bytes())
            self.assertEqual(damaged, witness.read_bytes())

    def test_expiry_during_final_directory_sync_holds_claim_for_reconciliation(self):
        self.apply("enable", self.pin)
        coordinator = Coordinator(self.fixture.source, self.operator, "alpha")
        journal = self.operator / ".factory-admission" / "journal"
        original = journal.stat()
        sync = os.fsync
        deadline = monotonic() + staging.FIXTURE_TIMEOUT
        with staging.fixture_deadline(deadline), patch("factory_admission.monotonic", return_value=monotonic()) as clock:
            def expire_after_publication(fd):
                sync(fd)
                if not os.path.samestat(original, journal.stat()):
                    clock.return_value = deadline

            with patch.object(os, "fsync", expire_after_publication), self.assertRaises(TimeoutError):
                coordinator.apply(tuple(self.snapshot[0]), "claim", *self.a, deadline=deadline)
        self.snapshot = self.invoke("status")
        self.assertEqual([[self.a, "pending"]], self.snapshot[3])
        self.invoke("claim", self.snapshot[0], *self.b, code=3, project="beta")
        self.apply("reconcile", *self.a, "unknown")
        self.apply("enable", self.pin)
        self.invoke("claim", self.snapshot[0], *self.a, code=3)

    def test_explicit_enable_checks_staged_contents_on_selection_and_each_claim(self):
        self.assertEqual(["off", None, []], self.snapshot[1:])
        self.invoke("claim", self.snapshot[0], *self.a, code=3)
        for pin in ("HEAD", "0" * 40):
            self.invoke("enable", self.snapshot[0], pin, code=3)
        self.apply("enable", self.second)
        self.invoke("claim", self.snapshot[0], *self.a, code=3)
        self.apply("shutdown")
        self.apply("enable", self.pin)
        self.fixture.revision.joinpath("AGENTS.md").write_text("changed")
        self.invoke("claim", self.snapshot[0], *self.a, code=3)
        self.assertEqual(self.snapshot, self.invoke("status"))
        self.apply("shutdown")
        self.invoke("enable", self.snapshot[0], self.pin, code=3)
        self.apply("enable", self.second)

    def test_new_and_missing_records_and_redirects_never_restore_permission(self):
        self.apply("enable", self.pin)
        old = self.operator
        self.operator = self.fixture.root / "redirect"
        self.operator.symlink_to(old)
        self.invoke("claim", self.snapshot[0], *self.a, code=3)
        self.operator = self.fixture.root / "other"
        self.operator.mkdir(mode=0o700)
        self.invoke("status", code=3)
        other = self.invoke("init")
        self.invoke("claim", self.snapshot[0], *self.a, code=3)
        self.invoke("enable", other[0], self.pin, code=3)
        self.operator = old
        journal = old / ".factory-admission" / "journal"
        moved = self.fixture.root / "saved"
        journal.rename(moved)
        self.invoke("init", code=3)
        self.invoke("status", code=3)
        for link in (os.symlink, os.link):
            link(moved, journal)
            self.invoke("claim", self.snapshot[0], *self.a, code=3)
            journal.unlink()
        moved.rename(journal)
        journal.chmod(0o644)
        self.invoke("status", code=3)
        journal.chmod(0o600)
        self.assertEqual(self.snapshot, self.invoke("status"))
        journal.write_text('{"mode":"on"}')
        self.invoke("enable", self.snapshot[0], self.pin, code=3)
        self.invoke("claim", self.snapshot[0], *self.a, code=3)

    def test_two_projects_observe_both_serial_orders_of_claim_and_shutdown(self):
        self.apply("enable", self.pin)
        first = self.snapshot[0]
        with self.process("claim", first, *self.a, barrier="before") as holder:
            self.invoke("shutdown", first, code=4, project="beta")
            self.assertEqual(0, self.release(holder))
        self.invoke("shutdown", first, code=3, project="beta")
        self.snapshot = self.invoke("status")
        self.apply("shutdown", project="beta")
        self.assertEqual("draining", self.snapshot[1])
        for operation, values in (("claim", self.b), ("enable", [self.second]), ("enable", [self.pin]),
                                  ("settle", [*self.a[:2], "beta", *self.a[3:], 3])):
            self.invoke(operation, self.snapshot[0], *values, code=3, project="beta")
        self.apply("settle", *self.a, 3)
        self.assertEqual(["off", self.pin, [[self.a, 3]]], self.snapshot[1:])
        self.invoke("settle", self.snapshot[0], *self.a, 3, code=3)
        self.apply("enable", self.pin)
        with self.process("shutdown", self.snapshot[0], barrier="before") as holder:
            self.invoke("claim", self.snapshot[0], *self.b, code=4, project="beta")
            self.assertEqual(0, self.release(holder))
        self.snapshot = self.invoke("status")
        self.invoke("claim", self.snapshot[0], *self.b, code=3, project="beta")
        self.apply("enable", self.pin)
        self.apply("claim", *self.b, project="beta")

    def release(self, holder):
        _, error = holder.communicate(b"+", timeout=staging.FIXTURE_TIMEOUT)
        self.assertFalse(error, error)
        return holder.returncode

    def kill_at_barrier(self, process):
        process.kill()
        _, error = process.communicate(timeout=staging.FIXTURE_TIMEOUT)
        self.assertEqual(-signal.SIGKILL, process.returncode, error)

    def interrupt(self, boundary, operation, *values):
        with self.process(operation, self.snapshot[0], *values, barrier=boundary) as process:
            self.kill_at_barrier(process)
        return self.invoke("status")

    def test_loss_on_either_side_of_each_publication_never_replays_an_attempt(self):
        self.apply("enable", self.pin)
        for operation, values, mode, usage in (("claim", self.a, "on", "pending"),
                                               ("shutdown", [], "draining", "pending"),
                                               ("reconcile", [*self.a, "unknown"], "off", "unknown")):
            self.assertEqual(self.snapshot, self.interrupt("before", operation, *values))
            self.snapshot = self.interrupt("after", operation, *values)
            self.assertEqual([mode, self.pin, [[self.a, usage]]], self.snapshot[1:])
            self.invoke(operation, self.snapshot[0], *values, code=3)
            self.invoke("claim", self.snapshot[0], *self.a, code=3)
        self.apply("enable", self.second)
        self.assertEqual([[self.a, "unknown"]], self.snapshot[3])

    def test_other_project_cannot_present_the_exact_outstanding_receipt(self):
        self.apply("enable", self.pin)
        self.invoke("claim", self.snapshot[0], *self.a, code=3, project="beta")
        self.apply("claim", *self.a)
        for action in ("settle", "reconcile"):
            self.invoke(action, self.snapshot[0], *self.a, 2, code=3, project="beta")
        self.assertEqual(self.snapshot, self.invoke("status"))

    def test_interrupted_normal_settlement_preserves_exact_spent_usage_once(self):
        self.apply("enable", self.pin)
        self.apply("claim", *self.a)
        self.assertEqual(self.snapshot, self.interrupt("before", "settle", *self.a, 4))
        self.snapshot = self.interrupt("after", "settle", *self.a, 4)
        self.assertEqual(["on", self.pin, [[self.a, 4]]], self.snapshot[1:])
        self.invoke("settle", self.snapshot[0], *self.a, 5, code=3)
        self.invoke("claim", self.snapshot[0], *self.a, code=3)

    def test_changed_history_and_an_older_valid_snapshot_cannot_release_a_spent_attempt(self):
        self.apply("enable", self.pin)
        ledger = self.operator / ".factory-admission" / "journal"
        before = ledger.read_bytes()
        self.apply("claim", *self.a)
        self.apply("settle", *self.a, 7)
        settled = ledger.read_bytes()
        edited = settled.replace(b"attempt-1", b"attempt-9")
        digest, record = json.loads(edited)
        recalculated = sha256(json.dumps(record, separators=(",", ":")).encode("ascii")).hexdigest()
        for damaged in (before, edited, edited.replace(digest.encode(), recalculated.encode())):
            ledger.write_bytes(damaged)
            self.invoke("status", code=3)
            self.invoke("claim", self.snapshot[0], *self.a, code=3)
        ledger.write_bytes(settled)
        self.assertEqual(self.snapshot, self.invoke("status"))

    def assert_private_scratch_refused(self, name):
        self.apply("enable", self.pin)
        control = self.operator / ".factory-admission"
        scratch = control / name
        sentinel = b"private fixture content\x00\xff"
        scratch.write_bytes(sentinel)
        scratch.chmod(0o600)
        journal = control / "journal"
        witness = control / "witness"
        before = journal.read_bytes(), witness.read_bytes()
        with scratch.open("rb") as original:
            self.invoke("claim", self.snapshot[0], *self.a, code=3)
            self.assertEqual(sentinel, original.read())
        self.assertEqual(sentinel, scratch.read_bytes())
        self.assertEqual(before, (journal.read_bytes(), witness.read_bytes()))
        self.assertEqual(self.snapshot, self.invoke("status"))
        scratch.unlink()
        self.apply("claim", *self.a)

    def test_foreign_private_candidate_preserves_bytes_and_history(self):
        self.assert_private_scratch_refused("pending")

    def test_foreign_private_witness_preserves_bytes_and_history(self):
        self.assert_private_scratch_refused("next")

    def test_each_exclusive_create_refuses_a_collision_at_open(self):
        control = self.operator / ".factory-admission"
        coordinator = Coordinator(self.fixture.source, self.operator, "alpha")
        sentinel = b"existing fixture bytes\x00\xff"
        journal = control / "journal"
        witness = control / "witness"
        before = journal.read_bytes(), witness.read_bytes()
        original_open = os.open
        for position in (1, 2):
            created = []

            def collide(name, flags, *args, **kwargs):
                if flags & os.O_CREAT and kwargs.get("dir_fd") is not None:
                    created.append(control / name)
                    if len(created) == position:
                        with created[-1].open("xb") as foreign:
                            foreign.write(sentinel)
                        created[-1].chmod(0o600)
                return original_open(name, flags, *args, **kwargs)

            with self.subTest(position=position):
                with patch.object(os, "open", collide), self.assertRaises(FileExistsError):
                    coordinator.apply(tuple(self.snapshot[0]), "enable", self.pin, deadline=monotonic() + staging.FIXTURE_TIMEOUT)
                self.assertEqual(sentinel, created[position - 1].read_bytes())
                self.assertEqual(before, (journal.read_bytes(), witness.read_bytes()))
                self.assertEqual(self.snapshot, self.invoke("status"))

    def test_witnessed_interrupted_candidate_from_the_fixed_name_format_recovers(self):
        self.apply("enable", self.pin)
        self.assertEqual(self.snapshot, self.interrupt("before", "claim", *self.a))
        control = self.operator / ".factory-admission"
        candidate, = control.glob("pending-*")
        candidate.rename(control / "pending")
        self.apply("shutdown")
        self.assertEqual(["off", self.pin, []], self.invoke("status")[1:])
        self.apply("enable", self.pin)

    def test_interrupted_preparation_leaves_the_authoritative_journal_usable(self):
        coordinator = Coordinator(self.fixture.source, self.operator, "alpha")
        dump = json.dump
        for position in (1, 2):
            calls = 0

            def interrupt(data, stream, **options):
                nonlocal calls
                calls += 1
                if calls == position:
                    stream.write("[")
                    raise InterruptedError
                dump(data, stream, **options)

            with patch.object(json, "dump", interrupt), self.assertRaises(InterruptedError):
                coordinator.apply(tuple(self.snapshot[0]), "enable", self.pin, deadline=monotonic() + staging.FIXTURE_TIMEOUT)
            self.assertEqual(self.snapshot, self.invoke("status"))
            self.apply("enable", self.pin)
            self.apply("shutdown")

    def test_an_alias_inside_another_worktree_blocks_initialization(self):
        target = self.fixture.root / "private"
        target.mkdir(mode=0o700)
        worktree = self.fixture.root / "other-project"
        worktree.mkdir()
        (worktree / ".git").touch()
        coordinator = Coordinator(self.fixture.source, target, "alpha")
        with staging.bound_directory(target, worktree / "ordinary"):
            with self.assertRaisesRegex(ValueError, "outside worktrees"):
                coordinator.initialize()
        with staging.bound_directory(target, self.fixture.root / "safe", self.fixture.source / "slot"):
            with self.assertRaisesRegex(ValueError, "outside the source"):
                coordinator.initialize()
        self.assertEqual([], list(target.iterdir()))

    def test_insecure_scratch_file_and_nested_control_directory_refuse_admission(self):
        self.apply("enable", self.pin)
        control = self.operator / ".factory-admission"
        nested = control / "nested"
        nested.mkdir(mode=0o700)
        self.operator = self.operator / ".FACTORY-Admission" / "nested"
        self.invoke("init", code=3)
        self.operator = nested
        self.invoke("init", code=3)
        self.operator = self.fixture.operator
        scratch = control / "pending"
        scratch.write_bytes(b"untouched")
        scratch.chmod(0o644)
        self.invoke("claim", self.snapshot[0], *self.a, code=3)
        self.assertEqual(b"untouched", scratch.read_bytes())
        self.assertEqual(self.snapshot, self.invoke("status"))

    def test_deadline_expiring_while_preparing_a_record_never_publishes_it(self):
        coordinator = Coordinator(self.fixture.source, self.operator, "alpha")
        dump = json.dump
        deadline = monotonic() + staging.FIXTURE_TIMEOUT
        with staging.fixture_deadline(deadline), patch("factory_admission.monotonic", return_value=monotonic()) as clock:
            def expire(*args, **kwargs):
                dump(*args, **kwargs)
                clock.return_value = deadline

            with patch.object(json, "dump", expire), self.assertRaises(TimeoutError):
                coordinator.apply(tuple(self.snapshot[0]), "enable", self.pin, deadline=deadline)
        self.assertEqual(self.snapshot, self.invoke("status"))

    def test_explicit_reconciliation_before_shutdown_releases_abandoned_command(self):
        self.apply("enable", self.pin)
        self.snapshot = self.interrupt("after", "claim", *self.a)
        self.invoke("claim", self.snapshot[0], *self.b, code=3, project="beta")
        self.apply("reconcile", *self.a, "unknown")
        self.assertEqual("off", self.snapshot[1])
        self.apply("enable", self.pin)
        self.invoke("claim", self.snapshot[0], *self.a, code=3)
        self.apply("claim", *self.b, project="beta")


if __name__ == "__main__":
    if sys.argv[1:2] == ["--fixture"]:
        sys.exit(child(json.loads(sys.argv[2])))
    unittest.main()
