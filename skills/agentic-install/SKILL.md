---
name: agentic-install
description: Install agentic-software-factory (the ticket workflow and the global rules) on a machine from a clone of its repo, or check an existing installation. Use when the owner asks to install, set up, repair or check the setup on this or a new machine.
disable-model-invocation: true
---

# agentic-install

Sets the repo up as `~/.claude` and proves it. Every step looks first and changes only what is missing, so a second run changes nothing. Before you overwrite or replace a file that exists, show the owner what differs and ask; without a clear yes, leave it. You never write, print or ask for a secret: the owner types it himself into his own terminal. "The owner" is the person who installs, on his own machine.

On a new machine this file is not yet in `~/.claude`: the owner clones the repo anywhere and tells you to read `<clone>/skills/agentic-install/SKILL.md`. Call that folder `<clone>` below.

This is the one document that carries an installation to another machine, macOS or Linux: tools, place, token, the rotation schedule, proof, first ticket, update and rollback. Its blocks marked `sh <name>` run in a POSIX shell on either system; run each with `sh -e`, so that the first error stops it, and with `URL` set to the `https://` address of the repo (`git -C <clone> remote get-url origin`). `test_install.py` walks every block offline in a home that holds only what Claude Code made, with stand-ins for the CLI, the token store and the service manager, on macOS and on Linux; the one block it cannot walk is named there with the reason.

Where to clone from: a stranger clones the public mirror `https://github.com/canoorg/agentic-software-factory.git` and needs no login. The owner and whoever he gives access clone the private source of truth `https://gitlab.com/canoorg/agentic-software-factory.git`: git asks for a user name and a password there, the password being a personal access token of his own with the scope `read_repository`, kept by his git credential helper (`osxkeychain` on macOS, `libsecret` on Linux); it is never written into the address. The update of step 7 fetches from the same place with the same login.

## 0. What only the human can do: ask first

Before you change anything, put these to the user as one numbered list, each with what it is for and what happens without it, and wait for the answers. You do none of them yourself.

1. **Install the missing tools** of step 1 (you name the command, he runs it).
2. **Decide on every file that exists and differs** (step 2): keep his or take the repo's. His own `CLAUDE.md`, his own `AGENTS.md` and `.gitignore` are kept aside without a question (step 2 says where).
3. **Say which other tools he uses** (Codex, Antigravity), so that only their links are made (step 3).
4. **Log in to Claude Code**; you never see a login or a code.
5. **Create the GitLab token** in his own account and type it into the Keychain or the Secret Service himself, in his own terminal (step 4); only when his projects use GitLab.
6. **Install the plugins and skills the areas name** (step 4), or say which areas he does not use.
7. **Say whether the weekly token rotation runs** (step 4).
8. **Say what the setup may do on his machine by itself:** nothing is installed, deleted or overwritten without his yes; which questions he wants asked each time and which once.
9. **Say whether the first ticket runs** (step 6): it starts real sessions of the CLI, which use his subscription or cost money.

Record his answers in the final report. An answer he did not give is a step you skip and name.

## 1. Tools

Check each with the command given; report what is missing with its install command and stop until it is there. Install nothing yourself.

| Tool | Check | Why |
|---|---|---|
| macOS or Linux | `uname -s` is `Darwin` or `Linux` | macOS: Keychain (`security`), `launchd`, `osascript` for notices. Linux: Secret Service (`secret-tool`, package `libsecret-tools`) for the GitLab token, systemd user timers for the schedules, `notify-send` for notices where installed |
| Git 2.40 or newer | `git --version` | the repo, worktrees of the runs; the merge step uses `git merge-tree --merge-base`, new in 2.40 |
| Python 3.11 or newer | `python3 --version` | the scripts use the standard library only, no `pip`; the tests read TOML with `tomllib` |
| The CLI of a listed provider | `claude --version` (today Claude Code) | the master and every ticket session |
| git identity | `git config --global user.email` | the commits of a ticket and of its merge |

Apart from these minimums the repo pins no version. The tests were last green on Python 3.15.2, Git 2.51.0 and Claude Code 2.1.325; report the versions you find next to these.

The same checks in one block; it stops at the first that is missing:

