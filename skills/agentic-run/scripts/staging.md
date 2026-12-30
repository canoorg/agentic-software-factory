# Stage a Factory revision

Use a trusted local Factory worktree, Python 3.11 or later, system Git, and a private directory on a local macOS or Linux filesystem that supports exclusive rename. Run the command from a trusted copy of the tooling. A verifier taken from the candidate could report success for its own changes.

Obtain the full commit ID independently, for example from the owner's approved release record. Confirm the repository identity and review the committed inputs before accepting the pin. Keep the approved ID outside the revision directory. A branch, a tag or the current checkout can move.

This example stages the MAN-165 base revision. Set `source` to the trusted worktree holding that commit and `tool` to the reviewed staging command. Create the operator directory once, outside all worktrees, under an ancestor controlled by the operator. Use its physical absolute path. For example, on macOS a directory under `/var` may have a physical path under `/private/var`.

Keep the mount namespace and directory names stable during each operation. On Linux, stage, verify and admission match each opened directory's procfs mount ID and canonical path to one mountinfo ancestry. A stacked filesystem can report a different device number through `fstat` than through mountinfo. The coordinator opens the mount points independently and requires a one-to-one mapping between the two sets of devices used in the comparison. Where another mount exposes a second path to the same backing directory, both paths must identify the same device and inode on their respective mounts. The coordinator holds the descriptors, reopens the names and rereads mountinfo before allowing the operation.

The operator path and its backing directories must stay outside the journal, retained revisions and pending exports. The source and operator must be disjoint in both directions, including across nested mounts. Starting at each endpoint, the coordinator follows each verified alternate path and its parents. At a mount boundary it also checks any exposed views of the directory covered by the mount. A path through another checkout or a Git marker on any verified operator ancestor stops stage, verify and admission. A sibling bind is usable when the namespace exposes its complete backing ancestry. At each mount rooted below the filesystem root, another verified view must expose that same directory from a strictly higher backing root. The walk checks each distinct view and ancestor, including those reached through an alias, until it reaches the filesystem root. A container that exposes only a checkout child cannot establish this chain. Use a private directory on a fully visible local filesystem for staging and recovery. For recovery after checkout removal the coordinator checks the closest existing source ancestor and the missing suffix. An unavailable or inconsistent directory or mount record stops the operation. Restore the trusted view before reconciling outstanding attempts. macOS uses the physical directory checks without procfs.

The six sanitized mountinfo records in `test_stage_factory.py` come from the coordinator’s disposable read-only Linux mounts on 2026-12-30 at 14:41:25 UTC, recorded in M8 under “MAN-170 review and Linux mount sample on 272060e”. The later “MAN-170 descriptor measurements on 06ab20b6” supplies the second set of mount IDs, the matching fdinfo IDs and the observed device pair of `0:52` in mountinfo and `0:50` in fstat for all six directories. The in-memory fixture assigns a synthetic namespace root and inode numbers to represent the observed directory identities. Its positive control adds a synthetic view of the complete backing filesystem at `/volume`. The partial-view case omits that mount. The host proof must exercise actual mounts on the final candidate.

Stage, verify and admission compare directory identities in both directions. Neither directory may contain the other, even through a case alias. A separate sibling is allowed. Use a filesystem with stable device and inode identities. The operator path is checked for a `.git` entry in every directory from the filesystem root through the operator directory. Search permission is sufficient on the ancestors. Only a lookup reporting that the entry is absent permits traversal. A dangling symlink, access denial or I/O error stops the command.

```sh
source="$HOME/src/agentic-software-factory"
tool="$source/skills/agentic-run/scripts/stage_factory.py"
pin=6fcf36bbf4f78cfe43db14118a208c1a0897e642
operator="$HOME/factory-revisions"
mkdir -m 700 "$operator" || exit 1
operator=$(cd -P -- "$operator" && pwd -P) || exit 1
python3 -IB "$tool" stage "$source" "$pin" "$operator"
python3 -IB "$tool" verify "$source" "$pin" "$operator"
```

Both commands print the revision path on success. Stage reads Git objects directly, including committed Pi settings, roles and policies. It preserves regular files as 0644 or 0755 and creates private directories. The sole permitted symlink is the committed root compatibility link for older documents. Its relative target must be the regular root file `AGENTS.md`, which holds the rules. Path components use portable ASCII letters, digits, spaces, and `._+@-`, with distinct case-insensitive names and no trailing dot or space.

