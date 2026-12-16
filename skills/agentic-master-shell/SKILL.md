---
name: agentic-master-shell
description: Creates the shell of a project for the ticket workflow (AGENTS.md with its CLAUDE.md link, contract, docs folders, owner inbox, gitignore) or checks an existing one against the target. Use when starting a new project for agentic ticket runs or when asked to set up, check or repair the agentic-run project shell.
---

# agentic-master-shell

You create the shell for the ticket workflow. The target is in `~/.claude/skills/agentic-run/agentic-ticket-format.md`, section "Project shell"; read it first. You overwrite nothing that is already there, and you write no spec and no tickets: that is the owner's work with the master.

## Detect the mode

If `.claude/agentic-run.json` is in the working directory, the project is initialised: mode **Check**. Otherwise mode **Create**. If the owner says explicitly what he wants, that applies.

## Create

1. **Ask, only for what is missing.** Project name and purpose in one sentence; main branch (default `main`); the code repos: name, path relative to the project, check command, checklist `backend`, `frontend`, `infra` or `core`. If repos are subfolders of the project, they go into the `.gitignore`. `"path": "."` only when the project itself is the code repo.
2. **Check the repos.** Every path exists and is a Git repo (`git -C <path> rev-parse`); otherwise have it created or correct the path. `ar check` checks repos only once tickets exist; hence here.
3. **Create the folders.** `docs/specs`, `docs/spec-results`, `docs/adr`, `docs/architecture`, `docs/epics`, `docs/workflow`, `.claude`. Empty folders get a `.gitkeep` that disappears with the first real file.
4. **Create the files**, each only if it is missing:
   - `.claude/agentic-run.json` with `tickets`, `decisions` and `repos` (`path`, `check`, `checklist`) following the pattern in the ticket format. `main_branch` only if it is not `main`. Nothing generic in it; that lives in `~/.claude/agentic-run.defaults.json`.
   - `docs/workflow/decisions.md` with the two header lines of the owner inbox from the ticket format, without entries.
   - `AGENTS.md` under 20 lines, without an `@` import line, and `CLAUDE.md` as a relative symlink to it (`ln -s AGENTS.md CLAUDE.md`; Claude Code reads `CLAUDE.md`, other agents such as Antigravity read `AGENTS.md`): two lines of purpose and a note on the code repos beside it; "Where things are" with spec and spec-results, ADRs (`docs/adr/`, next number `ADR-001`, three digits, never reused), tickets with inbox and contract, diagrams; "Rules" with two rules (no secrets in the repo; a ticket changes only its repos, otherwise report blocked) and a third only if the project has a hard rule, for example which Git hosting is the source of truth. Language and owner confirmation are global, not here.
   - `README.md`, if there is none: purpose, table of the repos (name, purpose, path), pointers to spec, ADRs, tickets, diagrams. The owner adds the five architecture lines as soon as the spec stands. It stays the only README.
   - `.gitignore` with `.agentic-run/`, `.claude/*`, `!.claude/agentic-run.json`, `.idea/`, `.vscode/` and one `/<repo>/` per code repo subfolder.
5. **Give the spec header.** Create no spec. Tell the owner the header line every spec gets on release: `> Status: **released for implementation, frozen** · <date> · results: [spec-results](../spec-results/<name>.md)`, and that `docs/spec-results/<name>.md` is created by the master at the end of the first milestone.
6. **Check.** `python3 ~/.claude/skills/agentic-run/scripts/agentic-run.py check .`: without tickets it ends with exit 4 and "No tickets", that is fine here.
7. **Handover.** List of the files created, then: write the spec, tickets according to `agentic-ticket-format.md`, set the release header line, start `/agentic-master`.

## Check

Only read, then report; the steps under "Create" do not apply. Fixing happens only after the owner's go, point by point. Reports under `docs/workflow/` beside the inbox are allowed as long as they are short-lived.

1. **Contract.** The JSON loads; it contains `tickets`, `decisions`, `repos`; no keys `rules`, `run_state`, `tools`, `services`, `plugins`, `skills` (replacement: global defaults; a repo's own `plugins`/`skills` only when they differ from the checklist). Every repo path exists and is a Git repo; `checklist` is `backend`, `frontend`, `infra` or `core`; `check` is missing only for `core`.
2. **Files that must exist.** `AGENTS.md` under 20 lines, without an `@` import line, with "Where things are" and "Rules" (at most three rules; no description of components, no status, no phase rules); `CLAUDE.md` a symlink to `AGENTS.md` (`git ls-files -s CLAUDE.md` shows mode 120000); exactly one `README.md` in the whole repo (`git ls-files | grep -i readme`); `.gitignore` with `.agentic-run/`; `docs/workflow/decisions.md` with the inbox header; the folders `docs/specs`, `docs/spec-results`, `docs/adr`, `docs/architecture`, `docs/epics`.
3. **Files that must not exist** (search via `git ls-files`, file names case-insensitive; footers: the last non-empty line starts with `*Part of`). Backlog or generator (`docs/backlog.md`, `tools/gen-*`), status file (`run-log.md`, `run-state.md`, `agentic-status.md`; replacement: `## Result` in the ticket and `.agentic-run/<ID>/status.json`), rules file (`rules.md`; replacement: `Rule:` lines in the spec and "Rules" in AGENTS.md), ADR index or `architecture.md` with text (replacement: ASCII diagrams under `docs/architecture/`), `_epic.md`, second README, decision log with settled entries or `agent-decisions.md` (replacement: inbox with open items only, critical decisions in `changelog.md`, master decisions under `## Changes`).
4. **Tickets.** Every file under `docs/epics/**` has a header with `id`; no fields `cost` or `model` (replacement: amount in the Why sentence, model in the brief); no footers; every `## Result` names commits, and as a spot check (three tickets) these commits are on the main branch of the respective repo; `ar next .` runs without errors.
5. **Specs and ADRs.** Every spec has a status line; released ones contain the parts "frozen", date and a link to the spec-results file of the same name (wording free, additions allowed). ADRs are named `ADR-NNN-<slug>.md`, without gaps from 001, status line `**Status:** Accepted · <date>`, without footer; the next number named in `AGENTS.md` is the highest existing one plus one.
6. **Links.** All relative links in `docs/**/*.md`, `README.md`, `AGENTS.md` resolve; dead links in frozen specs are noted in spec-results under "Notes on the frozen spec file".
7. **Language.** No German in docs and tickets except in quoted literals; the status words of the script (`done`, `waiting-for-owner` …) and quoted program output count as literals.
8. **Report.** Table: finding, target, proposed fix, risk. Then run `ar check .` and append the output. Fix only after the go; every fix on its own, check the links again afterwards.

No commit, no push without a task.
