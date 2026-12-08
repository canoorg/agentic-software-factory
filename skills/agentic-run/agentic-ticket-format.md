# Formats for agentic-run

The same in every project. Each project holds: tickets, owner inbox and the contract file. Generic parts of the contract live globally in `~/.claude/agentic-run.defaults.json`.

## Project shell

`ar` stands here for `python3 ~/.claude/skills/agentic-run/scripts/agentic-run.py`. Every project for the ticket workflow is an umbrella repo with this shell. It holds only docs and control; code lives in repos of its own. Create and check: skill `agentic-master-shell`.

```
<project>/
├── AGENTS.md                        purpose, places, project rules. Under 20 lines, no @ import.
├── CLAUDE.md                        symlink to AGENTS.md, for Claude Code.
├── README.md                        public page. The only README in the repo.
├── .gitignore                       .agentic-run/, .claude/* except agentic-run.json, code repos as subfolders
├── .claude/
│   └── agentic-run.json              contract: paths and repos. Generic parts live globally.
├── .agentic-run/                     run folder per ticket, not versioned
├── <code-repo-1>/ … <code-repo-n>/  Git repos of their own, gitignored, only mounted for the work
└── docs/
    ├── specs/<name>.md              spec; frozen from its release on
    ├── spec-results/<name>.md       per spec: what is built, deviations, measurements, open points
    ├── adr/ADR-NNN-<slug>.md        real decisions, consecutive, never reused
    ├── architecture/platform.md     ASCII diagram of the platform
    ├── architecture/software.md     ASCII diagram of the software
    ├── epics/<epic>/<ID>.md         tickets, source of truth
    ├── workflow/decisions.md        owner inbox
    ├── workflow/changelog.md        critical decisions of Claude, by kind
    ├── workflow/requirements.md     records of `agentic-requirements-analyzer`, each until its carrier exists
    ├── workflow/leftovers.md        by the script: leftovers from result.json, until the master assigns them
    ├── workflow/proofs.md           by the script: deferred e2e proofs, until `ar proofs` runs them green
    ├── workflow/<report>.md         optional, short-lived: evaluations, until their points are worked in
    └── design/                      optional: logos, assets that the spec or tickets point to
```

What is in each file:

