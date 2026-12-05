---
name: agentic-milestone-close
description: Close a milestone of the ticket workflow in the end sitting of the master: acceptance file, the owner's steps, read-only analysis of risky steps, secrets, gates, hand-over to the next milestone, clean-up and the report. Use when the master starts the end sitting of a milestone or the owner asks to close one.
argument-hint: "<milestone>"
---

# agentic-milestone-close

The master closes one milestone with the owner. Technical decisions are yours and final once recorded; what the product does, money, publishing, a missing access and deleting what Git cannot rebuild are the owner's (`~/.claude/PRINCIPLES.md`, "Who decides"). `ar` below is `python3 ~/.claude/skills/agentic-run/scripts/agentic-run.py`. The review of the milestone's decisions and costs is the skill `agentic-milestone-review`; this one is the sitting itself.

Project checks plug in where the project names them: its end-sitting ticket (`mode: owner`), its acceptance file, its Make targets. This skill calls them and does not contain them.

## 1. Before the sitting

1. **Acceptance file.** One row per point of the milestone's "done" list, from the Results of the tickets (`ar result`, `ar report . --milestone <M>`), never from memory. Status: `shown` (evidence quoted), `shown with a deviation` (with its changelog entry), `moved by the owner` (with the ticket that carries it), `not found` (where it was looked for). A row that needs the sitting says which step.
2. **Ticket stop.** New work goes to the next milestone unless an acceptance point is red; a red point becomes a fix ticket (`agentic-create`).
3. **The owner's list.** Everything only he can do, put to him once: for each step what it does, how long it takes, what it costs and what can go wrong.

## 2. Risky steps: analyse first

A destructive or never-run step (a rehearsal, a destroy, a migration) is analysed read-only by a subagent before its first action: the document it follows, step by step, against the real state. If the analysis finds the path does not run as written, nothing is started, the document is corrected, and the owner decides between running the corrected path and moving the step to the next milestone. A close that moves it is a close; a start on a path nobody read is not. (2026-12-05: seven stoppers were found before anything was destroyed.)

## 3. The owner's steps

- Each is asked for, or carried out on his explicit word; quote his words in the changelog entry (`~/.claude/skills/agentic-run/agentic-ticket-format.md`, kinds).
- What a frozen rule left to him and he hands to the master is a deviation: changelog entry with the rule it bends.
- A manual pipeline job, a credential rotation, a setting outside Git: name the effect before it starts, read the state before and after (ids, dates, counts), no secret value anywhere.

## 4. Secrets during the sitting

- A command that can emit a secret is never tested with a redirection. It gets a silent check mode, or its output goes into a byte count (`| wc -c`). The test is that nothing prints, not that you think it does.
- If one was exposed: say so at once; record cause and where the value now is (a changelog entry of the kind security); recommend rotation; rotate on the owner's word; read the token's id and end date before and after; check that Git and the API still work with the new one.

## 5. Gates

- Every ticket waiting for a pipeline is gated after the push of its default branch: `ar gate . <ID>`.
- The master's and the owner's halves of a done condition go under the ticket's `## Changes`, each with its evidence.
- Every leftover is assigned to a ticket and the leftovers file is emptied.

## 6. Hand over

- Every item the spec hands to the next milestone has a ticket there. A carrier ticket quotes its sources, because the inputs are deleted in step 7. What the sitting moved gets a carrier ticket too.
- The entry document of the next milestone lists decisions (with their changelog sections), sources, findings and open points; it points and repeats nothing else.
- `ar lint .` reports `Lint: 0 problem(s)` over all tickets.

## 7. Clean up (only after step 6)

1. Delete the short-lived inputs the spec names; `ls` the folder after.
2. Move done tickets to a `done` folder per epic. Before: grep for path references to the old files and check for duplicate IDs; the script finds tickets recursively. After: `ar lint .`.
3. `ar cleanup .` so that only the default branch is left in every repo.
4. The master's runtime folder holds nothing a later session needs; what is needed moves into Git by a ticket.

## 8. The close

1. Every row of the acceptance file has a final status.
2. The owner's sentence that he accepts the milestone is quoted with its date in the end-sitting ticket; without it the milestone is not closed.
3. The collected pushes go out and their pipelines are read.
4. Report to the owner in at most ten lines: tickets done and count, what moved with its ticket, deviations, cost and time (`ar report`), what waits for him.

## What does not belong in this skill

Project checks (a login at a test host, a budget read, a smoke) are targets in the project's own repos, in Git and tested. The master calls what the project names.
