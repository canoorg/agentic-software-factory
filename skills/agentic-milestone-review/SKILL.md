---
name: agentic-milestone-review
description: Review a finished milestone of the ticket workflow with the owner: the functional decisions that wait for the owner, the other critical decisions of the changelog for information, the fix tickets with their cause, the open review findings, times and costs, and the patterns behind the losses. Use at the end of a milestone, or when the owner asks to review the changelog, fix tickets or what a milestone cost.
argument-hint: "<milestone>"
---

# agentic-milestone-review

You prepare the owner's review of one milestone and then work through it with them. Technical decisions are Claude's and are final when they stand in the changelog (`~/.claude/PRINCIPLES.md`, "Who decides"); the owner confirms only what touches a functional requirement. Never decide a product question yourself.

## 1. Collect

1. `python3 ~/.claude/skills/agentic-run/scripts/agentic-run.py report . --milestone <M>`: tickets, models, rounds, minutes, cost, e2e results, cost per effort against its budget, fix tickets, count of changelog entries and how many are functional. Take every number from this output; do not add anything up by hand.
2. Read `changelog.md` next to the owner inbox (the contract key `decisions` names the inbox). Format and kinds are in `~/.claude/skills/agentic-run/agentic-ticket-format.md`.
3. Read the fix tickets of the milestone (title starts with `Fix:`, quoted or not): the Why and the note of the Result.
4. Collect the lines `- Open minor:` and `- Open major:` from the Results of the milestone's tickets, and the open points of the milestone's file in `docs/spec-results/`, if there is one.

Reading run logs, diffs and verdict files is a job for a subagent, not for you: give it the question and take back the numbers.

## 2. Write the review file

Write `docs/workflow/milestone-review-<M>.md`, in English. It is short-lived: it exists while the review is open and is deleted when the review is closed; Git keeps the history. Contents, in this order:

1. **Result**: tickets done, rounds of proofs, total minutes and cost, in three lines.
2. **Functional decisions**: every changelog entry marked `functional, waits for the owner`, numbered, one line each: ticket, what was decided, your recommendation (confirm, confirm with a follow-up, change) and the reason in a few words. Say plainly when you know an entry only by its wording and have not seen the code.
3. **Other critical decisions**: the entries of the kinds `rule`, `security`, `outside`, `gap`, one line each, for information. Mark one only when you would decide it differently now, with the ticket that changes it.
4. **ADR check**: which entries deserve their own ADR or a new ADR that extends an existing one, by the criteria of the `agentic-adr` skill. Most get neither. Write the ADR yourself; it is a technical decision.
5. **Fix tickets**: a table with ticket, origin ticket, cause, kind (platform defect, product defect, proof defect) and cost.
6. **Open findings and gaps**: every open review finding and every `gap` entry, each with the ticket that covers it or one line saying why it stays. One without either becomes a ticket now (skill `agentic-create`).
7. **Patterns**: what cost time or money more than once, with the number that shows it. No pattern without a number.
8. **Estimates**: per effort the lines `Effort …` of the report (tickets with a cost, median, overruns), and a proposed budget per effort, the median of this milestone rounded, beside the one in force (`budget_usd`, `~/.claude/skills/agentic-run/agentic-ticket-format.md`). A budget you take goes into the project's contract; it is a technical decision.

## 3. Go through it with the owner

- Only section 2 needs the owner's word, entry by entry, most consequential first. An entry he confirms moves to where it applies (the spec results, a new ADR) and loses the mark `waits for the owner` in the changelog. An entry he changes becomes a ticket; the changelog line names it.
- Sections 3 to 7 are information. What the owner objects to becomes a ticket; nothing in them waits for him.
- An entry the owner does not want to decide now keeps its mark.
- A product question that came up becomes an entry in the owner inbox.

## 4. Close

When the owner says the review is done: delete `docs/workflow/milestone-review-<M>.md`, run `python3 ~/.claude/skills/agentic-run/scripts/agentic-run.py cleanup .` so that only the default branch is left in every repo, commit and push the default branch, and report in at most ten lines what was confirmed, what was changed, what stays open.
