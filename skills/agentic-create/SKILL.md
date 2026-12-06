---
name: agentic-create
description: Write a ticket for the ticket workflow so that a worker can finish it and a checker can prove it: a planned ticket, a fix ticket after a red proof, a follow-up from a milestone review. Use whenever a ticket file is created or its acceptance is written, before the ticket is started.
---

# agentic-create

A ticket is a contract between whoever writes it and two agents that never talk to the writer: a worker that builds and a checker that proves. Why and acceptance are frozen once the ticket is started, so a criterion nobody can prove costs rounds, not a correction. Write it so that it can only be read one way.

The formats (header fields, fix ticket, sections that are added) are in `~/.claude/skills/agentic-run/agentic-ticket-format.md`. Read the sections "Ticket" and "Fix ticket" before the first ticket of a session.

## Before you write

1. One ticket, one lane, one outcome. If the work needs a setting outside Git, money, an access, a force push or something made public, split it: the code as `mode: auto`, the step outside as `mode: owner` with `deps` on the first.
2. Name every repo the ticket changes (`repo`, `other_repos`). A repo that is only read is not named.
3. Find the next free number of the prefix by listing the folder, not from memory.
4. `importance` is the owner's word from the requirement record (`must`, `should`, `could`); without one, leave it out (it counts as `should`). `effort` is your size estimate, `S`, `M` or `L`; it sets the budget of the ticket.

## The why

Two or three sentences: what is wrong or missing, where the reader finds the rule (spec section, ADR). A fix ticket names the original ticket by ID and quotes the red output: the command, its exit code and the one decisive line, not a paraphrase.

## The acceptance

For every criterion, answer this before you write it down: **who proves it, with which command, in which state of the world?**

- `[check]`: the check command of the header proves it in the worktree of the ticket branch, before the merge, without a cluster and without `main`. Reading a file, a unit or integration test, a rendered manifest, the pipeline of the pushed ticket branch.
- `[proof]`: only a live cluster shows it. It runs after the merge in the proof round and needs `proof:` in the header.
- Anything that only exists after the merge (the pipeline of `main`, a promoted tag, a published release) is neither. It is a `[proof]` the master runs after pushing the default branch, or it is reworded to what the branch can show.
- A property over time ("at any moment", "after a restart", "under load") is a `[proof]`. Its static half (the rule is in the manifest, a guard fails without it) is a separate `[check]`.
- One observable outcome per criterion, with the value it must show. No "works", "is correct", "as expected".
- A rule that says "every" or "any" gets a criterion per class of case, not one example (a log line for "every request" names the plain, the failing and the streamed response).
- "The Result names …" is a `[check]`: the checker reads it in the summary of `result.json`.
- A fix ticket has a criterion for the regression test: a check that fails without the fix, shown red once.
- Say what must not change (no limit raised, no proof weakened) as a sentence below the list, not as a criterion.

## After you write

1. `python3 ~/.claude/skills/agentic-run/scripts/agentic-run.py lint . <ID>` must report no problem. `ar start` refuses a ticket that does not pass. The lint knows only the mechanical cases; the questions above are yours.
2. Read the criteria once as the checker: only the ticket, the branch and the check command. Whatever you cannot prove that way, fix now.
3. A dependency that another ticket needs goes into that ticket's `deps`, with a line under its `## Changes`.
4. A fix ticket: one line under `## Changes` of the original ticket pointing to it, with the reason in a few words.