Both commands check each Git entry against the reviewed distribution paths in the staging tool. A new file or directory anywhere in the pinned tree stops the command unless its exact path and entry type are allowed. This excludes machine credentials such as `.netrc` and `.config/gitlab-token`, including nested copies and case variants. The distributed Pi settings belong at `skills/agentic-run/pi/settings.json`. When the Factory adds or renames a distributed file, review that path and update the trusted tool before staging the new pin. Review the contents of approved files when choosing the pin.

On macOS, use a mode-0700 operator directory with no extended access control list (ACL). An ACL can grant someone else access even when the mode is 0700. Both commands inspect the opened operator directory. Verification also checks the revision directory and every entry, including the compatibility link itself. An extended ACL or a failure to inspect it stops the command.

The operator must own the revision directory, every nested directory, every regular file and the compatibility link. Each regular file and the link must have exactly one filesystem name. The verifier checks the link's own mode. Staging with umask 0077 produces mode 0700 on macOS. Ordinary Linux symlinks have mode 0777.

Stage publishes the completed directory under its full commit ID in one exclusive rename. Use the same operator directory for each pin so revisions are siblings. Stage and verify refuse operator paths that contain a pending export name (`.stage-*`) or a revision name (40 or 64 hexadecimal digits). A collision leaves the existing directory intact. An abrupt process kill can leave a private `.stage-*` directory. Only a full commit ID selects a revision. Verify opens that revision read-only, compares its full membership, contents, link targets and modes to Git, and returns a nonzero exit status on a mismatch. Keep the operator directory under exclusive operator control during verification and selection.

To roll back, supply the retained earlier pin to the same verify command and select the earlier path it prints. Keep account settings, sign-ins, claims, job state and logs outside all revision directories. Verification establishes file identity only. Account use, dispatch, installation and switching the coordinator require separate authorization under MAN-155.

## Offline admission and shutdown

Use the reviewed `factory_admission.Coordinator(source, operator, project)` from the scripts directory. Supply the physical source and operator paths as absolute Path objects. The trusted launcher supplies a stable project identity independently of the ticket. All projects share one operator directory. Keep its ancestors, source and staged revisions under exclusive operator control. Use a local filesystem with directory locks, atomic rename and directory fsync. Keep the coordinator outside the candidate revision.

The coordinator checks the opened private journal directory before reading history, writing initial records or reconciling usage. On Linux the directory must be a direct child on the locked operator mount. Its visible aliases and backing parents must pass the same worktree and source separation checks as the operator. The journal and temporary initialization directory may use their own reserved name at the verified endpoint. Independent mounts of a record or mounts attached inside the journal stop access. Each opened record, witness and scratch file must belong to its parent mount at the expected name. A refusal leaves existing receipts in place. Restore a verifiable layout and inspect status before continuing.

Call `initialize()` once for a new installation. It syncs an off installation in a private staging sibling and publishes the complete directory exclusively as `.factory-admission`. The reserved name applies to every operator path component, including case variants and physical aliases. If interrupted before publication on a known fresh installation, confirm the control entry is absent under exclusive operator control and repeat initialization. An abandoned `.stage-` sibling has no authority. After publication, even if parent sync or the response failed, reopen the published state with `status()`. Pass the returned installation and version pair as `state.cursor` to each `apply(state.cursor, operation, *values, deadline=deadline)`. Use the returned state for the next operation. A busy nonblocking lock, stale cursor, timeout or error grants no permission. Inspect status after contention or an uncertain result.

| Operation | Values | Result |
| --- | --- | --- |
| enable | Independently approved full commit ID | From off, verify the staged revision against Git and turn on. Select a different retained pin only through this step. |
| claim | Installation ID, pin, project, ticket, fresh attempt ID | While on and idle, verify again and record one pending command across all projects. Only a successful return permits dispatch once. |
| shutdown | None | Turn off immediately when idle. Otherwise enter draining and refuse claims and enables. |
| settle | Exact five claim fields and nonnegative integer usage | Record usage once. Finish draining by turning off, otherwise stay on. |
| reconcile | Exact five claim fields and confirmed usage or `"unknown"` | After independently confirming the abandoned command has stopped, close the pending attempt and turn off. Explicitly enable to resume. |

