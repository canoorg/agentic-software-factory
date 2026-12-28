# Stage a Factory revision

Use a trusted local Factory worktree, Python 3.11 or later, system Git, and a private directory on a local macOS or Linux filesystem that supports exclusive rename. Run the command from a trusted copy of the tooling. A verifier taken from the candidate could report success for its own changes.

Obtain the full commit ID independently, for example from the owner's approved release record. Confirm the repository identity and review the committed inputs before accepting the pin. Keep the approved ID outside the revision directory. A branch, a tag or the current checkout can move.

This example stages the MAN-165 base revision. Set `source` to the trusted worktree holding that commit and `tool` to the reviewed staging command. Create the operator directory once, outside all worktrees, under an ancestor controlled by the operator. Use its physical absolute path. For example, on macOS a directory under `/var` may have a physical path under `/private/var`.

Stage and verify check for a `.git` entry in every directory from the filesystem root through the operator directory. Search permission is sufficient on the ancestors. Only a lookup reporting that the entry is absent permits traversal. A dangling symlink, access denial or I/O error stops the command.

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
