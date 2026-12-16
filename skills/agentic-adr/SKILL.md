---
name: agentic-adr
description: Write or review Architecture Decision Records. Use when asked to add an ADR, change or extend a decision (always a new ADR), decide whether something deserves an ADR, or review an ADR set for non-decisions.
---

# ADR

An ADR records **one** significant, hard-to-reverse architectural decision so a future reader understands the *why*. Everything else is spec material.

## Is it an ADR?

Write an ADR only if all four hold:
1. **Decision, not description.** It chooses between real alternatives; at least one serious option was rejected.
2. **Hard to reverse.** Changing it later costs weeks, money or data: cloud provider, compute model, persistence, messaging, identity, security model, service and repo split, hosting, CI/CD model, image strategy.
3. **Long-lived.** Still relevant after the next three milestones.
4. **One decision.** If the text bundles several, split it.

Not an ADR, move it to the spec, the design spec or the project rules:
- implementation details, configuration values, names of overlays, pools, topics, datasources
- measurements, benchmark tables, results of a slice or spike (summarise in one line, link the report)
- procedures, how-tos, build steps, runner setup, commands
- process and workflow rules, test tooling, coding rules ("read your own writes through the write unit")
- design guidelines, page lists, content structure, UI behaviour
- temporary state, open proposals, backlog items
- trivial choices with no alternative ("the owner wanted X")

A rejected option that matters later gets one line in the ADR that supersedes it, not its own ADR.

## Merged ADRs are immutable

An ADR on the default branch is never changed and never deleted, not even its status line. A decision that changes or extends it is a new ADR whose status line names it (`supersedes ADR-0xx` or `extends ADR-0xx`); an index, where the project has one, or the newer ADR carries the link, never the old file. An ADR not yet on the default branch may still be edited, split, merged or renumbered.

## Template

```
# ADR-NNN — <Decision in one line>

**Status:** accepted · <YYYY-MM-DD>   (add "supersedes ADR-0xx", "extends ADR-0xx" or "written retroactively from spec §x" when true)

**Context:** two to four sentences: the situation and the forces.

**Options:**
- **A** — ➕ … ➖ …
- **B** ← chosen — ➕ … ➖ …

**Decision:** one paragraph, present tense.

**Accepted drawbacks:** bullets.

**Consequences:** bullets; pointers to spec sections for details; one line per rule that derives from it.

[Back to the index](../architecture.md#2-architecture-decision-records)
```

Keep it under 40 lines. English. No code blocks longer than three lines.

## Numbering and links

- Consecutive, three digits, never reused. The index in `docs/architecture.md` and `CLAUDE.md` state the next free number; update both.
- File name `docs/adr/ADR-NNN-<english-slug>.md`. The title line and the index entry carry the same wording.
- Renumbering, only of ADRs not yet on the default branch: build the old→new mapping first, apply it in **one pass** (regex with a lookup, never sequential `sed` calls: numbers collide). Update every tracked file, run folders, and text references in sibling repos; keep a "former numbering" table in the index for history. Use `git mv`.
- After any change: grep for `ADR-0` across the repo and sibling repos, resolve every relative link, regenerate generated docs (backlog generator) instead of editing their output.

## Review checklist for an existing set

For each ADR on the default branch answer: keep, or superseded by a new ADR (with its content); trim / split / merge / drop only for ADRs not yet there, with the target section for moved content. Then list real decisions that live only in the spec and deserve an ADR. Report inconsistencies between ADRs and spec. Present the table to the owner; restructuring the ADR set is the owner's decision.
