---
name: agentic-watchdog
description: Set up, re-arm and end the watchdog that wakes the master of the ticket workflow after a usage limit paused it. Use when the master gets its task (set up), after every ticket result or a watchdog message (re-arm), at the end of the work (end), and when the owner asks to set up, check or stop the watchdog.
---

# agentic-watchdog

In Codex, leave the Claude desktop watchdog off. Skip the watchdog instructions below. This skill applies only to Claude Desktop.

## What it is and its limits

The master only works when something wakes it; a usage limit that pauses the master itself has nobody to wake it after the reset. The watchdog is one scheduled task of the desktop app, fired once a few minutes after the reset. It runs one command and wakes the master only when the script says so: `python3 ~/.claude/skills/agentic-run/scripts/agentic-run.py watchdog <project>` (`ar` below) prints `IDLE <reason>` or `WAKE <session id> <reason>`. The decision is the script's, never a model's; its conditions are in `~/.claude/skills/agentic-run/agentic-ticket-format.md`, section Watchdog.

How the master treats a message from the watchdog session is a rule of `~/.claude/skills/agentic-run/SKILL.md` (section "Your context stays small").

Limits:

- It runs only while the desktop app is open.
- If the limit pauses the master after the task fired and before it was re-armed, nothing wakes it: the owner's next message does.
- If the limit also stops the watchdog session, that run is lost.

## Set up

When the owner gives the task, before the first ticket:

1. **Own session id.** This session's `local_…` id is the name of the file under `~/Library/Application Support/Claude/claude-code-sessions/` that contains this session's CLI session id (the uuid in the path of the session's scratchpad directory):

   `grep -rl <uuid> "$HOME/Library/Application Support/Claude/claude-code-sessions"`
2. **Standing task.** `ar watchdog . --session <id> --task "<task in one line>" [--milestone <M>]`
3. **Fire time.** Read the limits with `mcp__ccd_session_mgmt__get_usage`. Take the earliest `resetsAt` among the windows with `percentUsed` of 80 or more, the reset of the 5-hour window when none is that full, plus three minutes.
4. **Scheduled task.** Create ONE task with `mcp__scheduled-tasks__create_scheduled_task`: `taskId` `agentic-watchdog-<project folder name>`, `fireAt` the fire time, `notifyOnCompletion: false`, the prompt below. One-time, never a cron: a polling watchdog costs a session per run. If a task of that id exists already, re-arm it with `mcp__scheduled-tasks__update_scheduled_task` instead.
5. **Model.** Add the line `model: haiku` to the frontmatter of the task file `~/.claude/scheduled-tasks/<taskId>/SKILL.md`; the tool has no model parameter. Whether the app honours the field is not proven; say so when you report.
6. **Tell the owner once** that the task runs in the default permission mode and may pause at its first run until he opens it under "Scheduled" and clicks "Run now".

The prompt of the scheduled task, exactly, with the absolute project path as the only placeholder:

```
Run exactly this one command and nothing else:

python3 ~/.claude/skills/agentic-run/scripts/agentic-run.py watchdog <absolute project path>

It prints one line. If the line starts with WAKE, its form is `WAKE <session id> <reason>`: send the text after the session id as a message to that session (SendMessage with the `local_…` id as `to`, or mcp__ccd_session_mgmt__send_message with it as `session_id`), prefixed with "Watchdog: ". If the line starts with IDLE or with anything else, or the command fails, do nothing.

Run no other command, read and change no file, start no ticket, decide nothing. Answer in one line: the line the command printed and whether a message was sent.
```

## Re-arm

After every ticket result, and when a watchdog message woke you, read the usage again. When the task's time has passed or another window became the binding one, `mcp__scheduled-tasks__update_scheduled_task` with the new `fireAt`. `mcp__scheduled-tasks__list_scheduled_tasks` shows the armed time.

## End

At the end of the work (`ar down .`): `ar watchdog . --off`, then disable the scheduled task with `mcp__scheduled-tasks__update_scheduled_task` and `enabled: false`.