```sh check
uname -s
git --version | awk '{ split($3, v, "."); if (v[1] < 2 || v[1] == 2 && v[2] < 40) { print "git " $3 " is older than 2.40" > "/dev/stderr"; exit 1 } print }'
python3 -c 'import sys; assert sys.version_info >= (3, 11), "Python %s is older than 3.11" % sys.version.split()[0]; print("Python", sys.version.split()[0])'
git config --global user.email >/dev/null || { echo 'git has no user.email: git config --global user.name "<name>" and git config --global user.email "<address>"' >&2; exit 1; }
claude --version
```

Not needed for the installation and its proof: Docker, a GitLab account, `rtk` (`RTK.md`) or Antigravity (step 3). A project needs the commands under `tools` and the `services` of `~/.claude/agentic-run.defaults.json` and of its contract; `ar check <project>` reports each one. The defaults list only what every project needs (`git`, `jq`); a project names its own stack in its contract.

## 2. The repo at `~/.claude`

The scripts and the skills name `~/.claude/...`; the repo must be checked out there. Its `.gitignore` is a whitelist, so what Claude Code keeps in that folder stays untracked. Find the case:

- **`~/.claude` is this repo already** (`git -C ~/.claude remote -v` shows the remote of `<clone>`): nothing to place. Report `git -C ~/.claude status --short` and go on. After an update that renamed a skill, the folder of its former name stays when ignored files (such as `.DS_Store`) are left in it; it holds no `SKILL.md`, so nothing finds it, but a clean home has none. For the rename of the skill adr to agentic-adr: `ls -A ~/.claude/skills/adr`; when it exists and holds no `SKILL.md`, show the listing and, with the owner's yes, remove `~/.claude/skills/adr`.
- **`~/.claude` does not exist:**

```sh clone
git clone -q "$URL" ~/.claude
```

- **`~/.claude` exists without `.git`**, the usual case: Claude Code made the folder at its first start. The block below takes the history in without touching a working file of Claude Code's. Three files of the owner's it sets aside instead of letting them stand in the way, and loses neither:
  - his own `.gitignore`: the repo's whitelist must always be in force, or `.credentials.json`, `settings.json` and the transcripts would be one `git add -A` from a commit. His lines go to `.git/info/exclude`, which git reads after the whitelist, so they can hide more files but never open one the whitelist closes.
  - his own `CLAUDE.md`: it moves to `rules/own-claude-md.md`. Claude Code loads every file of `~/.claude/rules/` in every project, and the whitelist keeps that folder out of the repo, so his rules stay his and no update ever meets a changed `CLAUDE.md`. An `@` import in it now resolves from `rules/`; correct its path there.
  - his own `AGENTS.md` at the root of `~/.claude`: it moves to `rules/own-agents-md.md` the same way (a link of his that dangles moves as it is), so the shared rules file of the repo takes its place. Tell him that from then on Claude Code loads it in every session, which it did not before; the block prints one line when it moves the file.

  Then it restores every tracked file that is missing and lists what is left:

```sh adopt
T=$(mktemp -d)
git clone -q --no-checkout "$URL" "$T/setup"
mv "$T/setup/.git" ~/.claude/.git
rm -rf "$T"
git -C ~/.claude reset -q
if [ -e ~/.claude/.gitignore ] && ! git -C ~/.claude diff --quiet -- .gitignore; then
  mkdir -p ~/.claude/.git/info && cat ~/.claude/.gitignore >> ~/.claude/.git/info/exclude
fi
git -C ~/.claude checkout -- .gitignore
if [ -e ~/.claude/CLAUDE.md ] && ! git -C ~/.claude diff --quiet -- CLAUDE.md; then
  [ ! -e ~/.claude/rules/own-claude-md.md ] || { echo "rules/own-claude-md.md exists; move it away first" >&2; exit 1; }
  mkdir -p ~/.claude/rules && cp ~/.claude/CLAUDE.md ~/.claude/rules/own-claude-md.md
  git -C ~/.claude checkout -- CLAUDE.md
fi
if { [ -e ~/.claude/AGENTS.md ] || [ -L ~/.claude/AGENTS.md ]; } && ! git -C ~/.claude diff --quiet -- AGENTS.md; then
  [ ! -e ~/.claude/rules/own-agents-md.md ] && [ ! -L ~/.claude/rules/own-agents-md.md ] || { echo "rules/own-agents-md.md exists; move it away first" >&2; exit 1; }
  mkdir -p ~/.claude/rules && mv ~/.claude/AGENTS.md ~/.claude/rules/own-agents-md.md
  echo "Moved your AGENTS.md to ~/.claude/rules/own-agents-md.md; Claude Code now loads it in every session."
  git -C ~/.claude checkout -- AGENTS.md
fi
git -C ~/.claude ls-files --deleted | while read -r file; do git -C ~/.claude checkout -- "$file"; done
git -C ~/.claude status --short
```

  What it prints: ` M` is another tracked file of the owner's that differs; show `git -C ~/.claude diff -- <file>` and ask whether the repo's version (`git -C ~/.claude checkout -- <file>`) or his stays (then every update stops at that file until he decides). `??` is a file of his own in a folder the repo tracks, such as an agent of his: it stays as it is and is never added. Say where his `.gitignore` lines, his `CLAUDE.md` and his `AGENTS.md` went.
