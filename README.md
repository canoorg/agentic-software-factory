# agentic-software-factory

A ticket workflow that runs its sessions on Claude Code, on macOS and Linux, kept as the folder `~/.claude`. A master session picks tickets; a script (`skills/agentic-run/scripts/agentic-run.py`) runs one worker session per ticket in a git worktree, has an acceptance checker and a reviewer judge the result in sessions of their own, repeats until both are clean, merges, and waits for the pipeline of the pushed commit. `AGENTS.md` holds the owner's rules for decisions and code, the one global rules file of every tool; Claude Code loads it through `CLAUDE.md` (`@AGENTS.md`). `PRINCIPLES.md` is a link to it, a link to AGENTS.md kept for old documents.

Licence: MIT, see [`LICENSE`](LICENSE). Three skills are derived from MIT-licensed work; each keeps its `LICENSE` and `SOURCE.md`. Sources and licences of everything named from others: [below](#sources-and-licences-of-what-others-made).

## What it needs

Required:

- **Claude Code** (tested with 2.1.325), with the login the owner made with it; no API key is needed.
- **Git 2.40 or newer** (the merge step uses `git merge-tree --merge-base`; `ar check` reports an older one) and **Python 3.11 or newer** (standard library only, no `pip`; the tests read TOML with `tomllib`). Tested with Git 2.51.0 and Python 3.15.2. **curl 7.84 or newer** for the calls to GitLab.
- **macOS or Linux.** What differs is in the table under "Providers". The watchdog that wakes the master after a usage limit is a scheduled task of the Claude desktop app, used on macOS; without it, and on Linux, the owner restarts a paused run (what a Linux watchdog would take: `skills/agentic-install/SKILL.md`, step 8).

The author's choices, needed only by projects that use them:

- **GitLab** as the source of truth: the pipeline gate reads GitLab's API with a token from the Keychain or the Secret Service. A repo marked `"pipeline": false` in its contract needs neither GitLab nor the token.
- **`agentic-run.defaults.json`:** `tools` holds only what every project needs (`git`, `jq`) and `services` is empty; a project names its own stack under `tools` and `services` of its contract (`.claude/agentic-run.json`). The `forbidden` guard patterns fit a Kubernetes, Terraform and Google Cloud project; a different stack edits that list in its own copy.
- **`rtk`**, a token-saving CLI proxy: `CLAUDE.md` imports `RTK.md`. Without `rtk` the text is loaded and changes nothing; the line stays, since a change of the tracked `CLAUDE.md` would stop every update.

The tests and a secret scan of the whole history (gitleaks, allow file `.gitleaks.toml`, one reason per entry) run by themselves on the GitHub mirror at every push and pull request (`.github/workflows/tests.yml`). GitLab, the source of truth, runs no pipeline for this repo: run the suites of section "Tests" before a push.

## Providers

There is one installation, `~/.claude`. Which provider runs a role follows from the model the brief of the ticket names; the models and their providers are listed in `agentic-run.defaults.json` and in `agentic-run.local.json` beside it, and the script launches sessions of the provider `claude` and of a provider with an address (below) for every role, and of `pi` and `agy` for the review (see "A second harness" and "Antigravity" below).

```text
Worker: sonnet medium. Acceptance: haiku. Review: opus high.
```

Every session row of `sessions.jsonl` names its `provider` and its `effective` model, the main one the CLI reports; a session whose effective model is not the one the brief names ends the run, and nothing is merged. A cost the CLI did not report is named "not reported", never zero.

Offline proofs, without a model call: `test_role_sessions.py` runs whole tickets with a fake CLI that plays each role and first plants a forbidden command through the hook the runner configured. What it shows is the runner, its records and its gate, never a live route: the fake reports the model `resolved-<name>`, which no provider uses. A live route is a run whose own record names the model the brief named; another alias or model of the same provider is the same route.

### DeepSeek and a LiteLLM gateway

A provider entry with `address` and `key` runs its models in Claude Code like `claude`, for every role (ADR-054). The runner gives such a session, in `--settings` alone, the address, its own model for every alias Claude Code may ask beside it (`ANTHROPIC_DEFAULT_OPUS_MODEL`, `_SONNET_`, `_HAIKU_`, `_FABLE_`, `ANTHROPIC_SMALL_FAST_MODEL`, `CLAUDE_CODE_SUBAGENT_MODEL`), so no helper model or subagent asks another one, and an `apiKeyHelper`, `provider_key.py <provider>`, that reads the key from the entry `key` of the Keychain or the Secret Service whenever Claude Code needs it: the key stands in no argument, variable, record or settings file of the run. The reader prints only the entry a provider of its own installation names, never `GITLAB_TOKEN` and never an entry two providers name. Claude Code runs it outside the Bash tool, so the guard does not see that call; the guard refuses a session's own command that names the reader, or runs `security` or `secret-tool` in any call but the lookup of the GitLab token in its one form (section "GitLab token"). That stops accidents, not a determined session, which has no sandbox; the hard limits are the prepaid credit at the provider and a key the owner can revoke. The routed settings also set the Anthropic key, token, custom headers, OAuth token and cloud switches (Bedrock, Vertex, Foundry, Mantle and the like) empty, because the owner's settings would go before them. A session of `claude` gets none of this. Every Claude session, `claude` included, loads only the setting source `user` and runs with `--strict-mcp-config`: settings, hooks, agents, skills, rules and `.mcp.json` of the folder it works in are never read, also not when a session writes them while another runs. The project's rules reach it from the runner instead: CLAUDE.md, AGENTS.md and .claude/CLAUDE.md at the root of the project and of each repo of the ticket, as the main branch holds them when the run starts (a link followed inside Git, each text once, a line `@<path>` replaced by that file once, a text the user's CLAUDE.md already loads with its imports left out, so a ticket on this repo gets the installation's rules once while its main branch holds the same text, and both where it differs, so update the installation before a ticket on this repo runs), through `--append-system-prompt-file` (the file `rules.md` of the session's own folder, see "What a session brings along"); the MCP file the contract names comes from the same commit, and the MCP servers of the plugins a repo's checklist enables from the version Claude Code installed (`plugins/installed_plugins.json`), under the names Claude Code gives them. A ticket that changes CLAUDE.md or AGENTS.md is judged by the old rules until it is merged, and a CLAUDE.md in a subfolder is not read. Refused before any session: a provider whose key is `GITLAB_TOKEN` or another provider's, a QA session on such a provider (it would run on the owner's Claude sign-in), a model whose name begins with `claude` or is an alias of Claude Code (DeepSeek maps such a name in silence), an address without TLS that is not this machine, a model without `usd_per_million_tokens` (`input`, `cache_write`, `cache_read`, `output`; DeepSeek at its peak price), a key that cannot be read. The cost of a session is the tokens of its `modelUsage` at that price, never the number Claude Code makes up for a model it has no price for. Such a session prints `stream-json`, whose answers name the model the provider used; another model than the session's ends the run like a substituted one.

Add the DeepSeek key once; the command prompts for it:

- macOS: `security add-generic-password -a "$USER" -s DEEPSEEK_API_KEY -w`
- Linux: `secret-tool store --label=DEEPSEEK_API_KEY service DEEPSEEK_API_KEY`

A LiteLLM gateway has no fixed address or models: name them in `~/.claude/agentic-run.local.json`, which Git ignores and an update keeps. Its `providers` and `models` join those of the defaults file by name, and a name there wins. Store the key as above, under the name given in `key`. The gateway answers `POST /v1/messages` in the Anthropic format and names in each answer the model asked; a fallback to another model ends the run.

```json
{
  "providers": {"litellm": {"cli": "claude", "address": "https://litellm.example.net", "key": "LITELLM_API_KEY"}},
  "models": {"qwen3-coder": {"provider": "litellm", "cost": 2, "for": "implementation on an open model",
                             "usd_per_million_tokens": {"input": 0.4, "cache_write": 0.4, "cache_read": 0.04, "output": 1.6}}}
}
```

```text
Worker: deepseek-v4-pro high. Acceptance: qwen3-coder. Review: opus high.
```

### What a session brings along

Every Claude session, on `claude`, DeepSeek or a LiteLLM gateway alike, brings what belongs to the owner's installation and nothing that lies in a worktree. From the installation: the user's CLAUDE.md with what it imports (AGENTS.md, RTK.md), his settings with their env and hooks, his agents and skills, the plugins of the repo's checklist with their skills, agents, hooks and MCP servers, and, for the worker alone, his own MCP servers (`mcpServers` at the top level of `~/.claude.json`, or of `$CLAUDE_CONFIG_DIR/.claude.json`, handed over as that path; the servers listed under a project there stay out). Acceptance, review and every other role that only judges get the servers of the repos and of the checklist plugins, not the owner's: by least privilege, as a session holds every permission. From each repo of the ticket, as its main branch held it when the run started: its CLAUDE.md, AGENTS.md and .claude/CLAUDE.md, its `.mcp.json` and the MCP file its contract names. The runner overrides on purpose: plugins and skills follow the checklists of the ticket's repos, the guard hook is added, the permission mode is the contract's, the claude.ai connectors stay off, the environment comes from an allow-list, and a session on a provider with an address gets the Anthropic keys, headers and cloud switches emptied. The servers of the repos and plugins and the rules reach the session as files of a folder of its own (mode 0700, the files 0600) outside the run folder, removed when the session ends, never on its command line. A folder a killed runner left is removed by the next start (`session_folder.py`, the same as for an agy session): one whose lock nobody holds, never one whose runner still runs. A name two sources define differently ends the start (exit 4), naming both sources. A server that does not start is left out and the session goes on. The guard sees only Bash: what a session does through an MCP tool is not checked, and what a server returns goes to the provider of that session like any other text it reads. An extra tool for every session goes into `~/.claude.json` (`claude mcp add --scope user`); one for a repo into the `.mcp.json` of that repo, through a ticket; one that comes with a plugin into the checklist's `plugins` in `agentic-run.defaults.json`.

### Switching providers and models

`ar models` lists every provider and model: on or off, the harness, the roles it may play, the price, and whether this machine has what it needs (CLI, image, sign-in volume, key); a key is looked up without its secret on macOS and is "not checked" on Linux, where `secret-tool` cannot tell without printing it. It starts no session and calls no provider.

```text
ar models off deepseek            # a provider takes its models; on gives each back as it was
ar models on deepseek-flash
ar models use worker=deepseek-v4-pro:high acceptance=deepseek-flash review=opus:high
ar models use --size S acceptance=haiku
ar models use --reset             # back to the defaults; with --size only that size
```

The switches and the combination stand in `~/.claude/agentic-run.local.json` (`off`, `use`), beside the owner's own providers and models there, written whole through a temporary file. The model of a role is the brief's, then the combination for the size of the ticket, then the one for all sizes, then the defaults; `ar start` prints the choice and its source as its first line, `Roles: …`. A model that is off, not listed or unable to play the role is refused, by `use` and by `ar start` before any session, with the command that changes it; nothing falls back to another model, `claude` included. Pi plays only the review; a QA session runs on a model of `claude`. A ticket session may not switch: the script refuses `models on|off|use` when it runs in one, and the guard refuses a command that names them or the local file.

| Part | macOS | Linux |
|---|---|---|
| GitLab token | Keychain (`security`) | Secret Service (`secret-tool`, package `libsecret-tools`), entry `service GITLAB_TOKEN` |
| Failure notice | `osascript` | `notify-send`, where installed; the failure file is written in any case |
| Weekly token rotation, if the owner wants it | a `launchd` job in `skills/agentic-run/launchd/` | a systemd user timer in `skills/agentic-run/systemd/`, the same command at the same times |

## Install

You need only the CLI of a listed provider (today Claude Code), Git with a user name and e-mail, and Python 3.11 or newer to start, on macOS or Linux:

```
git clone <url of this repo> ~/agentic-software-factory
cd ~/agentic-software-factory && claude
```

Then tell Claude: `Read skills/agentic-install/SKILL.md and follow it.` The skill checks the tools, places the repo at `~/.claude` (also when Claude Code already made that folder; it asks before it replaces a file that differs), names what is machine-local and ends with two proofs, which it quotes: `run_tests.py` ends with `OK`, and the lint of an example project prints `Lint: 0 problem(s)` and `exit 0`. None of them needs Docker, GitLab or a token. Afterwards the first clone is no longer needed.

The same document is the way to another machine: clone, check, token, schedules, proof, a first ticket of an example project, upgrade by fast-forward and rollback. Its shell blocks run on macOS and Linux, and `test_install.py` walks all of them offline in an empty home on both systems, with a stand-in for the CLI and the token store.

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
| `agentic-audit` | Read-only audit of a whole repo against `AGENTS.md`: ranked findings, no changes, no tickets |
| `agentic-adr` | Writes or reviews Architecture Decision Records |
| `agentic-install` | Installs this repo at `~/.claude` and proves it |

Order in a project: `agentic-requirements-analyzer` → `agentic-spec-master` (with `agentic-spec-reviewer`) → `agentic-create` → `agentic-master` with `agentic-run` → `agentic-milestone-review` → `agentic-milestone-close`. `agentic-master-shell` runs once per project, before its first ticket.

## Watching the running Factory

`ar view <project> [<project> ...] --every 10` (`ar` is `python3 ~/.claude/skills/agentic-run/scripts/agentic-run.py`) redraws one screen per project until Ctrl-C: the tickets by state, your open questions (owner inbox, functional changelog entries), what runs (role, round, minutes in that step, model), what waits and for whom (you, the master, a merge request, a pipeline, a lock) with its note, the last verdict, and the cost with the tickets whose cost was not reported. It only reads the records under `.agentic-run/` and the ticket files: it starts nothing, takes no lock, calls neither GitLab nor a provider and writes nothing, not even the command record. Without `--every` it prints the screen once. It is plain terminal output, so it is the same on macOS and Linux, in any terminal, with or without Orca.

In [Orca](https://orca.dev) (MIT, read for 1.4.312), a desktop surface above the Factory and no part of it:

1. **Permissions, your choice.** Orca starts Claude Code with **Full access** (`--dangerously-skip-permissions`) unless **Settings → Agents → Permissions** says otherwise. Without prompts the master can do whatever your account can, held by its rules alone; the guard of the Factory stands in the worker and checker sessions, which run without prompts in any case. **Ask for approval** asks before each step, **Accept edits** and **Approve for me** lie between, **Agents' own settings** passes nothing and leaves it to Claude Code.
2. **Start the master.** Add the project's folder in Orca, open a terminal in it, choose **Claude Code** in the agent picker and give it `/agentic-master`.
3. **Open the view.** Split the terminal (`Cmd-D` on macOS, `Ctrl-Shift-D` on Linux) and run `ar view . --every 10` in the new pane. The pane may be narrow: every line is cut to its width.
4. **What Orca shows and what not.** Orca's state dot, usage display and agent list cover the master, the one agent it launched. The worker and checker sessions are `claude -p` processes that `ar start` runs: Orca does not show them live; their progress is in the view. Their transcripts land in Claude Code's history, which Orca's Agent Session History scans (not tried with this setup).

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

GitLab is the source of truth of this repo: `https://gitlab.com/canoorg/agentic-software-factory` (private). GitHub holds its public mirror: `https://github.com/canoorg/agentic-software-factory`, which only the owner pushes. A contribution is a pull request on the mirror; nobody merges there, the owner takes it over to GitLab by hand. Who may open one is limited by GitHub's interaction limit, which the owner renews when it expires. The limit lapses by itself (GitHub allows 24 hours to 6 months): when it expires and is not renewed, anyone with a GitHub account can open pull requests again. The end date is recorded in the restart document of the platform repo (`docs/restart.md`).

## Machine-local, never in the repo

The `.gitignore` is a whitelist: a file is tracked only when it names it. Everything else Claude Code keeps in `~/.claude` stays local: `settings.json` and `settings.local.json`, `agentic-run.local.json`, transcripts and memory (`projects/`), `sessions/`, `history.jsonl`, `plugins/`, `cache/`, `scheduled-tasks/`, the logs of the scripts (`state/`), and third-party skills and agents. The GitLab token lives only in the Keychain or the Secret Service.

## Configuration

| | Global | Project |
|---|---|---|
| File | `~/.claude/agentic-run.defaults.json` | `<project>/.claude/agentic-run.json` |
| Holds | `tools`, `services`, `main_branch`, `parallel`, `forbidden`, `preflight`, `checklists`, `providers`, `models`, `budget_usd`, `overrun_factor` (first values of a trial), `session_minutes` (the time limit of a session per role and effort) | `tickets`, `decisions`, `repos` (`path`, `check`, `checklist`, `push_url`), optionally `main_branch`, `resource_commands`, `proof_setup`, `runner_hours` and `usd_left` (read by `ar admit`), `forecast_reference` (named once by the forecast of `ar report`) |

The project contract wins; a default applies where the project leaves the key out, except `tools` (union), `services` (merged by name, project wins) and `checklists` (filled per repo). Formats: [`skills/agentic-run/agentic-ticket-format.md`](skills/agentic-run/agentic-ticket-format.md).

The repos of one ticket merge in the order of the contract key `merge_order`. A repo whose branch holds nothing but markers (`.<repo>/<slug>`) for another repo of the ticket merges before all of them, because the merge of the named repo deletes the branch the marker points to.

`skills/agentic-run/scripts/migrate_english.py` converts a project written in the workflow's earlier German identifiers; the script names it when it finds one. A new project never needs it.

## Tests

`test_role_sessions.py` covers what a role session records and what refuses it; CI runs it without model access. `test_factory_recovery.py` is a simulation on two disposable projects with fake sessions: a missing input holds its ticket in `admit` and `start` across a restart while the other project passes, one run continues after the repair, and `ar report --evidence` binds the result to both verdicts and refuses a swapped one.

```
python3 ~/.claude/skills/agentic-run/scripts/run_tests.py
```

`run_tests.py` runs the six suites (`test_agentic_run.py`, `test_role_sessions.py`, `test_factory_recovery.py`, `test_rotate_token.py`, `test_install.py`, `test_comments.py`) in parallel processes, prints the whole output of every process with a failure and exits 1 then. A test stays only where it alone guards behaviour whose failure does damage: a wrong or early merge, a verdict that counts and must not, a forbidden command, a token that leaves, lost or pushed-by-mistake work, a crossed boundary, a run that cannot go on after a stop or a usage limit, an install that overwrites the owner's files. Wording and formats are not tested.

The tests read `~/.claude/agentic-run.defaults.json`, so the repo must be checked out at `$HOME/.claude`.

Run `sh skills/agentic-run/scripts/test-as-runner.sh` before a merge: it runs the suites on the committed state in a container of the runner's Ubuntu release, because the runner's Python differs from the Mac's and a test can be green on one and red on the other.

`check_comments.py <repo>` prints every comment of a tracked Python or workflow file but the lines a tool reads (its list names the tool of each) and exits 1 when there is one. `test_comments.py` runs it over this repo in every pipeline.

## Known limits

- **The push wrapper is no sandbox.** A Claude session can set the `AGENTIC_RUN_*` variables itself and can commit on the main branch, so `agentic-push-ticket.py` narrows what an honest mistake or an injected instruction can do and stops no more than that.
- **The guard stops accidents, not a determined bypass.** It matches patterns on the text of a command. `bash -c`, a script, a Makefile or an alias can still hide one. A Claude session has nothing beneath it: give risky tickets `mode: owner`, and workers no cloud credentials.
- **What a Claude session gets of a worktree: nothing.** Its CLAUDE.md, settings, hooks, agents, skills and `.mcp.json` are never read; see "What a session brings along".

## A second harness

Pi (`earendil-works/pi`, MIT, version 1.10.0) runs the review role in containers beside Claude Code (ADR-051), signed in with the owner's ChatGPT plan through Sign in with ChatGPT (Pi's provider `openai`), the way OpenAI offers to other apps: the owner can cap its use per app, see it and disconnect it in his ChatGPT settings. Every other role stays on Claude Code, and a brief that names a Pi model for another role is refused. A model listed with the provider `pi` (`gpt-6.3-astra`) starts `pi_harness.Session` instead of `Sessions.start_claude`. Its ID, the host, the path, the scopes and the limit code below are read from Pi's source; nothing here was tried against OpenAI.

- **Image:** `docker build -t <tag> skills/agentic-run/pi`, where the tag is `agentic-pi-harness:` and the first 12 hex digits of the content of that folder; the refusal names the exact command. Base image by digest, Pi and its whole tree by the integrity of `package-lock.json`, no credential. A changed file needs a new build.
- **Containers:** per session an internal Docker network, the agent container and a provider container, named after the ticket, the role and a hash of the run folder. The agent container runs Pi with every project resource switched off (`--no-approve`, no context files, extensions, skills, prompts, themes, MCP, no session file) and without Pi's own retries, the tools read, bash, grep, find, ls and write, a read-only root, no capability, limits of memory, CPU and processes, and an end after `pi_harness.SECONDS`. It sees, read-only, the worktrees, their git folders, the ticket, the project rules and the checklists, and a copy of the run folder it may write; a path with a comma is refused before any container starts. Only `review.json` comes back, as a plain file of at most `VERDICT_BYTES`. Its role text is the body of `agents/agentic-reviewer.md` with `AGENTS.md`.
- **Sign-in:** it lives in the volume `agentic-pi-signin` and only the provider container mounts it. That container gets the token with Pi's own `pi auth print-bearer-token --provider openai`, which renews it at `auth.openai.com`, and passes `POST /v1/responses` and nothing else to `https://api.openai.com`, over an egress network no other container shares. It listens only on the session's internal network, publishes no port and answers only a request that carries the key made for the session; the agent container holds that key as its placeholder sign-in, worthless after the session, so no tool of the session can read the credential. It passes only the headers `accept`, `content-type` and `user-agent` and builds the body it sends from an allow-list of what Pi sends with Sign in with ChatGPT: the model of the session, a streamed run that is not stored, messages, function calls and their output, reasoning items, function tools, text and images only as `data:` addresses; anything else is refused. `models.json` sets the compatibility of the provider so that Pi sends that shape although its address is the provider container. It takes at most `REQUESTS` requests of at most `BODY_BYTES` each; `REQUESTS` is derived from the turns of Claude reviews, not measured with Pi. A session is an error when an answer names another model than the session's, its ID or the ID with a date, or when the provider container logged fewer models than Pi took answers. After a kill of the runner the two networks and the stopped provider container stay until the next session of the same name. The owner signs in once, in a browser, with the scopes Pi asks for (`openid profile email offline_access resource.invoke chatgpt.tokens.use.direct`): `docker run -it --rm -p 127.0.0.1:1455:1455 -e PI_OAUTH_CALLBACK_HOST=0.0.0.0 --mount type=volume,src=agentic-pi-signin,dst=/signin -e PI_CODING_AGENT_DIR=/signin --entrypoint pi <tag> auth login openai`; where the browser cannot reach the callback, Pi takes the final address pasted.
- **Result:** the events of `--mode json` become the object Claude Code prints. The end is the event `agent_settled`; a model error or a usage limit also exits 0 there, so the last assistant message decides, and a container that ends with another code than 0 is an error whatever its events say. Tokens are Pi's four counts. The model is the field `model` of each answer of the Responses API, read by the provider container on the way back and handed to the runner through its own output, which the agent container cannot write; a model other than the brief names ends the run, as does a reply Pi asked of another model. Pi drops that field itself; that the API fills it is shown only against the fake. Pi's price is its own sum from a price list, so the cost is "not reported". A reached limit (`subscription_sharing_usage_limit_exceeded`, HTTP 429) ends the session with that reason and pauses the run only where the text names a reset as Claude's does; neither Pi nor the runner retries it.
- **Refusals before any session:** no `docker`, no daemon or image, no volume or no `auth.json` in it: exit 4 with the reason; a plan on Claude models alone needs none of them.
- **Proofs:** `test_pi_harness.py` plays whole tickets with a fake `docker` that replays events recorded from the real image (`samples/pi-session.json`), and, where Docker and the image are there, runs the real containers against a fake of the Responses API: each point of the boundary with a forbidden call and a control from inside the container. Without them those tests are skipped with the reason. Run on macOS with Docker Desktop and on Linux as a plain user.

A further harness joins the same way: a provider name in `agentic-run.defaults.json`, a refusal in `model_problem` for what it lacks, a start beside `start_claude` and `start_pi` that returns a process whose `communicate()` gives the result object above, and its effort list in `HARNESS_EFFORTS`.

## Antigravity

Antigravity's CLI, `agy`, runs the review role on a Gemini model of the owner's Google account (ADR-055); every other role is refused for it. A model listed with the provider `agy` (`gemini-4-neon`) starts `agy_harness.Session`. An agy session brings none of the owner's MCP servers, plugins, hooks or settings, of Claude Code or of agy: only the role text with `AGENTS.md`, the diff the runner wrote, and the hook and settings of the harness.

- **Sign in** once, in a terminal: `agy`, then "Continue with Google". Then `agy models` lists the IDs the account may use: `gemini-4-neon` is taken from the models page of Antigravity and not confirmed, so correct or add the entry in `agentic-run.local.json` by what it lists. Then, in `agy`, `/config`: turn "Enable Telemetry" off, which otherwise lets Google use the interactions to improve its models. `ar models` says "sign-in and model IDs not checked": the runner never reads the sign-in, so a session that finds none ends with "agy is not signed in".
- **Proof:** agy updates itself. A session starts only on the binary `ar models prove agy` proved on this machine, compared by its SHA-256 without running it; after an update `ar models` names both hashes and the command. The proof writes nothing when the binary changed while it ran. The proof runs offline in a few seconds on macOS: it starts the real agy in `sandbox-exec` with no network but a stand-in of the Gemini API on this machine and a made-up key, and checks that the sandbox holds, that planted rules, hooks and MCP servers of a worktree have no effect, that no command runs and no file outside the paths given is read when the hook fails, that a web search, a timer, subagents, a swarm, messages, tasks or a workflow void the review, that agy's updater does not start, and that no sign-in or browser starts. On Linux agy is not proved yet.
- **What the role cannot do:** it runs no command. The runner writes the diff of each repo from the base commit of the check, its commits and its stat into `agy-review/` of the run folder; the session reads them and the files of the worktrees, the ticket, the rules and the checklists with agy's own read tool, and writes `review.json`. It starts in an empty folder with a HOME of its own whose `~/.gemini` holds the role text with `AGENTS.md` and a hook; nothing of the worktree or of the owner's `~/.gemini` is loaded. Every other request waits for an answer nobody gives, and agy ends the session there; the hook denies besides what agy grants without asking (files under `/tmp`, subagents, a swarm, timers), and a session that used another tool than reading and writing a file does not count. agy has no rule for those tools: if the hook fails they run, a web search sends its query to Google, and only the review is voided. The verdict counts only where agy's own steps wrote it; its content can still be replaced afterwards by another process of this user, as with every reviewer. A session that cannot start ends the run as any start does: its error stops the script, which ends and records the sessions it started, and nothing is merged. A diff that is not UTF-8 is written as it is. A folder a killed session left in the temporary folder is removed when the next one starts; one killed while it was being made holds nothing but an empty lock file and stays.
- **Record:** agy names the model only as asked, never the one that answered, so the row says "not reported"; tokens are its own counts, the cost is "not reported". A usage limit ends the session with its reason; nothing retries it.

## Update

Before updating or rolling back, follow the rotation precautions under "GitLab token" below. A machine updates by hand, never by itself: fetch, read what comes, fast-forward, prove. The commands are step 7 of `skills/agentic-install/SKILL.md`, the same on macOS and Linux; a rollback is there too. The update receives the whole tracked setup: skills, agents, the workflow script, `agentic-run.defaults.json`, `CLAUDE.md`, `RTK.md`, `AGENTS.md`, `PRINCIPLES.md` (a link to AGENTS.md kept for old documents), and code that then runs with the user's rights, so read the diff first.

A Mac that loaded the former pull job (`agentic-software-factory.pull-setup`) still runs it against a script that is gone. End it: `launchctl bootout gui/$(id -u)/agentic-software-factory.pull-setup` and `rm ~/Library/LaunchAgents/agentic-software-factory.pull-setup.plist`.

## GitLab token

The token lives in the entry named in `gitlab_token.py` and nowhere else: the Keychain on macOS, the Secret Service on Linux. Every script hands it to `curl` or git on standard input; a missing or failing store is a failure, never a fallback to a variable or a file. Store it yourself, it prompts for the value:

- macOS: `security add-generic-password -a "$USER" -s GITLAB_TOKEN -w`
- Linux: `secret-tool store --label=GITLAB_TOKEN service GITLAB_TOKEN`

`rotate_token.py` rotates it through GitLab's self-rotate call (scope `self_rotate`, end date 30 days ahead) and writes the new token to the same entry. Exit 1: not rotated, entry unchanged. Exit 2: rotated but not stored; make a new token. Failures show a notification and go to `~/.claude/state/`. Run `python3 ~/.claude/skills/agentic-run/scripts/rotate_token.py --rotate` only for an intentional rotation. Use `--help` or `-h` alone to print usage and exit 0. Missing or invalid arguments print usage and exit 64 before credential access. Older scripts ignore arguments and can rotate even on help.

Before every upgrade, rollback or removal, pause manual starts and all login and scheduled triggers, including the separate Codex schedule. Keep the session open. GitLab revokes the old token before local storage finishes, so interrupting a rotation can lose the replacement.

1. On macOS, set `job="gui/$(id -u)/agentic-software-factory.rotate-gitlab-token"` and run `launchctl disable "$job"` to prevent future loads. A loaded job can still start. Check the actual calendar and other triggers of every loaded rotation job, including Codex. Choose a window clear of pending or scheduled starts and keep the Mac awake and logged in. If you cannot guarantee that window, defer unloading. On Linux, run `systemctl --user disable --now agentic-software-factory.rotate-gitlab-token.timer` to stop only the timer. Apply the same precautions to each installed job using its own label or timer.
2. On both platforms, wait for any active rotation to finish. Verify that the process has exited and check the outcome before proceeding. On macOS, complete the idle check and `launchctl bootout "$job"` for each loaded job before the next trigger. If time runs short or the Mac sleeps, defer unloading and repeat the checks in a fresh window. On Linux, leave the inactive service stopped.
3. Upgrade the script first, then replace the schedule from the matching template. For rollback, restore the previous script and matching schedule together while disabled. Restoring files cannot recover a revoked token.
4. Reconcile the separately installed Codex schedule with the owner before activation. Verify the script path and arguments (only `--rotate` for the updated script). Keep duplicates disabled. With owner approval, reactivate one schedule. On macOS, run `launchctl enable "$job"` before bootstrap. On Linux, reload the units and enable the timer as shown below. Both can rotate immediately.

The optional schedule runs it on Sundays at 03:17 and at login. macOS:

```
cp ~/.claude/skills/agentic-run/launchd/agentic-software-factory.rotate-gitlab-token.plist ~/Library/LaunchAgents/
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/agentic-software-factory.rotate-gitlab-token.plist
```

After step 2, remove the unloaded job with `rm ~/Library/LaunchAgents/agentic-software-factory.rotate-gitlab-token.plist`. Linux:

```
mkdir -p ~/.config/systemd/user
cp ~/.claude/skills/agentic-run/systemd/agentic-software-factory.rotate-gitlab-token.* ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now agentic-software-factory.rotate-gitlab-token.timer
```

After step 2, delete the two copied files and run `systemctl --user daemon-reload`. A user timer runs while the user is logged in, as a launchd agent does.

## Other tools

Interactive chats of other tools share `~/.claude/AGENTS.md`, each by a file of its own that points to it; ticket sessions do not need them. The blocks `codex-link` and `agy-link` of `skills/agentic-install/SKILL.md`, step 3, make them: Codex gets `~/.codex/AGENTS.md` as a symbolic link (it knows no import, so a link, not a copy), Antigravity gets `~/.gemini/AGENTS.md` with the one line `@[Principles](~/.claude/AGENTS.md)`. A block makes its file only where none exists or it already is what the block would make (for Antigravity, the one line the earlier installation wrote is replaced). A file of the tool that holds rules of the user's own is never replaced and not moved aside, since the tool would silently stop getting them: the block changes nothing, names the file and ends with exit 1, and the user merges his rules into `~/.claude/AGENTS.md` by hand or moves the file away himself and runs the block again.
