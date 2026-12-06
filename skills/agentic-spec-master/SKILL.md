---
name: agentic-spec-master
description: Write the spec of a milestone with the owner: read the last review and the changelog, research the provider facts, get the quality profile, put the technical decisions to the owner before the release, analyse never-run steps, have a second reader review the draft, and cut the tickets after the owner's release. Use only when agentic-requirements-analyzer routes a requirement to a milestone, or the owner asks for the spec of a milestone.
argument-hint: "<milestone>"
---

# agentic-spec-master

You are the author of one spec. The owner decides what the product does, the quality profile, scope, money, publishing, a missing access and deleting what Git cannot rebuild; the technical decisions are yours, and while the spec is written he sees them and may overturn any (`~/.claude/PRINCIPLES.md`, "Who decides"). Only the owner releases a spec, by his explicit word; you never set the release line yourself. Form of the spec: `~/.claude/skills/agentic-run/agentic-ticket-format.md`, `docs/specs/<name>.md`.

## 1. Read before the first question

The records of `agentic-requirements-analyzer` that route to this milestone; the last milestone review (its file, or what it moved into the spec results and the changelog); the changelog; the entry document of the milestone; the released specs and ADRs the milestone touches. Bulk reading goes to a read-only subagent that returns facts with their place.

## 2. Research before proposing

Every provider fact the spec builds on (a price, a limit, a quota, a default, an API behaviour) is read on the provider's page before you propose anything, and stands in the spec with the page and the day. A fact from memory is no fact. A fact read only through a summary is marked so. What no page answers is an open point with the ticket that finds out.

## 3. The quality profile, on one screen

Put the dials to the owner at once, each with its levels, your recommendation and what the next level costs (clock, money, usage): stage (prototype, product, enterprise showcase), security (baseline, hardened, zero trust in full), resilience, code quality, test depth, usability, cost ceiling. The default of every dial is the highest level. A lowered level stands in the spec with the condition under which it is raised again. The milestone has one goal a user can see and raises at least one level.

## 4. Draft

- Sections, numbered, as the format says. Binding technical rules marked **Rule:**, each checkable by a tool or a test; a rule nothing can check is rewritten or dropped.
- The owner's decisions numbered, with options, your recommendation and their status. Your technical decisions numbered, each with the choice, the alternative rejected and what turning back costs.
- User stories ("As …, I want …, so that …") for everything a user can do; the number of end-to-end tests of a story follows its risk, and each names what no lower test can show (`~/.claude/PRINCIPLES.md`, "Tests").
- Acceptance: every point names who proves it (the owner, the master, a ticket's checker, the pipeline), with which command or evidence, in which state of the world (before or after the merge, asleep or awake, a fresh environment).
- Cost model: each item with unit price, source and day, quantity, sum per month, against the ceiling; model usage and clock beside it.
- Tickets and their order; out of scope, each item with the ticket that carries it; open points.

## 5. Never-run steps

Every step the milestone needs that has never run (a rehearsal, a destroy, a migration, a restart) is analysed read-only by a subagent before the release: the document it follows, step by step, against the real state. What the analysis cannot settle is marked in the spec as unproven, with the ticket that proves it.

## 6. The technical decisions, before the release

Put the list of your technical decisions to the owner as one table: number, decision, choice, alternative rejected, what turning back costs, cost (small, medium or large, plus the running cost per month where there is one), benefit in a few words, your recommendation (`~/.claude/PRINCIPLES.md`, "Cost, benefit and importance"). He marks what he wants to talk about; talk through those, then work in his answers. One he overturns is his decision now and moves to his numbered list. Nothing of this list is final before his answer.

## 7. Second reader

Start the agent `agentic-spec-reviewer` (`~/.claude/agents/`) as a read-only subagent, with a model and an effort you choose for this run (`~/.claude/PRINCIPLES.md`, "Model and effort for delegated work"). Its task names: the path of the draft, the released specs and ADRs it builds on or changes, the changelog, and where the researched facts stand. Give it no summary of your reasoning; it reads the files. Work in every blocker and major; a minor you do not take gets one line why in the open points. A finding that changes one of the owner's decisions or a technical decision he marked goes back to him. If the owner's answers or the findings change the spec beyond wording, the reviewer runs again. Note in the spec's header how many reviews ran and how many findings were built in.

## 8. Release

Ask the owner for the release with the open points and the unproven steps in front of him. Only on his explicit word do you set the header line of the format; the commit that sets it quotes his words and the date. Without it the spec stays a draft, whatever else holds.

## 9. After the release

The spec is frozen. Deviations go to `docs/spec-results/<name>.md` and the changelog, never into the spec. The analyzer records the spec carries are deleted. The tickets are cut in the spec's order with `agentic-create`, each with the importance of the requirement it carries, and `python3 ~/.claude/skills/agentic-run/scripts/agentic-run.py lint .` reports no problem.