- **`~/.claude` is another Git repo:** stop and ask.

Afterwards `<clone>` is no longer needed; say so, delete nothing.

## 3. Links for other tools

Only when the owner uses the tool. Each file is outside the repo and holds no secret.

Both tools read one shared file, `~/.claude/AGENTS.md`. A file of the tool that holds rules of the user's own is never replaced, not even moved aside: the tool would silently stop getting those rules. Each block makes its file only when none exists or it already is what the block would make; in every other case it changes nothing, names the file and ends with exit 1. Then the user merges his rules into `~/.claude/AGENTS.md` by hand, or moves the file away himself, and runs the block again.

- Codex: `~/.codex/AGENTS.md` is a symbolic link to `~/.claude/AGENTS.md`; Codex knows no import, so a link, not a copy.

```sh codex-link
f=~/.codex/AGENTS.md
mkdir -p ~/.codex
if [ -L "$f" ] && [ "$(readlink "$f")" = ~/.claude/AGENTS.md ]; then
  :
elif [ ! -e "$f" ] && [ ! -L "$f" ]; then
  ln -s ~/.claude/AGENTS.md "$f"
else
  echo "$f already exists and is not the link to ~/.claude/AGENTS.md; left unchanged. Merge its rules into ~/.claude/AGENTS.md by hand, or move the file away yourself, then run this block again." >&2
  exit 1
fi
```

- Antigravity: `~/.gemini/AGENTS.md` holds the one line `@[Principles](~/.claude/AGENTS.md)`. The one file of ours the block replaces is a regular file that holds exactly the line the earlier installation wrote.

```sh agy-link
f=~/.gemini/AGENTS.md
line='@[Principles](~/.claude/AGENTS.md)'
old='@[Principles](~/.claude/PRINCIPLES.md)'
mkdir -p ~/.gemini
if [ -f "$f" ] && [ ! -L "$f" ] && [ "$(cat "$f")" = "$line" ]; then
  :
elif [ ! -e "$f" ] && [ ! -L "$f" ] || { [ -f "$f" ] && [ ! -L "$f" ] && [ "$(cat "$f")" = "$old" ]; }; then
  printf '%s\n' "$line" > "$f"
else
  echo "$f already exists and is not the one line @[Principles](~/.claude/AGENTS.md); left unchanged. Merge its rules into ~/.claude/AGENTS.md by hand, or move the file away yourself, then run this block again." >&2
  exit 1
fi
```

A link shares only the rules, for interactive chats; ticket sessions do not need it.

## 4. What is machine-local

Not in the repo, never copied from another machine. Name each to the owner with its state:

- **Claude Code's own state:** `projects/` (transcripts and memory), `sessions/`, `history.jsonl`, `file-history/`, `plugins/`, `cache/`, `state/` (logs of the scripts), `scheduled-tasks/` (the watchdog), and `~/.claude.json` in the home beside the folder. Claude Code and the scripts create them; nothing to do.
- **`settings.json`:** Claude Code's settings (plugins, hooks, status line). Not in the repo; Claude Code writes it on first use. The workflow reads only its `enabledPlugins` and works without the file.
- **Plugins and skills the areas name:** `checklists` in `~/.claude/agentic-run.defaults.json` lists plugins (`<name>@<marketplace>`) and skills per area. Plugins are installed with Claude Code's `/plugin` command. The skills outside the `agentic-*` set (for example `impeccable`) are not in the repo; the README section "Sources and licences of what others made" names where each comes from, and the owner installs them from there, or removes them from `checklists`. A missing one only means a ticket session runs without it. Report which are missing: `ls ~/.claude/skills` and `claude plugin list`.
- **GitLab token of the sessions:** an entry whose name stands in `~/.claude/skills/agentic-run/scripts/gitlab_token.py`: the Keychain on macOS, the Secret Service on Linux. Check that it exists without reading it:

