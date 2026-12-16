# agentic-software-factory

A ticket workflow that runs its sessions on Claude Code, on macOS and Linux, kept as the folder `~/.claude`. A master session picks tickets; a script (`skills/agentic-run/scripts/agentic-run.py`) runs one worker session per ticket in a git worktree, has an acceptance checker and a reviewer judge the result in sessions of their own, repeats until both are clean, merges, and waits for the pipeline of the pushed commit. `PRINCIPLES.md` holds the rules for decisions and code and is loaded into every session by Claude Code through `CLAUDE.md`.

Licence: MIT, see [`LICENSE`](LICENSE). Three skills are derived from MIT-licensed work; each keeps its `LICENSE` and `SOURCE.md`. Sources and licences of everything named from others: [below](#sources-and-licences-of-what-others-made).

## What it needs

Required:

- **Claude Code** (tested with 2.1.325), with the login the owner made with it; no API key is needed.
- **Git** and **Python 3.11 or newer** (standard library only, no `pip`; the tests read TOML with `tomllib`). Tested with Git 2.51.0 and Python 3.15.2. **curl 7.84 or newer** for the calls to GitLab.
- **macOS or Linux.** What differs is in the table under "Providers". The watchdog that wakes the master after a usage limit is a scheduled task of the Claude desktop app; without it the owner restarts a paused run.

The author's choices, needed only by projects that use them:

- **GitLab** as the source of truth: the pipeline gate reads GitLab's API with a token from the Keychain or the Secret Service. A repo marked `"pipeline": false` in its contract needs neither GitLab nor the token.
- **`agentic-run.defaults.json`:** `tools` holds only what every project needs (`git`, `jq`) and `services` is empty; a project names its own stack under `tools` and `services` of its contract (`.claude/agentic-run.json`). The `forbidden` guard patterns fit a Kubernetes, Terraform and Google Cloud project; a different stack edits that list in its own copy.
- **`rtk`**, a token-saving CLI proxy: `CLAUDE.md` imports `RTK.md`. Without `rtk` the text is loaded and changes nothing; delete the line `@RTK.md` if you do not want it.

The tests and a secret scan of the whole history (gitleaks, allow file `.gitleaks.toml`, one reason per entry) run by themselves on every push and pull request; the run is seen under the Actions tab of `canoorg/agentic-software-factory` on GitHub.

## Providers

There is one installation, `~/.claude`. Which provider runs a role follows from the model the brief of the ticket names; the models and their providers are listed in `agentic-run.defaults.json`, and the script launches sessions of the provider `claude`. A second harness that runs headless plugs in there (see "A second harness" below).

```text
Worker: sonnet medium. Acceptance: haiku. Review: opus high.
```

Every session row of `sessions.jsonl` names its `provider` and its `effective` model, the main one the CLI reports; a session whose effective model is not the one the brief names ends the run, and nothing is merged. A cost the CLI did not report is named "not reported", never zero.

Offline proofs, without a model call: `test_role_sessions.py` runs whole tickets with a fake CLI that plays each role and first plants a forbidden command through the hook the runner configured. What it shows is the runner, its records and its gate, never a live route: the fake reports the model `resolved-<name>`, which no provider uses. A live route is a run whose own record names the model the brief named; another alias or model of the same provider is the same route.

| Part | macOS | Linux |
|---|---|---|
| GitLab token | Keychain (`security`) | Secret Service (`secret-tool`, package `libsecret-tools`), entry `service GITLAB_TOKEN` |
| Failure notice | `osascript` | `notify-send`, where installed; the failure file is written in any case |
| Weekly rotation, pull of the setup | `launchd` | not set up yet; run the scripts by hand |

## Install

You need only Claude Code, Git and Python 3.11 or newer to start:

```
git clone <url of this repo> ~/agentic-software-factory
cd ~/agentic-software-factory && claude
```

Then tell Claude: `Read skills/agentic-install/SKILL.md and follow it.` The skill checks the tools, places the repo at `~/.claude` (also when Claude Code already made that folder; it asks before it replaces a file that differs), names what is machine-local and ends with three proofs, which it quotes: both test suites end with `OK`, and the lint of an example project prints `Lint: 0 problem(s)` and `exit 0`. None of them needs Docker, GitLab or a token. Afterwards the first clone is no longer needed.

## Skills and agents

| Name | What it does |
|---|---|
| `agentic-requirements-analyzer` | The interview before any ticket or spec: splits a one-sentence request into single requirements, has the owner confirm kind and urgency, names the next skill |
| `agentic-spec-master` | Writes the spec of a milestone with the owner and cuts its tickets after his release |
| `agentic-spec-reviewer` (agent) | Second reader of a spec draft, read-only |
| `agentic-master-shell` | Creates or checks the shell of a project: `AGENTS.md`, contract, docs folders, owner inbox |
| `agentic-create` | Writes one ticket so that a worker can finish it and a checker can prove it |
| `agentic-master` | Turns a session into the master: checks tools and services, loads role and state |
| `agentic-run` | The master's procedure and the script; `agentic-ticket-format.md` holds the formats, `checklists/` the area rules |
| `agentic-worker`, `agentic-acceptance`, `agentic-reviewer` (agents) | Implement, check the acceptance of, and review one ticket; started only by the script |
| `agentic-qa` (agent) | Tests one scope of user stories against a running system as a QA engineer and writes `qa.json`; started only by `ar qa`, only where the contract says `qa: batch`, on a Claude model, with no shell and only a list of tools |
| `agentic-diagnose` (agent) | Finds why the environment is red, read-only |
| `agentic-failed-job` | Finds the earliest failing step of one failed job and the assumption that changed, from its log, before a retry |
| `agentic-watchdog` | Wakes the master after a usage limit paused it |
| `agentic-milestone-review` | Reviews a finished milestone with the owner: decisions, fix tickets, findings, costs |
| `agentic-milestone-close` | The end sitting of a milestone: acceptance file, owner's steps, hand-over, clean-up |
| `agentic-test-driven-development`, `agentic-systematic-debugging`, `agentic-verification-before-completion` | Working rules the checklists switch on in ticket sessions |
| `agentic-audit` | Read-only audit of a whole repo against `PRINCIPLES.md`: ranked findings, no changes, no tickets |
| `agentic-adr` | Writes or reviews Architecture Decision Records |
| `agentic-install` | Installs this repo at `~/.claude` and proves it |

Order in a project: `agentic-requirements-analyzer` → `agentic-spec-master` (with `agentic-spec-reviewer`) → `agentic-create` → `agentic-master` with `agentic-run` → `agentic-milestone-review` → `agentic-milestone-close`. `agentic-master-shell` runs once per project, before its first ticket.

## Sources and licences of what others made

Read on the pages named below on 2026-12-10. The texts of the checklists are this repo's own; they only name the skills and plugins of others.

Taken into this repo (derived, each keeps its `LICENSE` and `SOURCE.md`):

| Skills here | Source | Licence |
|---|---|---|
| `agentic-systematic-debugging`, `agentic-test-driven-development`, `agentic-verification-before-completion` | `systematic-debugging`, `test-driven-development`, `verification-before-completion` of [`obra/superpowers`](https://github.com/obra/superpowers) | MIT, copyright 2025 Jesse Vincent ([LICENSE](https://github.com/obra/superpowers/blob/main/LICENSE)) |

Not in this repo. `checklists` in `agentic-run.defaults.json` names plugins and skills that ticket sessions of an area switch on; a missing one only means the session runs without it. Install them from the source named:

| Name | Source | Licence |
|---|---|---|
| plugins `jdtls-lsp`, `frontend-design`, `typescript-lsp` and `security-guidance` | marketplace `claude-plugins-official`, [`anthropics/claude-plugins-official`](https://github.com/anthropics/claude-plugins-official), folder `plugins/<name>` | Apache-2.0 (`LICENSE` in each folder, e.g. [`security-guidance`](https://github.com/anthropics/claude-plugins-official/blob/main/plugins/security-guidance/LICENSE)) |
| plugins `context7` and `playwright` | same marketplace, folder `external_plugins/<name>`: a pointer to the MCP server of Upstash (`context7`) and of Microsoft (`@playwright/mcp`) | the folders hold no licence file; the marketplace is Apache-2.0 ([LICENSE](https://github.com/anthropics/claude-plugins-official/blob/main/LICENSE)); the server projects [`upstash/context7`](https://github.com/upstash/context7) MIT and [`microsoft/playwright-mcp`](https://github.com/microsoft/playwright-mcp) Apache-2.0 |
| MCP server `@playwright/mcp@0.0.87`, the browser of a QA pass that `ar qa` starts (pinned in `agentic-run.py`; `npx` fetches it) | npm package `@playwright/mcp`, [`microsoft/playwright-mcp`](https://github.com/microsoft/playwright-mcp) | Apache-2.0 (npm registry, read 2026-12-16) |
| plugin `taste-skill@taste-skill` | [`Leonxlnx/taste-skill`](https://github.com/Leonxlnx/taste-skill) | MIT, copyright 2026 Leonxlnx ([LICENSE](https://github.com/Leonxlnx/taste-skill/blob/main/LICENSE)) |
| skill `impeccable` | [`pbakaus/impeccable`](https://github.com/pbakaus/impeccable) | Apache-2.0, copyright 2025 Paul Bakaus ([LICENSE](https://github.com/pbakaus/impeccable/blob/main/LICENSE)) |
| skills `apple-design`, `emil-design-eng`, `animate`, `animation-performance`, `review-animations`, `mobile-native`, `break-ui` | folder `skills/<name>` of [`emilkowalski/skills`](https://github.com/emilkowalski/skills) | MIT, copyright 2026 Emil Kowalski ([LICENSE](https://github.com/emilkowalski/skills/blob/main/LICENSE)) |
| plugin `rtk-plugin@enix` (optional, the script keeps it on if installed) | [`enixCode/plugins`](https://github.com/enixCode/plugins) | none stated: the page shows no licence file; nothing of it is copied here |

## Contributing

GitHub is the source of truth of this repo: `canoorg/agentic-software-factory`. A contribution is a pull request on GitHub. Who may open one is limited by GitHub's interaction limit, which the owner renews when it expires. The limit lapses by itself (GitHub allows 24 hours to 6 months): when it expires and is not renewed, anyone with a GitHub account can open pull requests again. The end date is recorded in the restart document of the platform repo (`docs/restart.md`).

## Machine-local, never in the repo

The `.gitignore` is a whitelist: a file is tracked only when it names it. Everything else Claude Code keeps in `~/.claude` stays local: `settings.json` and `settings.local.json`, transcripts and memory (`projects/`), `sessions/`, `history.jsonl`, `plugins/`, `cache/`, `scheduled-tasks/`, the logs of the scripts (`state/`), and third-party skills and agents. The GitLab token lives only in the Keychain.

## Configuration

| | Global | Project |
|---|---|---|
| File | `~/.claude/agentic-run.defaults.json` | `<project>/.claude/agentic-run.json` |
| Holds | `tools`, `services`, `main_branch`, `parallel`, `forbidden`, `preflight`, `checklists`, `providers`, `models`, `budget_usd`, `overrun_factor` (first values of a trial) | `tickets`, `decisions`, `repos` (`path`, `check`, `checklist`, `push_url`), optionally `main_branch`, `resource_commands`, `proof_setup`, `runner_hours` and `usd_left` (read by `ar admit`), `forecast_reference` (named once by the forecast of `ar report`) |

The project contract wins; a default applies where the project leaves the key out, except `tools` (union), `services` (merged by name, project wins) and `checklists` (filled per repo). Formats: [`skills/agentic-run/agentic-ticket-format.md`](skills/agentic-run/agentic-ticket-format.md).

The repos of one ticket merge in the order of the contract key `merge_order`. A repo whose branch holds nothing but markers (`.<repo>/<slug>`) for another repo of the ticket merges before all of them, because the merge of the named repo deletes the branch the marker points to.

`skills/agentic-run/scripts/migrate_english.py` converts a project written in the workflow's earlier German identifiers; the script names it when it finds one. A new project never needs it.

## Tests

`test_role_sessions.py` covers what a role session records and what refuses it; CI runs it without model access. `test_factory_recovery.py` is a simulation on two disposable projects with fake sessions: a missing input holds its ticket in `admit` and `start` across a restart while the other project passes, one run continues after the repair, and `ar report --evidence` binds the result to both verdicts and refuses a swapped one.

```
python3 ~/.claude/skills/agentic-run/scripts/test_agentic_run.py
python3 ~/.claude/skills/agentic-run/scripts/test_factory_recovery.py
python3 ~/.claude/skills/agentic-run/scripts/test_rotate_token.py
python3 ~/.claude/skills/agentic-run/scripts/test_pull_setup.py
python3 ~/.claude/skills/agentic-run/scripts/test_comments.py
python3 ~/.claude/skills/agentic-run/scripts/test_skill_inventory.py
```

The tests read `~/.claude/agentic-run.defaults.json`, so the repo must be checked out at `$HOME/.claude`.

Run `sh skills/agentic-run/scripts/test-as-runner.sh` before a merge: it runs the suites on the committed state in a container of the runner's Ubuntu release, because the runner's Python differs from the Mac's and a test can be green on one and red on the other.

`check_comments.py <repo>` prints every comment of a tracked Python or workflow file but the lines a tool reads (its list names the tool of each) and exits 1 when there is one. `test_comments.py` runs it over this repo in every pipeline.

## Known limits

- **The push wrapper is no sandbox.** A Claude session can set the `AGENTIC_RUN_*` variables itself and can commit on the main branch, so `agentic-push-ticket.py` narrows what an honest mistake or an injected instruction can do and stops no more than that.
- **The guard stops accidents, not a determined bypass.** It matches patterns on the text of a command. `bash -c`, a script, a Makefile or an alias can still hide one. A Claude session has nothing beneath it: give risky tickets `mode: owner`, and workers no cloud credentials.
- **Claude sessions load the MCP servers of the user configuration.** They start without `--strict-mcp-config`, because the flag would also drop the MCP servers of plugins a repo asks for. The claude.ai connectors stay out (`ENABLE_CLAUDEAI_MCP_SERVERS=false`). Bring the flag back when that list grows.

## A second harness

Only Claude Code runs sessions today. A second CLI that runs headless plugs in where the script refuses every provider but `claude` (`model_problem`) and where it builds the command line of a session (`Sessions.start_claude`), with its provider and models in `agentic-run.defaults.json`. What it must bring:

- **Start:** one call without a person: the task as text, the role file of `agents/` with the list of tools its front matter names (`tools:`), the model and the effort level; its working folder is the ticket worktree, its environment only what `session_environment` lets through plus the `AGENTIC_RUN_*` variables. A session ID it is given (`--session-id`) and a way to go on with it (`--resume`, used with `resume: true` in the contract), or the contract keeps `resume` off.
- **QA:** `ar qa` starts its own command line (`QaSessions.claude_command`): no shell, an explicit tool list with everything else denied, no agents of the user, the browser as its only MCP server; a second harness runs QA only once it can be held to the same.
- **Rights:** a hook before every shell command that runs `guard.py` and refuses on its exit 2, and no prompt for a permission. Like Claude Code it holds no boundary beneath that; a sandbox of its own is a gain, not a condition.
- **Result:** the worker commits in the worktree and writes `result.json`, a checker writes `acceptance.json` or `review.json` with the commit it judged, all in the run folder; the script reads each verdict once, when the session ends.
- **Usage:** one JSON object at the end with `is_error`, `num_turns`, `session_id`, `usage` (the four token counts), `total_cost_usd` or nothing, and `modelUsage` per model with `costUSD` and `outputTokens`; what it does not report is recorded as "not reported" and compares nothing.
- **Limits:** the effort levels it takes, a list per provider beside `CLAUDE_EFFORTS` (today one list, Claude Code's), and a usage limit as an error text that names its reset (`limit ... resets 3pm`), so the script waits for it.

## Rollout to subscribers

A commit on the default branch of this repo reaches every subscribed machine without a person. The subscribers are the contributors of the repo; there is no list to maintain. The rollout is fire and forget: nobody confirms it and nobody waits for it, and a failure shows a notification on the machine and holds nothing up. The master pushes the default branch only after he read the merged diff.

`pull_setup.py` is the pull job of a machine. Every 15 minutes and at login it fetches `origin` of `~/.claude` and fast-forwards the branch that is `origin`'s default branch to the fetched head, only when all hold: GitHub's run of `.github/workflows/tests.yml` for that commit ended `success` (read from the public API without a token, 30 seconds at most); no tracked file of `~/.claude` is changed; no `agentic-run.py start` process runs; the head is a fast-forward of the local branch; the repo's own git config (not the user's global one) defines no filter and no http extraheader. No hook, fsmonitor or filter of the repo runs for its git calls, and no `~/.netrc`, header, askpass or credential helper of the user reaches a remote. Every pull, refusal, deferral and failure writes one line (time, outcome, commit, reason) to `~/.claude/state/pull-setup.log`; a refusal or failure also shows a notification and leaves commit and tree as they were. A start that runs or a run still going is deferred without a notification: the next tick tries again.

A subscriber receives the whole tracked setup: skills, agents, the workflow script, `agentic-run.defaults.json`, `CLAUDE.md`, `RTK.md`, `PRINCIPLES.md`, and code that then runs with his rights. `origin` of `~/.claude` must be the `https://github.com/<owner>/<repo>` URL of the public repo (an SSH URL is refused, it would use the user's private key); no token is used or stored. Without a token GitHub allows 60 API calls an hour per address; a tick calls the API once, and only when `origin` has a head the machine does not have, so the job (4 ticks an hour) stays far under the limit.

Subscribe: `cp ~/.claude/skills/agentic-run/launchd/agentic-software-factory.pull-setup.plist ~/Library/LaunchAgents/` and `launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/agentic-software-factory.pull-setup.plist`. Leave: `launchctl bootout gui/$(id -u)/agentic-software-factory.pull-setup`, then delete the copied plist.

## GitLab token

The token lives in the Keychain entry named in `gitlab_token.py` and nowhere else; every script hands it to `curl` on standard input. Store it yourself: `security add-generic-password -a "$USER" -s GITLAB_TOKEN -w` (it prompts for the value).

`rotate_token.py` rotates it through GitLab's self-rotate call (scope `self_rotate`, end date 30 days ahead) and writes the new token to the same entry. Exit 1: not rotated, entry unchanged. Exit 2: rotated but not stored; make a new token. Failures show a notification and go to `~/.claude/state/`. The optional schedule runs it on Sundays and at login:

```
cp ~/.claude/skills/agentic-run/launchd/agentic-software-factory.rotate-gitlab-token.plist ~/Library/LaunchAgents/
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/agentic-software-factory.rotate-gitlab-token.plist
```

Unload: `launchctl bootout gui/$(id -u)/agentic-software-factory.rotate-gitlab-token`.

## Other tools

Interactive chats of other tools can share `PRINCIPLES.md` by a link. Ticket sessions do not need it. Keep any existing rules file.

```
mkdir -p ~/.gemini && printf '%s\n' '@[Principles](~/.claude/PRINCIPLES.md)' > ~/.gemini/AGENTS.md
```
