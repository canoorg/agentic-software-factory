---
name: agentic-failed-job
description: Find the earliest failing step of one failed pipeline job and the assumption that changed, from its log, before anything is retried. Read-only. Use when a job of a ticket branch, a default branch or a proof is red, before a retry, a fix ticket or a diagnosis by guess.
---

# agentic-failed-job

A red job is diagnosed before it runs again: its earliest failing step and the assumption that changed, read from the log, not guessed. You read, you change nothing: no retry, no new pipeline, no push, no write to GitLab or a project.

`ar` is `python3 ~/.claude/skills/agentic-run/scripts/agentic-run.py`; the scratchpad of the session holds the logs.

1. **The failed log.** For a job of a pushed ticket branch: `ar pipeline <project> <ID> --trace <job> > <scratchpad>/failed.log`; like every `ar` command outside a ticket session it writes one line to `.agentic-run/_master/commands.jsonl` of the project, and nothing else. For any other job by its ID, read its raw trace in the one form the guard lets the token take: `security find-generic-password -a "$USER" -s GITLAB_TOKEN -w | sed 's/^/PRIVATE-TOKEN: /' | curl -sf --max-time 30 -H @- "https://<gitlab host>/api/v4/projects/<project path, URL-encoded>/jobs/<job id>/trace" > <scratchpad>/failed.log` (on Linux the call starts with `secret-tool lookup service GITLAB_TOKEN`).
2. **The passing log**, when there is one: the same job in its newest green run on the same branch or on the default branch, read the same way into `<scratchpad>/passing.log`. Without one the change stays unnamed; say so.
3. **Read it.** `python3 ~/.claude/skills/agentic-run/scripts/failed_job.py <scratchpad>/failed.log [<scratchpad>/passing.log]`. It prints the end of the job, the earliest failing step (the sections GitLab runs after a failure are never it), its last line that reports a failure (standard error first) and the first line of the job's script that the passing log does not hold, with numbers, ids, addresses and pod suffixes made equal and repeated status lines left out. Exit 3 means the log names no cause: the job passed, or the log does not end in a job result (cut, or still running).
4. **Answer** in at most six lines:
   - **Step:** the step and its section, as printed.
   - **Evidence:** the printed evidence line.
   - **Changed assumption:** what the step relied on that the changed line shows no longer holds, in one sentence; or `not shown` with the reason the script printed. When no script line differs, look once at the runner, image and checkout lines of both logs, which the script does not compare, and name a difference there as such.
   - **Not shown:** with exit 3, the printed line word for word, and nothing more. Never name a cause the log does not show; a guess is marked as a guess.
   - **Kind:** environment (a retry may pass) or a change in a repo (a retry cannot pass); the decision to retry or to write a fix ticket is the master's, after this answer.
   - **Not checked:** what you could not read.