```sh token
case "$(uname -s)" in
Darwin) security find-generic-password -s GITLAB_TOKEN >/dev/null 2>&1 ;;
*) secret-tool lookup service GITLAB_TOKEN >/dev/null 2>&1 ;;
esac && echo "token present" || echo "token missing"
```

  If missing, the owner creates the token in GitLab and stores it himself in his own terminal; each command prompts for the value, which never stands on a command line:

```sh store-token
case "$(uname -s)" in
Darwin) security add-generic-password -a "$USER" -s GITLAB_TOKEN -w ;;
*) secret-tool store --label=GITLAB_TOKEN service GITLAB_TOKEN ;;
esac
```

  The pipeline gate needs it. A store that is missing, locked or refuses is a failure and never falls back to a variable or a file. A project whose repos have `"pipeline": false` and no `push_url` runs without it, and so does the proof below.
- **`rtk` (optional):** `CLAUDE.md` imports `AGENTS.md` and `RTK.md`, the rules of a token-saving CLI proxy. Without `rtk` (`command -v rtk` prints nothing) the text is loaded but changes nothing. Say so. The line stays: a change of the tracked `CLAUDE.md` would stop every update; rules of his own belong in `~/.claude/rules/`.
- **Token rotation (optional, only on the owner's word):** `rotate_token.py` renews the token through GitLab every Sunday at 03:17 and at each login (README, section "GitLab token"). A launchd job on macOS, a systemd user timer on Linux, the same command at the same times. A file placed for launchd or systemd runs from the next login on, so placing is switching on: the block does both in one step, and nothing is placed without the owner's yes.

Run `python3 ~/.claude/skills/agentic-run/scripts/rotate_token.py --rotate` only for an intentional rotation. Use `--help` or `-h` alone to print usage and exit 0. Missing or invalid arguments print usage and exit 64 before credential access. Exit 2 means GitLab rotated the token and the local store has no usable replacement. Create a new token before resuming the schedule. Older scripts ignore arguments and can rotate even on help.

Before every upgrade, rollback or removal, pause manual starts and all login and scheduled triggers, including the separate Codex schedule. Keep the session open. GitLab revokes the old token before local storage finishes, so interrupting a rotation can lose the replacement.

1. On macOS, set `job="gui/$(id -u)/agentic-software-factory.rotate-gitlab-token"` and run `launchctl disable "$job"` to prevent future loads. A loaded job can still start. Check the actual calendar and other triggers of every loaded rotation job, including Codex. Choose a window clear of pending or scheduled starts and keep the Mac awake and logged in. If you cannot guarantee that window, defer unloading. On Linux, run `systemctl --user disable --now agentic-software-factory.rotate-gitlab-token.timer` to stop only the timer. Apply the same precautions to each installed job using its own label or timer.
2. On both platforms, wait for any active rotation to finish. Verify that the process has exited and check the outcome before proceeding. On macOS, complete the idle check and `launchctl bootout "$job"` for each loaded job before the next trigger. If time runs short or the Mac sleeps, defer unloading and repeat the checks in a fresh window. On Linux, leave the inactive service stopped.
3. Upgrade the script first, then replace the schedule from the matching template. For rollback, restore the previous script and matching schedule together while disabled. Restoring files cannot recover a revoked token.
4. Reconcile the separately installed Codex schedule with the owner before activation. Verify the script path and arguments (only `--rotate` for the updated script). Keep duplicates disabled. With owner approval, reactivate one schedule. On macOS, run `launchctl enable "$job"` before bootstrap. On Linux, reload the units and enable the timer as shown in the schedule block. Both can rotate immediately.

```sh schedule
case "$(uname -s)" in
Darwin) mkdir -p ~/Library/LaunchAgents
  cp ~/.claude/skills/agentic-run/launchd/agentic-software-factory.rotate-gitlab-token.plist ~/Library/LaunchAgents/
  chmod 644 ~/Library/LaunchAgents/agentic-software-factory.rotate-gitlab-token.plist
  launchctl bootstrap "gui/$(id -u)" ~/Library/LaunchAgents/agentic-software-factory.rotate-gitlab-token.plist ;;
*) mkdir -p ~/.config/systemd/user
  cp ~/.claude/skills/agentic-run/systemd/agentic-software-factory.rotate-gitlab-token.* ~/.config/systemd/user/
  chmod 644 ~/.config/systemd/user/agentic-software-factory.rotate-gitlab-token.*
  systemctl --user daemon-reload
  systemctl --user enable --now agentic-software-factory.rotate-gitlab-token.timer ;;
esac
```

  Switch it off with the commands of the README, section "GitLab token", and delete the placed files.

## 5. Proof

Run and quote the summary line of each; any other result is a failed installation, reported with its output:

1. `python3 ~/.claude/skills/agentic-run/scripts/run_tests.py` ends with `OK`.
2. Lint of an example project ends with `Lint: 0 problem(s)` and exit 0:

```sh lint
T=$(mktemp -d) && mkdir -p "$T/.claude" "$T/docs/epics/example" "$T/docs/workflow" \
&& printf '%s\n' '{"tickets": "docs/epics", "decisions": "docs/workflow/decisions.md", "repos": {"example": {"path": ".", "checklist": "core"}}}' > "$T/.claude/agentic-run.json" \
&& printf '# Owner inbox\n' > "$T/docs/workflow/decisions.md" \
&& printf '%s\n' '---' 'id: EX-1' 'title: Example' 'milestone: M1' 'effort: S' 'deps: []' 'repo: example' 'other_repos: []' 'mode: auto' '---' '# EX-1 — Example' '' '**Why:** Proves the installation.' '' '**Acceptance:**' '- `true` exits 0.' > "$T/docs/epics/example/EX-1.md" \
&& python3 ~/.claude/skills/agentic-run/scripts/agentic-run.py lint "$T" EX-1; echo "exit $?"; rm -rf "$T"
```

## 6. First ticket

Only on the owner's word (item 9 of step 0): it starts a worker, an acceptance checker and a reviewer with the CLI of the provider. An example project in `~/agentic-example` with one ticket whose acceptance is `true`, no pipeline, no cluster, and a throwaway remote that only the worker may push its ticket branch to:

```sh ticket
P=~/agentic-example
mkdir -p "$P/.claude" "$P/docs/epics/example" "$P/docs/workflow"
git init -q --bare ~/agentic-example-remote.git
printf '{"tickets": "docs/epics", "decisions": "docs/workflow/decisions.md", "repos": {"example": {"path": ".", "checklist": "core", "pipeline": false, "cluster": false, "push_url": "%s"}}}\n' "$HOME/agentic-example-remote.git" > "$P/.claude/agentic-run.json"
printf '# Owner inbox\n' > "$P/docs/workflow/decisions.md"
printf '.agentic-run/\n' > "$P/.gitignore"
printf '%s\n' '---' 'id: EX-1' 'title: Example' 'milestone: M1' 'effort: S' 'deps: []' 'repo: example' 'other_repos: []' 'mode: auto' '---' '# EX-1 — Example' '' '**Why:** Proves the installation.' '' '**Acceptance:**' '- `true` exits 0.' > "$P/docs/epics/example/EX-1.md"
git -C "$P" init -q -b main && git -C "$P" add -A && git -C "$P" commit -q -m "Example project"
python3 ~/.claude/skills/agentic-run/scripts/agentic-run.py start "$P" EX-1
```

It ends with `TICKET EX-1: DONE (done)`: the ticket merged into `main`, its worktree and branch removed, no process of it left. Quote that line and the cost line below it. Then delete the example:

```sh cleanup
rm -rf ~/agentic-example ~/agentic-example-remote.git
```

## 7. Version, update and rollback

The version of an installation is the commit of `~/.claude`; quote it with the host in the report:

```sh version
printf 'setup %s on %s %s, %s, %s\n' "$(git -C ~/.claude rev-parse HEAD)" "$(uname -s)" "$(uname -r)" "$(python3 --version)" "$(git --version)"
```

Before updating or rolling back, follow the token rotation precautions in step 4 above. Nothing updates the installation by itself. An update is: fetch, read what comes, fast-forward, prove. A Mac that loaded the former pull job still runs it against a script that is gone: `launchctl bootout "gui/$(id -u)/agentic-software-factory.pull-setup"` and `rm ~/Library/LaunchAgents/agentic-software-factory.pull-setup.plist` end it. Fetch and list what comes:

```sh review-update
git -C ~/.claude fetch -q
git -C ~/.claude log --oneline HEAD..@{u}
git -C ~/.claude diff --stat HEAD...@{u}
```

Read the whole change with `git -C ~/.claude diff HEAD...@{u}`: it is code that runs with the owner's rights. Then fast-forward, keeping the commit before it for a rollback, and run the proof of step 5 again:

An own `AGENTS.md` of his (a file or a link, also one that dangles), untracked in the installation being updated, would stop the fast-forward; the block moves it to `rules/own-agents-md.md` first when the update brings the file, says so in one line, and never overwrites that name. Tell him Claude Code loads that file in every session from then on. The rollback point is written only when the update brings commits, so a second update that brings nothing leaves the one of the first:

```sh update
if { [ -e ~/.claude/AGENTS.md ] || [ -L ~/.claude/AGENTS.md ]; } && ! git -C ~/.claude ls-files --error-unmatch AGENTS.md >/dev/null 2>&1 && git -C ~/.claude cat-file -e @{u}:AGENTS.md; then
  [ ! -e ~/.claude/rules/own-agents-md.md ] && [ ! -L ~/.claude/rules/own-agents-md.md ] || { echo "rules/own-agents-md.md exists; move it away first" >&2; exit 1; }
  mkdir -p ~/.claude/rules && mv ~/.claude/AGENTS.md ~/.claude/rules/own-agents-md.md
  echo "Moved your AGENTS.md to ~/.claude/rules/own-agents-md.md; Claude Code now loads it in every session."
fi
if [ -n "$(git -C ~/.claude rev-list HEAD..@{u})" ]; then
  mkdir -p ~/.claude/state
  git -C ~/.claude rev-parse HEAD > ~/.claude/state/setup-before-update
fi
git -C ~/.claude merge -q --ff-only @{u}
```

A rollback checks out the commit before the update without a branch:

```sh rollback
git -C ~/.claude checkout -q --detach "$(cat ~/.claude/state/setup-before-update)"
```

Back to the newest commit of the branch:

```sh return
git -C ~/.claude checkout -q -
```

## 8. Limits on Linux

- **The watchdog** that wakes the master after a usage limit is a scheduled task of the Claude desktop app (skill `agentic-watchdog`), which this setup uses on macOS only. On Linux the owner restarts a paused run himself. What a Linux watchdog would take, not built: the decision is already a script, `ar watchdog <project>` prints `IDLE <reason>` or `WAKE <session id> <reason>` and calls no model, so a systemd user timer could run it every few minutes at no cost; on `WAKE` it would resume the master with `claude -p --resume <session id> "Watchdog: <reason>"`. Missing for that: the standing task would have to name the CLI session id of a master that runs in a terminal (today it names the `local_…` id of the desktop app), the resumed session runs without a person watching it and needs the master's permission mode set on the command line, and its answer goes to no window, so the master would have to write what it did to its own files.
- **The Secret Service** answers only inside a session with a message bus and an unlocked keyring, as a desktop login has (GNOME Keyring, KWallet). On a headless machine `secret-tool` reaches none: the token cannot be stored or read, the rotation fails closed at each Sunday and login with one line in `~/.claude/state/gitlab-token-rotation-failed.txt`, and the pipeline gate has no token. There, do not load the rotation; renew the token in GitLab by hand before it ends, and use projects whose repos need no gate (`"pipeline": false`) or run the master in a desktop session.
- **Notices** need `notify-send` and a desktop session; without them the files of `~/.claude/state/` are the only notice.
- **A user timer** runs while the user is logged in, as a launchd agent does; `loginctl enable-linger` would let it run without a login, which this setup does not ask for.
- **WSL2** follows the Linux layout and is not proven on a real host.

Then report in at most twelve lines: the case of step 2, the files the owner decided, the links, what is missing from step 4, the three results of step 5, the line of the first ticket, and the version line.