Every enable and claim syncs the locked operator directory before recording the transition. This confirms publication even if initialization stopped before the parent sync. Status can still report visible state during a sync failure. Withhold dispatch until a new claim succeeds. Hosts without directory sync cannot grant admission.

After process loss, read status in a new process. Never dispatch from history or retry an uncertain call. Treat pending usage as unknown until accounted for. Attempt IDs stay spent across projects and pin changes. The coordinator syncs a private candidate and a witness identifying the old and proposed records before atomically replacing the journal. The witness holds two distinct lowercase SHA-256 digests, with a null predecessor only for the initial empty journal. Both slots must be valid and one must match the journal. An interruption leaves the old or new journal authoritative. Replay indexes spent IDs once while retaining each full receipt for settlement. Each transaction creates both scratch files exclusively under fresh names while holding the operator lock. A collision stops the transition before publication. After an interruption, a fresh coordinator reads the journal and witness and uses new scratch names for the next explicit transition. Abandoned transaction files grant no rights and may remain for offline inspection.

For the earlier fixed-name format, a remaining `next` stops writes. A remaining `pending` can be removed under the lock only when its checksum, file identity, installation binding and the published witness prove it is the unpublished successor of the current journal. Any other fixed-name collision leaves the file and journal intact for investigation. Missing or invalid state requires offline investigation. Preserve the directory and reconcile against independent evidence before recovery. Never initialize over it or restore a stale backup. File identity and checksums detect accidental replacement and edits. The trusted operator can still replace the entire store.

If the checkout disappears, start a fresh coordinator with the exact recorded source path and the same private operator directory. Read status, request shutdown and settle confirmed usage or reconcile a stopped command under the usual lock. A recorded `on` mode alone grants no dispatch rights. Initialization, enable, pin changes and claims require the physical source. Restore the trusted checkout at its original path before enabling again. A different path or a symlink, including a dangling one, fails recovery.

Supply a finite absolute monotonic deadline for each transition. Git reads share the remaining time. The coordinator checks the deadline before replacement and again after the final directory sync and lock release. Expiry after replacement can leave a durable pending claim. Withhold dispatch, inspect status and reconcile the exact receipt before enabling again. Local filesystem calls can stall, so supervise the process under an outer deadline. The disposable tests reuse the measured staging budget below, including its cleanup reserve. They pause independent processes on either side of replacement and reopen after forced termination.

Run `python3 -B skills/agentic-run/scripts/test_factory_admission.py ReadOnlyChecks` for in-memory transitions. Omit the class for the full disposable process proof. MAN-155 still needs to connect every launcher, enforce dispatch and usage accounting, and prove independent end-to-end operation. These checks use no installed state or provider.

## Offline evidence

From the repository root, the first test below failed before implementation because Python could not open the staging command. The rollback regression first reproduced a successful second stage inside the printed revision path, after which the first pin failed verification. Earlier regressions caught sign-in files beside the Pi settings and a second stage writing inside a pending export.

On `ebcd719`, stage and verify both accepted a committed `skills/agentic-run/.claude/settings.local.json`. All 15 earlier tests also passed when a disposable verifier omitted its link-count check. The new hard-link test failed on that copy. It adds a second name outside the revision to the original staged role, then checks that removing the external name restores successful verification.

On `488eceb`, the first new regression saw stage publish a second revision under a mode-0700 directory with an ACL granting list, search and file creation. Verify also accepted the directory. Both commands accepted a root Gemini profile and a mixed-case nested profile. The corrected suite passed 21 tests, including two macOS ACL tests. The interruption case caps a child process's output file size during the second export, then races two processes to publish that revision. Both retained pins must verify afterward.

On `50bb14d`, fresh verification first accepted a fabricated committed `.netrc`. Stage also accepted it. Six credential and unlisted paths produced twelve unexpected successes across the two commands. With the directory-mode check removed in a disposable copy, verification accepted mode 0755 on the revision root and on `agents/` independently. The corrected macOS header passed 27 tests, including three checks that run without writable fixtures.

