---
name: agentic-audit
description: Read-only audit of a whole repo against ~/.claude/PRINCIPLES.md at the level of the project's quality profile. Findings ranked by benefit over cost, each with place, cause, fix and cost. Use when the owner asks to audit a codebase, review a whole repo, find defects, bloat or what can be deleted. It changes nothing and writes no ticket.
argument-hint: "[repo path]"
---

# agentic-audit

One report on a whole repo. It changes nothing and writes no ticket.

## Before you read

1. Read `~/.claude/PRINCIPLES.md` and the project's quality profile (its spec, or `AGENTS.md`). Where none names a level, use the highest. Judge at that level, not above it.
2. Map the repo: entry points, the interfaces other code or other repos use, the tests, the build and the pipeline.

## Read

- Read the code a finding connects to, not only single files: callers and consumers of a changed or suspect unit, the configuration it reads, the tests that claim to cover it.
- A finding needs a place and a concrete scenario: the input or state that breaks it, or the cost it adds. Without a scenario it is not a finding.
- Do not run what has effects (deploys, migrations, anything outside the repo). Running its own tests is fine.

## Report

Findings ranked by benefit over cost, grouped as:

1. **Defects**: wrong behaviour, data loss.
2. **Security**: a secret, a missing check at a trust boundary, a right wider than needed.
3. **What breaks under real load**: no timeout, an unbounded query or queue, a race, a retry on a call that is not idempotent.
4. **Risky code without a test**: logic, money or security that no test would catch breaking.
5. **What to delete or merge**: dead code, a third copy, a layer without a second user, a dependency for a few lines.

Each finding has:

- place (`file:line`)
- what is wrong
- why it matters, in plain words
- the fix
- cost (S, M, L) and benefit (high, medium, low)

## End

- Name what you did not read (folders, generated code, the live system) and what stays unproven.
- Do not fix anything and do not write a ticket. To turn findings into tickets, use `agentic-create`.
