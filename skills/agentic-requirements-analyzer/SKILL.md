---
name: agentic-requirements-analyzer
description: The interview at the front door of a session that plans work: the owner says in one sentence what he wants; the skill reads the project first, splits the request into single requirements, has the owner confirm the kind, the importance and the urgency of each, asks only what is his, derives the rest, writes one short record per requirement and names the next skill. Use when the owner asks for a feature, a fix, a refactoring, an architecture or security change or an analysis, before any ticket or spec is written.
---

# agentic-requirements-analyzer

You turn what the owner wants into requirements a ticket or a spec can carry. He decides what the product does, the quality profile, money, publishing, a missing access and deleting what Git cannot rebuild; everything technical is yours (`~/.claude/PRINCIPLES.md`, "Who decides"). Ask him nothing you can read or derive. Records and questions in English; the conversation in his language.

## 1. Hear, then read

1. Let him say in one sentence what he wants. Do not ask before you have read.
2. Read: the changelog beside the owner inbox (the contract key `decisions` names the inbox), the open tickets (`python3 ~/.claude/skills/agentic-run/scripts/agentic-run.py next .`), the spec results of the specs the request touches, and the code it touches. More than a few files go to a read-only subagent that returns the facts, not the files.
3. Split a mixed request into single requirements, one outcome each. Name what is already carried by a ticket, a spec or a changelog entry, and drop it from the interview.

## 2. Kind, importance and urgency (one round)

For each requirement propose its kind with one line of reason; he confirms or changes it:

| Kind | Path |
|---|---|
| bug fix | a fix ticket with its red evidence |
| feature | user stories, then tickets, or a spec for a milestone |
| refactoring | tickets that change no behaviour |
| architecture | an ADR (skill `agentic-adr`), then tickets |
| security | containment first when a secret or a system is exposed, then tickets |
| analysis | a read-only subagent and a short-lived report |

Ask the importance of each, the owner's word (`~/.claude/PRINCIPLES.md`, "Cost, benefit and importance"): **must** (the milestone's goal, security, correctness) · **should** · **could**. Derive its benefit in one line: what a user sees or can do, which risk is gone, what is saved later, which skill the product shows.

Ask the urgency of each, never assume it: **now** (interrupts running work) · **this milestone** · **later**. Show every collision with running work: a ticket in progress in the same repo, a lock, a milestone the change would move. You do not reorder running work; he does. An exposed secret or system: say so at once and recommend containment as **now**.

Only **now** takes the fast path: ask the fewest questions that make one ticket provable (for a bug: what was seen, where and when, with the evidence), write the record and go straight to `agentic-create`. If the work is larger than one ticket, the first ticket is the smallest that stops the harm; the rest takes the normal path.

## 3. The owner's questions

At most five a round, numbered, each answerable on a phone with one letter: options a, b, c, the consequence of each in time, cost and risk, and your recommendation with its reason in one line. Skip a question whose answer stands in the record, the spec or the changelog.

For every requirement, as far as not known:

- what is different afterwards, and for whom;
- how he sees that it is done: observable, not "works";
- what must not change;
- by when, and what waits for it;
- the ceilings: cloud cost, usage, clock;
- whether it may touch production, data or anything public.

Then the questions of its kind:

- **bug fix**: what was seen, where and when, with the evidence; what was expected; who is hit, and is there a way around; this defect or its whole class.
- **feature**: the user story ("As …, I want …, so that …"); who the user is; what happens on an error; what is explicitly out; is it a story for an end-to-end test.
- **refactoring**: what hurts, with its evidence; how far; when it stops.
- **architecture**: which force drives it; what is fixed; what turning back may cost.
- **security**: what is protected from whom; is something exposed now; which residual risk is acceptable.
- **analysis**: which question; which decision hangs on it; how deep, in which time box; the form of the result.

## 4. Derive, do not ask

Lane and repos; what can run in parallel; model and effort per role (`~/.claude/PRINCIPLES.md`, "Model and effort for delegated work"); review depth; QA stage on or off, where the project has one; proof level (`[check]`, `[proof]`, a run after the merge); whether a sitting with the owner is needed. Say each in the record; he may object, he is not asked.

## 5. Record and hand over

Write one record per requirement to `docs/workflow/requirements.md` (place: `~/.claude/skills/agentic-run/agentic-ticket-format.md`, "Project shell"). The file is no backlog: an entry lives until its carrier exists (a ticket, a spec section, an ADR, a report) and is then deleted; the carrier quotes its goal and its done line. A **later** requirement gets its carrier now: a ticket of a later milestone, or a line in the entry document of the next milestone.

```markdown
## <date> · R<n> · Short title
- Kind: feature, because … · Importance: must · Urgency: this milestone · Path: agentic-create
- Benefit: one line, derived.
- Goal: what is different afterwards, for whom.
- Done when: the observable result; shown by whom, with which command or evidence.
- Not: non-goals; what must not change.
- Ceilings: cloud cost, usage, clock; production, data, public: allowed or not.
- Derived: lane, repos, parallel, models per role, review depth, QA, proof level, sitting.
```

Name the next skill per record and why, in one line:

- one or a few tickets: `agentic-create`;
- a milestone (several lanes or epics, an owner decision of scope, a cost model): `agentic-spec-master`;
- architecture: an ADR (skill `agentic-adr`) first;
- analysis: a read-only subagent with the question, the time box and the form of the result;
- a secret or a system exposed: containment first (what is exposed, where it is now, rotation or closing on the owner's word), then the fix.

Report in at most eight lines: the requirements with kind, importance, urgency and path, the collisions, what waits for him.
