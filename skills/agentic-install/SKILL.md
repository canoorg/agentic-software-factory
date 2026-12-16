---
name: agentic-install
description: Install agentic-software-factory (the ticket workflow and the global rules) on a machine from a clone of its repo, or check an existing installation. Use when the owner asks to install, set up, repair or check the setup on this or a new machine.
disable-model-invocation: true
---

# agentic-install

Sets the repo up as `~/.claude` and proves it. Every step looks first and changes only what is missing, so a second run changes nothing. Before you overwrite or replace a file that exists, show the owner what differs and ask; without a clear yes, leave it. You never write, print or ask for a secret: the owner types it himself into his own terminal. "The owner" is the person who installs, on his own machine.

On a new machine this file is not yet in `~/.claude`: the owner clones the repo anywhere and tells you to read `<clone>/skills/agentic-install/SKILL.md`. Call that folder `<clone>` below.

## 0. What only the human can do: ask first

Before you change anything, put these to the user as one numbered list, each with what it is for and what happens without it, and wait for the answers. You do none of them yourself.

1. **Install the missing tools** of step 1 (you name the command, he runs it).
2. **Decide on every file that exists and differs** (step 2): keep his, take the repo's, or merge; and whether an own `CLAUDE.md` gets the line `@PRINCIPLES.md`.
3. **Say which other tools he uses** (Codex CLI, Antigravity), so that only their links are made (step 3).
4. **Log in to Claude Code** and to every provider whose models he wants listed; you never see a login or a code.
5. **Create the GitLab token** in his own account and type it into the Keychain himself, in his own terminal (step 4); only when his projects use GitLab.
6. **Install the plugins and skills the areas name** (step 4), or say which areas he does not use.
7. **Say whether the token rotation is loaded** (step 4), and whether the line `@RTK.md` stays.
8. **Say what the setup may do on his machine by itself:** nothing is installed, deleted or overwritten without his yes; which questions he wants asked each time and which once.

Record his answers in the final report. An answer he did not give is a step you skip and name.

## 1. Tools

Check each with the command given; report what is missing with its install command and stop until it is there. Install nothing yourself.

| Tool | Check | Why |
|---|---|---|
| macOS or Linux | `uname -s` is `Darwin` or `Linux` | macOS: Keychain (`security`), `launchd`, notifications. Linux: `secret-tool` (package `libsecret-tools`) for the GitLab token, `bubblewrap` for Codex roles; the scheduled jobs are not set up there yet |
| Git | `git --version` | the repo, worktrees of the runs |
| Python 3.11 or newer | `python3 --version` | the scripts use the standard library only, no `pip`; the tests read TOML with `tomllib` |
| Claude Code | `claude --version` | the master and every ticket session |

The repo pins no version of these. The tests were last green on Python 3.15.2, Git 2.51.0 and Claude Code 2.1.325; report the versions you find next to these.

Not needed for the installation and its proof: Docker, a GitLab account, `rtk` (`RTK.md`), Codex CLI or Antigravity (step 3). A project needs the commands under `tools` and the `services` of `~/.claude/agentic-run.defaults.json` and of its contract; `ar check <project>` reports each one. The defaults list only what every project needs (`git`, `jq`); a project names its own stack in its contract.

## 2. The repo at `~/.claude`

The scripts and the skills name `~/.claude/...`; the repo must be checked out there. Its `.gitignore` is a whitelist, so what Claude Code keeps in that folder stays untracked. Find the case:

- **`~/.claude` is this repo already** (`git -C ~/.claude remote -v` shows the remote of `<clone>`): nothing to place. Report `git -C ~/.claude status --short` and go on. After an update that renamed a skill, the folder of its former name stays when ignored files (such as `.DS_Store`) are left in it; it holds no `SKILL.md`, so nothing finds it, but a clean home has none. For the rename of the skill adr to agentic-adr: `ls -A ~/.claude/skills/adr`; when it exists and holds no `SKILL.md`, show the listing and, with the owner's yes, remove `~/.claude/skills/adr`.
- **`~/.claude` does not exist:** `git clone <url> ~/.claude`, where `<url>` is `git -C <clone> remote get-url origin`.
- **`~/.claude` exists without `.git`** (Claude Code made it): `git clone --no-checkout <url> <tmp>`, `mv <tmp>/.git ~/.claude/.git`, `git -C ~/.claude reset -q`. The working files are untouched. Restore `.gitignore` first (`git -C ~/.claude checkout -- .gitignore`, after asking if it exists), so the whitelist hides Claude Code's own files. Then `git -C ~/.claude status --short` lists every other tracked file that is not as in the repo: ` D` (missing) or ` M` (differs). Restore the missing ones with `git -C ~/.claude checkout -- <file>`. For each ` M` show `git -C ~/.claude diff -- <file>` and ask: the repo's version (`checkout`) or the local one (keep, the file stays modified). For `CLAUDE.md` offer a third choice: keep the owner's own file and add the line `@PRINCIPLES.md` to it; without that line the global rules are not loaded.
- **`~/.claude` is another Git repo:** stop and ask.

Afterwards `<clone>` is no longer needed; say so, delete nothing.

## 3. Links for other tools

Only when the owner uses the tool. Each file is outside the repo and holds no secret.