- **`AGENTS.md`** (read by Claude Code through the symlink `CLAUDE.md`, by Codex and Antigravity directly): Two lines of purpose and a note that the repo holds only docs and the code repos sit beside it. Section "Where things are": spec and spec-results, ADRs with the next number, tickets with inbox and contract, diagrams. Section "Rules": at most three project rules (no secrets in the repo; a ticket changes only its repos, otherwise report blocked; one project-specific rule). No description of the components, no status, no phase rules: those are in README, tickets and briefs.
- **`README.md`**: Purpose, architecture in five lines, table of the repos with purpose and place, pointers to diagrams, ADRs, spec, tickets. Deliberately repeats parts of the spec for readers without context.
- **`.claude/agentic-run.json`**: only `tickets`, `decisions`, optionally `main_branch`, and `repos` with `path`, `check` (omitted for checklist `core`, for example the umbrella repo itself), `checklist`. Pattern below.
- **`.gitignore`**: `.agentic-run/`, `.claude/*`, `!.claude/agentic-run.json`, one entry per code repo subfolder, IDE folders. System clutter such as `.DS_Store` globally in `~/.gitignore_global`.
- **`docs/specs/<name>.md`**: Spec in numbered sections (§1 goal a user can see and the quality profile, §2 decisions: the owner's and the technical ones, each numbered, §3 user stories, §4 architecture with diagram, §5 domain core, §6 services and repos, §7 environments, §8 CI/CD and tests, §9 cost model, §10 security, §11 ADR state, §12 tickets and order, §13 out of scope with the ticket that carries each item, §14 acceptance, §15 open points; order and number depend on the project). Every acceptance point names who proves it, with which command or evidence, in which state of the world. Binding technical rules marked in the text as **Rule:**. Written with the skill `agentic-spec-master`. Header line from the release on: `> Status: **released for implementation, frozen** · <date> · results: [spec-results](../spec-results/<name>.md)`. After that no more changes; line numbers stay stable, briefs may point to lines.
- **`docs/spec-results/<name>.md`**: Header (spec, release date, last update, milestones covered, sources, format). Then: table "Status per section" (section, status, tickets, evidence, remark); table "Deviations from the spec" (spec says, what was built, why, ticket, source); "Results and measurements"; "Open points and leftovers" with the ticket or milestone where it closes; "Notes on the frozen spec file" for dead links and renames. The master writes it at the end of every milestone and immediately on every deviation.
- **`docs/adr/`**: one file per decision according to the skill `adr` (criteria, template, numbering). Status line `**Status:** Accepted · <date>`. No index, no footers; the next number is in `AGENTS.md`.
- **`docs/architecture/`**: two files, each with ASCII sketches in code blocks of up to 100 columns, drawn so that a reader sees at once what is going on: one reading direction, box-drawing characters with every box closed and aligned, zones as nested boxes with their name in the border, arrows labelled with what flows, a title and a short legend, few words per box. Planned parts dashed. Details stand as short text below the sketch, not in it. No image files.
- **`docs/epics/<epic>/<ID>.md`**: one folder per epic, folder name English and lower case; ticket IDs with a prefix per epic (`BE-`, `FE-`, `PLT-`, `CI-`, `INF-`, `MAN-` for steps only the owner can do). No `_epic.md`, no footers, no backlog: `ar next` shows the state. Content of a ticket: section "Ticket" below.
- **`docs/workflow/decisions.md`**: owner inbox, format below. Empty except for open questions.
- **`docs/workflow/changelog.md`**: critical decisions by kind, format below. Only the functional ones wait for the owner.
- **`docs/workflow/leftovers.md`** and **`docs/workflow/proofs.md`**: written by the script; the master empties them (assignment, proof round). If they are missing, nothing is open.
- **`.agentic-run/<ID>/`**: section "Run folder" below.

Rules of the shell: docs, code and commits in English. Spec and tickets are frozen from the release on; deviations are in spec-results, in the ticket only `## Changes` and `## Result` are added. No status file, no generator: the script reads the status from the tickets. The master decides the model in the brief. The inbox holds only open owner questions; decided means deleted and entered where it applies. Only the owner releases a spec. Agents decide themselves and log it; the owner confirms at the end of the milestone.

## Ticket

One Markdown file per ticket, file name `<ID>.md`. The header is flat: one line per field, no nesting. Files without a header with `id` are ignored.

```markdown
---
id: BE-3
title: Vertical slice
milestone: M2
effort: L
importance: must
deps: [BE-2, PLT-7]
repo: shop-api
other_repos: [shop-docs]
mode: auto
---
# BE-3 — Vertical slice

**Why:** One or two sentences, with pointers to the spec section and the ADR.

**Acceptance:**
- One checkable criterion per line.
- Every criterion can be proven by running something.

**After the merge:** What the master reads once the ticket is merged (a pipeline of the main branch, an install). No criterion.
```

The criteria are the list items right under `**Acceptance:**` and nothing else: the acceptance checker writes one entry of `criteria` per item, in their order, and the script refuses an `acceptance.json` with another number of entries (the checker runs again). A condition the master reads after the merge stands in a paragraph of its own below the list that starts with `**After the merge:**`.

A header value may stand in quotes: `title: "Fix: x"` reads `Fix: x` everywhere in the script (report, lint, the start of a fix ticket). Only one pair of quotes around the whole value is taken off; `"a" and "b"` stays as written.

| Field | Meaning |
|---|---|
| `id` | Prefix and number, unique in the project |
| `deps` | IDs that must be done before the ticket starts. Empty: `[]`. A fix ticket (title starting `Fix:`) also starts on a dep that was merged and then failed at its pipeline gate (below) |
| `repo` | Main repo, a key from `repos` of the contract file. The session runs there. Tickets without a repo: `-` |
| `other_repos` | Further repos the ticket changes. Empty: `[]`. A repo that is only read does not belong here |
| `effort` | `S`, `M` or `L`, the size estimate. Decides the models when the brief names no model, and the budget (below). Three or more repos or a check against the cluster: at least `M`. Lint refuses another value |
| `importance` | optional: `must`, `should` or `could`, the owner's word from the requirement record. `ar next` shows `must` before `should` before `could`, the usual order inside a level; without the field a ticket counts as `should`. Lint refuses another value |
| `check` | Mandatory for checklist `backend` and `infra`: a command without a cluster that proves the ticket. Level 1: in the service (unit and integration with Testcontainers, `./mvnw verify`). Level 2: Compose e2e with the images of all components (`make e2e`), then `resources: [compose]`. Runs in round 1 and during checking |
| `proof` | optional, level 3: a Make target against the Kubernetes cluster (manifests, zero trust, pooler). It is deferred and run in the proof round at the end of the milestone (`ar proofs`); in the pipeline the same level runs on the throwaway k3d |
| `resources` | optional: further locks the run holds, for example `[k3d]` for a software ticket that needs the cluster itself |
| `jobs` | optional: jobs of the pipeline of the pushed commit of the main repo that must have ended `success` for the pipeline gate, for example `[bootstrap, smoke]`. A pipeline that is green with one of them skipped or missing is not |
| `found` | optional, only for a fix ticket: where the defect was found, one of `local`, `branch`, `default-branch`, `smoke`, `full-proof`, `visitor`. Lint refuses another value, and refuses a fix ticket without the field whose first line under `## Changes` carries a date after 2026-12-08 (the date of the Result of MAN-69); a fix ticket created before keeps its header. `ar report` counts the fix tickets by it (measure 4) |
| `mode` | `auto`: may run unattended. `owner`: needs the human and is never started |
| `milestone`, `title` | Order and display |

`mode: owner` goes to every ticket that does something irreversible, costs money, is visible outside or needs an access only the human has.

The master chooses per role in the first lines of the brief, model and optional effort level: `Model: opus high` (worker), `Acceptance: sonnet`, `Review: fable xhigh`. How it chooses: `~/.claude/PRINCIPLES.md`, section "Model and effort for delegated work". What it chooses from: the global defaults, key `models` (per model its `provider`, `cost` rank from 1 = cheapest, and `for`, what it is suited for) and key `providers` (per provider its `cli` and how a `session` is started); a project contract that sets either key is exit 4. `start` ends with exit 4 before any session when a model of the run (named in the brief, by `--model` or by the table below) is not listed, its provider is not listed, its provider's CLI is not installed, or the provider is not `claude`: the script starts only Claude Code sessions, because the guard of the other CLIs is unproven. Without a defaults file nothing is checked, as for `forbidden`.

Models by effort, for every role the brief does not name:

| Effort | Worker | Acceptance checker | Reviewer |
|---|---|---|---|
| S | sonnet | haiku | sonnet |
| M | sonnet | sonnet | opus |
| L | opus | sonnet | opus |

## Contract file `.claude/agentic-run.json`

```json
{
  "tickets": "docs/epics",
  "decisions": "docs/workflow/decisions.md",
  "repos": {
    "shop-api": { "path": "shop-api", "check": "./mvnw -q verify", "checklist": "backend" }
  }
}
```

- Mandatory are `tickets`, `decisions` (owner inbox) and `repos`. Paths are relative to the project folder. `tickets` is searched recursively. Without `main_branch`, `main` applies.
- Per repo: `path` to the Git repo, `check` as a command that must be green before checking starts (omitted for `core`), `checklist` as `backend`, `frontend`, `e2e` (Playwright project with the one Compose file), `infra` or `core`; the checklist decides the lane: `infra` is platform, everything else software. Lane rule: a repo with `"cluster": false` (for example an infrastructure repo that needs no cluster) takes no `k3d` lock and no slot of its lane, so one of its tickets runs beside the one ticket of the platform lane that holds `k3d`; its repo lock keeps it to one ticket of that repo at a time. A ticket stays in one lane; `start` refuses tickets whose repos mix platform and software. Optionally `resource_commands` in the contract: `{"k3d": {"start": "make cluster-up", "stop": "make cluster-down"}}`. `start` runs whenever a run or the proof round takes the lock of the resource and must be safe to repeat; if it fails, the command ends with exit 4 before any session. `stop` runs only with `ar down <project>`, which the master calls at the end of the work and after a crash: between runs the resource stays up. `ar down` refuses with exit 4 while a run holds the resource, and ends with exit 1 when a stop command fails. Further per repo `checklist` as `backend`, `frontend`, `infra` or `core`. `core` means: only `checklists/core.md`, which holds for every ticket. Optionally `plugins`, `skills` (override the defaults of the checklist) and `mcp` (path to an MCP configuration for this repo only). A project with only one repo enters `"path": "."`.
- Global defaults `~/.claude/agentic-run.defaults.json`, merged in by the script (a file that exists but is not a JSON object is exit 4, never an empty default): `parallel` (`{"software": "auto"|N, "platform": 1, "gib_per_lane": 2, "max": 4}`; `auto` derives N from free Docker memory and load), `lanes` (checklist → lane, default backend/frontend/core → software, infra → platform), `proof_setup` (command before the proof round, for example a rollout of `main`), `resume` (true: continue the old worker session instead of a fresh session), `tools` (commands that must be present; union), `services` (must be running: `check` with exit code 0, optionally `start` and `wait` in seconds; the project overrides those of the same name), `main_branch`, `permissions` (permission mode, default `bypassPermissions`), `forbidden` (regular expressions; the guard below refuses matching shell commands) and `checklists` (`{"backend": {"plugins": [...], "skills": [...], "plugin_skills": ["superpowers:test-driven-development"]}}`, applies to every repo of this checklist without a setting of its own; `plugin_skills` switches on only the named skills of a plugin). The connectors of claude.ai are always off in ticket sessions.
- `"pipeline": false` per repo marks a repo that has no pipeline (yet): the pipeline gate passes it and says so (`Pipeline gate <repo>: no pipeline (contract)`). Without the mark a missing pipeline is never green. `required_jobs` per repo (optional, a list in order) names jobs every ticket of that repo needs green in the pipeline of its pushed commit, each started after the one before it ended. An infrastructure repo, for example, names its apply job and the plan after it, `["apply", "plan-after-apply"]`, where the plan job ends `failed` when the plan reports a change (`terraform plan -detailed-exitcode`); the gate is red for an apply followed by a plan with changes.
- `push_url` per repo (optional, default absent: nobody pushes): the owner's pre-authorisation to push the ticket branch of this repo, a URL or a path, for example `"push_url": "git@gitlab.com:group/repo.git"`. It must be committed on the main branch of the project; a value that is only in the file is refused. The only way to push is the wrapper `python3 ~/.claude/skills/agentic-run/scripts/agentic-push-ticket.py <worktree path>` (no other argument); the task of the worker names the full command on its line `Push:`. The wrapper refuses with exit 2 unless the session is the worker of the ticket (the runner sets `AGENTIC_RUN_ROLE=worker`, `AGENTIC_RUN_ID` and `AGENTIC_RUN_PROJECT` in the worker session; acceptance and review get the role `checker`), the path is the worktree of one of the ticket's repos, the worktree is on the ticket branch `ticket/<ID>` and that is not the main branch, and the repo has `push_url`. It pushes that commit to `push_url` as `refs/heads/ticket/<ID>`, never forced and never with a `+` refspec; when that remote branch has diverged (the script rebased the branch after a red merge gate) it pushes to `ticket/<ID>-r<N>` with the next free N and prints the ref. The push runs from an empty repo of its own without `GIT_*` variables and hooks, so `remote.origin.url`, `pushurl`, push refspecs and URL rewrites of the worktree play no part. No sandbox: a session can set the three variables itself.
- `"merge": "request"` per repo (optional; without the key the script squash-merges the ticket branch locally, as before, and the master pushes): GitLab merges the ticket through a merge request, and nobody pushes the default branch of that repo. After the clean verdicts of acceptance and review, and never before, the script records the head of the ticket branch of every repo with a commit of its own as its reviewed commit (`merges.<repo>.reviewed` in `status.json`), opens one merge request per repo from `ticket/<ID>` to the main branch (`squash: false`, `remove_source_branch: true`) and, only when GitLab's head of every remote ticket branch is the reviewed commit, sets auto-merge on each with `sha` set to that commit. A head that differs (a commit pushed after the verdict) gets no auto-merge and ends the ticket `failed` with both commits in the note; so does a write GitLab refuses (no write is repeated); when auto-merge is refused for one repo, the script cancels it on the merge requests that already have it and names each with whether the cancel worked. A repo whose ticket branch holds no commit of its own gets no merge request and counts as merged (`Merge request <repo>: no commit of its own, nothing to merge`). The ticket is then `waiting-for-merge`, and the script asks every merge request every 15 seconds, at most `merge_minutes` of the contract (default 60). A merge request that is closed, whose branch pipeline failed or was canceled, whose branch is behind the main branch (the script does not rebase it) or conflicts with it, whose auto-merge GitLab took back (`merge_when_pipeline_succeeds` false after the answer to the PUT had it true, for example after a push to the branch; a merge request whose pipeline had passed already is merged at once in the background without auto-merge, and a `locked` one is being merged, both are waited for) or that carries a `merge_error` ends the ticket `failed` with its address and GitLab's reason; the script then cancels auto-merge on the other merge requests of the ticket still open, and records, compares and names each other one GitLab merged already with its merged commit, so its main checkout is fast-forwarded. Once merged, the script reads each merge request again and compares the commit GitLab merged (`merge_commit_sha`, else `squash_commit_sha`, else `sha`, the head a fast-forward merge puts on the main branch) with the reviewed commit: equal is `waiting-for-pipeline` with that commit, different is `failed` with both commits in the note, exit 3 and no Result; a commit that lands on the main branch after the merge (a promotion) is no difference, because the merge request is read, not the branch; the merged commit must still be on `origin/<main>` after a fetch, else the ticket is `failed` as for a difference; a fetch that fails or gives no answer within 120 seconds (`FETCH_SECONDS`, git sets no timeout of its own) is `failed` with git's error and the note that whether `origin/<main>` holds the commit is unread. Then it fetches the main branch into the main checkout and fast-forwards it; a main checkout that cannot be fast-forwarded ends with exit 4 and names the repo. `start` on a ticket in `waiting-for-merge` takes up the wait and starts no session (a second `start` while one waits is exit 4: the wait holds the lock `merge-wait-<ID>`); at the deadline the status stays and the exit code is 3. Every call goes to the GitLab API of `push_url` with the token as the pipeline gate takes it (below): `POST /projects/:id/merge_requests`, `PUT /projects/:id/merge_requests/:iid/merge` (`sha`, `auto_merge: true`), `GET /projects/:id/merge_requests/:iid`, and only to take auto-merge back `POST /projects/:id/merge_requests/:iid/cancel_auto_merge`. The line `Push:` of the worker's task tells it to push such a repo with the wrapper after its last commit of every round, because the merge request is opened from the remote ticket branch. A ticket of repos with and without the key merges the merge requests first, then the other repos locally. Another value of `merge` is exit 4.
- The guard (`forbidden`): a hook in every ticket session refuses a shell command when a pattern matches the whole command (`^` matches at every line start) or one of its segments; segments are split at `|`, `;`, `&`, newlines, `$(` and a backtick, and line continuations (a backslash before a newline) are joined first. Every segment is held against the patterns as written and in a normalised form: leading variable assignments, wrappers (`env`, `sudo`, `xargs`, `nohup`, `time`, `exec`, `command`, `rtk`) and shell keywords dropped, the program reduced to its basename. The default patterns need a command start. There is no allow-list: what is forbidden is forbidden for every session (the push wrapper above is no `git push` for the guard, it is its own gate), and a contract or defaults file with a key `allowed` is exit 4. So is a `forbidden` that is not a list of valid regular expressions; a hook input, list or pattern the guard cannot read refuses the command. The script holds the commands it runs itself against the same list before it runs them (proof commands from `proofs.md`, the `proof` of the ticket, the `check` of a repo, `proof_setup`, resource and service commands); a hit is exit 4 with the pattern. The guard is no sandbox: `bash -c`, a script, a Makefile or an alias still hide a command. It stops honest mistakes and injected instructions that use the plain command. The default list also refuses, for a cloud project: `--kubeconfig <path>` and `KUBECONFIG=<path>` with a path other than the kubeconfig of k3d (`~/.config/k3d/kubeconfig-<cluster>.yaml`), `terraform import` and `terraform state`, `firebase` and `gsutil` as commands (also behind `npx` and `npm exec`), and every command that names the credential paths of `gcloud` (`~/.config/gcloud`, `application_default_credentials.json`, `GOOGLE_APPLICATION_CREDENTIALS=`).
- Session environment: every session the script starts (worker, acceptance, review, preflight) gets `CLOUDSDK_CONFIG` set to an empty folder of its own (`.agentic-run/<ID>/cloudsdk-<role>`, emptied at each start) and no `GOOGLE_APPLICATION_CREDENTIALS`, so it finds no Google credential by accident. Session mark: `AGENTIC_RUN_SESSION` is `worker`, `acceptance` or `review` (the preflight runs as `acceptance`); a target that must not run in a session of the workflow, such as a target that creates cloud resources, refuses when it is set, and refuses with `worker` in every case. These three stop accidents and are no boundary: the owner's login is on the same machine.
- Area rules: `checklists/core.md` holds for every ticket; the task of worker and reviewer names, by file (`checklists/core.md`, `checklists/infra.md`), the checklists of the ticket's repos and, from round 2 and for every check, those of the files its diff against the main branch changes: a pipeline file (`.gitlab-ci*.yml`, `.gitlab/`, `templates/*.yml` at the root) adds `pipeline`, a Terraform file (`.tf`, `.tfvars`, `.tftest.hcl`, the lock file) `infra`, a YAML file with `apiVersion:` and `kind:` `manifests`, a file under `db/` or `migrations/` or a `.sql` file `db`.
- Budget (`budget_usd`, USD per effort, and `overrun_factor`, both in the defaults, a project may override them): when the cost of a ticket over all its runs is more than `overrun_factor` times the budget of its effort, `start` prints, as the line after `TICKET …`, `OVERRUN <ID>: $<spent> spent, more than <factor> times the budget $<budget> of effort <S|M|L>; decide anew`. The exit code stays what the run earned; the master decides (skill `agentic-run`). The script stops nothing. First values of a trial (2026-12-06): `S` $2.50, `M` $5, `L` $12, the median cost per effort of the 133 M5 runs of the first project; a milestone review proposes new ones from `ar report`.
- `long_proofs` (optional, list of command strings, default empty, read from the project contract only): a row of `proofs.md` whose command is listed here, character for character, runs only with `ar proofs --long`. Without the flag it is reported as `SKIPPED` and stays in the list.
- `runner_hours` (optional, a command, default absent): prints the runner hours left. `start` runs it once at each start of a run (after the refusals, 60 seconds at most, held against `forbidden` like the other commands of the contract), takes the first number of its output and appends `{"time", "hours"}` to `runner_hours` in `status.json`. A command that fails or prints no number is one line on standard error and records nothing. Without the key nothing is recorded (measure 9).
- `rules` (path to project rules) is optional; without the file the sessions read the `AGENTS.md` of the project.

## Ticket status

No file of its own. `done` is in the ticket as `## Result` (written by the script, only when the pipeline gate is green). Running states are in `.agentic-run/<ID>/status.json` (`status`, `date`, `model`, `rounds`, `commit`, `note`, `runs`, `usd`, `minutes`, `e2e`; every `e2e` entry holds `proof`, `result`, `date` and the `minutes` the proof took; a ticket of a repo with `"merge": "request"` also `merges`: per repo `reviewed`, `iid`, `url` and, once GitLab merged, `merged`). `ar record <project> <ID> <status> [--note TEXT]` sets the status by hand and keeps `model`, `rounds` and `commit` as the file holds them; the pipeline gate needs the commits. A ticket without both is open. `ar next` shows the state, `ar next --free` only what can start now. `ar report <project> [--milestone M1-M4]` prints one line per ticket (status, worker models in the order they ran, rounds as the number of worker sessions, minutes, USD, e2e results with their minutes), then the sums, per effort the tickets with a cost, their median and how many are over `overrun_factor` times the budget, one line per merge request GitLab merged with the reviewed and the merged commit and the line `Merged is not reviewed: <N> of <M> tickets` (only when a merge request was merged), the fix tickets (title starts with `Fix:`, quoted or not) and the number of changelog entries with how many of them are functional. Its data comes from `status.json`, `sessions.jsonl` and the tickets, and for the block Measures from the records named in the section "Records for the measures of the premortem".

Several runs at once: every run holds locks (`.agentic-run/locks/`) for its repos (`repo-<name>`), the resources of its lane (`platform` → `k3d`) and `resources` from the header; the bookkeeping in the project runs under `bookkeeping`. Every run works in worktrees `.agentic-run/wt/<ID>/<repo>`, the main checkout of every repo stays on the main branch. Merge of a repo without `"merge": "request"`: rebase onto the main branch, check command of the repo, squash merge. If the rebase was a no-op (same commit before and after), the check command is skipped, because the checkers saw exactly this tree, and the output has a line `Merge gate <repo>: rebase was a no-op, check command skipped`. A conflict or a red check ends the run as `failed`.

Restart: before the worker of any start runs, the script looks at the ticket branch in every repo of the ticket. A branch without commits of its own (a run that was blocked, failed or aborted before it committed) is moved to the current main branch by a fast-forward, so it stands on what was merged in between. A branch with commits of its own keeps them and is not rebased by the script; when the main branch has commits the branch lacks, the script appends one line to `brief.md`: `- Restart <date>: `main` of <repo> has <N> commit(s) that the ticket branch `ticket/<ID>` does not hold; the branch keeps its own commits and is not rebased by the script.` The rebase comes at the merge. When the fast-forward fails (a file left in the worktree stands in its way), `start` ends with exit 4 and one line that names the worktree, before any session, and the status of the ticket stays as it was.

| Status | Meaning |
|---|---|
| `open` | not started yet. With the note "Session aborted": a session failed, for example through the usage limit. State stays; the next start continues on the branch as the section Restart above says |
| `in-progress` | the run is started |
| `checked` | check passed, not merged yet |
| `waiting-for-merge` | clean verdicts, merge requests open with auto-merge on the reviewed commit, the script waits for GitLab to merge them; `start` on it takes up the wait and starts no session, and no other ticket of its repos starts (`start` ends with exit 4 and names it) |
| `waiting-for-pipeline` | merged into the main branch, waiting at the pipeline gate: no `## Result` yet, tickets that depend on it are not free, and no other ticket of its repos starts (`start` ends with exit 4 and names it) |
| `done` | merged, and the pipeline gate is green |
| `blocked` | the worker has stopped, `blocker.md` is in the run folder |
| `failed` | ten rounds without a clean check, a red merge gate, a merge request GitLab does not merge or that merged another commit than the reviewed one, or a red pipeline gate after the merge (its note starts with `pipeline red: `) |
| `waiting-for-owner` | the master has decided that the human must decide |

Pipeline gate: a ticket is done only when the pipeline of its pushed commit is green. After the squash merge `start` sets `waiting-for-pipeline` and prints `TICKET <ID>: MERGED (waiting-for-pipeline)`; when every repo of the ticket has `"pipeline": false` it is done at once. The master pushes the repos without `"merge": "request"` (never one with it: GitLab merged that one), then runs `ar gate <project> <ID>`. Per repo it takes, for a merge request, the commit GitLab merged (`merges.<repo>.merged`), else the tip of `origin/<main branch>`, which must contain the merged commit, and reads the newest pipeline of that commit on the main branch through the GitLab API of `push_url`, in short calls every 15 seconds until it has ended (at most 180 minutes). The token comes from the Keychain entry `GITLAB_TOKEN` (its name stands only in `scripts/gitlab_token.py`), read anew for every call so a rotation in between does no harm, and goes through standard input into the header of `curl` (`-H @-`): it stands in no argument, no file and no output. A read that gets no answer (a timeout of its 30 seconds, no connection) is tried again every 15 seconds, each try with its own timeout, and ends the gate with exit 1 only when the reads of one call have failed for 10 minutes; an answer that is not 2xx (401, 403, 404) ends it at once. The script tells the two apart by the HTTP status (`curl -w '%{http_code}'`), not by the exit code of `curl`, which is 56 for a refused call under HTTP/2 (`scripts/samples/gitlab.json`). Every repo `success`, the jobs of `jobs` and `required_jobs` `success`: `done`, `## Result`, deferred proof to `proofs.md`, exit 0. One repo red (failed, canceled, skipped, manual, or a named job not `success`): status `failed` with the repo and the pipeline in the note and in the output, no Result, exit 3; a red pipeline is a fix ticket. Still running at the end: the status stays, exit 3. A ticket that does not wait is exit 4.

Pipeline read: `ar pipeline <project> <ID> [--trace <job>]` prints, per repo of the ticket, the newest pipeline of the head of the ticket branch `ticket/<ID>` (the commit the worker pushed, under `ticket/<ID>` or `ticket/<ID>-r<N>`), one line per job with name and status, and with `--trace` the log of that job. It reads GitLab as the gate does (token, hosts, the repeated read) and changes nothing. Exit 0 when every pipeline is `success`, 3 otherwise (red, running, none), 4 without the ticket branch or when every repo has a pipeline and no job of them has the name given to `--trace` (while a pipeline is missing it stays 3). The task of every session names the command on its line `Pipeline of the pushed ticket branch:`, so a ticket carries no line with the token.

## Owner inbox (`decisions`)

Written by the master, only open questions to the owner. Decided entries are deleted, the decision lands where it applies (spec-results, a new ADR, `## Changes` of the ticket). The master's own decisions are one line under `## Changes` in the ticket and, when they have one of the five kinds, in the changelog.

Header of the file, two lines:

```markdown
# Owner inbox

Questions only the owner can decide, each with the master's recommendation and the source. Decided entries are deleted; the decision lands where it applies.
```

```markdown
## 2026-11-06 · BE-13 · Short title
- Question: What the owner must decide, in one sentence.
- Recommendation: What the master proposes, and why in one sentence.
- Source: Ticket, run folder or spec-results.
```

## Changelog (`changelog.md`, next to the owner inbox)

Critical decisions Claude took, and only those. A decision is critical when it has one of five kinds: `rule` (weakens a rule of a spec or an ADR), `security` (lowers a security property or widens a right), `outside` (changes something outside Git), `gap` (leaves a known gap), `functional` (touches what the product does for its user). The script writes the entries of the workers from `result.json` (an entry of `decisions` that starts with its kind, `security: …`), the master his own. Every entry is one line: what, why, what was rejected, what it costs to undo. An entry is final when it stands here; only a `functional` one waits for the owner, who confirms or changes it at the end of the milestone. A confirmed functional entry moves to where it applies (spec-results, a new ADR) and loses the mark; a changed one becomes a ticket. Routine decisions are not here: they are `- Decision:` lines in the Result of their ticket.

```markdown
# Changelog

## PLT-19 · 2026-11-10 · worker
- **security** What was decided. Why. Rejected: the other path. Undo: what it costs.
- **functional, waits for the owner** …

## PLT-25 · 2026-11-11 · master
- **gap** …
```

## Ticket sections that are added

- `## Changes`: one line per header change that really takes effect: `- <date> · <what> · <why>`. Why and acceptance of the ticket never change. If the master replaces a criterion, its number and the new wording are here; the checkers follow it.
- Marks at the end of an acceptance criterion, when the ticket has a deferred proof: `[check]` is proven by the `check` before the merge, `[proof]` by the deferred `proof` in the proof round. A criterion that neither of the two can prove does not belong in the ticket.
- `## Result`: written by the script on `done`: date, status, model, rounds, commits, minutes, USD, per criterion `[x] n — evidence`, result of the proof round, note, `- Decision:` per routine decision of the worker, `- Open <severity>:` per review finding left open.

## Fix ticket

A red pipeline gate gets a fix ticket the same way, with the red pipeline in the Why. The original ticket is merged and stands `failed` with a note that starts with `pipeline red: `; `start` and `ar next` let a fix ticket (title starting `Fix:`) start on such a dep. A ticket that is no fix ticket still waits for its deps to be `done`, and a fix ticket still waits on a dep that failed before its merge (its note does not start that way).

A fix ticket created after 2026-12-08 carries the header field `found` (see Ticket); the lint asks for it.

For every red proof of the proof round the master creates a ticket: ID with the prefix of the original ticket and the next free number, `deps` on the original ticket, `effort: S` or `M`, `check` set to the red command and `proof` empty (if the red command is a cluster proof, it cannot turn green from a worktree: then `check` set to the check command of the repo and the red command as `proof`), Why names the original ticket and the red output in one sentence, acceptance: "`<command>` is green against `main`". No ticket is reopened for this.

## Run folder `.agentic-run/<ID>/`

Not versioned. Content: `brief.md` by the master (first lines `Model: …`, `Acceptance: …`, `Review: …`; the script appends the lines of section Restart), `state.md`, `result.json` (with `leftovers` and `decisions`) and `blocker.md` by the worker, `acceptance.json` and `review.json` by the checkers (`review.json` holds the open findings and, in every verdict, `read`, `assumption` and `unproven`, see the agent `agentic-reviewer`; the gate refuses a review whose `read` is not a list of file names with at least one entry, whose `assumption` is empty or whose `unproven` is not a list; an acceptance with another number of criteria than list items under **Acceptance:** is refused alike. An invalid verdict is checked once more without a worker round, the run prints `Re-check in round <N> without a worker round: …`; invalid again, it goes to the worker) plus `-r<N>.json` per round and `.round<N>.json` (before every worker round the script takes the two verdicts out of the way and writes them under that name, for the worker to read). The script reads a verdict file exactly once, when its checker session ends; the gate judges those bytes and never opens the file again. A verdict of an earlier round is reused only if its copy still has the recorded hash, so a changed file means the checker runs again, and a restarted run checks anew, `sessions.jsonl` with role, model, start, end, turns, USD and tokens of every session (acceptance and review run side by side, each end is its own), `sessions-raw.jsonl` with the unchanged result JSON of every session CLI call (to check token counts later; the cost is still summed from `sessions.jsonl`), `status.json` by the script, `cloudsdk-<role>/` as the empty `CLOUDSDK_CONFIG` of each session. Beside them `.agentic-run/locks/` and `.agentic-run/wt/` for locks and worktrees of all runs, and `.agentic-run/proofs/` for the proof round: `<ID>.log` with the full output of the ticket's proof in the last round (overwritten per round) and `setup.stamp`, written after a successful `proof_setup` with the setup command and the main commit of every repo of the contract. While the stamp matches, the next round skips the setup; a `start` that takes a resource lock and `ar down` remove it. A round that runs the setup (`--setup`, or the stamp is not current) does not run the `start` command of `resource_commands` before it: the setup is the first command that touches the cluster, so a cluster that does not come back from a cold start cannot keep the round from its own rebuild. With a current stamp or `--skip-setup` the round starts the resource first, as a run does. After a round the script commits the changed or deleted `proofs.md` together with the tickets it rewrote.

## Records for the measures of the premortem

Written beside what the script does, for the ten measures of spec `m6.md` 5.11 (MAN-69). A record holds only times, IDs, fixed words and numbers: no token, no prompt, no task text, no file content (`round1.patch` is a diff and the one exception: it is a copy of the ticket branch, not a record of the script). One helper appends a line; a record that cannot be written (full disk, no folder) is one line `Record not written (<file>): <reason>` on standard error and never stops the command.

- `.agentic-run/<ID>/events.jsonl` (measure 1): one line per state change of a run, `{"time", "state", "round", "waiting_for"}`. `state`: `worker`, `checkers`, `waiting-for-lock`, `merging`, then the state the run ends in (`done`, `waiting-for-merge`, `waiting-for-pipeline`, `checked`, `blocked`, `failed`, `open`); `gate` adds `gating` and ends in `done`, `failed` or `waiting-for-pipeline`. `waiting_for`: `session:worker`, `session:acceptance`, `session:review` (the two checkers joined by `,`), `lock:<name>`, `merge` (also the wait for GitLab's merge in `waiting-for-merge`), `pipeline`, `master`, `none`.
- `sessions.jsonl` gets per session `effort` (the level it ran at, `default` where none was named) and `resolved` (the model names the provider resolved, the keys of `modelUsage` of the session result) (measure 5); per worker session after the first `cause` (measure 2): a list of `review-blocker`, `review-major`, `acceptance`, `invalid-verdict` as the verdicts of the last check gave them, `["none"]` when no verdict asked for the round; per review session `findings`, its open blockers and majors as `{"severity", "checklist"}` (the checklist is the area of the file of the finding, else the checklist of the repo). A pause on a usage limit (measure 8) is its own line with `pause_minutes`, `{"role", "round", "start", "pause_minutes"}`, and the role of the session that hit the limit. `ar report` does not count it as a session. The verdict files of every round stay in the run folder (`acceptance-r<N>.json`, `review-r<N>.json`, `*.round<N>.json`).
- `.agentic-run/<ID>/round1.patch` (measure 6): `git diff <main>...HEAD` of every repo as the checkers of round 1 judged it, a line `# repo: <name>` before each.
- `status.json` gets `pipelines` from `ar gate` (measure 9): per repo `{"repo", "id", "status", "seconds"}`, the seconds from creation to the last update of the pipeline it read last (the list of pipelines gives no other duration; the time it queued is in it); `runner_hours` from `start` (contract key `runner_hours`); `red_at` (measure 10): the last update of the red pipeline of the default branch, written when the gate ends red; `fixed_at`: written by the gate of a fix ticket into the status file of the failed ticket it fixes, the commit time of the merged fix. `ar report` prints the minutes between the two. A revert has no ticket and no gate: it is not recorded.
- `.agentic-run/starts.jsonl` (measure 3): one line per call of `start`, `{"time", "ticket", "outcome", "cause", "named"}`: `refused` (before a run began; cause `lock`, `lane-full`, `resource`, `open-dependency`, `lint`, `pipeline-gate`, `owner-mode`, `ticket-not-found`, `legacy-file`, `brief`, `model-not-listed`, `no-check`, `mixed-lanes`, `repo-state`, `worktree`, `forbidden-command`, `precondition`, `error`; `named` the lock, lane, ticket, repo or model), `started` (a run began; cause `passed`, `not-passed`, `aborted`, `error`) or `blocked` (cause `preflight` or `worker-blocked`).
- `.agentic-run/_master/commands.jsonl` (measure 7): one line per call of `ar` outside a ticket session (the sessions set `AGENTIC_RUN_ID`), `{"time", "subcommand", "ticket", "exit"}` and no further argument.
- `.agentic-run/gitlab-reads.jsonl`: one line per failed read of GitLab by `gate` or `pipeline`, `{"time", "call", "kind"}` with the call without its token (the token goes through standard input) and `kind` `timeout` (curl exit 28), `no connection` (any other curl exit) or `status` with `status` and the first 200 characters of `body`; the next read that succeeds appends `{"time", "recovered_after_seconds"}`, counted from the first failure after the last success. It is the measurement behind `GITLAB_RETRY_MINUTES` and behind the answer to a 502, 503 or 504, which ends the read at once until a sample says otherwise.
- `ar report` prints the block `Measures` last before the changelog line: the ten measures, each a number or `not recorded` (nothing was recorded, which is not the same as zero). Counts of sessions count only sessions that carry `effort`.

## Watchdog

The master only works when something wakes it; a usage limit that pauses the master itself has no one to wake it after the reset. A scheduled session of the desktop app, fired once after the reset of the usage limit, runs one command and wakes the master only when the script says so; the decision is the script's, never a model's. How the master sets it up, re-arms and ends it: the skill `agentic-watchdog`.

- `ar watchdog <project> --session <id> --task "<text>" [--milestone M5]` writes the standing task `.agentic-run/master.json` (`session`, `task` with whitespace collapsed, `milestone` or null, `set` as date-time). `ar watchdog <project> --off` removes it. The session id matches `^[A-Za-z0-9_-]+$` on set and on read; anything else, or a file that is not a JSON object, is exit 4. The task text is for the master only and never printed.
- `ar watchdog <project>` prints exactly one line and exits 0: `IDLE <reason>` or exactly `WAKE <session id> <reason>`. A ticket session can write `master.json` and ticket headers and the WAKE line is relayed into the master, so the reason holds only fixed words, integers and ticket IDs that match `^[A-Z]+-[0-9]+$`; any other ticket is named `1 ticket` (`1 ticket failed`). No other text from a ticket or from `master.json` reaches the line. It says WAKE only when all of these hold, checked in this order; the first that fails is the IDLE reason:
  1. a standing task exists (`no standing task`);
  2. no lock under `.agentic-run/locks/` is held, so no run, proof round or `down` is alive; a lock file of a dead process holds nothing (`run alive: <holder>`);
  3. nothing changed for 15 minutes: newest mtime of `master.json` and every `status.json` and `sessions.jsonl` of the run folders (`activity <N> min ago`);
  4. within the milestone(s) of the standing task, if set: a ticket `failed`, `blocked`, `checked`, `waiting-for-merge`, `waiting-for-pipeline`, `in-progress` (no run is alive, see 2) or `open` with the note "Session aborted" (reason `<ID> <status>`, `<ID> in-progress without a run`, `<ID> aborted`), else at least one ticket that `ar next --free` shows (`<N> tickets free`). Tickets that are `waiting-for-owner` or `mode: owner` alone give `only the owner's turn`; nothing at all gives `nothing to do`.