On `bb7dcec`, verification first accepted a foreign owner on the revision root. It also accepted a foreign owner on a nested directory, role, runner and link. On macOS, changing only the link's mode to 0755 or giving it a second name also passed. The installer check accepted a renamed tracked link when its expected name came from the staging tool. It now checks the public filename independently. The corrected staging suite passed 31 tests, including four read-only controls.

On `1155081`, staging failed with permission denied when the operator could traverse an ancestor but could not list it. The regression runs as a non-root user and checks that both stage and verify succeed beneath that ancestor.

On `72af478`, the first regression staged a revision despite an injected access denial on an ancestor's `.git` lookup. Verification also succeeded despite an injected I/O error. The staging suite now has 35 tests, including a read-only control for lookup errors at the filesystem root and a disposable fixture with a dangling marker.

On `5ef5a0c`, the competing stages called `communicate()` without a deadline. The regression checks that both children start before either result is collected and that startup, timeout and output-read failures propagate after cleanup. On `a47db84`, the ownership and indeterminate-marker cases still passed no timeout to their first in-process Git call. To reproduce the latter check, run `python3 -B skills/agentic-run/scripts/test_stage_factory.py FixtureDeadlines`. Its clock advances between two Git reads and a simulated stall leaves half a second for cleanup. Each case must propagate the timeout and reap its child within the remaining budget.

On 28 December 2026 the isolated macOS coordinator (Python 3.15.2, `a47db84`) timed launch through completed communication using a monotonic clock. The 36 tests took 48.068 s. Maxima rounded up were 0.110 s for 288 direct Git calls, 1.152 s for 169 Python calls and 0.018 s for ten chmod calls. The ten-second per-command deadline leaves at least 8.848 s over the slowest observed command. The coordinator measured the Python commands as a whole, including time spent waiting for their children.

On the MAN-165 macOS worker the same day, the ownership case took 2.479 s and the marker case 1.423 s on `a47db84`, including setup and cleanup. After fixture setup, each of these two test bodies now shares one ten-second monotonic deadline across its stage command, in-process Git reads and final verification. Output collection gets the first nine seconds, leaving at least 6.521 s over the longer measured case. All waits to reap a child, including those inside Python's subprocess cleanup, use the time left until the original deadline. The final second is reserved for cleanup. Killing and reaping a disposable Git process reading stdin took at most 0.003 s over 32 trials on that worker, leaving 0.997 s of margin.

On `7b5db56`, a Git child survived a staging timeout both while the interpreter was waiting for Git and after the interpreter had exited and been reaped. Reproduce both cases with `python3 -B skills/agentic-run/scripts/test_stage_factory.py FactoryStaging.test_timeout_stops_waiting_git_even_after_the_cli_exits`. Git answers a query on a private socket before the test triggers the timeout. The test checks for EOF while its input is still open. Each fixture invocation now keeps a pipe-fed process in its own process group until cleanup, so the group ID stays reserved even if the command exits first. Cleanup signals that group and reaps the direct children within the ten-second deadline. Fixture commits disable automatic Git maintenance.

```sh
TMPDIR=$(cd -P -- "${TMPDIR:-/tmp}" && pwd -P) || exit 1
export TMPDIR
python3 -B skills/agentic-run/scripts/test_stage_factory.py FactoryStaging.test_only_commit_contents_and_modes_reach_the_revision
python3 -B skills/agentic-run/scripts/test_stage_factory.py
```

From `skills/agentic-run/scripts`, run `python3 -B -m unittest test_install.GlobalFiles` to check the policy source and the tracked compatibility link. The first candidate failed one of these three tests on 11 references. The check scans files listed in the Git index, so a run before the staging files enter the index covers only the earlier file list.

A reader without writable storage can run these commands from the repository root. They check tracked distribution paths, fabricated credential paths, directory modes, link metadata, the public compatibility name and refusal on indeterminate marker lookups.

```sh
python3 -B skills/agentic-run/scripts/test_stage_factory.py ReadOnlyChecks
(cd skills/agentic-run/scripts && python3 -B -m unittest test_install.GlobalFiles)
```

Verify the retained export with the independently supplied source and pin, then repeat with `HEAD` and confirm refusal. Match the candidate Git tree to the coordinator's recorded header result and export comparison. Before merge the coordinator also runs the complete macOS and Ubuntu suites on that tree. An earlier pin's result establishes only what passed for that pin.