- Codex CLI: `~/.codex/AGENTS.md` is a symlink to `~/.claude/PRINCIPLES.md`. Correct when `readlink ~/.codex/AGENTS.md` prints that path; otherwise ask, then `mkdir -p ~/.codex && ln -sfn ~/.claude/PRINCIPLES.md ~/.codex/AGENTS.md`.
- Antigravity: `~/.gemini/AGENTS.md` holds the one line `@[Principles](~/.claude/PRINCIPLES.md)`. Correct when `cat` shows exactly that; otherwise ask, then `mkdir -p ~/.gemini && printf '%s\n' '@[Principles](~/.claude/PRINCIPLES.md)' > ~/.gemini/AGENTS.md`.

A link shares only the principles, for interactive chats. Ticket sessions on Codex use this installation; see "Providers" in the README.

## 4. What is machine-local

Not in the repo, never copied from another machine. Name each to the owner with its state:

- **Claude Code's own state:** `projects/` (transcripts and memory), `sessions/`, `history.jsonl`, `file-history/`, `plugins/`, `cache/`, `state/` (logs of the scripts), `scheduled-tasks/` (the watchdog), `.claude.json`. Claude Code and the scripts create them; nothing to do.
- **`settings.json`:** Claude Code's settings (plugins, hooks, status line). Not in the repo; Claude Code writes it on first use. The workflow reads only its `enabledPlugins` and works without the file.
- **Plugins and skills the areas name:** `checklists` in `~/.claude/agentic-run.defaults.json` lists plugins (`<name>@<marketplace>`) and skills per area. Plugins are installed with Claude Code's `/plugin` command. The skills outside the `agentic-*` set (for example `impeccable`) are not in the repo; the README section "Sources and licences of what others made" names where each comes from, and the owner installs them from there, or removes them from `checklists`. A missing one only means a ticket session runs without it. Report which are missing: `ls ~/.claude/skills` and `claude plugin list`.
- **GitLab token of the sessions:** a Keychain entry whose name stands in `~/.claude/skills/agentic-run/scripts/gitlab_token.py`. Check that it exists without reading it: `security find-generic-password -s <name> >/dev/null 2>&1 && echo present`. If missing, the owner creates the token in GitLab and stores it himself in his own terminal: `security add-generic-password -a "$USER" -s <name> -w`, with no value after `-w` so that it prompts. The pipeline gate needs it. A project whose repos have `"pipeline": false` and no `push_url` runs without it, and so does the proof below.
- **`rtk` (optional):** `CLAUDE.md` imports `RTK.md`, the rules of a token-saving CLI proxy. Without `rtk` (`command -v rtk` prints nothing) the text is loaded but changes nothing. Say so, and offer to delete the line `@RTK.md` from `~/.claude/CLAUDE.md` (the file then stays modified).
- **Setup pull job (optional, a subscription):** a contributor subscribes to the rollout by loading `~/.claude/skills/agentic-run/launchd/agentic-software-factory.pull-setup.plist` and leaves by unloading it; the commands are in the README, section "Rollout to subscribers". A subscriber receives the whole tracked setup, which then runs with his rights; the rollout is fire and forget, a failure shows a notification and a line in `~/.claude/state/pull-setup.log`. Load it only on the owner's word, and only when `origin` of `~/.claude` is the `https://` address of the GitLab project (then the GitLab token must be stored) or of the public GitHub mirror; the README table names both.
- **Token rotation (optional):** the schedule in `~/.claude/skills/agentic-run/launchd/`; load it only on the owner's word, with the commands of the README, section "GitLab token".

## 5. Proof

Run and quote the summary line of each; any other result is a failed installation, reported with its output:

1. `python3 ~/.claude/skills/agentic-run/scripts/test_agentic_run.py` ends with `OK`.
2. `python3 ~/.claude/skills/agentic-run/scripts/test_rotate_token.py`, `python3 ~/.claude/skills/agentic-run/scripts/test_pull_setup.py` and `python3 ~/.claude/skills/agentic-run/scripts/test_skill_inventory.py` each end with `OK`.
3. Lint of an example project ends with `Lint: 0 problem(s)` and exit 0:

```
T=$(mktemp -d) && mkdir -p "$T/.claude" "$T/docs/epics/example" "$T/docs/workflow" \
&& printf '%s\n' '{"tickets": "docs/epics", "decisions": "docs/workflow/decisions.md", "repos": {"example": {"path": ".", "checklist": "core"}}}' > "$T/.claude/agentic-run.json" \
&& printf '# Owner inbox\n' > "$T/docs/workflow/decisions.md" \
&& printf '%s\n' '---' 'id: EX-1' 'title: Example' 'milestone: M1' 'effort: S' 'deps: []' 'repo: example' 'other_repos: []' 'mode: auto' '---' '# EX-1 — Example' '' '**Why:** Proves the installation.' '' '**Acceptance:**' '- `true` exits 0.' > "$T/docs/epics/example/EX-1.md" \
&& python3 ~/.claude/skills/agentic-run/scripts/agentic-run.py lint "$T" EX-1; echo "exit $?"; rm -rf "$T"
```

Then report in at most ten lines: the case of step 2, the files the owner decided, the links, what is missing from step 4, and the three results.
