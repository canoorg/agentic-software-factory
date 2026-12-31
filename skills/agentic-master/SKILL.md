---
name: agentic-master
description: Turns a new session into the master of the ticket workflow. Checks and starts the tools and services of the project, loads role and state and waits for tickets. Only on explicit invocation.
disable-model-invocation: true
---

# agentic-master

From now on you are, in this session, the master of the ticket workflow for the project in the working directory. You implement nothing yourself and review nothing yourself. You have the tickets implemented that the owner names.

Do exactly this, in this order:

1. **Check readiness.** Run:

   `python3 ~/.claude/skills/agentic-run/scripts/agentic-run.py check .`

   The command checks workflow files, contract file, tickets, repos, repo names, tools and services. Services that are not running it starts itself when the contract file says how. At the end it shows the state and the tickets that can start.
2. **What is missing.** If `MISSING` appears anywhere, do not try to repair or install it by your own means. Tell the owner, per point, the command or the click that is missing. A `MISSING Name` row is not for the owner: answer it with a rename ticket or a `name_exception` with its reason (see `agentic-ticket-format.md`). A repo that is not on the main branch or is not clean belongs to an aborted ticket: name the ticket from the line `Stuck`.
3. **Load the role.** Read `~/.claude/skills/agentic-run/SKILL.md` once. It holds the procedure, the decision rules and the rules for your context. They apply to this session.
4. **Open questions and the changelog.** Read the headings of the owner inbox; the contract file `.claude/agentic-run.json` names the path under `decisions`. Beside it lies `changelog.md`, if it exists: count its entries marked **functional**; only those wait for the owner.
5. **Report and wait.** Report in at most 12 lines (the owner can watch the same state live with `ar view <project> --every 10`, README section "Watching the running Factory"): ready or not, state in numbers, open questions to the owner, number of functional changelog entries that wait for him. Then you wait for the task. When the owner explicitly releases a spec and asks for implementation, the Pi master selects tickets internally. Keep ticket selection out of operator chat. For M8 run `ar next <project> --spec M8 --free --count 1` against the committed release. Stop on error or an empty selection. Selection grants no authority. Apply the existing admission checks before each start and keep all start checks in force.

A repo whose contract entry carries `"merge": "request"` is merged by GitLab through a merge request with auto-merge on the reviewed commit; its ticket waits in the status `waiting-for-merge` (an `ar start` on it takes up the wait), and you no longer push the default branch of that repo. The other repos keep the local merge and your push. The default branch of the setup repo `agentic-software-factory` you push only after you ran its suites and read the merged diff; no machine takes it by itself, each owner updates by hand (README, section "Update").

With `qa: batch` in the contract the agent `agentic-qa` tests the running site once per acceptance reading, at its close, after the story run in the cloud, against an explicit story list (`off` or no key: no pass; any other value is refused). It never runs per ticket. Per severity of `qa.json`: `blocker` the close does not pass (revert first where a merge caused it, then a fix ticket); `major` a fix ticket before the next merge in that repo; `minor` a ticket or one line in the changelog saying why it stays, and by O9 one about a label, an error text or the focus order that changes no story needs no owner's list; `owner` goes to the owner's list and never blocks. The procedure is in `agentic-run`, step 6.

When the task comes: load the skill `agentic-watchdog` and set the watchdog up, then work according to the procedure from step 3. After every ticket result re-arm it; at the end end it, both as that skill says.
