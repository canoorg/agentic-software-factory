#!/usr/bin/env python3
"""agentic-run: the deterministic part of the ticket workflow.

  check  <project>                                   readiness: workflow files, contract, repos, tools, services
  next   <project> [--milestone M1-M4 | --spec M8] [--count 5]   show tickets that can start now
  start  <project> <ID> [--model X] [--no-merge]     Ralph loop for one ticket, then merge
  gate   <project> <ID>                              after the push: done when the pipeline of the pushed commit is green
  pipeline <project> <ID> [--trace JOB]              the newest pipeline of the pushed ticket branch per repo, its jobs
  revert <project> <ID> --reason TEXT [--repo NAME] take the merge of a ticket back through a merge request revert/<ID>
  record <project> <ID> <status> [--note TEXT]       set a ticket's running state by hand
  result <project> [ID ...]                          rewrite the Result section of done tickets
  qa     <project> <milestone|S-01,S-02> --base-url URL --hosts H,H --model X
                                                     one QA pass of the agent agentic-qa against a running site; its findings
                                                     become an exit code (0, 3), drafts and the owner's list
  capacity <project>                                 free lanes right now (memory, load, running runs)
  admit  <project> <ID> [<ID> ...]                   read only: per repo the head of the default branch and its pipeline,
                                                     per ticket each reason it cannot be admitted now (exit 4) or none (0)
  proofs <project> [--only ID] [--long] [--setup|--skip-setup]
                                                     run the deferred e2e proofs against main, under the k3d lock
  down   <project>                                   stop every resource of the contract (end of the work, after a crash)
  report <project> [--milestone M1-M4] [--evidence [ID ...]]
                                                     per ticket: status, model, rounds, minutes, cost, e2e; then the sums and
                                                     the blocks Throughput, Forecast, Analysis and Measures (the ten measures
                                                     of the premortem); with --evidence one row per criterion and repo bound
                                                     to the commits both verdicts judged, exit 3 unless every ticket is proven
  view   <project> [<project> ...] [--every SECONDS]
                                                     read only: per project the running tickets (role, round, minutes),
                                                     the waiting ones (for whom, why), the last verdict, the cost and what
                                                     was not reported, the owner's open questions; writes nothing, not even
                                                     the command record; --every redraws it until Ctrl-C
  watchdog <project> [--session ID --task TEXT [--milestone M5] | --off]
                                                     set or clear the master's standing task; without flags one line:
                                                     WAKE <session> <reason> or IDLE <reason>

start runs the loop itself, at most ten rounds: worker session, then acceptance and review as separate
sessions, then a hard check of their verdict files. Not clean: a fresh worker session gets the findings.
The loop ends on the check, never on what the worker says about itself. Every run works in git worktrees
under .agentic-run/wt/<ID>/ and holds file locks for its repos and resources, so several runs may go on at
once (lanes: software and platform, capacity from ~/.claude/agentic-run.defaults.json).

Exit codes of start: 0 merged (done, or waiting-for-pipeline until `gate`), 2 blocked, 3 not passed (or still
waiting-for-merge at the deadline), 4 precondition missing, 5 aborted, 1 error.
A repo with "merge": "request" in the contract is merged by GitLab through a merge request with auto-merge on the reviewed
commit; `start` on a ticket in waiting-for-merge takes up that wait and starts no session. The merge requests of a ticket
go through the merge step one after the other (merge_order), each under the lock merge-<repo>; a branch behind the
default branch is rebased there and pushed with a lease on the reviewed commit, the one forced push of the workflow.
No merge step opens on a default branch whose newest pipeline failed (exit 4) but a fix ticket's and a revert's; a commit
GitLab merged that is not the reviewed one is reverted by the script, which prints FIX TICKET NEEDED <ID>.
Aborted means a session itself failed (usage limit, API, CLI). That says nothing about the ticket.
Names from before the move to English (contract and header keys, statuses, run file names) stop the command
with exit code 4; migrate_english.py converts a project.
No session pushes with git; agentic-push-ticket.py pushes the ticket branch of a repo whose contract entry has push_url.
Formats: ../agentic-ticket-format.md
"""
import argparse
import base64
import collections
import contextlib
import fcntl
import datetime
import glob
import http.client
import http.server
from html.parser import HTMLParser
import hashlib
import io
import itertools
import json
import math
import os
import re
import select
import shlex
import shutil
import signal
import socket
import statistics
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import unicodedata
from types import SimpleNamespace
import urllib.parse
import urllib.request
import uuid

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from guard import QA_BUILTIN_TOOLS, QA_REFUSED_TOOLS, QA_TOOLS, blocked, reads_owner_credential  # noqa: E402
from gitlab_token import KEYCHAIN_SERVICE, entry_exists, read_token  # noqa: E402
from provider_key import key_problem  # noqa: E402
import agy_harness  # noqa: E402
import prove_agy  # noqa: E402
import pi_harness  # noqa: E402
import session_folder  # noqa: E402

HOME = os.path.expanduser("~")
SKILL = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CONTRACT = os.path.join(".claude", "agentic-run.json")
MAX_ROUNDS = 10
DONE = "done"
WAITING = "waiting-for-pipeline"
WAITING_MERGE = "waiting-for-merge"
STATUSES = ("open", "in-progress", "checked", WAITING_MERGE, WAITING, DONE, "blocked", "failed", "waiting-for-owner")
HOLDS_REPOS = {WAITING_MERGE: "waits for its merge request", WAITING: "waits at the pipeline gate"}
SESSION_ROLES = {"agentic-worker": "worker", "agentic-acceptance": "acceptance", "agentic-reviewer": "review"}
POLL_SECONDS = 15
DIED_LINES = 40
GATE_MINUTES = 180
MERGE_MINUTES = 60
LIMIT_STEP_SECONDS = POLL_SECONDS
MEASURED_SECONDS = {
    "PIPELINE_APPEARS_SECONDS": {
        "measured": "a pipeline listed 1.7 to 3 s after the push of its branch, five pushes", "slowest": 3,
        "day": "2026-12-09", "where": "canoorg/m6-sandbox", "kept": 120,
        "why": "five pushes on one calm day show no tail, and a miss lets a merge through: after the limit the merge step "
               "takes an older ended pipeline of the default branch as its verdict and counts a promoter head without a "
               "listed pipeline as one GitLab runs none for"},
    "FETCH_SECONDS": {
        "measured": "a push took 1.5 to 2 s, a fetch of the largest repo of the contract 1.1 s", "slowest": 2,
        "day": "2026-12-09", "where": "canoorg/m6-sandbox", "kept": 60,
        "why": "five calls on one calm day show no tail, and a cut call costs a ticket ended in its merge step, a push of the "
               "rebased ticket branch whose arrival is then open until the remote is read again, and a merge or a revert "
               "left half done"}}


def limit_seconds(name):
    """The limit of a wait: 1.25 times the slowest measurement of MEASURED_SECONDS, rounded up to LIMIT_STEP_SECONDS; the
    larger `kept` value of an entry when its `why` says why a short wait would let a wrong verdict through."""
    measured = MEASURED_SECONDS[name]
    return measured.get("kept", math.ceil(1.25 * measured["slowest"] / LIMIT_STEP_SECONDS) * LIMIT_STEP_SECONDS)


PIPELINE_APPEARS_SECONDS = limit_seconds("PIPELINE_APPEARS_SECONDS")
FETCH_SECONDS = limit_seconds("FETCH_SECONDS")
CANCELLED, NOT_SET, TAKEN_BACK = "cancelled", "was not set", "was taken back by GitLab"
BORROWED = "agentic-borrowed-"
GITLAB_RETRY_MINUTES = 10
READ_ATTEMPTS = 3
READ_SECONDS = 17
WRITE_SECONDS = 30
READ_PAUSE_SECONDS = 3
CURL_TIMEOUT = 28
QUIET_MINUTES = 15
MASTER = os.path.join(".agentic-run", "master.json")
SESSION_ID = re.compile(r"[A-Za-z0-9_-]+")
TICKET_ID = re.compile(r"[A-Z]+-[0-9]+")
RUNNING_PIPELINE = ("created", "waiting_for_resource", "preparing", "pending", "running", "scheduled")
ENDED_PIPELINE = ("success", "failed", "canceled", "skipped")
GITLAB_REMOTE = re.compile(r"^(?:https://|ssh://git@|git@)([A-Za-z0-9.-]+)[/:]([^@]+?)(?:\.git)?/?$")
AREAS = (("pipeline", re.compile(r"(^|/)\.gitlab-ci[^/]*\.ya?ml$|^\.gitlab/|^templates/[^/]+\.ya?ml$")),
         ("infra", re.compile(r"\.(tf|tfvars)$|\.tftest\.hcl$|(^|/)\.terraform\.lock\.hcl$")),
         ("db", re.compile(r"(^|/)(db|migrations?)/|\.sql$")))
AGENTS = ("agentic-worker", "agentic-acceptance", "agentic-reviewer")
PRIVATE = "agentic-session-"
QA_AGENT = "agentic-qa"
QA_MODES = ("off", "batch")
QA_STORIES = os.path.join("docs", "stories.md")
QA_BUDGETS = {"milestone": (150, 90), "list": (60, 20)}
QA_BROWSER = ("npx", "@playwright/mcp@0.0.87")
QA_LOOPBACK = ("localhost", "127.0.0.1")
SESSION_POLL_SECONDS = 1
STOPS = (signal.SIGTERM, signal.SIGINT, signal.SIGHUP)
SESSION_GRACE_SECONDS = 10
PS_SECONDS = 10
QA_BROWSER_ARGS = ("--webrtc-ip-handling-policy=disable_non_proxied_udp",)
QA_AXE = {"version": "4.14.1", "url": "https://registry.npmjs.org/axe-core/-/axe-core-4.14.1.tgz",
          "integrity": "sha512-FHfa+lmNjQZfJz1q8wKqIDwC6DExcHt/pkjNQb09a3NPjCKg2rhu5qb2S4r76ASyFNNtuFooJpZe37OgudVGtQ=="}
STORY_HEADING = re.compile(r"^## ([A-Z]+-\d+) · (.+)$", re.M)
PLUGINS_OF_EVERY_SESSION = ("rtk-plugin@", "security-guidance@")
GUARD = "python3 " + os.path.join(SKILL, "scripts", "guard.py")
GLOBAL_RULES = os.path.join(SKILL, "..", "..", "AGENTS.md")
PUSH = "python3 " + os.path.join(SKILL, "scripts", "agentic-push-ticket.py")
SESSION_ENV = ("PATH", "HOME", "USER", "LOGNAME", "SHELL", "TMPDIR", "TERM", "TZ", "LANG", "CLAUDE_CONFIG_DIR",
               "JAVA_HOME", "DOCKER_HOST")
SESSION_ENV_PREFIXES = ("LC_",)
EFFORTS = ("S", "M", "L")
TOKEN_KEYS = ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens", "output_tokens")
FOUNDS = ("local", "branch", "default-branch", "smoke", "full-proof", "visitor")
FOUND_REQUIRED_AFTER = "2026-12-08"
SAFE_NAME = re.compile(r"[A-Za-z0-9._-]+")
IMPORTANCE = ("must", "should", "could")
NUMBER = re.compile(r"\d+(?:\.\d+)?")
CLAUDE_NAMES = re.compile(r"claude|(?:default|best|sonnet|opus|haiku|fable|opusplan)(?:\[[^\]]*\])?$", re.I)
MODEL_VARIABLES = ("ANTHROPIC_DEFAULT_OPUS_MODEL", "ANTHROPIC_DEFAULT_SONNET_MODEL", "ANTHROPIC_DEFAULT_HAIKU_MODEL",
                   "ANTHROPIC_DEFAULT_FABLE_MODEL", "ANTHROPIC_SMALL_FAST_MODEL", "CLAUDE_CODE_SUBAGENT_MODEL")
CLEARED_VARIABLES = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_CUSTOM_HEADERS", "CLAUDE_CODE_OAUTH_TOKEN",
                     "CLAUDE_CODE_USE_BEDROCK", "CLAUDE_CODE_USE_VERTEX", "CLAUDE_CODE_USE_FOUNDRY", "CLAUDE_CODE_USE_MANTLE",
                     "CLAUDE_CODE_USE_ANTHROPIC_AWS", "CLAUDE_CODE_USE_ANTHROPIC_GOOGLE_CLOUD")
SETTING_SOURCES = "user"
RULE_FILES = ("CLAUDE.md", "AGENTS.md", ".claude/CLAUDE.md")
IMPORT_LINE = re.compile(r"^@(\S+)$", re.M)
USER_IMPORT_DEPTH = 5
PRICED_TOKENS = {"input": "inputTokens", "cache_write": "cacheCreationInputTokens", "cache_read": "cacheReadInputTokens",
                 "output": "outputTokens"}
LOOPBACK = ("localhost", "127.0.0.1", "::1")
KEY_READER = os.path.join(SKILL, "scripts", "provider_key.py")
USE_SCOPES = ("all", "S", "M", "L")
ROLES = ("worker", "acceptance", "review", "qa")
MODELS_PER_ROLE = {"S": ("sonnet", "haiku", "sonnet"),
          "M": ("sonnet", "sonnet", "opus"),
          "L": ("opus", "sonnet", "opus")}
POINTERS = """Ticket: {ticket}
Run folder: {run}
Project rules: {rules}
Branch in every repo: {branch}
Repos of the ticket as worktrees, the first one is the working directory:
{repos}
Check in the ticket (mandatory; the worker runs it once on the final state before stopping, not after every edit; the reviewer does not run it): {check}
Deferred e2e proof (runs only in the proof round at the end of the milestone, not here): {proof}
Push: {push}
Pipeline of the pushed ticket branch: {pipeline}
Area rules (worker and reviewer share them; read each under {skill}): {checklists}"""
PREFLIGHT = """Preflight for ticket {id}. Check nothing and change nothing. Read the ticket: why, acceptance and `## Changes` (a line there may replace a criterion).
Decide for every acceptance criterion whether it can be proven where it must be proven:
- marked [proof]: by the deferred proof on a live cluster after the merge;
- every other one: before the merge, in the worktree of the ticket branch, by the check command, by reading files or by the pipeline of the pushed ticket branch.
Not provable: something that only exists after the merge (the pipeline of the default branch, a promoted tag, a release), a property over time that is not marked [proof], an outcome without a value to compare it with.
Write {run}/preflight.json and nothing else: {{"criteria": [{{"n": 1, "provable": true, "reason": ""}}]}}, with the reason in one sentence where provable is false.
""" + POINTERS
FIRST = "Implement ticket {id}. Follow your rules as agentic-worker. Round 1 of {max}.\n" + POINTERS
AGAIN = """Round {round} of {max} for ticket {id}. You are a fresh session. The re-check is not clean:
{problems}
First read state.md in the run folder, then the newest review.round<N>.json and acceptance.round<N>.json there (the verdicts of the last check; the script set them aside and discards every verdict file a worker writes or changes), then `git diff {base}..HEAD --stat` per repo.
Fix the findings with severity blocker or major and the criteria that did not pass, commit, update state.md and result.json, stop. If you cannot get further, report blocked.
""" + POINTERS
CHECK = "Check ticket {id}, round {round}.\n" + POINTERS
LANES = {"backend": "software", "frontend": "software", "e2e": "software", "core": "software", "infra": "platform"}
LANE_RESOURCES = {"platform": ["k3d"]}
MIGRATE = "run %s <project>" % os.path.join(SKILL, "scripts", "migrate_english.py")
LEGACY_CONTRACT = ("entscheidungen", "pfad", "pruefen", "checkliste", "checklisten", "werkzeuge", "dienste", "warten",
                   "hauptzweig", "rechte", "verboten", "e2e_vorbereitung", "ressourcen_befehle", "regeln")
LEGACY_HEADER = ("titel", "meilenstein", "aufwand", "weitere", "modus", "beleg", "beleg_e2e", "ressourcen")
LEGACY_STATUS = ("offen", "in-arbeit", "geprueft", "erledigt", "blockiert", "fehlgeschlagen", "wartet-auf-owner")
LEGACY_FILES = ("akzeptanz.json", "ergebnis.json")


class Refused(SystemExit):
    """An exit that refuses before a run does anything; `start` records its cause and the names it holds. Its text is the
    message die() printed."""

    def __init__(self, code, cause, named, message):
        super().__init__(code)
        self.cause, self.named, self.message = cause, list(named), message

    def __str__(self):
        return self.message


def die(msg, code=1, cause="", named=()):
    print("ERROR: " + "\n".join(one_line(line) for line in msg.split("\n")), file=sys.stderr)
    raise Refused(code, cause, named, msg)


def stamp():
    return datetime.datetime.fromtimestamp(time.time()).isoformat(timespec="seconds")


def append_record(path, record):
    """One line to a .jsonl record of the run, with an `id` of its own: the time has whole seconds, so two genuine lines of
    one second can be equal, and only the id tells them from a line replayed. A record that cannot be written is one line
    on standard error and never stops the command: the run is worth more than its bookkeeping."""
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(dict(record, id=uuid.uuid4().hex), ensure_ascii=False) + "\n")
    except OSError as e:
        unwritten(path, e)


def unwritten(path, error):
    print("Record not written (%s): %s" % (os.path.basename(path), error), file=sys.stderr, flush=True)


def amend_status(run, **fields):
    """Fields of a record in .agentic-run/<ID>/status.json beside what `record` writes; `record` keeps them."""
    path = os.path.join(run, "status.json")
    status = dict(load_json(path) or {}, **fields)
    try:
        os.makedirs(run, exist_ok=True)
        write_status(run, status)
    except OSError as e:
        unwritten(path, e)


def write_status(run, status):
    """Replaces status.json of a run at once, so another run that reads it meanwhile reads the old or the new file whole."""
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=run, prefix=".status-", suffix=".json", delete=False) as f:
        json.dump(status, f, ensure_ascii=False, indent=1)
    os.replace(f.name, os.path.join(run, "status.json"))


def note_event(run, state, round_no, waiting_for):
    """One state change of a run: what it is in now and what it waits for (a session, a lock, the merge, a pipeline, the
    master, or none)."""
    append_record(os.path.join(run, "events.jsonl"),
                  {"time": stamp(), "state": state, "round": round_no, "waiting_for": waiting_for})


def sh(args, cwd=None, check=True):
    r = subprocess.run(args, cwd=cwd, text=True, capture_output=True)
    if check and r.returncode != 0:
        die("%s: %s" % (" ".join(args[:5]), (r.stderr or r.stdout).strip()[:300]))
    return r.stdout.strip()


def git(repo, *args, **kw):
    return sh(["git", "-C", repo] + list(args), **kw)


def load_json(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


DEFAULTS = os.path.join(HOME, ".claude", "agentic-run.defaults.json")
LOCAL = "agentic-run.local.json"


def local_path():
    return os.path.join(os.path.dirname(DEFAULTS), LOCAL)


def local_choices():
    """What the owner sets on this machine, in the file LOCAL beside the defaults file, which Git ignores: his own
    providers and models, the names he switched off (`off`) and the model per role by size or for `all` sizes (`use`,
    {scope: {role: [model, effort level]}}); {} without the file."""
    path = local_path()
    if not os.path.exists(path):
        return {}
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError) as e:
        die("Local file %s cannot be read: %s" % (path, e), 4)
    if not (isinstance(data, dict) and all(isinstance(data.get(key, {}), dict) for key in ("providers", "models"))
            and isinstance(data.get("off", []), list) and all(isinstance(name, str) for name in data.get("off", []))
            and isinstance(data.get("use", {}), dict) and all(
                scope in USE_SCOPES and isinstance(roles, dict) and all(
                    role in SESSION_ROLES.values() and isinstance(pick, list) and len(pick) == 2
                    and all(isinstance(x, str) for x in pick) for role, pick in roles.items())
                for scope, roles in data.get("use", {}).items())):
        die("Local file %s: 'providers' and 'models' must be JSON objects, 'off' a list of names and 'use' "
            "{\"all\" or a size: {role: [model, effort level]}}" % path, 4)
    return data


@contextlib.contextmanager
def local_held():
    """The local file to itself from the read to the write: a lock on a file beside it."""
    with open(local_path() + ".lock", "w", encoding="utf-8") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def write_local(data):
    """The local file written whole through a temporary file and a rename, so a reader sees the old or the new one."""
    write_session_result(local_path(), json.dumps(data, indent=2) + "\n")


def model_config(d):
    """The providers and models of the defaults `d` with those of the local file over them by name, its switches and its
    combination."""
    local = local_choices()
    config = {key: d[key] for key in ("models", "providers", "model_defaults") if key in d}
    for key in ("providers", "models"):
        if key in local:
            config[key] = dict(config.get(key, {}), **local[key])
    return dict(config, off=local.get("off", []), use=local.get("use", {}), proved=local.get("proved", {}))


def legacy_keys(data):
    """Legacy keys anywhere in a contract or defaults file, nested objects included: the German names from before the
    move to English. Taken as "not set", one would switch off a guard list, a check command or an owner ticket, or run a
    done ticket again, so each of them stops the script."""
    if isinstance(data, dict):
        return [k for k in data if k in LEGACY_CONTRACT] + [x for v in data.values() for x in legacy_keys(v)]
    return [x for v in data for x in legacy_keys(v)] if isinstance(data, list) else []


def session_minutes_valid(limits):
    """A finite number of minutes above 0 for each role and effort, and no other role or effort."""
    return isinstance(limits, dict) and set(limits) == set(SESSION_ROLES.values()) and all(
        isinstance(efforts, dict) and set(efforts) == set(EFFORTS) and all(
            type(minutes) in (int, float) and 0 < minutes < math.inf for minutes in efforts.values())
        for efforts in limits.values())


def load_contract(project):
    """Project contract, with the generic parts filled from ~/.claude/agentic-run.defaults.json.

    Defaults: tools (union), services (by name, project wins), main_branch and permissions (if missing),
    checklists: {"backend": {"plugins": [...], "skills": [...]}} applied to every repo of that
    checklist that does not set the key itself. A defaults file or a list that cannot be read stops the script: taken as
    empty it would switch the guard off. So does a key `allowed`: taken as "nothing allowed" it would hide that the owner
    expects an exception."""
    path = os.path.join(project, CONTRACT)
    c = load_json(path)
    if c is None:
        die("Contract file is missing or not JSON: %s (format: %s/agentic-ticket-format.md)" % (path, SKILL), 4)
    d = load_json(DEFAULTS)
    if not isinstance(d, dict):
        if os.path.exists(DEFAULTS):
            die("Defaults file is not a JSON object: %s" % DEFAULTS, 4)
        d = {}
    if not isinstance(c, dict):
        die("Contract file is not a JSON object: %s" % path, 4)
    for source, data in ((path, c), (DEFAULTS, d)):
        old = legacy_keys(data)
        if old:
            die("Legacy key '%s' in %s; %s" % (old[0], source, MIGRATE), 4)
        if "allowed" in data:
            die("Key 'allowed' in %s does not exist: the guard has no allow-list" % source, 4)
    for key in ("models", "providers", "model_defaults", "off", "use"):
        if key in c:
            die("Key '%s' in %s belongs to the global defaults only: %s" % (key, path, DEFAULTS), 4)
    c.update(model_config(d))
    for key in ("tickets", "decisions", "repos"):
        if key not in c:
            die("Contract file without field '%s'" % key, 4)
    c["tools"] = list(dict.fromkeys(d.get("tools", []) + c.get("tools", [])))
    services = {x.get("name"): x for x in d.get("services", [])}
    services.update({x.get("name"): x for x in c.get("services", [])})
    c["services"] = list(services.values())
    for key in ("main_branch", "permissions", "forbidden", "parallel", "lanes", "proof_setup", "resume", "resource_commands",
                "preflight", "budget_usd", "overrun_factor", "session_minutes"):
        if key not in c and key in d:
            c[key] = d[key]
    c.setdefault("parallel", {"software": "auto", "platform": 1, "gib_per_lane": 2, "max": 4})
    try:
        if not isinstance(c.get("forbidden", []), list):
            raise TypeError("not a list")
        for pattern in c.get("forbidden", []):
            re.compile(pattern)
    except (TypeError, re.error) as e:
        die("Contract key 'forbidden' must be a list of regular expressions (%s)" % e, 4)
    if "session_minutes" in c and not session_minutes_valid(c["session_minutes"]):
        die("Contract key 'session_minutes' must give a finite number of minutes above 0 for each role (%s) and effort (%s) "
            "and nothing else" % (
            ", ".join(SESSION_ROLES.values()), ", ".join(EFFORTS)), 4)
    if "merge_minutes" in c and (isinstance(c["merge_minutes"], bool) or not isinstance(c["merge_minutes"], (int, float))
                                 or c["merge_minutes"] < 0):
        die("Contract key 'merge_minutes' must be a number of minutes", 4)
    ref = c.get("forecast_reference")
    if ref is not None and not (isinstance(ref, dict) and type(ref.get("usd")) in (int, float) and filled_text(ref.get("source"))):
        die("Contract key 'forecast_reference' must be {\"usd\": <number>, \"source\": \"<what it measured>\"}", 4)
    for name, cfg in c["repos"].items():
        if cfg.get("merge", "request") != "request":
            die("Repo %s: 'merge' is \"request\" or absent (the local squash merge)" % name, 4)
        if "push_url" in cfg and (not isinstance(cfg["push_url"], str) or not cfg["push_url"].strip()
                                  or cfg["push_url"].startswith("-")):
            die("Repo %s: 'push_url' must be a URL or a path" % name, 4)
    for key, names in [("merge_order", c.get("merge_order", []))] + [
            ("repos.%s.promoted_by" % name, cfg.get("promoted_by", [])) for name, cfg in c["repos"].items()]:
        if not isinstance(names, list) or not all(isinstance(n, str) and n in c["repos"] for n in names):
            die("Contract key '%s' must be a list of repo names of the contract" % key, 4)
    for name, cfg in c["repos"].items():
        for other in [n for n in cfg.get("promoted_by", []) if not requests_merge(c["repos"][n])]:
            die("Repo %s is named in promoted_by of %s and does not carry \"merge\": \"request\": a promotion that follows "
                "a push of the master is held by no merge lock" % (other, name), 4)
    if c.setdefault("qa", "off") not in QA_MODES:
        die("Contract key 'qa' must be %s, not %s" % (" or ".join(json.dumps(m) for m in QA_MODES), json.dumps(c["qa"])), 4)
    c["lanes"] = dict(LANES, **c.get("lanes", {}))
    for name, cfg in c["repos"].items():
        if cfg.get("checklist") == "kern":
            die("Legacy checklist 'kern' for repo %s in %s; %s" % (name, path, MIGRATE), 4)
        for key, val in d.get("checklists", {}).get(cfg.get("checklist", "core"), {}).items():
            cfg.setdefault(key, val)
    return c


def as_list(value):
    return [x.strip() for x in value.strip("[]").split(",") if x.strip()]


QUOTED = re.compile(r'"([^"]*)"|\'([^\']*)\'')


def header_value(text):
    """A header value as written, or the inside of one pair of quotes around it: `title: "Fix: x"` reads `Fix: x`."""
    m = QUOTED.fullmatch(text.strip())
    return next(g for g in m.groups() if g is not None) if m else text.strip()


def parse_ticket(path):
    with open(path, encoding="utf-8") as f:
        m = re.match(r"---\n(.*?)\n---\n", f.read(), re.S)
    if not m:
        return None
    t = {}
    for line in m.group(1).splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            t[k.strip()] = header_value(v)
    if "id" not in t:
        return None
    t["deps"] = as_list(t.get("deps", ""))
    t["other_repos"] = as_list(t.get("other_repos", ""))
    t["path"] = path
    return t


def parsed_tickets(project, c):
    """Every ticket file under the ticket folder, done ones included, in path order; a file with no ticket header is left out."""
    paths = sorted(glob.glob(os.path.join(project, c["tickets"], "**", "*.md"), recursive=True))
    return [t for t in map(parse_ticket, paths) if t]


def load_tickets(project, c):
    found = {}
    for t in parsed_tickets(project, c):
        old = [k for k in LEGACY_HEADER if k in t]
        if old:
            die("Ticket %s has the legacy header key '%s' (%s); %s" % (t["id"], old[0], t["path"], MIGRATE), 4)
        found[t["id"]] = t
    if not found:
        die("No tickets with a header under %s" % c["tickets"], 4)
    unknown = sorted({d for t in found.values() for d in t["deps"] if d not in found})
    if unknown:
        die("Dependency on unknown tickets: " + ", ".join(unknown), 4)
    return found


def is_fix(t):
    return t.get("title", "").startswith("Fix:")


NOT_ON_A_BRANCH = re.compile(r"(`main`|\bmain\b) pipeline|pipeline (of|on) (`main`|main\b)", re.I)


def acceptance_items(t):
    """The criteria of a ticket: the list items right under **Acceptance:**. A paragraph after the list is none."""
    with open(t["path"], encoding="utf-8") as f:
        text = f.read()
    crit, inside = [], False
    for line in text.split("\n"):
        if line.startswith("**Acceptance:**"):
            inside = True
        elif inside and line.startswith("- "):
            crit.append(line[2:].strip())
        elif inside and not line.startswith("  "):
            break
    return crit


def created_after(text, date):
    """True when the first line under `## Changes` of a ticket (the one that says it was created) starts with a date after
    `date`. A ticket without such a line is older than the field and not asked for it."""
    m = re.search(r"^## Changes\n\n- (\d{4}-\d\d-\d\d) ", text, re.M)
    return bool(m) and m.group(1) > date


def lint_ticket(t):
    """Problems that make a ticket unfit to start; empty list when it is fine. Owner tickets are not linted."""
    if t.get("mode") == "owner":
        return []
    with open(t["path"], encoding="utf-8") as f:
        text = f.read()
    problems, crit = [], acceptance_items(t)
    for key, allowed in (("importance", IMPORTANCE), ("effort", EFFORTS)):
        if key in t and t[key] not in allowed:
            problems.append("%s '%s' is not one of %s" % (key, t[key], ", ".join(allowed)))
    if not crit:
        problems.append("no acceptance criteria under **Acceptance:**")
    proof = t.get("proof", "").strip()
    for n, c in enumerate(crit, 1):
        mark = re.search(r"\[(check|proof)\]$", c)
        if mark and mark.group(1) == "proof" and not proof:
            problems.append("criterion %d: marked [proof] but the header names no proof" % n)
        hit = NOT_ON_A_BRANCH.search(c)
        if hit and not (mark and mark.group(1) == "proof"):
            problems.append("criterion %d: names '%s', which no ticket branch can show; mark it [proof] with a proof in "
                            "the header, or word it so that the check command proves it" % (n, hit.group(0)))
    if "pool_hours" in t and not NUMBER.fullmatch(t["pool_hours"]):
        problems.append("pool_hours '%s' is no number of hours" % t["pool_hours"])
    if "found" in t and t["found"] not in FOUNDS:
        problems.append("found '%s' is not one of %s" % (t["found"], ", ".join(FOUNDS)))
    if is_fix(t):
        if "found" not in t and created_after(text, FOUND_REQUIRED_AFTER):
            problems.append("fix ticket: the header field found is missing (one of %s)" % ", ".join(FOUNDS))
        why = re.search(r"^\*\*Why:\*\*(.*)$", text, re.M)
        if not t["deps"]:
            problems.append("fix ticket without deps on the original ticket")
        elif not (why and any(d in why.group(1) for d in t["deps"])):
            problems.append("fix ticket: the why does not name the original ticket (%s)" % ", ".join(t["deps"]))
        if t.get("effort") not in ("S", "M"):
            problems.append("fix ticket: effort is S or M")
    return problems


def dependency_loops(open_tickets):
    """One loop per start of a walk over the deps among open tickets, as the list of IDs from its first back to it."""
    loops, settled = [], set()

    def walk(tid, path):
        if tid in path:
            loops.append(path[path.index(tid):] + [tid])
        elif tid in open_tickets and tid not in settled:
            for dep in open_tickets[tid]["deps"]:
                walk(dep, path + [tid])
            settled.add(tid)

    for tid in sorted(open_tickets):
        walk(tid, [])
    return loops


def lint_set(project, c, ts, state):
    """Problems that lie between tickets, as lines: a loop of deps among open tickets, an auto ticket of two lanes, one ID in
    two files (done ones included)."""
    open_tickets = {i: t for i, t in ts.items() if status_of(state, i) != DONE}
    lines = ["dependency loop " + " -> ".join(loop) for loop in dependency_loops(open_tickets)]
    for tid, t in sorted(open_tickets.items()):
        lanes = {repo_lane(c["repos"].get(name, {}), c) for name in [t.get("repo")] + t["other_repos"]}
        if t.get("mode") != "owner" and len(lanes) > 1:
            lines.append("%s mixes the lanes %s: platform and software are separate, one ticket each" % (tid, ", ".join(sorted(lanes))))
    paths = {}
    for t in parsed_tickets(project, c):
        paths.setdefault(t["id"], []).append(t["path"])
    lines += ["%s is the ID of two files: %s" % (tid, ", ".join(files)) for tid, files in sorted(paths.items()) if len(files) > 1]
    return lines


def cmd_lint(a):
    """Lint one ticket, or every ticket that is not done. Exit 3 when a ticket has problems."""
    project = os.path.abspath(a.project)
    c = load_contract(project)
    ts, state = load_tickets(project, c), read_state(project, c)
    if a.ticket and a.ticket not in ts:
        die("Ticket %s not found" % a.ticket, 4)
    bad = 0
    for tid in [a.ticket] if a.ticket else [i for i in ts if status_of(state, i) != DONE]:
        for problem in lint_ticket(ts[tid]):
            bad += 1
            print("%-8s %s" % (tid, problem))
    for line in [] if a.ticket else lint_set(project, c, ts, state):
        bad += 1
        print(line)
    print("Lint: %d problem(s)" % bad)
    sys.exit(3 if bad else 0)


RESULT_LINE = re.compile(r"^- (\d{4}-\d\d-\d\d) · (\S+) · (\S+) · (\S+) round\(s\) · commits (.*)$")


def read_state(project, c):
    """Rows per ticket: done tickets from their Result section, running states from .agentic-run/<ID>/status.json. A status
    file without a status says nothing about the state."""
    rows = {}
    for tid, t in load_tickets(project, c).items():
        with open(t["path"], encoding="utf-8") as f:
            text = f.read()
        m = re.search(r"^## Result\n\n(- .*)$", text, re.M)
        m = m and RESULT_LINE.match(m.group(1))
        if m and m.group(2) in LEGACY_STATUS:
            die("Legacy status '%s' in the Result line of %s; %s" % (m.group(2), t["path"], MIGRATE), 4)
        if m:
            commits = " ".join(re.findall(r"`([^`]+)`", m.group(5))) or "–"
            rows[tid] = [tid, m.group(2), m.group(1), m.group(3), m.group(4), commits, "–"]
        st_path = os.path.join(project, ".agentic-run", tid, "status.json")
        st = load_json(st_path)
        if st and st.get("status") in LEGACY_STATUS:
            die("Legacy status '%s' in %s; %s" % (st["status"], st_path, MIGRATE), 4)
        if st and st.get("status") not in (None, DONE):
            rows[tid] = [tid, st["status"], st.get("date", "–"), st.get("model", "–"), str(st.get("rounds", "–")),
                         st.get("commit", "–"), st.get("note", "–")]
    return rows


def book_files(project, c):
    return [f for f in (c.get("decisions"),) if f and os.path.isfile(os.path.join(project, f))]


class Lock:
    """A file lock under .agentic-run/locks/. Held by the process until released or until it exits."""

    def __init__(self, project, name):
        d = os.path.join(project, ".agentic-run", "locks")
        os.makedirs(d, exist_ok=True)
        self.path, self.name, self.fh = os.path.join(d, name + ".lock"), name, None

    def acquire(self, blocking=False, owner=""):
        self.fh = open(self.path, "a+")
        try:
            fcntl.flock(self.fh, fcntl.LOCK_EX | (0 if blocking else fcntl.LOCK_NB))
        except OSError:
            self.fh.close()
            self.fh = None
            return False
        self.fh.seek(0)
        self.fh.truncate()
        self.fh.write("%s %d %s\n" % (owner, os.getpid(), datetime.datetime.now().isoformat(timespec="seconds")))
        self.fh.flush()
        return True

    def release(self):
        if self.fh:
            self.fh.seek(0)
            self.fh.truncate()
            fcntl.flock(self.fh, fcntl.LOCK_UN)
            self.fh.close()
            self.fh = None

    def holder(self):
        """Owner written into the lock file if someone holds it, else None."""
        if not os.path.isfile(self.path):
            return None
        with open(self.path) as f:
            try:
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                f.seek(0)
                return (f.read().split() or ["?"])[0]
            fcntl.flock(f, fcntl.LOCK_UN)
        return None


def refuse(refusals):
    """Exit 4 on the first of the refusals, each (message, cause, named); nothing when there is none."""
    for message, cause, named in refusals:
        die(message, 4, cause, named)


def forbidden_refusals(c, *commands):
    """Commands the script runs itself come from files a session could have edited (proofs.md, ticket header,
    contract): none of them may match the `forbidden` list."""
    for cmd in filter(None, commands):
        hit = blocked(cmd, c.get("forbidden", []))
        if hit:
            yield ("The script does not run '%s': it matches the forbidden pattern %s" % (" ".join(cmd.split())[:120], hit),
                   "forbidden-command", [])


def refuse_forbidden(c, *commands):
    refuse(forbidden_refusals(c, *commands))


def resource_command(c, name, which):
    return ((c.get("resource_commands") or {}).get(name) or {}).get(which)


def resource_up(project, c, name):
    """Run the start command of a resource (e.g. k3d) when a lock on it is taken; returns False on failure."""
    cmd = resource_command(c, name, "start")
    if not cmd:
        return True
    log = os.path.join(project, ".agentic-run", "resource-%s.log" % name)
    os.makedirs(os.path.dirname(log), exist_ok=True)
    with open(log, "w", encoding="utf-8") as f:
        f.write("$ %s\n" % cmd)
        f.flush()
        ok = subprocess.run(cmd, shell=True, cwd=project, stdout=f, stderr=subprocess.STDOUT).returncode == 0
    if not ok:
        print("Start of %s failed, log: %s" % (name, os.path.relpath(log, project)), file=sys.stderr, flush=True)
    return ok


def cmd_down(a):
    """Stop every resource of the contract. Runs do not stop them any more, so that they stay up between runs."""
    project = os.path.abspath(a.project)
    c = load_contract(project)
    failed, names = [], sorted(c.get("resource_commands") or {})
    refuse_forbidden(c, *[resource_command(c, name, "stop") for name in names])
    for name in names:
        cmds = {"stop": resource_command(c, name, "stop")}
        if not cmds["stop"]:
            continue
        lock = Lock(project, name)
        if not lock.acquire(owner="down"):
            die("%s is locked by %s; nothing more stopped" % (name, lock.holder()), 4)
        try:
            ok = subprocess.run(cmds["stop"], shell=True, cwd=project).returncode == 0
        finally:
            lock.release()
        drop_setup_stamp(project)
        print("%-8s %s  %s" % ("DOWN" if ok else "FAILED", name, cmds["stop"]), flush=True)
        failed += [] if ok else [name]
    sys.exit(1 if failed else 0)


def ticket_branch(tid):
    """The branch of a ticket in every repo it changes. agentic-push-ticket.py pushes exactly this branch."""
    return "ticket/" + tid


def repo_lane(cfg, c):
    return c["lanes"].get(cfg.get("checklist", "core"), "software")


def lane_of(t, c):
    return repo_lane(c["repos"].get(t.get("repo"), {}), c)


def needs_cluster(t, c):
    return c["repos"].get(t.get("repo"), {}).get("cluster", True)


def repo_names(t):
    return [n for n in [t.get("repo")] + t["other_repos"] if n]


def lock_names(t, c):
    """Locks a run holds: one per repo of the ticket, the lane's resources, plus any named in the header."""
    names = ["repo-" + n for n in repo_names(t)]
    names += LANE_RESOURCES.get(lane_of(t, c), []) if needs_cluster(t, c) else []
    names += as_list(t.get("resources", ""))
    return list(dict.fromkeys(names))


def slot_names(c, name):
    """Lock names behind one name: a repo has as many as the contract allows runs in it at once (parallel.per_repo)."""
    if not name.startswith("repo-"):
        return [name]
    return [name] + ["%s.%d" % (name, i) for i in range(2, int(c.get("parallel", {}).get("per_repo", 1)) + 1)]


def one_run_per_repo(c):
    return int(c.get("parallel", {}).get("per_repo", 1)) == 1


def holders(project, c, name):
    return [Lock(project, n).holder() for n in slot_names(c, name)]


def running_runs(project, c):
    """Tickets whose status.json says in-progress and whose repo lock is held by them."""
    out = {}
    for t in load_tickets(project, c).values():
        st = load_json(os.path.join(project, ".agentic-run", t["id"], "status.json")) or {}
        if st.get("status") == "in-progress" and t["id"] in holders(project, c, "repo-" + str(t.get("repo"))):
            out[t["id"]] = lane_of(t, c) if needs_cluster(t, c) else lane_of(t, c) + ", no cluster"
    return out


def capacity(project, c):
    """Free slots per lane: configured maximum, reduced by running runs and by Docker memory headroom."""
    par, running = c["parallel"], running_runs(project, c)
    busy = {lane: list(running.values()).count(lane) for lane in ("software", "platform")}
    r = subprocess.run(["docker", "info", "--format", "{{json .}}"], capture_output=True, text=True)
    total = (json.loads(r.stdout).get("MemTotal", 0) if r.returncode == 0 and r.stdout.strip() else 0) / 2 ** 30
    used = 0.0
    r = subprocess.run(["docker", "stats", "--no-stream", "--format", "{{.MemUsage}}"], capture_output=True, text=True)
    for line in r.stdout.splitlines() if r.returncode == 0 else []:
        m = re.match(r"([\d.]+)\s*([KMG]i?B)", line.strip())
        if m:
            used += float(m.group(1)) * {"K": 2 ** -20, "M": 2 ** -10, "G": 1}[m.group(2)[0]]
    free_gib = max(total - used, 0.0)
    load = os.getloadavg()[0] if hasattr(os, "getloadavg") else 0.0
    cpus = os.cpu_count() or 1
    soft_max = par.get("software", "auto")
    if soft_max == "auto":
        soft_max = min(par.get("max", 4), int(free_gib // par.get("gib_per_lane", 2)) + busy["software"])
        if load > cpus * 1.5:
            soft_max = min(soft_max, busy["software"] + 1)
    return {"software": max(int(soft_max) - busy["software"], 0),
            "platform": max(int(par.get("platform", 1)) - busy["platform"], 0),
            "docker_gib_free": round(free_gib, 1), "docker_gib_total": round(total, 1),
            "load": round(load, 1), "cpus": cpus, "running": running}


NOTE_CHARS = 200
NOTE_KEPT = re.compile(r"https?://\S+|auto-merge of !\d+ (?:%s|may still merge, its cancel failed)" % "|".join(map(re.escape, (CANCELLED, TAKEN_BACK))))


def shorten_note(note):
    """The note of a status on one line, `|` as `/`. A note longer than NOTE_CHARS keeps every address and every line on
    auto-merge of a merge request whole and cuts the free text around them (GitLab's answer, a reason) to what is left of
    NOTE_CHARS, at least NOTE_CHARS // 5, each cut ending in `(cut)`: its length is bounded by the addresses, which are
    bounded by the repos of the ticket."""
    text = " ".join(note.replace("|", "/").split())
    if len(text) <= NOTE_CHARS:
        return text or "–"
    cuts, ends = [], 0
    for kept in NOTE_KEPT.finditer(text):
        cuts += [(text[ends:kept.start()], False), (kept.group(), True)]
        ends = kept.end()
    cuts.append((text[ends:], False))
    room = max(NOTE_CHARS - sum(len(t) for t, whole in cuts if whole), NOTE_CHARS // 5)
    parts = []
    for part, whole in cuts:
        if whole or not re.search(r"\w", part) or len(part) <= room:
            parts.append(part)
            room = max(room - (0 if whole else len(part)), 0)
        else:
            parts.append(part[:room].rstrip() + " (cut)" + (" " if part.endswith(" ") else ""))
            room = 0
    return " ".join("".join(parts).split())


def session_rows(run):
    """The sessions of every start of the ticket, as `sessions.jsonl` holds them: each once, without the pauses."""
    return [row for row in receipts(os.path.join(run, "sessions.jsonl")) or [] if "pause_minutes" not in row]


def counted_cost(old, rows):
    """(usd, counted_sessions) of status.json: the sessions no record has counted yet added to the cost it holds, those of
    a start that ended before its own record included. A status written before the count began has counted every
    session there is."""
    counted = old.get("counted_sessions", len(rows) if old else 0)
    return round((old.get("usd") or 0) + sum(row.get("usd") or 0 for row in rows[counted:]), 2), len(rows)


def record(project, c, tid, status, model=None, rounds=None, commit=None, note="", extra=(), minutes=None,
           unreported_cost=False):
    """Write the ticket's running state to .agentic-run/<ID>/status.json; commit the inbox and extra files on main.
    Model, rounds and commit not given keep what the status file holds. The bookkeeping is committed on the main branch
    only, by one writer at a time."""
    note = shorten_note(note)
    run = os.path.join(project, ".agentic-run", tid)
    os.makedirs(run, exist_ok=True)
    old = load_json(os.path.join(run, "status.json")) or {}
    rows = session_rows(run)
    usd, counted = counted_cost(old, rows)
    st = dict(old, status=status, date=datetime.date.today().isoformat(),
              model=old.get("model", "–") if model is None else model,
              rounds=old.get("rounds", "–") if rounds is None else str(rounds),
              commit=old.get("commit", "–") if commit is None else commit, note=note,
              runs=old.get("runs", 0) + (1 if minutes is not None else 0), usd=usd, counted_sessions=counted,
              minutes=int(old.get("minutes", 0) + (minutes or 0)), e2e=old.get("e2e", []))
    if unreported_cost or old.get("unreported_cost") or any(row.get("usd") is None for row in rows):
        st.update(unreported_cost=True, usd=st["usd"] or None)
    write_status(run, st)
    if os.path.isdir(os.path.join(project, ".git")) and \
            git(project, "rev-parse", "--abbrev-ref", "HEAD") == c.get("main_branch", "main"):
        files = book_files(project, c) + [f for f in extra if os.path.isfile(os.path.join(project, f))
                                          or git(project, "ls-files", "--", f, check=False)]
        if files:
            lock = Lock(project, "bookkeeping")
            lock.acquire(blocking=True, owner=tid)
            try:
                commit_files(project, c.get("main_branch", "main"), files, "agentic-run: %s %s" % (tid, status))
            finally:
                lock.release()


def commit_files(path, main, files, message):
    """Commits `files` of the checkout `path`, which stands on `main`, and stages them, as `git commit -- <files>` does:
    the commit made in a borrowed repo, the branch and the index entries moved through its view, so no hook, filter or
    signing program a setting of the repo names runs. Nothing when the files hold what HEAD holds, and nothing but an exit
    when a name stands for another path, as a file that became a folder does."""
    def step(repo, *args, env=None):
        failed, out = clean_git(repo, *args, env=env)
        if failed:
            die("Bookkeeping of %s not committed: %s" % (path, failed))
        return out

    head = git(path, "rev-parse", "HEAD")
    with borrowed(path) as clean:
        staged = {"GIT_INDEX_FILE": os.path.join(clean, "index")}
        step(clean, "read-tree", head, env=staged)
        step(clean, "--work-tree=" + path, "add", "--", *files, env=staged)
        tree = step(clean, "write-tree", env=staged)
        if tree == git(clean, "rev-parse", head + "^{tree}"):
            return
        changed = step(clean, "diff-tree", "-r", "--no-renames", "--name-only", "-z", head, tree).split("\0")
        others = set(filter(None, changed)) - {os.path.normpath(file) for file in files}
        if others:
            die("Bookkeeping of %s not committed: %s was not named" % (path, ", ".join(sorted(others))))
        sha = step(clean, "commit-tree", tree, "-p", head, "-m", message, env=identity(path))
        unadopted = adopt(clean, path, sha)
        if unadopted:
            die("Bookkeeping of %s not committed: %s" % (path, unadopted))
        at = view(clean, path)
        step(at, "update-ref", "refs/heads/" + main, sha, head)
        step(at, "--work-tree=" + path, "add", "--", *files, env={"GIT_INDEX_FILE": index_of(path)})


RESULT_HEAD = "## Result"


def cost_label(usd, unreported):
    if unreported:
        return "$%.2f recorded, some cost not reported" % usd if usd else "not reported"
    return "$%.2f" % (usd or 0)


def write_result(t, run, status, model, rounds, commits, note="", date=None):
    """Append or replace a compact Result section in the ticket file. Returns the ticket path relative to the project. An
    existing section keeps its criterion and note lines, which may have been edited by hand. `run` is
    <project>/.agentic-run/<ID>."""
    acc = load_json(os.path.join(run, "acceptance.json")) or {}
    st = load_json(os.path.join(run, "status.json")) or {}
    usd, unreported = st.get("usd"), st.get("unreported_cost")
    cost = " · %d min · %s" % (st["minutes"], cost_label(usd, unreported)) if usd or unreported else ""
    lines = [RESULT_HEAD, "", "- %s · %s · %s · %s round(s) · commits %s%s" % (
        date or datetime.date.today().isoformat(), status, model, rounds,
        " ".join("`%s`" % x for x in commits if x) or "–", cost)]
    for e in st.get("e2e", []):
        lines.append("- e2e proof `%s`: %s %s" % (e["proof"], e["result"], e["date"]))
    path = t["path"]
    with open(path, encoding="utf-8") as f:
        text = f.read()
    old = re.search(r"\n## Result\n(.*?)(?=\n---\n\*|\Z)", text, re.S)
    kept = [l for l in (old.group(1).split("\n") if old else [])
            if l.startswith(("- [", "- Note:", "- Open minor:", "- Decision:"))]
    if kept:
        lines += kept
    else:
        for i, k in enumerate(acc.get("criteria", []), 1):
            proof = " ".join(str(k.get("evidence", "")).split())[:120]
            lines.append("- [%s] %d — %s" % ("x" if k.get("passed") else " ", i, proof))
        for d in split_decisions(load_json(os.path.join(run, "result.json")) or {})[1]:
            lines.append("- Decision: " + d[:200])
        for f in (load_json(os.path.join(run, "review.json")) or {}).get("findings", []):
            lines.append("- Open %s: %s" % (f.get("severity", "minor"), " ".join(
                ("%s: %s" % (f.get("file", ""), f.get("problem", ""))).split())[:200]))
        if note:
            lines.append("- Note: " + " ".join(str(note).split())[:160])
    block = "\n".join(lines) + "\n"
    text = re.sub(r"\n## Result\n.*?(?=\n---\n\*|\Z)", "\n", text, count=1, flags=re.S).rstrip("\n") + "\n"
    m = re.search(r"\n---\n\*Part of .*\Z", text, re.S)
    text = (text[:m.start()] + "\n" + block + text[m.start():]) if m else (text + "\n" + block)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    return os.path.relpath(path, os.path.dirname(os.path.dirname(os.path.abspath(run))))


def close_run(project, c, t, run, status, model, rounds, commits, note, extra, minutes=None, unreported_cost=False):
    """The record of a run that ends: a done ticket gets its Result section, committed with `extra`."""
    if status == DONE:
        record(project, c, t["id"], status, model, rounds, " ".join(commits), note, minutes=minutes,
               unreported_cost=unreported_cost)
        write_result(t, run, status, model, rounds, commits, note)
        record(project, c, t["id"], status, model, rounds, " ".join(commits), note, extra=extra)
    else:
        record(project, c, t["id"], status, model, rounds, " ".join(commits), note, extra=extra, minutes=minutes,
               unreported_cost=unreported_cost)


def dirty(repo, project, c):
    """Uncommitted changes in a ticket repo, not counting the bookkeeping files of the project: read through a view of
    the repo, so no fsmonitor, filter or hook a setting of the repo names runs."""
    excluded = [":(exclude)" + f for f in book_files(project, c)] if repo == project else []
    with borrowed(repo) as clean:
        at, env = at_checkout(clean, repo)
        failed, changes = clean_git(at, "--work-tree=" + os.path.abspath(repo), "--no-optional-locks", "status",
                                    "--porcelain", "--", ".", *excluded, env=env)
    if failed:
        die("Status of %s unread: %s" % (repo, failed))
    return changes


def status_of(state, tid):
    return state[tid][1] if tid in state else "open"


PIPELINE_RED = "pipeline red: "


def red_at_gate(state, tid):
    """True for a ticket that was merged and then failed at its pipeline gate, which `gate` marks by the start of its note."""
    return status_of(state, tid) == "failed" and state[tid][6].startswith(PIPELINE_RED)


def open_deps(state, t):
    """The deps that keep a ticket from starting: every one that is not done. A fix ticket also starts on a dep that was
    merged and then failed at its pipeline gate."""
    return [d for d in t["deps"] if status_of(state, d) != DONE and not (is_fix(t) and red_at_gate(state, d))]


BRIEF_LABEL = re.compile(r"(?:^|[.;,][ \t]+)(Model{1,2}|Worker|Acceptance|Review):[ \t]*", re.M | re.I)
MODEL_EFFORTS = ("minimal", "low", "medium", "high", "xhigh", "max", "ultra")
CLAUDE_EFFORTS = ("low", "medium", "high", "xhigh", "max")
CLAUDE_EFFORT_REFUSAL = "Claude Code takes no effort level '%s'; it takes " + ", ".join(CLAUDE_EFFORTS)
PI_EFFORT_REFUSAL = "Pi takes no effort level '%s'; it takes " + ", ".join(pi_harness.EFFORTS)
AGY_EFFORT_REFUSAL = "agy takes no effort level '%s'; it takes " + ", ".join(agy_harness.EFFORTS)
HARNESS_EFFORTS = {"pi": (pi_harness.EFFORTS, PI_EFFORT_REFUSAL), "agy": (agy_harness.EFFORTS, AGY_EFFORT_REFUSAL)}
REVIEW_ONLY = {"pi": "Pi runs only the review, not the %s (ADR-051)",
               "agy": "agy runs only the review, not the %s (ADR-055)"}
BRIEF_VALUE = re.compile(r"([a-z0-9]+(?:[.-][a-z0-9]+)*)\b[ \t]*(%s)?\b" % "|".join(MODEL_EFFORTS), re.I)


def efforts_of(c, model):
    """The effort levels the harness of the model takes, and the refusal of another one."""
    return HARNESS_EFFORTS.get(c.get("models", {}).get(model, {}).get("provider"), (CLAUDE_EFFORTS, CLAUDE_EFFORT_REFUSAL))


def brief_roles(project, tid):
    """Every role label of the brief, at a line start or after '. ', '; ' or ', ', with its value read, or None where it
    cannot be."""
    path = os.path.join(project, ".agentic-run", tid, "brief.md")
    if not os.path.isfile(path):
        return []
    with open(path, encoding="utf-8") as f:
        text = f.read()
    return [("worker" if m.group(1).lower().startswith("model") else m.group(1).lower(), BRIEF_VALUE.match(text, m.end()))
            for m in BRIEF_LABEL.finditer(text)]


def brief_choice(project, tid):
    """What the master chose in the brief, per role: {"worker": (model, effort level or ""), ...}.

    Lines 'Model: opus high' (or 'Worker:', the old 'Modell:' still counts), 'Acceptance: sonnet', 'Review: fable xhigh',
    one per line or in one line 'Model: opus. Acceptance: sonnet. Review: opus.'.
    The effort level is optional; a role the brief does not name follows the effort of the ticket."""
    out = {}
    for role, value in brief_roles(project, tid):
        if value:
            out.setdefault(role, (value.group(1).lower(), (value.group(2) or "").lower()))
    return out


def effort_of(t):
    return t.get("effort") if t.get("effort") in EFFORTS else "M"


def session_limits(c, t):
    """{role: minutes} a session of the ticket may run, as `session_minutes` gives them for its effort; {} without the key."""
    return {role: efforts[effort_of(t)] for role, efforts in c.get("session_minutes", {}).items()}


def session_choices(t, c, override=None, project=None):
    return tuple((model, level) for model, level, _ in role_choices(t, c, override, project))


def role_choices(t, c, override=None, project=None):
    """Per role (model, effort level, where it comes from): `--model` for the worker, then the brief, then the combination
    of `ar models use` for the size of the ticket and for all sizes, then the defaults."""
    effort = effort_of(t)
    own = brief_choice(project, t["id"]) if project else {}
    configured = c.get("model_defaults")
    if configured is not None:
        defaults = configured.get(effort) if isinstance(configured, dict) else None
        if not (isinstance(defaults, list) and len(defaults) == len(SESSION_ROLES)
                and all(isinstance(item, list) and len(item) == 2 and isinstance(item[0], str)
                        and SAFE_NAME.fullmatch(item[0]) and item[1] in CLAUDE_EFFORTS for item in defaults)):
            die("Specify a model and reasoning effort for every role in model_defaults.%s in %s; the efforts are those "
                "Claude Code takes: %s" % (effort, DEFAULTS, ", ".join(CLAUDE_EFFORTS)), 4, "model-not-listed")
    else:
        defaults = [(model, "") for model in MODELS_PER_ROLE[effort]]
    out = []
    use = c.get("use", {})
    for role, default in zip(SESSION_ROLES.values(), defaults):
        picks = [(override, "", "--model")] if override and role == "worker" else []
        picks += [own[role] + ("the brief",)] if role in own else []
        picks += [tuple(use[scope][role]) + ("the combination for %s (ar models use%s %s=<model>, or --reset)" % (
            "all sizes" if scope == "all" else "size " + scope, "" if scope == "all" else " --size " + scope, role),)
                  for scope in (effort, "all") if role in use.get(scope, {})]
        model, level, source = (picks + [tuple(default) + ("the defaults (ar models use %s=<model>)" % role,)])[0]
        out.append((model, level or default[1], source))
    return tuple(out)


def session_provider(c, role, model):
    if "models" not in c and not os.path.exists(DEFAULTS):
        return "claude", "claude"
    refuse_unlisted(c, ((role, model),))
    name = c["models"][model]["provider"]
    configured = c["providers"][name]["cli"]
    return name, os.path.abspath(shutil.which(configured) or configured)


def unlisted_refusals(c, roles):
    """Every model of a run, given with its role as (role, model), is listed under 'models' of the global defaults, its
    provider under 'providers' with an installed CLI, and the script launches sessions of that provider for that role.
    Without a defaults file nothing is configured and every model passes. At most one refusal per model, the first it
    meets."""
    if "models" not in c:
        if os.path.exists(DEFAULTS):
            yield "No 'models' list in %s: name every model the workflow may use" % DEFAULTS, "", []
        return
    for role, model in roles:
        problem = model_problem(c, role, model)
        if problem:
            yield problem[0], problem[1], [model]


def role_problem(c, role, model):
    """(message, cause) when the model is not listed, is switched off or cannot play the role, whatever this machine has;
    None otherwise."""
    entry = c["models"].get(model)
    if not entry:
        return "Model '%s' is not listed under 'models' in %s or %s (ar models)" % (model, DEFAULTS, LOCAL), "model-not-listed"
    name = entry.get("provider")
    if name not in c.get("providers", {}):
        return "Model '%s': provider '%s' is not listed under 'providers' in %s" % (model, name, DEFAULTS), "model-not-listed"
    switched = next((n for n in (name, model) if n in c.get("off", [])), None)
    if switched:
        return "Model '%s' is off%s: ar models on %s" % (
            model, " with its provider %s" % name if switched == name else "", switched), "model-off"
    if role not in playable_roles(c, model):
        return "Model '%s': %s" % (model, REVIEW_ONLY[name] % role if name in REVIEW_ONLY else
                                   "a QA session is not routed to a provider with an address"), "model-not-listed"
    return None


def playable_roles(c, model):
    name = c["models"][model]["provider"]
    if name in REVIEW_ONLY:
        return ("review",)
    return ROLES[:3] if "address" in c["providers"][name] else ROLES


def model_problem(c, role, model):
    """(message, cause) of the first thing that keeps the script from a session on the model, None when nothing does."""
    problem = role_problem(c, role, model)
    if problem:
        return problem
    entry = c["models"][model]
    name = entry["provider"]
    provider = c["providers"][name]
    cli = provider.get("cli", "")
    if not isinstance(cli, str) or not shutil.which(cli):
        return "Model '%s': the CLI '%s' of provider '%s' is not installed" % (model, cli, name), "model-not-listed"
    if name in ("pi", "agy"):
        problem = pi_harness.problem() if name == "pi" else agy_problem(c, cli)
        return ("Model '%s': %s" % (model, problem), "harness-not-ready") if problem else None
    if "address" in provider:
        return routed_problem(c, model, name, provider, entry)
    if name != "claude":
        return "Model '%s': the script has no session launch for provider '%s'" % (model, name), "model-not-listed"
    return None


def agy_problem(c, cli):
    """Why agy starts no session here: '' when the installed binary is the one `ar models prove agy` proved."""
    return agy_harness.problem(os.path.abspath(shutil.which(cli)), c.get("proved", {}).get("agy"))


def routed_problem(c, model, name, provider, entry):
    """(message, cause) of the first thing that keeps a session on a provider with an address from starting, None when
    nothing does. The key is read and dropped, so a missing one stops the run before any session."""
    price = entry.get("usd_per_million_tokens")
    address = urllib.parse.urlparse(str(provider["address"]))
    if CLAUDE_NAMES.match(model):
        return ("Model '%s' of provider '%s' would be mapped in silence: a name that begins with claude or is an alias of "
                "Claude Code is refused (ADR-054)" % (model, name), "model-not-listed")
    if not (isinstance(price, dict) and set(price) == set(PRICED_TOKENS)
            and all(type(usd) in (int, float) and 0 <= usd < math.inf for usd in price.values())):
        return ("Model '%s' of the paid provider '%s' has no price: name 'usd_per_million_tokens' with %s"
                % (model, name, ", ".join(PRICED_TOKENS)), "model-not-listed")
    if not (address.scheme == "https" or address.scheme == "http" and address.hostname in LOOPBACK):
        return ("Provider '%s': the address %s has no TLS and is not this machine" % (name, provider["address"]),
                "model-not-listed")
    problem = key_problem(c["providers"], name)
    if problem:
        return "Provider '%s': %s; one provider, one key, never GITLAB_TOKEN" % (name, problem), "model-not-listed"
    if not read_token(provider["key"]):
        return ("Provider '%s': no key in the entry %s of the Keychain or the Secret Service; README, section 'Providers'"
                % (name, provider.get("key")), "harness-not-ready")
    return None


def routed_settings(c, model):
    """The settings that send a session to a provider with an address (ADR-054): the address, the model for every name
    Claude Code may ask beside it, so no helper model or subagent asks another one, and the command that reads the key
    from the secret store whenever Claude Code needs it. An Anthropic key, token, header or cloud switch in the owner's
    settings would go before it, so each is set empty. {} for every other provider."""
    name = c.get("models", {}).get(model, {}).get("provider")
    provider = c.get("providers", {}).get(name, {})
    if "address" not in provider:
        return {}
    return {"apiKeyHelper": shlex.join([sys.executable, KEY_READER, name]),
            "env": dict(dict.fromkeys(MODEL_VARIABLES, model), **dict.fromkeys(CLEARED_VARIABLES, ""),
                        ANTHROPIC_BASE_URL=provider["address"])}


def priced(price, model_usage):
    """The cost in USD of the tokens of every model a session named, at the price of its own model; None where it named
    none."""
    if not isinstance(model_usage, dict):
        return None
    return sum((use.get(field) or 0) * price[kind] for use in model_usage.values() if isinstance(use, dict)
               for kind, field in PRICED_TOKENS.items()) / 1e6


def refuse_unlisted(c, roles):
    """Exit 4 before any session on the first (role, model) of the run the script cannot start a session on."""
    refuse(unlisted_refusals(c, roles))


def over_budget(c, effort, usd):
    """True when the cost is more than overrun_factor times the budget of the effort; never without both."""
    budget, factor = c.get("budget_usd", {}).get(effort), c.get("overrun_factor")
    return budget is not None and factor is not None and usd > factor * budget


def importance_rank(t):
    """must before should before could; a ticket without the field counts as should, an unknown value comes last."""
    value = t.get("importance", "should")
    return IMPORTANCE.index(value) if value in IMPORTANCE else len(IMPORTANCE)


def sort_key(t):
    m = re.match(r"([A-Za-z]+)-(\d+)", t["id"])
    return (t.get("milestone", ""), m.group(1) if m else t["id"], int(m.group(2)) if m else 0)


def milestones(arg):
    """'M1' -> {M1}, 'M1,M3' -> {M1, M3}, 'M1-M4' -> {M1, M2, M3, M4}."""
    out = set()
    for part in arg.split(","):
        m = re.match(r"^([A-Za-z]*)(\d+)-\1(\d+)$", part.strip())
        if m:
            out |= {m.group(1) + str(n) for n in range(int(m.group(2)), int(m.group(3)) + 1)}
        elif part.strip():
            out.add(part.strip())
    return out


def scoped(project, c, milestone):
    """All tickets, their state and the tickets of the milestone(s) in start order."""
    ts = load_tickets(project, c)
    wanted = milestones(milestone) if milestone else None
    return ts, read_state(project, c), [t for t in sorted(ts.values(), key=sort_key) if not wanted or t.get("milestone") in wanted]


def startable(project, c, ts, state, scope, free):
    """Open tickets of the scope whose deps are done, and of those the auto ones as (ticket, lane, waiting note).
    With free, only the auto tickets that can start now."""
    ready = [t for t in scope if status_of(state, t["id"]) == "open" and not open_deps(state, t)]
    auto = sorted((t for t in ready if t.get("mode", "auto") == "auto"), key=importance_rank)
    cap = capacity(project, c) if free else None
    gated = {r: "%s %s" % (x["id"], HOLDS_REPOS[status_of(state, x["id"])]) for x in ts.values()
             if status_of(state, x["id"]) in HOLDS_REPOS for r in repo_names(x)}
    shown = []
    for t in auto:
        held = [n for n in lock_names(t, c) if all(holders(project, c, n))]
        at_gate = sorted({gated[r] for r in repo_names(t) if r in gated})
        lane = lane_of(t, c)
        note = ""
        if at_gate and one_run_per_repo(c):
            note = "waiting: " + ", ".join(at_gate)
        elif held:
            note = "waiting: %s locked" % ", ".join(held)
        elif cap and needs_cluster(t, c) and cap[lane] - sum(1 for x in shown if x[1] == lane and not x[2]) <= 0:
            note = "waiting: lane %s full" % lane
        if free and note:
            continue
        shown.append((t, lane, note))
    return ready, shown


def print_next(project, c, milestone=None, count=5, free=False):
    ts, state, scope = scoped(project, c, milestone)
    counts = {}
    for t in scope:
        s = status_of(state, t["id"])
        counts[s] = counts.get(s, 0) + 1
    print("State: " + ", ".join("%s=%d" % kv for kv in sorted(counts.items())))
    ready, shown = startable(project, c, ts, state, scope, free)
    for t, lane, note in shown[:count]:
        print("\t".join([t["id"], session_choices(t, c, project=project)[0][0], t.get("repo", "-"), t.get("effort", "-"),
                         lane, t.get("title", "")] + ([note] if note else [])))
    auto = [x[0] for x in shown]
    if len(auto) > count:
        print("... %d more can start" % (len(auto) - count))
    owner = [t["id"] for t in ready if t.get("mode", "auto") != "auto"]
    if owner:
        print("Owner's turn: " + ", ".join(owner))
    stuck = ["%s(%s)" % (t["id"], status_of(state, t["id"])) for t in scope
             if status_of(state, t["id"]) not in ("open", DONE)]
    if stuck:
        print("Stuck: " + ", ".join(stuck))


def cmd_next(a):
    project = os.path.abspath(a.project)
    if a.spec is not None:
        if len(a.spec) != 1 or not re.fullmatch(r"M[0-9]+[a-z]?", a.spec[0]):
            die("--spec requires one milestone such as M8", 4)
        name = a.spec[0].lower()
        path = f"docs/specs/{name}.md"
        lines = git(project, "--no-replace-objects", "cat-file", "blob", f"HEAD:{path}").splitlines()
        header = next((line for line in lines[1:] if line.strip()), "")
        standard = (r"> Status: \*\*released for implementation, frozen\*\* · [0-9]{4}-[0-9]{2}-[0-9]{2}"
                    rf" · results: \[spec-results\]\(\.\./spec-results/{name}\.md\)")
        if not lines or not lines[0].startswith("# ") or not re.fullmatch(standard, header):
            die(f"{path} at HEAD is a draft or lacks a valid release header", 4)
        a.milestone = a.spec[0]
    print_next(project, load_contract(project), a.milestone, a.count, a.free)


def standing_task(project):
    """The master's standing task from .agentic-run/master.json, or None when no task is set."""
    path = os.path.join(project, MASTER)
    if not os.path.exists(path):
        return None
    task = load_json(path)
    if not isinstance(task, dict) or not isinstance(task.get("session"), str) or not SESSION_ID.fullmatch(task["session"]):
        die("Standing task file is not a JSON object with a session id of letters, digits, _ and -: %s" % path, 4)
    return task


def watchdog(project, c, task):
    """'WAKE <session> <reason>' or 'IDLE <reason>'; the first cause that holds is the reason.

    The line is relayed into the master, so it holds only fixed words, integers, the validated session id and
    ticket IDs that match TICKET_ID; any other ticket is named '1 ticket'. A held lock under .agentic-run/locks
    is a live run or proof round; past that check an in-progress ticket has no run."""
    if not task:
        return "IDLE no standing task"
    run_dir = os.path.join(project, ".agentic-run")
    held = [Lock(project, os.path.basename(f)[:-len(".lock")]).holder()
            for f in sorted(glob.glob(os.path.join(run_dir, "locks", "*.lock")))]
    if any(held):
        return "IDLE run alive: " + next(h for h in held if h)
    files = [os.path.join(project, MASTER)] + glob.glob(os.path.join(run_dir, "*", "status.json")) \
        + glob.glob(os.path.join(run_dir, "*", "sessions.jsonl"))
    quiet = (time.time() - max(os.path.getmtime(f) for f in files)) / 60
    if quiet < QUIET_MINUTES:
        return "IDLE activity %d min ago" % quiet
    ts, state, scope = scoped(project, c, task.get("milestone"))
    wake = "WAKE %s %%s %%s" % task["session"]
    for t in scope:
        s, name = status_of(state, t["id"]), t["id"] if TICKET_ID.fullmatch(t["id"]) else "1 ticket"
        if s in ("failed", "blocked", "checked", WAITING_MERGE, WAITING):
            return wake % (name, s)
        if s == "in-progress":
            return wake % (name, "in-progress without a run")
        if s == "open" and t["id"] in state and state[t["id"]][6].startswith("Session aborted"):
            return wake % (name, "aborted")
    ready, shown = startable(project, c, ts, state, scope, free=True)
    if shown:
        return wake % (len(shown), "tickets free" if len(shown) > 1 else "ticket free")
    if ready or any(status_of(state, t["id"]) == "waiting-for-owner" for t in scope):
        return "IDLE only the owner's turn"
    return "IDLE nothing to do"


def cmd_watchdog(a):
    project = os.path.abspath(a.project)
    path = os.path.join(project, MASTER)
    if bool(a.session) != bool(a.task) or a.milestone and not a.session:
        die("--session and --task go together, --milestone only with them", 4)
    if a.off:
        if os.path.exists(path):
            os.remove(path)
        print("Standing task cleared")
    elif a.session:
        if not SESSION_ID.fullmatch(a.session):
            die("The session id is letters, digits, _ and -: %r" % a.session, 4)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"session": a.session, "task": " ".join(a.task.split()), "milestone": a.milestone,
                       "set": datetime.datetime.now().isoformat(timespec="seconds")}, f, ensure_ascii=False, indent=1)
        print("Standing task set for session " + a.session)
    else:
        task = standing_task(project)
        print(watchdog(project, load_contract(project), task))


NAME_ENDINGS = {"backend": ("-be", "-api"), "frontend": ("-fe", "-api"), "e2e": ("-at",)}
NO_ENDING_CHECKLISTS = ("core", "infra", "db", "manifests", "pipeline")


def name_row(name, checklist, cfg):
    """The row about the name of a repo as (status, hint), or None where its checklist asks for no ending and no
    exception is set. The status is True, False or "EXEMPT". A checklist that is neither listed with an ending nor
    known to ask for none is a row of its own that fails."""
    if checklist not in NAME_ENDINGS and checklist not in NO_ENDING_CHECKLISTS:
        return False, "unknown checklist " + str(checklist)
    endings = NAME_ENDINGS.get(checklist)
    reason = cfg.get("name_exception")
    if "name_exception" not in cfg:
        if endings is None:
            return None
        return (True, "") if name.endswith(endings) else (False, "expected ending " + " or ".join(endings))
    if endings is None or name.endswith(endings) or not filled_text(reason):
        return False, "stale or empty exception"
    return "EXEMPT", reason


GIT_MINIMUM = (2, 40)


def cmd_check(a):
    """Readiness of a project for the workflow. Starts services that are down when the contract says how."""
    project = os.path.abspath(a.project)
    c = load_contract(project)
    bad = []

    def row(ok, what, hint=""):
        print("%-9s %s%s" % (ok if isinstance(ok, str) else "OK" if ok else "MISSING", what, "  " + hint if hint else ""))
        if ok is False:
            bad.append(what)

    providers = c.get("providers") or {"claude": {"cli": "claude"}}
    installed = [name for name in sorted(providers) if shutil.which(providers[name].get("cli", ""))]
    row(bool(installed), "CLI of a provider", "installed: " + (", ".join(installed) or "none of " + ", ".join(sorted(providers))))
    git_version = subprocess.run(["git", "--version"], capture_output=True, text=True).stdout.strip()
    found = re.search(r"(\d+)\.(\d+)", git_version)
    new_enough = bool(found) and tuple(map(int, found.groups())) >= GIT_MINIMUM
    row(new_enough, "Git %d.%d or newer" % GIT_MINIMUM, "" if new_enough else git_version)
    for agent in AGENTS + (QA_AGENT,) * (c["qa"] == "batch"):
        row(os.path.isfile(os.path.join(HOME, ".claude", "agents", agent + ".md")), "Agent " + agent)
    row(len(load_tickets(project, c)) > 0, "Tickets readable")
    refuse_forbidden(c, *[d.get(k) for d in c.get("services", []) for k in ("check", "start")])
    main = c.get("main_branch", "main")
    for name, cfg in c["repos"].items():
        named = name_row(name, cfg.get("checklist", "core"), cfg)
        if named:
            row(named[0], "Name " + name, named[1])
        path = os.path.normpath(os.path.join(project, cfg.get("path", ".")))
        if not os.path.exists(os.path.join(path, ".git")):
            row(False, "Repo " + name, "no Git repo at " + path)
            continue
        branch = git(path, "rev-parse", "--abbrev-ref", "HEAD", check=False)
        clean = not dirty(path, project, c)
        row(branch == main and clean, "Repo " + name,
            "" if branch == main and clean else "Branch %s%s" % (branch, "" if clean else ", not clean"))
    for tool in c.get("tools", []):
        row(shutil.which(tool) is not None, "Tool " + tool)
    for d in c.get("services", []):
        def up():
            return subprocess.run(d["check"], shell=True, capture_output=True, cwd=project).returncode == 0
        if up():
            row(True, "Service " + d["name"])
        elif d.get("start"):
            subprocess.run(d["start"], shell=True, capture_output=True, cwd=project)
            deadline = time.time() + d.get("wait", 90)
            while not up() and time.time() < deadline:
                time.sleep(3)
            row("STARTED" if up() else False, "Service " + d["name"], "" if up() else "Start failed: " + d["start"])
        else:
            row(False, "Service " + d["name"], "Check failed: " + d["check"])
    print("Ready." if not bad else "Not ready: " + ", ".join(bad))
    cap = capacity(project, c)
    print("Free lanes: software=%d platform=%d (Docker %.1f GiB free, load %.1f)" % (
        cap["software"], cap["platform"], cap["docker_gib_free"], cap["load"]))
    print_next(project, c)
    sys.exit(0 if not bad else 4)


def checker_reads(project, c, t, worktrees):
    """What a checker in a container reads: the worktrees and the git folders they stand on, the ticket, the project rules and
    the checklists."""
    commons = [git(wt, "rev-parse", "--path-format=absolute", "--git-common-dir") for wt in worktrees]
    return list(dict.fromkeys(worktrees + commons + checker_files(project, c, t)))


def checker_files(project, c, t):
    """What every checker reads beside the worktrees: the ticket, the project rules and the checklists."""
    rules = [os.path.join(project, c["rules"])] if c.get("rules") else []
    return [t["path"]] + rules + [os.path.join(SKILL, "checklists")]


def ticket_repos(t, c, project):
    """The repos a ticket changes as (name, config, path); the main repo comes first."""
    out = []
    for name in [t.get("repo")] + t["other_repos"]:
        cfg = c["repos"].get(name)
        if cfg is None:
            die("Repo '%s' is not in the contract" % name, 4)
        out.append((name, cfg, os.path.normpath(os.path.join(project, cfg.get("path", ".")))))
    return out


def session_settings(cfgs, c):
    """Settings for worker and checker sessions: only the plugins and personal skills they need. A repo's plugins load even
    when the user keeps them off; of their skills only those under `plugin_skills` stay on."""
    user = load_json(os.path.join(HOME, ".claude", "settings.json")) or {}
    extra = {p for cfg in cfgs for p in cfg.get("plugins", [])}
    keep = {s for cfg in cfgs for s in cfg.get("skills", [])}
    plugins = {p: False for p, on in user.get("enabledPlugins", {}).items()
               if on and not p.startswith(PLUGINS_OF_EVERY_SESSION) and p not in extra}
    plugins.update({p: True for p in extra})
    skills_dir = os.path.join(HOME, ".claude", "skills")
    skills = {s: "off" for s in (os.listdir(skills_dir) if os.path.isdir(skills_dir) else [])
              if s not in keep and os.path.isdir(os.path.join(skills_dir, s))}
    wanted = {s for cfg in cfgs for s in cfg.get("plugin_skills", [])}
    for p in extra:
        name, _, market = p.partition("@")
        for d in glob.glob(os.path.join(HOME, ".claude", "plugins", "cache", market, name, "*", "skills", "*")):
            key = name + ":" + os.path.basename(d)
            if os.path.isdir(d) and key not in wanted:
                skills[key] = "off"
    hooks = {"PreToolUse": [{"matcher": "Bash", "hooks": [{"type": "command", "command": GUARD}]}]}
    return {"enabledPlugins": plugins, "skillOverrides": skills, "hooks": hooks}


def add_lines(path, wanted):
    have = open(path, encoding="utf-8").read().splitlines() if os.path.isfile(path) else []
    missing = [w for w in wanted if w not in have]
    if missing:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "a", encoding="utf-8") as f:
            f.write("\n".join(missing) + "\n")


def filled_text(value):
    return isinstance(value, str) and bool(value.strip())


REVIEW_FIELDS = {"read": lambda v: isinstance(v, list) and bool(v) and all(map(filled_text, v)),
                 "assumption": filled_text,
                 "unproven": lambda v: isinstance(v, list)}


def verdict_lists(rev, acc, wanted):
    """Findings and criteria of the two verdicts, and what is invalid about them. A verdict whose list is missing
    or malformed (say, written with the old German keys), a review without the fields that earn a clean verdict and
    an acceptance with another number of criteria than the `wanted` list items of the ticket are never clean."""
    problems = []
    findings, crit = (rev or {}).get("findings"), (acc or {}).get("criteria")
    if rev and not (isinstance(findings, list) and all(isinstance(f, dict) and "severity" in f for f in findings)):
        problems.append("Review invalid: review.json needs a list 'findings' whose entries have 'severity'")
        findings = []
    lacking = [k for k, filled in REVIEW_FIELDS.items() if rev and not filled(rev.get(k))]
    if lacking:
        problems.append("Review invalid: review.json lacks " + ", ".join(lacking))
    if acc and not (isinstance(crit, list) and all(isinstance(k, dict) for k in crit)):
        problems.append("Acceptance invalid: acceptance.json needs a list 'criteria'")
        crit = []
    elif acc and len(crit) != wanted:
        problems.append("Acceptance invalid: %d criteria for the %d list item(s) under **Acceptance:** of the ticket"
                        % (len(crit), wanted))
    return problems, findings or [], crit or []


QA_ENVS = ("stack", "test", "prod")
QA_RESULTS = ("pass", "fail", "skipped")
QA_CLASSES = ("journey", "truth", "state", "timing", "a11y", "usability", "contract", "data")
QA_SEVERITIES = ("blocker", "major", "minor", "owner")
QA_BECOMES = ("test", "ticket", "owner", "record")
QA_MAX_FINDINGS = 10
QA_FIELDS = ("sha", "env", "base_url", "stories", "findings", "budget", "unproven")
QA_FINDING_FIELDS = ("id", "severity", "class", "story", "steps", "expected", "actual", "oracle", "evidence", "reproduced",
                     "fingerprint", "duplicate_of", "becomes")
QA_LINE_LIMIT = 500
QA_FINGERPRINT = re.compile(r"(?!.*(?:://|(?i:www\.)))[\w./:#-]{1,60}(?:\|[\w./:#-]{1,60}){3}", re.ASCII)
QA_DUPLICATE = re.compile(r"[\w+][\w.+-]*/[\w+][\w.-]*", re.ASCII)
QA_FINDING_ID = re.compile(r"F-[0-9]{1,4}")
QA_STORY = re.compile(r"[A-Z]+-[0-9]+")
QA_FINDING_LINES = ("expected", "actual", "oracle")
QA_UNKNOWN_COST = "unknown"
QA_TASK_PARTS = ("stories", "expected", "targets", "budget", "folder")
QA_TASK_HEADINGS = {"stories": "Stories", "expected": "Expected behaviour", "targets": "Approved targets", "budget": "Budget",
                    "folder": "Folder"}
QA_PATH = re.compile(r"[\w.:+/-]{1,200}", re.ASCII)


def qa_count(value):
    return type(value) is int and value >= 0


def qa_number(value):
    return type(value) in (int, float) and math.isfinite(value) and value >= 0


def qa_path_problems(where, value):
    """A path of the run folder as the agent names it: relative, no `.` or `..` or empty part, plain characters."""
    ok = isinstance(value, str) and QA_PATH.fullmatch(value) and not any(part in ("", ".", "..") for part in value.split("/"))
    return [] if ok else [where + " must be a relative path inside the run folder"]


def qa_evidence_problems(where, value):
    if not (isinstance(value, list) and value):
        return [where + " must be a list with at least one entry"]
    return [p for n, path in enumerate(value) for p in qa_path_problems("%s[%d]" % (where, n), path)]


def qa_line_problems(where, value):
    """One line of plain text: no control character (a newline, an escape, a bidirectional mark), no line separator, at most
    QA_LINE_LIMIT characters. What reaches the owner inbox, the terminal or a draft is such a line, so that it can neither open a
    heading nor move the cursor."""
    if not filled_text(value):
        return [where + " is empty"]
    if len(value) > QA_LINE_LIMIT or any(unicodedata.category(c)[0] == "C" or unicodedata.category(c) in ("Zl", "Zp") for c in value):
        return ["%s must be one line of at most %d characters without control characters" % (where, QA_LINE_LIMIT)]
    return []


def qa_lines_problems(where, value, least=1):
    if not (isinstance(value, list) and len(value) >= least):
        return [where + (" must be a list with at least one entry" if least else " must be a list")]
    return [p for n, line in enumerate(value) for p in qa_line_problems("%s[%d]" % (where, n), line)]


def qa_story_problems(where, value, scope):
    if not (isinstance(value, str) and QA_STORY.fullmatch(value)):
        return [where + " must be a story ID like S-01"]
    return [] if scope is None or value in scope else ["%s %r is not in the scope (%s)" % (where, value, ", ".join(scope))]


def qa_choice(where, value, allowed):
    return [] if value in allowed else ["%s is not one of %s" % (where, ", ".join(allowed))]


QA_BUDGET = {"actions": qa_count, "minutes": qa_number, "model": filled_text, "effort": filled_text,
             "usd": lambda v: qa_number(v) or v == QA_UNKNOWN_COST,
             "tokens": lambda v: v == QA_UNKNOWN_COST or isinstance(v, dict) and set(v) == set(TOKEN_KEYS) and all(map(qa_count, v.values()))}


def qa_budget_problems(budget):
    if not isinstance(budget, dict):
        return ["budget is not an object"]
    return ["budget.%s is missing or invalid" % key for key, valid in QA_BUDGET.items() if key not in budget or not valid(budget[key])]


def qa_finding_problems(n, f, scope):
    where = "findings[%d]" % n
    if not isinstance(f, dict):
        return [where + " is not an object"]
    problems = [where + ".%s is missing" % key for key in QA_FINDING_FIELDS if key not in f]
    if "id" in f and not (isinstance(f["id"], str) and QA_FINDING_ID.fullmatch(f["id"])):
        problems.append(where + ".id must be F- and a number of at most four digits")
    for key in QA_FINDING_LINES:
        if key in f:
            problems += qa_line_problems(where + "." + key, f[key])
    if "steps" in f:
        problems += qa_lines_problems(where + ".steps", f["steps"])
    if "evidence" in f:
        problems += qa_evidence_problems(where + ".evidence", f["evidence"])
    if "story" in f:
        problems += qa_story_problems(where + ".story", f["story"], scope)
    if "fingerprint" in f and not (isinstance(f["fingerprint"], str) and QA_FINGERPRINT.fullmatch(f["fingerprint"])):
        problems.append(where + ".fingerprint must be four parts class|page|role|element of letters, digits and _ . / : # -, each up to 60, and no address")
    if "duplicate_of" in f and f["duplicate_of"] is not None and not (
            isinstance(f["duplicate_of"], str) and QA_DUPLICATE.fullmatch(f["duplicate_of"])):
        problems.append(where + ".duplicate_of must be null or <run folder>/<finding id>")
    for key, allowed in (("severity", QA_SEVERITIES), ("class", QA_CLASSES), ("becomes", QA_BECOMES)):
        if key in f:
            problems += qa_choice(where + "." + key, f[key], allowed)
    if "reproduced" in f and not (type(f["reproduced"]) is int and f["reproduced"] in (1, 2)):
        problems.append(where + ".reproduced must be 1 or 2")
    elif f.get("reproduced") == 1 and f.get("becomes") in QA_BECOMES and f["becomes"] != "ticket":
        problems.append(where + ".becomes must be \"ticket\" when reproduced is 1: a finding seen once is a race")
    return problems


def qa_problems(verdict, scope=None):
    """What is wrong with a qa.json read as JSON: one line per fault, each naming its field and never quoting the text it
    refuses; [] for a valid verdict. The findings are at most QA_MAX_FINDINGS, ordered by severity, and each carries an oracle,
    its steps and two reproductions, or one reproduction and a ticket of its own; its story is one of the `scope` (a list of IDs)
    where that is given, its fingerprint four plain parts, every text one line, every evidence a relative path; it is also one of the stories the verdict
    lists, the ids of the findings are all different, and a story that passed has no blocker. The numbers are finite. The cost a provider did not report is the word
    "unknown", never a number."""
    if not isinstance(verdict, dict):
        return ["qa.json is not a JSON object"]
    problems = ["qa.json lacks " + key for key in QA_FIELDS if key not in verdict]
    if "env" in verdict:
        problems += qa_choice("env", verdict["env"], QA_ENVS)
    if "base_url" in verdict:
        problems += qa_line_problems("base_url", verdict["base_url"])
    if "sha" in verdict and not (isinstance(verdict["sha"], dict) and verdict["sha"] and all(map(filled_text, verdict["sha"].values()))):
        problems.append("sha must name the commit of at least one repo")
    if "unproven" in verdict:
        problems += qa_lines_problems("unproven", verdict["unproven"], least=0)
    if "budget" in verdict:
        problems += qa_budget_problems(verdict["budget"])
    stories = verdict.get("stories", [])
    if not isinstance(stories, list):
        problems.append("stories is not a list")
    for n, story in enumerate(stories if isinstance(stories, list) else []):
        problems += qa_story_problems("stories[%d].id" % n, story.get("id") if isinstance(story, dict) else None, scope)
        problems += qa_choice("stories[%d].result" % n, story.get("result") if isinstance(story, dict) else None, QA_RESULTS)
    if "stories" in verdict and isinstance(stories, list) and not stories:
        problems.append("stories must list at least one story")
    findings = verdict.get("findings", [])
    if not isinstance(findings, list):
        return problems + ["findings is not a list"]
    if len(findings) > QA_MAX_FINDINGS:
        problems.append("findings holds %d entries, at most %d" % (len(findings), QA_MAX_FINDINGS))
    result_of = {st["id"]: (n, st.get("result")) for n, st in enumerate(stories) if isinstance(st, dict) and isinstance(st.get("id"), str)} \
        if isinstance(stories, list) else {}
    first = {}
    for n, finding in enumerate(findings):
        found = qa_finding_problems(n, finding, scope)
        problems += found
        if not isinstance(finding, dict):
            continue
        if isinstance(finding.get("id"), str):
            if finding["id"] in first:
                problems.append("findings[%d].id repeats findings[%d].id" % (n, first[finding["id"]]))
            first.setdefault(finding["id"], n)
        story = finding.get("story")
        if not any(".story" in p for p in found) and isinstance(story, str) and result_of and len(result_of) == len(stories):
            if story not in result_of:
                problems.append("findings[%d].story %r is not among the stories of the verdict" % (n, story))
            elif finding.get("severity") == "blocker" and result_of[story][1] == "pass":
                problems.append("stories[%d] is pass, and findings[%d] is a blocker of %s" % (result_of[story][0], n, story))
    ranks = [QA_SEVERITIES.index(f["severity"]) for f in findings if isinstance(f, dict) and f.get("severity") in QA_SEVERITIES]
    if ranks != sorted(ranks):
        problems.append("findings are not ordered %s" % ", ".join(QA_SEVERITIES))
    return problems


def gate(repos, rev, acc, project, c, wanted):
    """Both verdicts must be clean and must belong to the trees that are checked out now. `rev` and `acc` are the
    verdicts as the runner read them once when the checker sessions ended; the gate opens no verdict file. `wanted`
    is the number of criteria of the ticket."""
    problems = []
    for name, _, path in repos:
        if dirty(path, project, c):
            problems.append("uncommitted changes in " + name)
        head = git(path, "rev-parse", "HEAD")
        with borrowed(path) as clean:
            for label, verdict in (("Review", rev), ("Acceptance", acc)):
                sha = (verdict or {}).get("sha")
                sha = sha.get(name) if isinstance(sha, dict) else sha if len(repos) == 1 else None
                if verdict and clean_git(clean, "diff", "--quiet", "--end-of-options", str(sha), head)[0]:
                    problems.append("%s does not apply to the current state of %s" % (label, name))
    more, findings, crit, failed = verdict_problems(rev, acc, wanted)
    return problems + more, findings, crit, failed


def verdict_problems(rev, acc, wanted):
    """What keeps the two verdicts from being clean, whatever tree they judged: a missing or invalid verdict, an open blocker
    or major, a criterion not passed. Returns the problems, findings, criteria and failed criteria."""
    problems = [label + " is missing" for label, verdict in (("Review", rev), ("Acceptance", acc)) if not verdict]
    invalid, findings, crit = verdict_lists(rev, acc, wanted)
    problems += invalid
    sev = [f.get("severity") for f in findings]
    if "blocker" in sev or "major" in sev:
        problems.append("Review open: %d blocker, %d major" % (sev.count("blocker"), sev.count("major")))
    failed = [k for k in crit if not k.get("passed")]
    if acc and (not crit or failed):
        problems.append("Acceptance: %d of %d not passed" % (len(failed), len(crit)))
    return problems, findings, crit, failed


def session_environment(environ):
    return {k: v for k, v in environ.items() if k in SESSION_ENV or k.startswith(SESSION_ENV_PREFIXES)}


def write_session_result(path, text):
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=os.path.dirname(path), delete=False) as f:
        temporary = f.name
        try:
            f.write(text)
            f.close()
            os.replace(temporary, path)
        finally:
            with contextlib.suppress(FileNotFoundError):
                os.remove(temporary)


NOT_REPORTED = "not reported"


def model_share(use):
    """What a model did in a session as the provider reported it: its cost, then its output tokens."""
    use = use if isinstance(use, dict) else {}
    return tuple(use[key] if isinstance(use.get(key), (int, float)) else 0 for key in ("costUSD", "outputTokens"))


def effective_model(sess, requested):
    """The model that did the most of a session by the provider's own report (`modelUsage`), or None where it reported none.
    A helper model Claude Code runs beside the main one does less. Where cost and output tokens set no model apart, the
    requested one among them is it."""
    usage = sess.get("modelUsage")
    if not isinstance(usage, dict) or not usage:
        return None
    most = max(model_share(use) for use in usage.values())
    leading = sorted(name for name, use in usage.items() if model_share(use) == most)
    return next((name for name in leading if requested and names_model(requested, name)), leading[0])


def names_model(requested, reported):
    """True when the model the provider reported is the one the brief names: the same ID, or an alias that stands in it as
    words between hyphens (`sonnet` names `claude-sonnet-5-5`, not `claude-opus-5-5`); a context size in brackets such as
    `[1m]` on either side names the same model."""
    requested, reported = (re.sub(r"\[[^\]]*\]$", "", name) for name in (requested, reported))
    return re.search(r"(?:^|-)%s(?:-|$)" % re.escape(requested), reported) is not None


def result_of(out):
    """The result object a session printed, None where it printed none. Of the events of `stream-json` it is the last result,
    with the models the provider named in its answers under `answered`."""
    try:
        return json.loads(out)
    except ValueError:
        events = [e for e in map(pi_harness.event, out.splitlines()) if isinstance(e, dict)]
    results = [e for e in events if e.get("type") == "result"]
    if not results:
        return None
    answered = {str(e["message"].get("model")) for e in events
                if e.get("type") == "assistant" and isinstance(e.get("message"), dict)}
    return dict(results[-1], answered=sorted(answered))


def committed_text(folder, sha, path, depth=5):
    """The text of the file at `path` in the commit, a link followed inside the commit; None where there is none."""
    entry = subprocess.run(["git", "-C", folder, "ls-tree", sha, "--", path], capture_output=True, text=True,
                           timeout=30).stdout.split()
    if len(entry) < 3 or depth == 0:
        return None
    text = subprocess.run(["git", "-C", folder, "cat-file", "blob", entry[2]], capture_output=True, text=True,
                          timeout=30).stdout
    if entry[0] != "120000":
        return text
    return committed_text(folder, sha, os.path.normpath(os.path.join(os.path.dirname(path), text.strip())), depth - 1)


def imported_rules(read, path, depth):
    """The rules file at `path` as `read` gives it, then each file a line that is only `@<path>` imports, to `depth`
    imports deep: [(path, text)]."""
    text = read(path)
    if text is None:
        return []
    return [(path, text)] + [found for imported in (IMPORT_LINE.findall(text) if depth else ())
                             for found in imported_rules(read, os.path.normpath(os.path.join(os.path.dirname(path), imported)),
                                                         depth - 1)]


def file_text(path):
    """The text of the file at `path`, a link followed; None where there is none."""
    try:
        with open(path, encoding="utf-8") as f:
            return f.read()
    except FileNotFoundError:
        return None


def project_rules(folders, main, user_rules):
    """The rules every session of a ticket gets, as the main branch of the project and of each repo holds them when the
    run starts: CLAUDE.md, AGENTS.md and .claude/CLAUDE.md at the root, a link followed inside the commit, each text once.
    A line that is only `@<path>` is replaced by that file of the same commit, once; its own imports are not followed. A
    CLAUDE.md in a subfolder is not read. A text the session loads already, the user's CLAUDE.md at `user_rules` with what
    it imports as Claude Code follows it, is left out."""
    loaded = {text for _, text in imported_rules(file_text, user_rules, USER_IMPORT_DEPTH)}
    texts = {}
    for folder in dict.fromkeys(folders):
        sha = main_commit(folder, main)
        for path in RULE_FILES if sha else ():
            for where, text in imported_rules(lambda found: committed_text(folder, sha, found), path, 1):
                if text not in loaded and text not in texts:
                    texts[text] = "%s, %s" % (os.path.basename(folder), where)
    return "\n\n".join("# Rules of %s, main branch\n\n%s" % (where, text) for text, where in texts.items())


def repo_servers(project, cfgs, folders, main):
    """The MCP servers of every repo of the ticket as its main branch holds them when the run starts, as (file, servers):
    the `.mcp.json` at its root and the file the contract names for it, read from the project's main branch."""
    sources = []
    for cfg, folder in zip(cfgs, folders):
        for where, path in ((folder, ".mcp.json"), (project, cfg.get("mcp"))):
            text = committed_text(where, main_commit(where, main) or "", path) if path else None
            if path and path != ".mcp.json" and text is None:
                die("The MCP file %s of the contract is not on the main branch %s" % (path, main), 4)
            found = result_of(text or "{}")
            sources.append((os.path.join(where, path or ""), found.get("mcpServers", {}) if isinstance(found, dict) else {}))
    return sources


def plugin_servers(plugins, project):
    """The MCP servers of the plugins a session's checklists enable, from the version Claude Code installed
    (plugins/installed_plugins.json): the entry of scope user, else the one of this project. Named as Claude Code names a
    plugin's server, ${CLAUDE_PLUGIN_ROOT} replaced by the plugin's folder. A plugin that is not installed brings none, as
    when Claude Code loads it."""
    record = os.path.join(HOME, ".claude", "plugins", "installed_plugins.json")
    data = load_json(record) if os.path.exists(record) else {}
    installed = data.get("plugins", {}) if isinstance(data, dict) else None
    servers = {}
    for plugin in sorted(plugins):
        entries = installed.get(plugin, []) if isinstance(installed, dict) else None
        if not isinstance(entries, list) or not all(
                isinstance(entry, dict) and isinstance(entry.get("installPath"), str) for entry in entries):
            die("%s cannot be read for %s: 'plugins' must map each plugin to a list of entries with an installPath"
                % (record, plugin), 4)
        chosen = [e for e in entries if e.get("scope") == "user"] + [e for e in entries if e.get("projectPath") == project]
        for entry in chosen[:1]:
            root = entry["installPath"]
            found = load_json(os.path.join(root, ".mcp.json")) or {}
            for name, server in found.get("mcpServers", found).items():
                servers["plugin_%s_%s" % (plugin.partition("@")[0], name)] = json.loads(
                    json.dumps(server).replace("${CLAUDE_PLUGIN_ROOT}", json.dumps(root)[1:-1]))
    return servers


def merged_servers(sources):
    """The MCP servers of the sources, (where, servers), by name; a name two sources define differently ends the start
    with both sources named, never what they hold."""
    servers, where = {}, {}
    for label, found in sources:
        for name, server in found.items():
            if name in servers and servers[name] != server:
                die("MCP server '%s' is defined differently by %s and %s" % (name, where[name], label), 4)
            servers[name] = server
            where.setdefault(name, label)
    return servers


def write_private(folder, name, text):
    """A file only the owner reads, in a folder only the owner opens."""
    path = os.path.join(folder, name)
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as f:
        f.write(text)
    return path


def main_commit(cwd, main):
    """The commit of the main branch itself, refs/heads/<main>, which no tag or other ref of the same name stands for."""
    found = subprocess.run(["git", "-C", cwd, "rev-parse", "--verify", "--quiet", "refs/heads/%s^{commit}" % main],
                           capture_output=True, text=True, timeout=30)
    return found.stdout.strip() if found.returncode == 0 else None


class Sessions:
    """Starts provider sessions for one ticket and keeps a log of what each one used. Each session runs in a process group of
    its own, which its time limit ends whole. Every session the script started and has not seen end is in `running`, which
    the end of the script ends, however it ends; every session without its line in `sessions.jsonl` is in `unrecorded`,
    which the end of the script records."""

    running = set()
    unrecorded = set()

    def __init__(self, cwd, project, run, cfgs, c, recheck=False, reads=(), limits=None):
        """Each session stands alone: nothing in its environment ties it to the calling session. `reads` are the paths a
        session in a container reads, `limits` the minutes a session of a role may run ({role: minutes})."""
        self.cwd, self.run, self.total, self.limited, self.recheck, self.reads = cwd, run, {}, None, recheck, reads
        self.limits = limits or {}
        self.project, self.c, self.cfg, self.cfgs = project, c, cfgs[0], cfgs
        self.env = session_environment(os.environ)
        main = c.get("main_branch", "main")
        folders = [os.path.normpath(os.path.join(project, cfg.get("path", "."))) for cfg in cfgs]
        self.rules = project_rules([project] + folders, main, os.path.join(
            self.env.get("CLAUDE_CONFIG_DIR") or os.path.join(HOME, ".claude"), "CLAUDE.md"))
        sources = repo_servers(project, cfgs, folders, main) + [(os.path.join(HOME, ".claude", "plugins", "installed_plugins.json"),
                                                                 plugin_servers({p for cfg in cfgs for p in cfg.get("plugins", [])}, project))]
        self.mcp = merged_servers(sources)
        config = os.path.join(self.env.get("CLAUDE_CONFIG_DIR") or HOME, ".claude.json")
        user = (load_json(config) or {}).get("mcpServers")
        merged_servers(sources + [(config, user if isinstance(user, dict) else {})])
        self.user_mcp = config if isinstance(user, dict) else None
        self.env["AGENTIC_RUN_FORBIDDEN"] = json.dumps(c.get("forbidden", []))
        self.env["AGENTIC_RUN_GITLAB_HOSTS"] = json.dumps(gitlab_hosts())
        self.env.update(AGENTIC_RUN_ID=os.path.basename(run), AGENTIC_RUN_PROJECT=project)

    def claude_command(self, cli, prompt, agent, model, extra, effort, private):
        """`private` is the session's own folder for the rules and the MCP servers, which can hold a token. The owner's
        user-scope servers go to the worker alone: a checker only judges (ADR-054)."""
        routed = routed_settings(self.c, model)
        cmd = [cli, "-p", prompt, "--agent", agent, "--model", model, "--permission-mode",
               self.c.get("permissions", "bypassPermissions"), "--output-format", "stream-json" if routed else "json",
               "--setting-sources", SETTING_SOURCES, "--strict-mcp-config",
               "--settings", json.dumps(dict(session_settings(self.cfgs, self.c), **routed))]
        if routed:
            cmd.append("--verbose")
        if self.rules:
            cmd += ["--append-system-prompt-file", write_private(private, "rules.md", self.rules)]
        given = ([write_private(private, "mcp.json", json.dumps({"mcpServers": self.mcp}))] if self.mcp else []) + (
            [self.user_mcp] if self.user_mcp and agent == AGENTS[0] else [])
        cmd += ["--mcp-config"] + given if given else []
        if self.cwd != self.project:
            cmd += ["--add-dir", self.project]
        cmd += list(extra)
        if effort:
            cmd += ["--effort", effort]
        return cmd

    def start(self, prompt, agent, model, extra=(), effort="", *, role, round_no):
        """Only the worker session carries the worker role; agentic-push-ticket.py refuses every other one. `role` and
        `round_no` name its line in `sessions.jsonl`."""
        provider, cli = session_provider(self.c, self.role_of(agent), model)
        start = {"pi": self.start_pi, "agy": self.start_agy}.get(provider, self.start_claude)
        proc = start(cli, prompt, agent, model, extra, effort)
        Sessions.running.add(proc)
        Sessions.unrecorded.add(proc)
        proc.tr_run, proc.tr_role, proc.tr_round = self.run, role, round_no
        proc.tr_start, proc.tr_model, proc.tr_effort = time.time(), model, effort or "default"
        proc.tr_limit = self.limits.get(self.role_of(agent))
        proc.tr_provider = provider
        return proc

    def role_of(self, agent):
        return SESSION_ROLES[agent]

    def start_claude(self, cli, prompt, agent, model, extra, effort):
        role = self.role_of(agent)
        cloudsdk = os.path.join(self.run, "cloudsdk-" + role)
        if os.path.exists(cloudsdk):
            shutil.rmtree(cloudsdk)
        os.makedirs(cloudsdk)
        env = dict(self.env, AGENTIC_RUN_ROLE="worker" if agent == AGENTS[0] else "checker", AGENTIC_RUN_SESSION=role,
                   CLOUDSDK_CONFIG=cloudsdk, ENABLE_CLAUDEAI_MCP_SERVERS="false")
        private, lock = session_folder.made(PRIVATE)
        try:
            proc = subprocess.Popen(self.claude_command(cli, prompt, agent, model, extra, effort, private), cwd=self.cwd,
                                    env=env, text=True, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                    stderr=subprocess.PIPE, start_new_session=True)
        except BaseException:
            session_folder.remove(private, lock)
            raise
        proc.tr_private = private, lock
        return proc

    def start_pi(self, cli, prompt, agent, model, extra, effort):
        """The role text is the body of the role file of `agents/` with the principles after it, as Claude Code has them."""
        role = self.role_of(agent)
        with open(GLOBAL_RULES, encoding="utf-8") as f:
            principles = f.read()
        name = "agentic-pi-%s-%s-%s" % (os.path.basename(self.run), role, hashlib.sha256(self.run.encode()).hexdigest()[:8])
        limit = self.limits.get(role)
        return pi_harness.Session(name, self.run, VERDICTS[1], self.reads,
                                  self.cwd, model, effort, agent_file(agent)[1].strip() + "\n\n" + principles, prompt,
                                  round(limit * 60) + pi_harness.DOCKER_SECONDS if limit else pi_harness.SECONDS)

    def start_agy(self, cli, prompt, agent, model, extra, effort):
        """Like Pi's, with the diff, the commits and the stat from the bases of the check written for it, as an agy
        review runs no command."""
        role = self.role_of(agent)
        with open(GLOBAL_RULES, encoding="utf-8") as f:
            principles = f.read()
        limit = self.limits.get(role)
        return agy_harness.Session(cli, self.run, VERDICTS[1], self.reads, model, effort,
                                   agent_file(agent)[1].strip() + "\n\n" + principles,
                                   prompt + "\n\n" + agy_harness.write_material(self.run, self.bases),
                                   round(limit * 60) if limit else agy_harness.SECONDS,
                                   dict(self.env, AGENTIC_RUN_ROLE="checker", AGENTIC_RUN_SESSION=role))

    @staticmethod
    def wait(procs):
        """Wait for sessions that run in parallel, each ended at its time limit; each one's end is stamped when it really
        ends."""
        def one(proc):
            if not getattr(proc, "tr_out", None):
                out, err, proc.tr_cut = run_until(proc, getattr(proc, "tr_limit", None))
                proc.tr_out = out, err
                Sessions.running.discard(proc)
            proc.tr_end = time.time()
            if getattr(proc, "tr_file", None):
                proc.tr_verdict = read_verdict(proc.tr_file)
        threads = [threading.Thread(target=one, args=(proc,)) for proc in procs]
        for th in threads:
            th.start()
        for th in threads:
            th.join()

    def pause(self, minutes):
        """The wait on a usage limit, as the line of the session that hit it."""
        role, round_no = self.limited
        append_record(os.path.join(self.run, "sessions.jsonl"),
                      {"role": role, "round": round_no, "start": stamp(), "pause_minutes": minutes})

    def finish(self, proc, role, round_no, more=None):
        """Log a session that ended. `more` adds fields to its line: the cause of a worker round, the findings of a review.
        A session cut at its time limit has no result, whatever it printed."""
        if not getattr(proc, "tr_out", None):
            self.wait([proc])
        out, err = proc.tr_out
        remove_private(proc)
        end = datetime.datetime.fromtimestamp(getattr(proc, "tr_end", time.time())).isoformat(timespec="seconds")
        provider = getattr(proc, "tr_provider", "claude")
        cut = getattr(proc, "tr_cut", False)
        sess = None if cut else result_of(out)
        if sess is None:
            sess = {"is_error": True, "result": self.died(proc, role, round_no, out, err)}
        append_record(os.path.join(self.run, "sessions-raw.jsonl"), {"role": role, "round": round_no, "end": end, "result": sess})
        if not isinstance(sess, dict):
            sess = {"is_error": True, "result": str(sess)[-300:]}
        requested = getattr(proc, "tr_model", None)
        effective = effective_model(sess, requested)
        other = [m for m in [effective] + sess.get("answered", []) if m and requested and not names_model(requested, m)]
        if other and not sess.get("is_error"):
            proc.tr_substituted = True
            sess = dict(sess, is_error=True, result="model substituted: the brief names %s for the %s, %s reported %s as the "
                        "model of the session; it does not count" % (requested, role, provider, other[0]))
        price = self.c.get("models", {}).get(requested, {}).get("usd_per_million_tokens")
        use = sess.get("usage") or {}
        entry = {"role": role, "round": round_no, "model": getattr(proc, "tr_model", None),
                 "start": datetime.datetime.fromtimestamp(getattr(proc, "tr_start", time.time())).isoformat(timespec="seconds"),
                 "end": end,
                 "turns": sess.get("num_turns"),
                 "usd": priced(price, sess.get("modelUsage")) if price else sess.get("total_cost_usd"),
                 "effort": getattr(proc, "tr_effort", "default"),
                 "resolved": sorted(sess["modelUsage"]) if isinstance(sess.get("modelUsage"), dict) else [],
                 "effective": effective or NOT_REPORTED, "provider": provider,
                 "error": bool(sess.get("is_error")), "session": sess.get("session_id"),
                 "message": " ".join(str(sess.get("result", "")).split())[:300] if sess.get("is_error") else "",
                 "tokens": {k: use.get(k) for k in TOKEN_KEYS}}
        entry.update(more or {})
        if cut:
            entry["time_limit_minutes"] = proc.tr_limit
        if role == "worker" and getattr(proc, "tr_substituted", False):
            entry["before"] = proc.tr_before
        if role == "review" and getattr(proc, "tr_file", None):
            entry.update(review_findings(proc, self.cfg))
        if self.recheck:
            entry["recheck"] = True
        append_record(os.path.join(self.run, "sessions.jsonl"), entry)
        Sessions.unrecorded.discard(proc)
        if entry["error"] and not self.limited and limit_wait(entry["message"]):
            self.limited = (role, round_no)
        for k, v in entry["tokens"].items():
            self.total[k] = self.total.get(k, 0) + (v or 0)
        self.total["usd"] = self.total.get("usd", 0) + (entry["usd"] or 0)
        if entry["usd"] is None:
            self.total["unreported_cost"] = True
        self.total["turns"] = self.total.get("turns", 0) + (entry["turns"] or 0)
        return entry["message"] or ("no message" if entry["error"] else "")

    def died(self, proc, role, round_no, out, err):
        """Keeps how a session ended that returned no result, with the end of its output, and says it in one line after
        what it wrote last."""
        how = "killed by signal %d" % -proc.returncode if proc.returncode < 0 else "exit %d" % proc.returncode
        ended = "ended at the time limit of %g minutes" % proc.tr_limit if getattr(proc, "tr_cut", False) else \
            "ended without a result"
        name = "died-%s-r%d%s.txt" % (role, round_no, "-recheck" if self.recheck else "")
        with open(os.path.join(self.run, name), "w", encoding="utf-8") as f:
            f.write("%s\n\nstandard output:\n%s\n\nstandard error:\n%s\n" % (how, *(
                "\n".join(text.splitlines()[-DIED_LINES:]) for text in (out, err))))
        return " ".join(filter(None, [(err or out).strip()[-150:], "%s of round %d %s, %s; its last output is in %s" % (
                                          role, round_no, ended, how, name)]))

    def check(self, prompt, round_no, kept, checkers, wt_repos, wanted, bases):
        """One check of the heads of the worktrees: an acceptance and a review session where no kept verdict of this
        process still holds for them, each with its (model, effort) from `checkers`, then the gate on the verdicts as
        read the moment each session ended. `bases` are the (name, worktree, base commit) the prompt names. Returns the
        problems, findings, criteria and failed criteria of the gate, and why a session aborted ('' when none did)."""
        self.bases = bases
        wt_of = {name: path for name, _, path in wt_repos}
        procs = []
        for name, agent, (model, effort), role in zip(VERDICTS, AGENTS[1:], checkers, ("acceptance", "review")):
            if not verdict_reusable(parsed(current_verdict(self.run, name, kept)), role == "review", wt_repos, wt_of, wanted):
                proc = self.start(prompt, agent, model, effort=effort, role=role, round_no=round_no)
                proc.tr_file = os.path.join(self.run, name)
                procs.append((proc, role))
        if procs:
            note_event(self.run, "checkers", round_no, ",".join("session:" + role for _, role in procs))
        self.wait([proc for proc, _ in procs])
        aborted = "; ".join(filter(None, [self.finish(proc, role, round_no) for proc, role in procs]))
        kept.update({os.path.basename(proc.tr_file): getattr(proc, "tr_verdict", None) for proc, _ in procs})
        if aborted:
            return [], [], [], [], aborted
        for name in VERDICTS:
            if kept.get(name):
                put(os.path.join(self.run, name.replace(".json", "-r%d%s.json" % (
                    round_no, "-recheck" if self.recheck else ""))), kept[name])
                put(os.path.join(self.run, name), kept[name])
        return gate(wt_repos, parsed(kept.get("review.json")), parsed(kept.get("acceptance.json")), self.project, self.c,
                    wanted) + ("",)


def wait_for_reset(sessions, aborted):
    """After a session that aborted on a usage limit with a reset within six hours: waits for the reset. The caller shares
    the limit; returning only after the reset lets an unattended run go on by itself."""
    wait = limit_wait(aborted)
    if 0 < wait <= 6 * 3600:
        print("Limit reached, waiting %d min for the reset" % (wait // 60), flush=True)
        sessions.pause(wait // 60)
        time.sleep(wait)


def limit_wait(text, now=None):
    """Seconds until a usage limit named in an error text resets, 0 if the text names no time of day."""
    now = now or datetime.datetime.now()
    m = re.search(r"limit.*resets (\d{1,2})(?::(\d{2}))?\s*(am|pm)", text, re.I)
    if not m:
        return 0
    hour = int(m.group(1)) % 12 + (12 if m.group(3).lower() == "pm" else 0)
    reset = now.replace(hour=hour, minute=int(m.group(2) or 0), second=0, microsecond=0)
    if reset <= now:
        reset += datetime.timedelta(days=1)
    return int((reset - now).total_seconds()) + 120


def worktree_path(project, tid, name):
    return os.path.join(project, ".agentic-run", "wt", tid, name)


def worktree(project, tid, name, path, branch, main):
    """Create or reuse the worktree of one repo for a run; returns its path. The primary checkout stays on main. Only
    git writes the files that make a worktree of a repo, into that repo: that one step runs there, without hooks and
    without a checkout; the branch and the checkout are made through a view, where no setting of the repo runs."""
    wt = worktree_path(project, tid, name)
    if os.path.isdir(os.path.join(wt, ".git")) or os.path.isfile(os.path.join(wt, ".git")):
        return wt
    os.makedirs(os.path.dirname(wt), exist_ok=True)
    with borrowed(path) as clean:
        failed = "" if git(path, "rev-parse", "--verify", "-q", branch, check=False) else clean_git(
            view(clean, path), "update-ref", "refs/heads/" + branch, git(path, "rev-parse", "--verify", main), "")[0]
        if not failed:
            failed = check_out(clean, path, wt, wt, branch)
    if failed:
        die("Worktree %s of %s not made: %s" % (wt, branch, failed), 4, "worktree")
    return wt


def check_out(clean, path, wt, *added):
    """A new worktree of the repo of `path` at `wt` (`git worktree add` with `added`) and its files, through the borrowed
    repo `clean`. Returns '' or what git says."""
    git(path, "-c", "core.hooksPath=/dev/null", "worktree", "add", "-q", "--no-checkout", *added)
    return fill(clean, wt)


def fill(clean, wt):
    """Index and files of the checkout `wt` as its HEAD holds them. Returns '' or what git says."""
    at, env = at_checkout(clean, wt)
    return clean_git(at, "--work-tree=" + wt, "reset", "-q", "--hard", env=env)[0]


def align_with_main(wt, main):
    """Before a worker starts: a ticket branch without commits of its own moves to the current main (a fast-forward),
    through the view of a borrowed repo. One with commits of its own keeps them and is not rebased. Returns the number of
    commits of main the branch lacks."""
    if git(wt, "rev-list", "--count", main + "..HEAD") == "0":
        with borrowed(wt) as clean:
            failed = move_checkout(clean, wt, git(wt, "rev-parse", "--abbrev-ref", "HEAD"), git(wt, "rev-parse", main),
                                   git(wt, "rev-parse", "HEAD"))
        if failed:
            die("Worktree %s cannot be brought onto `%s` by a fast-forward; clean it or remove it, then start again"
                % (wt, main), 4, "worktree")
        return 0
    return int(git(wt, "rev-list", "--count", "HEAD.." + main))


def last_worker_row(run):
    return ([{}] + [r for r in session_rows(run) if r.get("role") == "worker"])[-1]


def take_back_owed(tid, run, wt_repos):
    """take_back for the last worker session of an earlier start when it does not count and that start was stopped before it
    took it back."""
    row = last_worker_row(run)
    if "before" not in row or row["id"] == (load_json(os.path.join(run, "status.json")) or {}).get("taken_back"):
        return []
    return take_back(tid, run, wt_repos, row["before"])


def take_back(tid, run, wt_repos, before):
    """What a worker session that does not count left, its result and, in the worktrees, its commits and its files, tracked or
    not, is taken back to the commit each worktree had before it (`before`). All of it is kept in this clone alone, under
    refs/agentic-run/dropped/<ID>/<repo>-<commit>. Where the ticket branch moved and the repo has `push_url`, so the session
    may have pushed it, a commit on top restores the tree and the next push needs no force; elsewhere the branch moves back.
    One line per repo that changed. `taken_back` in status.json then names the row of the session, so it is done once."""
    for name in ("result.json", "state.md"):
        with contextlib.suppress(FileNotFoundError):
            os.remove(os.path.join(run, name))
    lines, branch = [], ticket_branch(tid)
    for name, cfg, wt in [repo for repo in wt_repos if repo[0] in before]:
        if git(wt, "rev-parse", "--abbrev-ref", "HEAD") != branch:
            die("What the worker session left in %s is not taken back: %s is not on %s; check that branch out there, then start "
                "again" % (name, wt, branch), 4, "worktree", [name])
        head = git(wt, "rev-parse", "HEAD")
        with borrowed(wt) as clean:
            at, env = at_checkout(clean, wt)
            left = snapshot(at, env, wt, head, "%s: what a worker session that does not count left" % tid)
            if left == before[name]:
                continue
            ref = "refs/agentic-run/dropped/%s/%s-%s" % (tid, name, left[:12])
            failed = adopt(at, wt, left) or clean_git(at, "update-ref", ref, left)[0]
            target, how = before[name], "is back on %s" % before[name][:12]
            if head != before[name] and cfg.get("push_url") and not failed:
                target, failed = commit_in(at, wt, git(wt, "rev-parse", before[name] + "^{tree}"), head,
                                           "%s: take back what a worker session that does not count left" % tid)
                how = "gets %s, which restores the tree of %s" % (target[:12], before[name][:12])
            failed = failed or clean_git(at, "update-ref", "refs/heads/" + branch, target, head)[0] or fill(clean, wt) or \
                clean_git(at, "--work-tree=" + wt, "clean", "-fdq", env=env)[0]
        if failed:
            die("What the worker session left in %s is not taken back: %s" % (name, failed), 4, "worktree", [name])
        lines.append("%s: what the session left is kept as %s, the ticket branch %s" % (name, ref, how))
    amend_status(run, taken_back=last_worker_row(run).get("id"))
    return lines


def snapshot(at, env, wt, head, message):
    """A commit on `head` that holds every file of the checkout `wt`, tracked or not and not ignored, or `head` itself
    when the files are its own; the index of the checkout stays as it is."""
    staged = dict(env, GIT_INDEX_FILE=os.path.join(os.path.dirname(at), "snapshot-index"))
    failed = clean_git(at, "read-tree", head, env=staged)[0] or clean_git(at, "--work-tree=" + wt, "add", "-A", env=staged)[0]
    failed, tree = (failed, "") if failed else clean_git(at, "write-tree", env=staged)
    if failed:
        die("The files of %s are not read: %s" % (wt, failed))
    if tree == git(at, "rev-parse", head + "^{tree}"):
        return head
    sha, failed = commit_in(at, wt, tree, head, message)
    if failed:
        die("The files of %s are not kept: %s" % (wt, failed))
    return sha


def commit_in(at, wt, tree, parent, message):
    """(commit of `tree` on `parent` made in the view `at`, written into the repo of `wt`, '' or why not)."""
    failed, sha = clean_git(at, "commit-tree", tree, "-p", parent, "-m", message, env=identity(wt))
    return sha, failed or adopt(at, wt, sha)


def remove_worktree(path, wt):
    subprocess.run(["git", "-C", path, "-c", "core.hooksPath=/dev/null", "worktree", "remove", "--force", wt], capture_output=True)


def drop_branch(path, branch):
    subprocess.run(["git", "-C", path, "-c", "core.hooksPath=/dev/null", "branch", "-q", "-D", branch], capture_output=True)


def drop_worktree(path, wt, branch):
    remove_worktree(path, wt)
    drop_branch(path, branch)


def rebase_onto_main(clean, wt, branch, held):
    """Bring `held`, the commit main stands on, into the ticket branch `branch` checked out at `wt`. Returns '' or the
    conflict text.

    A branch that holds main already stays as it is. Else it is rebased; when the rebase conflicts, a merge of main is
    tried, which keeps a conflict that the worker resolved in an earlier merge of main. Both are made in a worktree of
    the borrowed repo `clean` and the branch is moved through its view, so no setting of the repo runs."""
    head = git(wt, "rev-parse", "HEAD")
    if not clean_git(clean, "merge-base", "--is-ancestor", held, head)[0]:
        return ""
    how, new = onto_held(clean, head, held, "Merge %s into %s" % (held[:12], branch), identity(wt))
    return move_checkout(clean, wt, branch, new, head) if how else new


def locked_merge(project, name, owner, *args, note=lambda state, waits: None):
    """merge_worktree under the merge lock of the repo: two runs of one repo rebase and merge one after the other. `note`
    is told when the run waits for the lock and when it holds it."""
    lock = Lock(project, "merge-" + name)
    if not lock.acquire(owner=owner):
        note("waiting-for-lock", "lock:merge-" + name)
        lock.acquire(blocking=True, owner=owner)
    note("merging", "merge")
    try:
        return merge_worktree(project, *args)
    finally:
        lock.release()


def merge_worktree(project, path, wt, main, branch, message, check_cmd):
    """Squash-merge the ticket branch into main of the primary checkout, which stands on main. Returns (sha, problem,
    note). Rebase and squash commit are made in a borrowed repo and both branches moved through its view, so no setting
    of the repo runs. The squash commit is made and main moved under the lock `record` commits on main under.

    The check command runs only when the rebase moved HEAD: an unmoved HEAD is the tree the checkers saw."""
    before, held = git(wt, "rev-parse", "HEAD"), git(path, "rev-parse", main)
    with borrowed(path) as clean:
        conflict = rebase_onto_main(clean, wt, branch, held)
        if conflict:
            return None, "Rebase onto %s with conflict: %s. Merge %s into the ticket branch, resolve, check, commit." % (
                main, conflict, main), ""
        head, note = git(wt, "rev-parse", "HEAD"), ""
        if check_cmd and head == before:
            note = "rebase was a no-op, check command skipped"
        elif check_cmd:
            r = subprocess.run(check_cmd, shell=True, cwd=wt, capture_output=True, text=True)
            if r.returncode != 0:
                return None, "Check command red after rebase: " + (r.stderr or r.stdout).strip()[-200:], ""
        checked_out = git(path, "rev-parse", "--abbrev-ref", "HEAD")
        if checked_out != main:
            return None, "The main checkout %s is on %s, not on %s; bring it there by hand" % (path, checked_out, main), ""
        lock = Lock(project, "bookkeeping")
        lock.acquire(blocking=True, owner=branch)
        try:
            failed = squash_commit(clean, path, main, held, head, message)
        finally:
            lock.release()
        if failed:
            return None, "Squash merge into %s failed: %s" % (main, failed), ""
    drop_worktree(path, wt, branch)
    return git(path, "rev-parse", "--short", "HEAD"), "", note


def squash_commit(clean, path, main, held, head, message):
    """The commit of what `head`, which holds `held`, adds to `held`, on `main` of the checkout `path` as it stands now:
    the tree of `head` when main still stands on `held`, else, as `git merge --squash` does, the commits main gained since
    merged with it. Made in the borrowed repo `clean` and set as `main` through its view, only while main stands where it
    was read; nothing is made when the tree is the tree of main. '' or why not."""
    now = git(path, "rev-parse", main)
    tree = git(clean, "rev-parse", head + "^{tree}")
    if now != held:
        failed, out = clean_git(clean, "merge-tree", "--write-tree", "--merge-base", held, now, head)
        if failed:
            return "%s moved to %s during the merge and does not merge with the ticket branch: %s" % (main, now[:12],
                                                                                                     failed)
        tree = out.splitlines()[0]
    if tree == git(clean, "rev-parse", now + "^{tree}"):
        return ""
    failed, sha = clean_git(clean, "commit-tree", tree, "-p", now, "-m", message, env=identity(path))
    return failed or move_checkout(clean, path, main, sha, now)


VERDICTS = ("acceptance.json", "review.json")


def read_verdict(path):
    """The one read of a verdict file: (sha256, bytes), or None without a file. Everything the runner decides
    about a verdict it decides on these bytes, never on a second look at the file."""
    try:
        with open(path, "rb") as f:
            raw = f.read()
    except OSError:
        return None
    return hashlib.sha256(raw).hexdigest(), raw


def parsed(record):
    """The verdict of a record from read_verdict as a dict, or None (no file, not JSON, not an object)."""
    try:
        v = json.loads(record[1]) if record else None
    except ValueError:
        return None
    return v if isinstance(v, dict) else None


def put(path, record):
    with open(path, "wb") as f:
        f.write(record[1])


def round_copy(run, name, round_no):
    return os.path.join(run, name.replace(".json", ".round%d.json" % round_no))


def set_verdicts_aside(run, round_no, kept):
    """Before a worker round no verdict file stays in place. The worker reads the last verdicts as
    *.round<N>.json, written from the bytes the runner kept (after a restart: the unverified file, moved)."""
    for name in VERDICTS:
        path = os.path.join(run, name)
        if kept.get(name):
            put(round_copy(run, name, round_no - 1), kept[name])
        elif os.path.exists(path):
            os.replace(path, round_copy(run, name, round_no - 1))
        if os.path.exists(path):
            os.remove(path)


def restore_verdicts(run, round_no, kept):
    """After a worker round: a verdict of an earlier round comes back only if its copy still has the recorded
    hash; then it is in place again for reuse and for the reviewer's follow-up. A changed copy or a missing
    record is no verdict: the checker runs again. A verdict file the worker left in the run folder is removed."""
    for name in VERDICTS:
        path, copy = os.path.join(run, name), read_verdict(round_copy(run, name, round_no - 1))
        if os.path.exists(path):
            os.remove(path)
        if kept.get(name) and copy and copy[0] == kept[name][0]:
            put(path, copy)
        else:
            kept[name] = None


def current_verdict(run, name, kept):
    """The kept verdict if its file still has the recorded hash, else None (and the record is dropped)."""
    now = read_verdict(os.path.join(run, name))
    if not (kept.get(name) and now and now[0] == kept[name][0]):
        kept[name] = None
    return kept[name]


def verdict_reusable(v, review, repos, wt_of, wanted):
    """A clean verdict whose sha matches every repo's HEAD needs no new checker session. `v` is a verdict the
    runner kept from a checker session of this process; a file alone cannot attest itself."""
    if not v:
        return False
    for rname, _, path in repos:
        sha = v.get("sha")
        sha = sha.get(rname) if isinstance(sha, dict) else sha if len(repos) == 1 else None
        if not sha or git(wt_of[rname], "rev-parse", "HEAD", check=False) != sha:
            return False
    invalid, findings, crit = verdict_lists(v if review else None, None if review else v, wanted)
    if invalid:
        return False
    if review:
        return not any(f.get("severity") in ("blocker", "major") for f in findings)
    return bool(crit) and all(k.get("passed") for k in crit)


def is_manifest(path):
    with open(path, encoding="utf-8", errors="replace") as f:
        text = f.read()
    return bool(re.search(r"^apiVersion:", text, re.M) and re.search(r"^kind:", text, re.M))


def areas(repos, main):
    """Checklists of a ticket: those of its repos, and those of the files its diff changes."""
    names = [cfg.get("checklist", "core") for _, cfg, _ in repos]
    for _, _, wt in repos:
        for f in git(wt, "diff", "--name-only", "--diff-filter=d", main + "...HEAD").splitlines():
            names += [name for name, pattern in AREAS if pattern.search(f)]
            if f.endswith((".yaml", ".yml")) and is_manifest(os.path.join(wt, f)):
                names.append("manifests")
    return ", ".join("checklists/%s.md" % name for name in dict.fromkeys(names))


def environment_failure(failed):
    """True when every failed acceptance criterion is marked as an environment problem, not a code problem."""
    return bool(failed) and all(k.get("environment") for k in failed)


def checker_failure(problems, failed):
    """True when the checker, not the code, failed: every problem is an invalid verdict, or every failed criterion is
    an environment problem and no finding is open. A worker round cannot fix either."""
    invalid = all(p.startswith(("Review invalid", "Acceptance invalid")) for p in problems)
    return invalid or environment_failure(failed) and not any(p.startswith("Review open") for p in problems)


def note_leftovers(project, c, t, res):
    """Append the worker's leftovers to docs/workflow/leftovers.md next to the inbox; returns the file or None."""
    items = [str(x).strip() for x in res.get("leftovers", []) if str(x).strip()]
    if not items:
        return None
    path = os.path.join(project, os.path.dirname(c["decisions"]), "leftovers.md")
    if not os.path.isfile(path):
        with open(path, "w", encoding="utf-8") as f:
            f.write("# Leftovers\n\nWritten by agentic-run from result.json. The master assigns every entry to a ticket "
                    "(one line under that ticket's ## Changes) and deletes it here.\n")
    with open(path, "a", encoding="utf-8") as f:
        f.write("\n## %s · %s\n" % (t["id"], datetime.date.today().isoformat()))
        f.write("".join("- %s\n" % x for x in items))
    return os.path.relpath(path, project)


CRITICAL = re.compile(r"^(rule|security|outside|gap|functional):\s*(.+)$", re.I)
CHANGELOG_HEAD = ("# Changelog\n\nDecisions Claude took that weaken a rule of a spec or an ADR (rule), lower a security property or "
                  "widen a right (security), change something outside Git (outside), leave a known gap (gap) or touch a "
                  "functional requirement (functional). They are final when they stand here; only the functional ones wait "
                  "for the owner. Routine decisions are in the Result of their ticket.\n")


def split_decisions(res):
    """The worker's decisions as (critical, routine). A critical one starts with its kind: 'security: ...'."""
    critical, routine = [], []
    for x in res.get("decisions", []):
        text = " ".join(str(x).split())
        m = CRITICAL.match(text)
        if m:
            critical.append((m.group(1).lower(), m.group(2)))
        elif text:
            routine.append(text)
    return critical, routine


def note_decisions(project, c, t, res):
    """Append the worker's critical decisions to changelog.md next to the inbox; returns the file or None."""
    critical = split_decisions(res)[0]
    if not critical:
        return None
    path = os.path.join(project, os.path.dirname(c["decisions"]), "changelog.md")
    if not os.path.isfile(path):
        with open(path, "w", encoding="utf-8") as f:
            f.write(CHANGELOG_HEAD)
    with open(path, "a", encoding="utf-8") as f:
        f.write("\n## %s · %s · worker\n" % (t["id"], datetime.date.today().isoformat()))
        f.write("".join("- **%s** %s\n" % ("functional, waits for the owner" if kind == "functional" else kind, text)
                        for kind, text in critical))
    return os.path.relpath(path, project)


def criteria_digest(t):
    """The hash of the acceptance criteria of a ticket as they are worded: what a later line under `## Changes` leaves alone."""
    return hashlib.sha256("\n".join(acceptance_items(t)).encode()).hexdigest()


def ticket_digest(t):
    """The hash of the ticket file without its `## Result` section: what the checkers judged the branch against."""
    with open(t["path"], encoding="utf-8") as f:
        return hashlib.sha256(f.read().partition("\n## Result")[0].encode()).hexdigest()


def preflight(sessions, t, run, ptr, model, effort):
    """One checker session reads the criteria before any worker runs; returns those it cannot prove as written."""
    digest = ticket_digest(t)
    path = os.path.join(run, "preflight.json")
    verdict = load_json(path) or {}
    if verdict.get("ticket") != digest:
        if os.path.exists(path):
            os.remove(path)
        proc = sessions.start(PREFLIGHT.format(**ptr), AGENTS[1], model, effort=effort, role="preflight", round_no=0)
        error = sessions.finish(proc, "preflight", 0)
        if getattr(proc, "tr_substituted", False):
            print("Preflight did not count, the run goes on without it: " + error, flush=True)
        if error:
            return []
        else:
            verdict = load_json(path) or {}
        verdict = dict(verdict, ticket=digest)
        write_session_result(path, json.dumps(verdict, indent=1))
    return ["criterion %s: %s" % (k.get("n"), " ".join(str(k.get("reason", "")).split())[:200])
            for k in verdict.get("criteria", []) if isinstance(k, dict) and k.get("provable") is False]


def defer_proof(project, c, t):
    """Record a deferred e2e proof in docs/workflow/proofs.md; returns the file or None."""
    proof = t.get("proof", "").strip()
    if not proof:
        return None
    path = os.path.join(project, os.path.dirname(c["decisions"]), "proofs.md")
    if not os.path.isfile(path):
        with open(path, "w", encoding="utf-8") as f:
            f.write("# Deferred e2e proofs\n\nWritten by agentic-run. `ar proofs .` runs them against main under the "
                    "k3d lock and removes the ones that pass.\n\n| Ticket | Repo | Proof | Since |\n|---|---|---|---|\n")
    with open(path, "a", encoding="utf-8") as f:
        f.write("| %s | %s | `%s` | %s |\n" % (t["id"], t.get("repo"), proof.replace("|", "/"), datetime.date.today().isoformat()))
    return os.path.relpath(path, project)


def cmd_defer(a):
    """Put a proof on the list of the next proof round, e.g. the full proof an owner ticket asks for."""
    project = os.path.abspath(a.project)
    c = load_contract(project)
    t = load_tickets(project, c).get(a.ticket) or die("Ticket %s not found" % a.ticket, 4)
    path = defer_proof(project, c, dict(t, proof=a.proof or t.get("proof", "")))
    if not path:
        die("Ticket %s names no proof; pass --proof" % a.ticket, 4)
    print("Deferred %s: %s" % (a.ticket, path))


def take_locks(project, c, t, force):
    """Locks of a run: every repo of the ticket and the lane's resources, held until the process ends. A ticket of a
    repo without cluster takes no slot of its lane: it runs beside the one ticket that holds k3d."""
    locks = []
    for name in lock_names(t, c):
        lock = next((x for x in (Lock(project, n) for n in slot_names(c, name)) if x.acquire(owner=t["id"])), None)
        if not lock:
            for held in locks:
                held.release()
            die("Locked: %s (by %s)" % (name, ", ".join(h for h in holders(project, c, name) if h)), 4, "lock", [name])
        locks.append(lock)
    lane = lane_of(t, c)
    cap = capacity(project, c) if needs_cluster(t, c) and not force else None
    if cap and cap[lane] <= 0:
        for lock in locks:
            lock.release()
        die("Lane %s is full (%s); --force overrides that" % (lane, cap["running"]), 4, "lane-full", [lane])
    if any(not lock.name.startswith("repo-") for lock in locks):
        drop_setup_stamp(project)
    for lock in locks:
        if not lock.name.startswith("repo-") and not resource_up(project, c, lock.name):
            for held in locks:
                held.release()
            die("Resource %s could not be started" % lock.name, 4, "resource", [lock.name])
    return locks


def round_cause(problems, findings, failed):
    """Why a worker round follows, as the verdicts of the checkers gave it; `none` when no verdict asked for it."""
    severities = {f.get("severity") for f in findings}
    cause = ["review-" + s for s in ("blocker", "major") if s in severities]
    if failed:
        cause.append("acceptance")
    if any(p.startswith(("Review invalid", "Acceptance invalid")) for p in problems):
        cause.append("invalid-verdict")
    return cause or ["none"]


def finding_checklist(finding, cfg):
    """The checklist a finding breaks: the area of its file, else the checklist of the repo."""
    return next((name for name, pattern in AREAS if pattern.search(str(finding.get("file", "")))), cfg.get("checklist", "core"))


def review_findings(proc, cfg):
    """The open blockers and majors of a review session, each with its checklist: the line of that session says them."""
    findings = (parsed(getattr(proc, "tr_verdict", None)) or {}).get("findings")
    return {"findings": [{"severity": f["severity"], "checklist": finding_checklist(f, cfg)}
                         for f in findings if isinstance(f, dict) and f.get("severity") in ("blocker", "major")]
            if isinstance(findings, list) else []}


def keep_diff(path, repos, main):
    """The diff of the ticket branch as the checkers of round 1 judge it, one block per repo: read in a borrowed repo, so
    no diff program or textconv a setting of the repo names runs."""
    blocks = []
    for name, _, wt in repos:
        with borrowed(wt) as clean:
            failed, diff = clean_git(clean, "diff", "%s...%s" % (git(wt, "rev-parse", main), git(wt, "rev-parse", "HEAD")))
        if failed:
            die("Diff of %s unread: %s" % (name, failed))
        blocks.append("# repo: %s\n%s\n" % (name, diff))
    try:
        with open(path, "w", encoding="utf-8") as f:
            f.write("".join(blocks))
    except OSError as e:
        unwritten(path, e)


RUNNER_HOURS_SECONDS = 60


def number_from(c, project, key):
    """(number, problem) of the command under contract key `key`, which prints an amount left: the first number of its
    output, or None with why not (refused by `forbidden`, no answer in RUNNER_HOURS_SECONDS, a failure, no number). Without
    the key (None, '')."""
    command = c.get(key)
    if not command:
        return None, ""
    hit = blocked(command, c.get("forbidden", []))
    if hit:
        return None, "the command matches the forbidden pattern %s" % hit
    try:
        r = subprocess.run(command, shell=True, capture_output=True, text=True, timeout=RUNNER_HOURS_SECONDS, cwd=project)
    except subprocess.TimeoutExpired:
        return None, "the command did not answer in %d s" % RUNNER_HOURS_SECONDS
    number = NUMBER.search(r.stdout)
    if r.returncode != 0 or not number:
        return None, "the command printed no number (exit %d)" % r.returncode
    return float(number.group(0)), ""


def note_runner_hours(c, project, run):
    """With `runner_hours` in the contract (a command that prints the runner hours left) its number goes into status.json at
    each start; without the key nothing is recorded."""
    hours, problem = number_from(c, project, "runner_hours")
    if problem:
        return print("Runner hours: " + problem, file=sys.stderr, flush=True)
    if hours is not None:
        before = (load_json(os.path.join(run, "status.json")) or {}).get("runner_hours", [])
        amend_status(run, runner_hours=before + [{"time": stamp(), "hours": hours}])


def start_outcome(code, error, ctx):
    """(outcome, cause, named) of a `start` call from the way it ended: refused before a run began, blocked (exit 2), or a
    run that began. The cause is a fixed word; the names are the lock, lane, ticket, repo or model that caused a refusal."""
    if not ctx.get("begun"):
        cause = getattr(error, "cause", "") or ("precondition" if code == 4 else "error")
        return "refused", cause, getattr(error, "named", [])
    if code == 2:
        return "blocked", ctx["blocked_by"], []
    return "started", {0: "passed", 3: "not-passed", 5: "aborted"}.get(code, "error"), []


def cmd_start(a):
    """start_ticket, and one line of .agentic-run/starts.jsonl for the call, however it ends. A project whose contract or
    tickets cannot be read gets no line: the script writes nothing into a project it refuses to read."""
    ctx = {}
    try:
        start_ticket(a, ctx)
    except (SystemExit, Exception) as e:
        if not ctx.get("read"):
            raise
        outcome, cause, named = start_outcome(e.code if isinstance(e, SystemExit) else 1, e, ctx)
        append_record(os.path.join(os.path.abspath(a.project), ".agentic-run", "starts.jsonl"), {
            "time": stamp(), "ticket": a.ticket if TICKET_ID.fullmatch(a.ticket) else None, "outcome": outcome,
            "cause": cause, "named": [n for n in named if SAFE_NAME.fullmatch(n)],
            "version": factory_version(os.path.abspath(a.project))})
        raise


def note_judged(run, t, wt_of):
    """What the clean verdicts in the run folder judged: the head of every repo, the ticket by its ID and its text, and the
    verdicts themselves."""
    amend_status(run, judged={name: git(path, "rev-parse", "HEAD") for name, path in wt_of.items()},
                 judged_id=t["id"], judged_ticket=ticket_digest(t), judged_criteria=criteria_digest(t),
                 judged_verdicts={name: (read_verdict(os.path.join(run, name)) or ("",))[0] for name in VERDICTS})


def standing_verdicts(project, c, run, wt_repos, t):
    """What `start` on a `checked` ticket may keep: ('', (findings, criteria, failed)) while every repo stands at the
    commit the script recorded as `judged` when the verdicts were clean and both verdicts in the run folder still pass
    the gate; else (why not, ()). A missing record is never kept."""
    st = load_json(os.path.join(run, "status.json")) or {}
    judged, hashes = st.get("judged"), st.get("judged_verdicts")
    if not isinstance(judged, dict) or not judged or not isinstance(hashes, dict):
        return "the script recorded no commit the verdicts judged", ()
    if st.get("judged_ticket") != ticket_digest(t):
        return "the ticket changed since the verdicts", ()
    read = {name: read_verdict(os.path.join(run, name)) for name in VERDICTS}
    if any(not read[name] or read[name][0] != hashes.get(name) for name in VERDICTS):
        return "a verdict is not the one the script recorded as clean", ()
    for name, _, path in wt_repos:
        head = git(path, "rev-parse", "HEAD")
        if judged.get(name) != head:
            return "%s is at %s and the verdicts judged %s" % (name, head[:12], str(judged.get(name, "no commit"))[:12]), ()
    problems, findings, crit, failed = gate(wt_repos, parsed(read["review.json"]), parsed(read["acceptance.json"]),
                                            project, c, len(acceptance_items(t)))
    return ("the verdicts do not hold: " + "; ".join(problems), ()) if problems else ("", (findings, crit, failed))


def take_up_lost_place(project, c, t):
    """A failed ticket whose merge request only lost its place goes back to waiting-for-merge while every repo stands at
    the commit the clean verdicts judged: the merge step needs no worker for it. False when it needs a round."""
    run = os.path.join(project, ".agentic-run", t["id"])
    merges = recorded_merges(run)
    lost = [name for name, merge in merges.items() if merge.get("lost_place") and merge["lost_place"] == merge["reviewed"]]
    wt_repos = [(name, cfg, os.path.join(project, ".agentic-run", "wt", t["id"], name))
                for name, cfg, _ in ticket_repos(t, c, project)]
    if not lost or not all(os.path.isdir(path) for _, _, path in wt_repos):
        return False
    why_not, _ = standing_verdicts(project, c, run, wt_repos, t)
    if why_not:
        print("Start %s: not taken up in the merge step, %s" % (t["id"], why_not), flush=True)
        return False
    for name in lost:
        note_merge(run, name, lost_place="")
    record(project, c, t["id"], WAITING_MERGE, note="taken up in the merge step: %s" % ", ".join(lost))
    return True


def pointers(project, c, t, wt_repos, base_ref):
    """What every task of a session of the ticket names: ticket, run folder, worktrees with their base commit (the merge
    base of `base_ref` and the head) and the checklists of the diff from it, check, proof, push and pipeline."""
    main, branch = c.get("main_branch", "main"), ticket_branch(t["id"])
    bases = [(name, wt, git(wt, "merge-base", base_ref, "HEAD")) for name, _, wt in wt_repos]
    lines = ["- %s: %s, base commit %s, check command: %s" % (name, wt, base[:12], cfg.get("check", "none"))
             for (name, wt, base), (_, cfg, _) in zip(bases, wt_repos)]
    pushes = ["`%s %s`" % (PUSH, wt) for _, cfg, wt in wt_repos if cfg.get("push_url") and not requests_merge(cfg)]
    merge_pushes = ["`%s %s`" % (PUSH, wt) for _, cfg, wt in wt_repos if cfg.get("push_url") and requests_merge(cfg)]
    return dict(id=t["id"], ticket=t["path"], run=os.path.join(project, ".agentic-run", t["id"]), branch=branch, skill=SKILL,
                bases=bases,
                repos="\n".join(lines), max=MAX_ROUNDS, rules=os.path.join(project, c["rules"]) if c.get("rules") else "none",
                checklists=areas(wt_repos, base_ref),
                check=t.get("check", "").strip() or "none in the header; every criterion still needs evidence",
                proof=t.get("proof", "").strip() or "none", base=main,
                push=push_line(pushes, merge_pushes, branch),
                pipeline="`python3 %s pipeline %s %s`, with `--trace <job>` for the log of a job; it reads the GitLab token "
                "itself, so no command of yours names it" % (os.path.abspath(__file__), project, t["id"])
                if any(cfg.get("push_url") and cfg.get("pipeline", True) is not False for _, cfg, _ in wt_repos)
                else "none, no repo of this ticket has push_url and a pipeline")


def ticket_refusals(c, ts, state, t):
    """What keeps `start` from a ticket before it takes up a merge that only lost its place, in the order it checks, each
    (message, cause, named)."""
    problems = lint_ticket(t)
    if problems:
        yield "Ticket %s does not pass the lint:\n  %s" % (t["id"], "\n  ".join(problems)), "lint", [t["id"]]
    waiting_for = open_deps(state, t)
    if waiting_for:
        yield "Open dependencies: " + ", ".join(waiting_for), "open-dependency", waiting_for
    if t.get("mode", "auto") != "auto":
        yield "Ticket %s has mode '%s' and belongs to the owner" % (t["id"], t.get("mode")), "owner-mode", [t["id"]]
    for other in ts.values():
        shared = sorted(set(repo_names(other)) & set(repo_names(t)))
        other_status = status_of(state, other["id"])
        if other_status in HOLDS_REPOS and shared and one_run_per_repo(c):
            yield ("Ticket %s %s of %s; run `%s` for it first" % (
                other["id"], HOLDS_REPOS[other_status], ", ".join(shared), "gate" if other_status == WAITING else "start"),
                "pipeline-gate", [other["id"]])


def run_refusals(project, c, t, model):
    """What keeps `start` from a run of a ticket after that, in the order it checks: its repos in the contract, the run
    folder, the brief and the models, the check of its checklist, its lanes, the main checkouts, GitLab and the
    commands of the `forbidden` list. Reads only."""
    unknown = [name for name in [t.get("repo")] + t["other_repos"] if name not in c["repos"]]
    if unknown:
        yield "Repo '%s' is not in the contract" % unknown[0], "", []
        return
    yield from input_refusals(project, t)
    repos = ticket_repos(t, c, project)
    run = os.path.join(project, ".agentic-run", t["id"])
    old = [f for f in LEGACY_FILES if os.path.exists(os.path.join(run, f))]
    if old:
        yield "Run folder %s holds the legacy file %s; %s" % (run, old[0], MIGRATE), "legacy-file", []
    unread = [role for role, value in brief_roles(project, t["id"]) if not value]
    if unread:
        yield ("Brief of %s: the model of %s cannot be read; use 'Review: <model> <effort>'" % (t["id"], ", ".join(unread)),
               "brief", [])
    choices = role_choices(t, c, model, project)
    for role, (chosen, _, source) in zip(SESSION_ROLES.values(), choices):
        for message, cause, named in unlisted_refusals(c, ((role, chosen),)):
            yield "%s; the %s comes from %s" % (message, role, source), cause, named
    for chosen, effort, _ in choices:
        on_pi = c.get("models", {}).get(chosen, {}).get("provider") == "pi"
        efforts, refusal = efforts_of(c, chosen)
        if effort and effort not in efforts:
            yield "Brief of %s, %s: %s" % (t["id"], chosen, refusal % effort), "brief", []
        mounted = ([run] + [worktree_path(project, t["id"], name) for name, _, _ in repos] + [path for _, _, path in repos]
                   + checker_files(project, c, t)) if on_pi else []
        commas = [path for path in mounted if "," in path]
        if commas:
            yield ("Model '%s': the Pi session mounts %s, and docker reads its comma as a new option" % (chosen, commas[0]),
                   "harness-not-ready", [])
    if repos[0][1].get("checklist") in ("backend", "infra") and not t.get("check", "").strip():
        yield ("Ticket %s has no 'check' in its header; mandatory for checklist %s" % (t["id"], repos[0][1]["checklist"]),
               "no-check", [t["id"]])
    lanes = {repo_lane(cfg, c) for _, cfg, _ in repos}
    if len(lanes) > 1:
        yield ("Ticket %s mixes the lanes %s: platform and software are separate, one ticket each" % (
            t["id"], ", ".join(sorted(lanes))), "mixed-lanes", [t["id"]])
    yield from checkout_refusals(c, repos)
    for name, cfg, _ in repos:
        problem = gitlab_api_problem(name, cfg) if requests_merge(cfg) else ""
        if problem:
            yield problem, "", []
    yield from forbidden_refusals(c, t.get("proof"), c.get("runner_hours"), *[cfg.get("check") for _, cfg, _ in repos],
                                  *[resource_command(c, name, "start") for name in lock_names(t, c)])


def input_refusals(project, t):
    """Every path of the header `inputs` must be a readable file or folder inside the project, the project itself too. The
    hold lasts as long as the input is missing, so no record of it can outlive the repair or be lost in a restart."""
    root = os.path.realpath(project)
    for name in as_list(t.get("inputs", "")):
        path = os.path.realpath(os.path.join(root, name))
        if path != root and not path.startswith(root + os.sep):
            yield "input %s is outside the project" % name, "input", [t["id"]]
        elif not os.access(path, os.R_OK):
            yield "input %s is not there" % name, "input", [t["id"]]


def checkout_refusals(c, repos):
    """The main checkout of every repo of the ticket holds the main branch and stands on it."""
    main = c.get("main_branch", "main")
    for name, _, path in repos:
        if not git(path, "rev-parse", "--verify", "-q", main, check=False):
            yield "Repo %s has no branch %s" % (name, main), "repo-state", [name]
        elif git(path, "rev-parse", "--abbrev-ref", "HEAD", check=False) != main:
            yield ("Repo %s is not on %s (worktrees work on the ticket branch, the main checkout stays on %s)"
                   % (name, main, main), "repo-state", [name])


def start_ticket(a, ctx):
    """One run of a ticket, from its checks to its record. Run files stay out of git through the local exclude file, in
    every ticket repo and in the project. Per verdict file `kept` holds the hash and the bytes of the one read when its
    checker session ended. A checked ticket whose branches stand at the judged commits goes to the merge without a session.
    Round 1 starts the worker, a later round a fresh session with the findings, or with `resume: true` in the contract the
    same session again. A later round need not write result.json again. A round that leaves uncommitted changes starts no
    checker. Resources stay up for the next run; `down` stops them."""
    project = os.path.abspath(a.project)
    c = load_contract(project)
    ts = load_tickets(project, c)
    ctx["read"] = True
    t = ts.get(a.ticket) or die("Ticket %s not found" % a.ticket, 4, "ticket-not-found")
    state = read_state(project, c)
    if status_of(state, t["id"]) == WAITING_MERGE:
        ctx["begun"] = True
        take_up_merge(project, c, t)
    refuse(ticket_refusals(c, ts, state, t))
    if status_of(state, t["id"]) == "failed" and not a.no_merge and take_up_lost_place(project, c, t):
        ctx["begun"] = True
        take_up_merge(project, c, t)
    refuse(run_refusals(project, c, t, a.model))
    repos = ticket_repos(t, c, project)
    main = c.get("main_branch", "main")
    branch = ticket_branch(t["id"])
    run = os.path.join(project, ".agentic-run", t["id"])
    os.makedirs(run, exist_ok=True)
    choices = role_choices(t, c, a.model, project)
    print("Roles: " + "; ".join("%s %s %s(%s)" % (role, model, level + " " if level else "", source.split(" (")[0])
                                for role, (model, level, source) in zip(SESSION_ROLES.values(), choices)), flush=True)
    (worker, worker_effort), *checkers = [(model, level) for model, level, _ in choices]

    locks = take_locks(project, c, t, a.force)
    release_for_a_round(run, repos)

    for r in {p for _, _, p in repos} | {project}:
        if os.path.exists(os.path.join(r, ".git")):
            ex = git(r, "rev-parse", "--git-path", "info/exclude")
            add_lines(ex if os.path.isabs(ex) else os.path.join(r, ex), [".agentic-run/"])
    wt_of, restart = {name: worktree(project, t["id"], name, path, branch, main) for name, _, path in repos}, []
    cfgs = [cfg for _, cfg, _ in repos]
    wt_repos = [(name, cfg, wt_of[name]) for name, cfg, _ in repos]
    for line in take_back_owed(t["id"], run, wt_repos):
        print(line, flush=True)
    wanted = len(acceptance_items(t))
    standing = ()
    if status_of(state, t["id"]) == "checked":
        why_not, standing = standing_verdicts(project, c, run, wt_repos, t)
        print("Start %s: checked, %s" % (t["id"], "every repo stands at the commit the verdicts judged; no new round"
                                         if not why_not else "but %s; verdicts not kept, new round" % why_not), flush=True)
    for name, _, _ in repos:
        behind = 0 if standing else align_with_main(wt_of[name], main)
        if behind:
            restart.append("- Restart %s: `%s` of %s has %d commit(s) that the ticket branch `%s` does not hold; the branch "
                           "keeps its own commits and is not rebased by the script." % (
                               datetime.date.today().isoformat(), main, name, behind, branch))
    record(project, c, t["id"], "in-progress", worker)
    note_runner_hours(c, project, run)
    if restart:
        add_lines(os.path.join(run, "brief.md"), restart)
    ptr = pointers(project, c, t, wt_repos, main)
    sessions = Sessions(wt_of[repos[0][0]], project, run, cfgs, c,
                        reads=checker_reads(project, c, t, [wt_of[name] for name, _, _ in repos]), limits=session_limits(c, t))
    sid = str(uuid.uuid4())
    started = time.time()
    res, problems, findings, crit, failed, round_no, aborted = {}, ["not run"], [], [], [], 0, ""
    rechecked, gate_notes = False, []
    kept = {}
    rounds_to_run = range(1, MAX_ROUNDS + 1)
    if standing:
        findings, crit, failed = standing
        res, problems, rounds_to_run = load_json(os.path.join(run, "result.json")) or {}, [], ()
        rounds_of_run = str((load_json(os.path.join(run, "status.json")) or {}).get("rounds"))
        round_no = int(rounds_of_run) if rounds_of_run.isdigit() else 1
    else:
        amend_status(run, judged={}, judged_verdicts={}, judged_ticket="")

    cause, ctx["begun"] = ["none"], True
    unprovable = []
    if c.get("preflight") and not standing:
        try:
            unprovable = preflight(sessions, t, run, ptr, *checkers[0])
        except SessionAborted as error:
            aborted, rounds_to_run = str(error), ()
    for round_no in rounds_to_run:
        if unprovable:
            res = {"status": "blocked", "summary": "preflight: " + "; ".join(unprovable)}
            with open(os.path.join(run, "blocker.md"), "w", encoding="utf-8") as f:
                f.write("# %s blocked before the first round\nProblem: the preflight cannot prove these criteria as they are "
                        "written:\n%s\nOptions: make each one concrete in a line under `## Changes` of the ticket (what proves "
                        "it, where), or mark it [proof] with a proof in the header; then start again.\n"
                        % (t["id"], "\n".join("- " + u for u in unprovable)))
            break
        if os.path.exists(os.path.join(run, "result.json")):
            os.remove(os.path.join(run, "result.json"))
        set_verdicts_aside(run, round_no, kept)
        ptr["checklists"] = areas(wt_repos, main)
        prompt = FIRST.format(**ptr) if round_no == 1 else \
            AGAIN.format(round=round_no, problems="\n".join("- " + p for p in problems), **ptr)
        extra = ["--session-id", sid] if round_no == 1 else ["--resume", sid] if c.get("resume") else []
        note_event(run, "worker", round_no, "session:worker")
        before = {name: git(path, "rev-parse", "HEAD") for name, _, path in wt_repos}
        proc = sessions.start(prompt, AGENTS[0], worker, extra, worker_effort, role="worker", round_no=round_no)
        proc.tr_before = before
        aborted = sessions.finish(proc, "worker", round_no, {"cause": cause} if round_no > 1 else None)
        if getattr(proc, "tr_substituted", False):
            taken = take_back(t["id"], run, wt_repos, before)
            for line in taken:
                print(line, flush=True)
            aborted = "; ".join([aborted] + taken)
        if aborted:
            break
        res = load_json(os.path.join(run, "result.json")) or res
        if res.get("status") == "blocked":
            break
        wip = [name for name, _, path in wt_repos if dirty(path, project, c)]
        if wip:
            problems, cause = ["uncommitted changes in " + ", ".join(wip)], ["none"]
            continue
        restore_verdicts(run, round_no, kept)
        if round_no == 1:
            keep_diff(os.path.join(run, "round1.patch"), wt_repos, main)
        while True:
            ptr["checklists"] = areas(wt_repos, main)
            problems, findings, crit, failed, aborted = sessions.check(CHECK.format(round=round_no, **ptr), round_no, kept,
                                                                       checkers, wt_repos, wanted, ptr["bases"])
            if aborted:
                break
            cause = round_cause(problems, findings, failed)
            if problems and not rechecked and checker_failure(problems, failed):
                rechecked = True
                print("Re-check in round %d without a worker round: %s" % (round_no, "; ".join(problems)), flush=True)
                continue
            break
        if aborted or not problems:
            break

    if aborted:
        outcome, code, problems = "aborted", 5, ["Session aborted: " + aborted]
    elif res.get("status") == "blocked":
        outcome, code = "blocked", 2
        ctx["blocked_by"] = "preflight" if unprovable else "worker-blocked"
    elif not problems:
        outcome, code = "done", 0
    else:
        outcome, code = "not passed", 3
    status = {0: "checked", 2: "blocked", 3: "failed", 5: "open"}[code]
    commits = [git(path, "rev-parse", "--short", "HEAD") for _, _, path in wt_repos]
    if code == 0:
        note_judged(run, t, {name: path for name, _, path in wt_repos})
    requested, merge_failed = markers_first(
        merge_sequence(c, [r for r in repos if requests_merge(r[1])]), {name: git(wt, "rev-parse", "HEAD") for name, wt in wt_of.items()},
        main), False
    if code == 0 and not a.no_merge and requested:
        use_reads_log(project)
        try:
            open_merge_requests(run, requested, wt_of, main, branch, merge_message(t, res))
            outcome, status = "merge requested", WAITING_MERGE
        except MergeFailed as e:
            outcome, code, status, problems, merge_failed = "not passed", 3, "failed", [str(e)], True
    elif code == 0 and not a.no_merge:
        message = merge_message(t, res)
        merged = []
        for name, cfg, path in repos:
            sha, problem, gate_note = locked_merge(project, name, t["id"], path, wt_of[name], main, branch, message,
                                                    cfg.get("check"), note=lambda state, waits: note_event(run, state, round_no, waits))
            if gate_note:
                gate_notes.append("Merge gate %s: %s" % (name, gate_note))
            if problem:
                outcome, code, status, problems = "not passed", 3, "failed", [name + ": " + problem]
                break
            merged.append(sha)
        else:
            commits, status = merged, DONE
            if any(cfg.get("pipeline", True) is not False for _, cfg, _ in repos):
                outcome, status = "merged", WAITING
            else:
                gate_notes += ["Pipeline gate %s: no pipeline (contract)" % name for name, _, _ in repos]
    tot = sessions.total
    note = "; ".join(problems) if aborted or merge_failed else res.get("summary") or "; ".join(problems)
    extra = [os.path.relpath(t["path"], project)] if status == DONE else []
    for f in (note_leftovers(project, c, t, res), note_decisions(project, c, t, res),
              defer_proof(project, c, t) if status == DONE else None):
        if f:
            extra.append(f)
    close_run(project, c, t, run, status, worker, round_no, commits, note, extra, minutes=(time.time() - started) // 60, unreported_cost=tot.get("unreported_cost", False))
    note_event(run, DONE if status == DONE else status, round_no, "none" if status == DONE else "master")
    for lock in locks:
        lock.release()

    sev = [f.get("severity") for f in findings]
    print("TICKET %s: %s (%s)" % (t["id"], outcome.upper(), status))
    spent = (load_json(os.path.join(run, "status.json")) or {}).get("usd") or 0
    if over_budget(c, t.get("effort"), spent):
        print("OVERRUN %s: $%.2f spent, more than %s times the budget $%.2f of effort %s; decide anew" % (
            t["id"], spent, c["overrun_factor"], c["budget_usd"][t["effort"]], t["effort"]))
    print("Model %s, rounds %d of %d, turns %d, %d min, %s" % (
        worker, round_no, MAX_ROUNDS, tot.get("turns", 0), (time.time() - started) // 60,
        cost_label(tot.get("usd"), tot.get("unreported_cost"))))
    print("Tokens: input %d, cache new %d, cache read %d, output %d" % tuple(tot.get(k, 0) for k in TOKEN_KEYS))
    print("Acceptance %d of %d, review %d blocker, %d major, %d minor, commit %s" % (
        len(crit) - len(failed), len(crit), sev.count("blocker"), sev.count("major"), sev.count("minor"),
        " ".join(commits)))
    for line in gate_notes:
        print(line)
    if code != 0 and problems:
        print("Open: " + "; ".join(problems))
    if res.get("summary"):
        print("Summary: " + " ".join(str(res["summary"]).split())[:300])
    if res.get("leftovers"):
        print("Leftovers: %d, see docs/workflow/leftovers.md" % len(res["leftovers"]))
    if split_decisions(res)[0]:
        print("Changelog: %d, see docs/workflow/changelog.md" % len(split_decisions(res)[0]))
    for f in [f for f in findings if f.get("severity") in ("blocker", "major")][:5]:
        print("- [%s] %s:%s %s" % (f.get("severity"), f.get("file"), f.get("line"), str(f.get("problem"))[:160]))
    if code == 2 and os.path.isfile(os.path.join(run, "blocker.md")):
        print("Blocker: " + os.path.join(run, "blocker.md"))
    wait_for_reset(sessions, aborted)
    if status == WAITING_MERGE:
        take_up_merge(project, c, t)
    sys.exit(code)


GITLAB_READS = os.path.join(".agentic-run", "gitlab-reads.jsonl")
reads_log = None


def use_reads_log(project):
    global reads_log
    reads_log = os.path.join(project, GITLAB_READS)


def read_failure(url, returncode, status, body):
    """The line of a failed GitLab read: the call without its token (the token goes through standard input, never into the
    call), and the kind: timeout, no connection, or the status code with the first 200 characters of the body."""
    line = {"time": stamp(), "call": url}
    if returncode == 0:
        return dict(line, kind="status", status=int(status), body=" ".join(body.split())[:200])
    return dict(line, kind="timeout" if returncode == 28 else "no connection")


def note_read_succeeded():
    """The next read that succeeds closes the open failure: the seconds since the first failure after the last success."""
    first = None
    for entry in (read_jsonl(reads_log) if reads_log else None) or []:
        first = (first or entry["time"]) if "kind" in entry else None
    if first:
        now = stamp()
        seconds = (datetime.datetime.fromisoformat(now) - datetime.datetime.fromisoformat(first)).total_seconds()
        append_record(reads_log, {"time": now, "recovered_after_seconds": int(seconds)})


def gitlab_call(url, method="GET", data=None):
    """One call to the GitLab API with the token of this moment, which a rotation may have replaced since the last one.
    The token goes on standard input into the header, never into an argument; a write sends its JSON body as an
    argument. Returns the finished curl process, the body and status of the answer, and its Retry-After header."""
    token = read_token() or die("No GitLab token in the entry %s of the Keychain or the Secret Service" % KEYCHAIN_SERVICE, 4)
    header, args, seconds = "PRIVATE-TOKEN: %s\n" % token, [], READ_SECONDS
    if method != "GET":
        seconds = WRITE_SECONDS
        header += "Content-Type: application/json\n"
        args = ["-X", method, "--data-binary", json.dumps(data)]
    r = subprocess.run(["curl", "-sS", "--max-time", str(seconds), "-H", "@-", "-w", "\n%{http_code} %header{retry-after}"] + args + [url],
                       input=header, capture_output=True, text=True)
    body, _, answered = r.stdout.rpartition("\n")
    status, _, retry_after = answered.partition(" ")
    return r, body, status, retry_after.strip()


def gitlab_read(url, retry_minutes=GITLAB_RETRY_MINUTES):
    """The body of one GitLab API read, which is idempotent. A read GitLab answers with 500 or above or that times out is
    asked READ_ATTEMPTS times at most, within 60 seconds in all. One without a connection is asked again every
    POLL_SECONDS until `retry_minutes` have passed (cause no-answer). Any other answer ends the command at once; a
    429 names the wait GitLab asks for."""
    deadline, unanswered = time.time() + retry_minutes * 60, 0
    while True:
        r, body, status, retry_after = gitlab_call(url)
        if r.returncode == 0 and status.startswith("2"):
            note_read_succeeded()
            return body
        if reads_log:
            append_record(reads_log, read_failure(url, r.returncode, status, body))
        failure = r.stderr.strip() or "HTTP %s %s" % (status, " ".join(body.split())[:200])
        if r.returncode == 0 and not status.startswith("5"):
            wait = "; GitLab asks to retry after %s s" % retry_after if status == "429" and retry_after else ""
            die("GitLab call failed (%s): %s%s" % (url, failure[:300], wait), 1)
        pause = POLL_SECONDS
        if r.returncode in (0, CURL_TIMEOUT):
            unanswered, pause = unanswered + 1, READ_PAUSE_SECONDS
            if unanswered >= READ_ATTEMPTS:
                die("GitLab call failed (%s): %s" % (url, failure[:300]), 1, "" if r.returncode == 0 else "no-answer")
        elif time.time() >= deadline:
            die("GitLab call failed for %d min (%s): %s" % (retry_minutes, url, failure[:300]), 1, "no-answer")
        print("GitLab read failed, again in %d s: %s" % (pause, failure[:300]), file=sys.stderr, flush=True)
        time.sleep(pause)


def gitlab_get(url, retry_minutes=GITLAB_RETRY_MINUTES):
    try:
        return json.loads(gitlab_read(url, retry_minutes))
    except ValueError:
        die("GitLab answered no JSON for %s" % url, 1)


class MergeFailed(Exception):
    """GitLab does not merge the ticket, or merged what was not reviewed; the text is the note of the failed ticket."""


class LostPlace(MergeFailed):
    """GitLab does not merge the ticket only because its branch fell behind or its auto-merge is gone: the merge request
    is still opened on the reviewed commit and no pipeline of it failed."""


class GitLabRefused(MergeFailed):
    """A write GitLab answered with a status other than 2xx; `status` is that status."""

    def __init__(self, text, status):
        super().__init__(text)
        self.status = status


class SessionAborted(Exception):
    """A session of the merge step aborted, which says nothing about the ticket; the text is the session's message,
    `sessions` the Sessions it ran in."""

    def __init__(self, message, sessions):
        super().__init__(message)
        self.sessions = sessions


def gitlab_write(method, url, data):
    """One write to the GitLab API and its JSON answer. A write is not repeated: one that fails raises MergeFailed with
    GitLab's answer, and the ticket ends with it."""
    r, body, status, _ = gitlab_call(url, method, data)
    if r.returncode == 0 and status.startswith("2"):
        try:
            return json.loads(body)
        except ValueError:
            pass
    raise GitLabRefused("GitLab refused %s %s: %s" % (method, url, (r.stderr.strip() or "HTTP %s %s" % (
        status, " ".join(body.split())))[:200]), status)


def gitlab_hosts():
    """The hosts the token may go to: only from the global defaults, never from a project contract a ticket can change."""
    try:
        with open(DEFAULTS) as f:
            hosts = json.load(f).get("gitlab_hosts")
    except (OSError, ValueError, AttributeError):
        hosts = None
    return hosts if isinstance(hosts, list) else ["gitlab.com"]


def gitlab_api_problem(name, cfg):
    """Why the token may not go to the GitLab project of the repo; '' when it may."""
    m = GITLAB_REMOTE.match(cfg.get("push_url", ""))
    if not m:
        return "Repo %s: no push_url names its GitLab project; a repo without a pipeline needs \"pipeline\": false" % name
    if m.group(1) not in gitlab_hosts():
        return "Repo %s: push_url host %s is not in gitlab_hosts of the global defaults; the token goes nowhere else" % (name, m.group(1))
    return ""


def gitlab_api(name, cfg):
    problem = gitlab_api_problem(name, cfg)
    if problem:
        die(problem, 4)
    m = GITLAB_REMOTE.match(cfg["push_url"])
    return "https://%s/api/v4/projects/%s" % (m.group(1), urllib.parse.quote(m.group(2), safe=""))


def pushed_commit(name, path, short, main):
    """The tip of origin/<main> when it contains the merged commit of the ticket: the commit the push started."""
    full = git(path, "rev-parse", "--verify", "-q", short + "^{commit}", check=False)
    tip = git(path, "rev-parse", "--verify", "-q", "refs/remotes/origin/" + main, check=False)
    if not full or not tip or subprocess.run(["git", "-C", path, "merge-base", "--is-ancestor", full, tip]).returncode:
        die("Repo %s: origin/%s does not contain %s; push first" % (name, main, short), 4)
    return tip


def jobs_verdict(ran, jobs, ordered):
    """'' when every named job ended success, and those of the contract in their order; else what is wrong. `ran` holds the
    jobs of the pipeline by name."""
    for name in jobs:
        if (ran.get(name) or {}).get("status") != "success":
            return "job %s %s" % (name, ran[name].get("status") if name in ran else "missing")
    for first, then in zip(ordered, ordered[1:]):
        ended, began = ran[first].get("finished_at"), ran[then].get("started_at")
        if not (ended and began and began >= ended):
            return "job %s started before %s ended" % (then, first)
    return ""


def pipeline_verdict(api, sha, main, jobs, ordered):
    """('wait' | 'red' | 'green', text, pipeline) for the newest pipeline of the pushed commit on the main branch; the
    pipeline is None while there is none."""
    found = gitlab_get("%s/pipelines?sha=%s&ref=%s&order_by=id&sort=desc&per_page=1" % (
        api, sha, urllib.parse.quote(main, safe="")))
    if not found:
        return "wait", "no pipeline yet", None
    p = found[0]
    text = "pipeline %s %s %s" % (p.get("id"), p.get("status"), p.get("web_url", ""))
    if p.get("status") in RUNNING_PIPELINE:
        return "wait", text, p
    if p.get("status") != "success" or not jobs:
        return "red" if p.get("status") != "success" else "green", text, p
    ran = {j.get("name"): j for j in gitlab_get("%s/pipelines/%s/jobs?per_page=100" % (api, p["id"]))}
    p = dict(p, jobs=[{key: ran[name].get(key) for key in ("name", "id", "status", "finished_at")} for name in jobs if name in ran])
    wrong = jobs_verdict(ran, jobs, ordered)
    return ("red", "%s in %s" % (wrong, text), p) if wrong else ("green", text, p)


def gitlab_time(text):
    return datetime.datetime.fromisoformat(text.replace("Z", "+00:00"))


def pipeline_record(repo, p):
    """What the gate keeps of a pipeline it read: its duration from creation to its last update, which holds the time it
    queued, as the list of pipelines gives no other, and the jobs it named and read, each with its ID."""
    created, updated = p.get("created_at"), p.get("updated_at")
    seconds = int((gitlab_time(updated) - gitlab_time(created)).total_seconds()) if created and updated else None
    return dict({"repo": repo, "id": p.get("id"), "status": p.get("status"), "seconds": seconds},
                **({"jobs": p["jobs"]} if "jobs" in p else {}))


def push_line(pushes, merge_pushes, branch):
    """The line `Push:` of the task. A repo merged through a merge request needs its final state on the remote: GitLab
    opens the merge request from the remote ticket branch and the script sets auto-merge only on the reviewed commit."""
    parts = (["the worker, in every round after its last commit and before it stops, always with " + " and ".join(
        merge_pushes) + ": the script opens the merge request from %s on the remote and refuses it when its head is not "
        "the final commit" % branch] if merge_pushes else []) + (
        ["only the worker, only when the ticket or the brief asks for it, only with " + " or ".join(pushes)]
        if pushes else [])
    return "; ".join(parts) or "not possible, no repo of this ticket has push_url in the contract"


def requests_merge(cfg):
    return cfg.get("merge") == "request"


def merge_message(t, res):
    text = str(res.get("commit") or t.get("title", ""))
    return "%s: %s" % (t["id"], re.sub(r"^%s\s*:\s*" % re.escape(t["id"]), "", text))


def recorded_merges(run, kind="merges"):
    """The merge requests of a run as status.json holds them, per repo: under `merges` those of the ticket (reviewed
    commit, iid, address, the default branch before the merge as `base`, merged commit), under `reverts` those of its
    revert (the reverting commit as `sha`, iid, address, merged commit)."""
    return (load_json(os.path.join(run, "status.json")) or {}).get(kind) or {}


def note_merge(run, name, kind="merges", **fields):
    merges = recorded_merges(run, kind)
    amend_status(run, **{kind: dict(merges, **{name: dict(merges.get(name, {}), **fields)})})


def note_auto_merge(run, name, kind, answer):
    """Records that the script set auto-merge on the merge request, from GitLab's answer to the PUT that did: always
    `auto_merge`, and `at_once` when that answer shows no auto-merge held because the merge request could merge at once."""
    note_merge(run, name, kind, auto_merge=True, at_once=not answer.get("merge_when_pipeline_succeeds"))


def begin_revert_record(run, name, sha):
    """A fresh record of the revert of repo `name`, bound to the merge it reverts (`of`): what an earlier revert of the
    ticket left there (address, merged commit) is not the state of this one."""
    reverts = recorded_merges(run, "reverts")
    amend_status(run, reverts=dict(reverts, **{name: {"sha": sha, "of": recorded_merges(run)[name].get("merged")}}))


def taken_back(run):
    """The repos whose current merge a revert has merged: the record of a revert counts only for the merge it names."""
    return reverted(load_json(os.path.join(run, "status.json")) or {})


def reverted(st):
    """taken_back of the status record `st`."""
    merges = st.get("merges") or {}
    return {name: r for name, r in (st.get("reverts") or {}).items() if isinstance(r, dict)
            and r.get("merged") and r.get("merged") == r.get("sha") and r.get("of") == (merges.get(name) or {}).get("merged")}


def forget_auto_merge(run, name, kind):
    merges = recorded_merges(run, kind)
    amend_status(run, **{kind: dict(merges, **{name: {k: v for k, v in merges[name].items() if k not in ("auto_merge", "at_once")}})})


def merge_request_url(name, cfg, iid):
    return "%s/merge_requests/%s" % (gitlab_api(name, cfg), iid)


def markers_first(sequence, heads, main):
    """The merge order of a ticket with every repo first whose branch holds nothing but markers for another repo of the
    ticket. A marker is a file `.<repo>/<slug>`: it makes the pipeline read the ticket branch of that repo, which the
    merge of that repo deletes. `heads` names the commit of each repo still to merge; the files are those it adds to the
    default branch, local or fetched, read from the objects, as the worktree of a merged repo is gone."""
    def only_marks(name, path):
        if name not in heads:
            return False
        held = [git(path, "rev-parse", "--verify", "-q", ref, check=False) for ref in (main, "refs/remotes/origin/" + main)]
        with borrowed(path) as clean:
            base = git(clean, "merge-base", heads[name], *filter(None, held))
            changed = git(clean, "diff", "--name-only", base, heads[name]).splitlines()
        others = tuple(".%s/" % other for other, _, _ in sequence if other != name)
        return bool(changed and others) and all(file.startswith(others) for file in changed)

    return sorted(sequence, key=lambda repo: not only_marks(repo[0], repo[2]))


def merge_sequence(c, requested):
    """The merge requests of a ticket in the order they merge: the repos of `merge_order` in its order, producers before
    consumers, then the others in the order of `repos` in the contract."""
    order = c.get("merge_order", [])
    order = order + [name for name in c["repos"] if name not in order]
    return sorted(requested, key=lambda r: order.index(r[0]))


def open_merge_requests(run, requested, wt_of, main, branch, title):
    """After clean verdicts, for the repos in the order they merge: per repo with a commit of its own, its head is recorded
    as the reviewed commit and its merge request opened from the ticket branch, fast-forward only (no squash) and the
    branch removed after the merge; the one an earlier start opened is taken while it is still open. MergeFailed when the
    head of a remote ticket branch is not the reviewed commit. A repo without a commit of its own gets none and counts as
    merged. Auto-merge is set later, in the merge step of each repo."""
    earlier, nothing = recorded_merges(run), []
    amend_status(run, merges={}, nothing_to_merge=nothing)
    for name, cfg, _ in requested:
        if git(wt_of[name], "rev-list", "--count", main + "..HEAD") == "0":
            print("Merge request %s: no commit of its own, nothing to merge" % name)
            nothing.append(name)
            amend_status(run, nothing_to_merge=nothing)
            continue
        reviewed = git(wt_of[name], "rev-parse", "HEAD")
        note_merge(run, name, reviewed=reviewed)
        mr = open_merge_request(name, cfg, earlier.get(name, {}).get("iid"), reviewed, {
            "source_branch": branch, "target_branch": main, "title": title, "squash": False, "remove_source_branch": True})
        note_merge(run, name, iid=mr.get("iid"), url=mr.get("web_url"))
        if mr.get("sha") != reviewed:
            raise MergeFailed("%s: the remote ticket branch holds %s, the checkers judged %s; no auto-merge on %s" % (
                name, str(mr.get("sha"))[:12], reviewed[:12], mr.get("web_url")))


def open_merge_request(name, cfg, iid, reviewed, body):
    """The merge request of an earlier start while it is open, as soon as GitLab shows the pushed head on it; else a new
    one."""
    if iid:
        mr = gitlab_get(merge_request_url(name, cfg, iid))
        if mr.get("state") == "opened":
            return shown_head(merge_request_url(name, cfg, iid), mr, reviewed, time.time() + GITLAB_RETRY_MINUTES * 60)
    return gitlab_write("POST", gitlab_api(name, cfg) + "/merge_requests", body)


def shown_head(url, mr, sha, deadline):
    """The merge request once GitLab shows `sha` as its head with the pipeline of that head, which it does a moment after
    a push; asked every POLL_SECONDS until the deadline, then the last answer."""
    while mr.get("sha") != sha or (mr.get("head_pipeline") or {}).get("sha") != sha:
        if time.time() >= deadline:
            return mr
        time.sleep(POLL_SECONDS)
        mr = gitlab_get(url)
    return mr


class UnreviewedMerge(MergeFailed):
    """GitLab merged another commit than the reviewed one; the text says what the script's revert of it did."""


NPM_DEPENDENCY_KEYS = ("dependencies", "devDependencies", "peerDependencies", "optionalDependencies")
MAVEN_PLACEHOLDER = re.compile(r"\$\{([^}]+)\}")
MAVEN_PROPERTY_LEVELS, MAVEN_VERSION_CHARS = 10, 256


class PomReader(HTMLParser):
    """The `properties` of the project and every `dependency` of a pom.xml, each with its child elements as text. Read by
    html.parser, which lowercases names, so that no compiled XML parser is needed; a pom is not validated. Fails closed:
    no element holds raw text (html.parser would otherwise swallow the content of script, style, textarea and title, and
    a mode it enters on its own, as for plaintext, raises ValueError), the
    text of an element is the sum of its pieces (a comment may split it), and CDATA raises ValueError."""

    CDATA_CONTENT_ELEMENTS = ()
    RCDATA_CONTENT_ELEMENTS = ()

    def __init__(self):
        super().__init__()
        self.path, self.properties, self.dependencies = [], {}, []

    def handle_starttag(self, tag, attrs):
        self.path.append(tag)
        if tag == "dependency":
            self.dependencies.append({})

    def handle_endtag(self, tag):
        if tag in self.path:
            while self.path.pop() != tag:
                pass

    def handle_data(self, data):
        if len(self.path) > 1 and self.path[-2] == "dependency":
            fields, key = self.dependencies[-1], self.path[-1]
        elif len(self.path) == 3 and self.path[:2] == ["project", "properties"]:
            fields, key = self.properties, self.path[-1]
        else:
            return
        fields[key] = fields.get(key, "") + data

    def set_cdata_mode(self, *args, **kwargs):
        raise ValueError("the pom holds an element the reader would take as raw text up to the end of the file")

    def unknown_decl(self, data):
        raise ValueError("the pom holds a declaration the script does not read: <![%s]>" % data[:40])

    def handle_comment(self, data):
        if data.startswith("[CDATA["):
            self.unknown_decl(data)


def resolved_version(version, properties):
    """A Maven version with its `${property}` placeholders replaced by the value the properties of the pom give, level by
    level for at most MAVEN_PROPERTY_LEVELS levels and MAVEN_VERSION_CHARS characters. ValueError when a placeholder is
    left other than ${project.version}, the own version of the project: a circle, a chain of doubling values, or a
    property the script does not read (of a profile or a parent pom). Such a version cannot be judged."""
    for _ in range(MAVEN_PROPERTY_LEVELS):
        replaced = MAVEN_PLACEHOLDER.sub(lambda m: properties.get(m.group(1).lower(), m.group(0)), version)
        if replaced == version or len(replaced) > MAVEN_VERSION_CHARS:
            break
        version = replaced
    if any(m.group(1).lower() != "project.version" for m in MAVEN_PLACEHOLDER.finditer(version)):
        raise ValueError("the version %s does not resolve to a value" % version[:MAVEN_VERSION_CHARS])
    return version


def snapshots_of_pom(text):
    """`group:artifact version` of every dependency and every entry of dependencyManagement of a pom whose version, with
    its properties resolved, ends in -SNAPSHOT; the own version of the project is none."""
    pom = PomReader()
    pom.feed(text)
    pom.close()
    properties = {name: value.strip() for name, value in pom.properties.items()}
    found = []
    for fields in pom.dependencies:
        version = resolved_version(fields.get("version", "").strip(), properties)
        if version.endswith("-SNAPSHOT"):
            found.append("%s:%s %s" % (fields.get("groupid", "").strip(), fields.get("artifactid", "").strip(), version))
    return found


def snapshots_of_package_json(text):
    """`name version` of every dependency of a package.json, of every kind, whose version holds SNAPSHOT."""
    data = json.loads(text)
    return ["%s %s" % (name, version) for key in NPM_DEPENDENCY_KEYS for name, version in (data.get(key) or {}).items()
            if "SNAPSHOT" in str(version)]


def locked_entries(dependencies):
    for name, entry in dependencies.items():
        yield name, entry.get("version", "")
        yield from locked_entries(entry.get("dependencies") or {})


def snapshots_of_package_lock(text):
    """`name version` of every locked package of a package-lock.json, of both lockfile layouts, whose version holds
    SNAPSHOT; the entry of the project itself is none."""
    data = json.loads(text)
    entries = [(key.rpartition("node_modules/")[2], entry.get("version", "")) for key, entry in (data.get("packages") or {}).items()
               if "node_modules/" in key]
    return list(dict.fromkeys("%s %s" % entry for entry in entries + list(locked_entries(data.get("dependencies") or {}))
                              if "SNAPSHOT" in str(entry[1])))


SNAPSHOT_READERS = {"pom.xml": snapshots_of_pom, "package.json": snapshots_of_package_json,
                    "package-lock.json": snapshots_of_package_lock}


def hold_for_snapshot(name, wt, reviewed):
    """Raises MergeFailed naming repo, file and dependency when the pom.xml, package.json or package-lock.json at the root
    of the reviewed commit holds a dependency on a snapshot (Maven: a version that ends in -SNAPSHOT, through a property
    too; npm: a version that holds SNAPSHOT), or one of them cannot be read: such a branch gets no auto-merge, as it
    would merge with its snapshot and only the pipeline of the default branch would fail. Reads the commit, not the
    worktree."""
    held = []
    with borrowed(wt) as clean:
        failed, listed = clean_git(clean, "ls-tree", "--name-only", reviewed, "--", *SNAPSHOT_READERS)
        if failed:
            raise MergeFailed("%s: the files of %s cannot be listed: %s; no auto-merge" % (name, reviewed[:12], failed))
        for file in listed.split():
            failed, text = clean_git(clean, "cat-file", "blob", "%s:%s" % (reviewed, file))
            if failed:
                raise MergeFailed("%s: %s of %s cannot be read: %s; no auto-merge" % (name, file, reviewed[:12], failed))
            try:
                held += ["%s: %s holds the snapshot dependency %s" % (name, file, dependency)
                         for dependency in SNAPSHOT_READERS[file](text)]
            except (ValueError, AttributeError, TypeError, RecursionError) as e:
                raise MergeFailed("%s: %s of %s cannot be parsed: %s; no auto-merge" % (name, file, reviewed[:12], e)) from e
    if held:
        raise MergeFailed("; ".join(held) + "; no auto-merge on it or on a repo after it, the commit that moves it to the fixed "
                          "version runs acceptance and review again")


def merge_step(project, c, t, run, repo, wt_of, rounds):
    """The merge step of one repo of the ticket: under its merge locks, on a default branch whose newest pipeline did not
    fail (a fix ticket excepted), after the promotions into it ended, the ticket branch brought onto the default branch of
    the remote, auto-merge set on the reviewed commit, the merge awaited and compared. True when merged (or nothing to
    merge), False when a wait reached the deadline of merge_minutes, after auto-merge was cancelled; MergeFailed when
    GitLab does not merge it or the branch cannot be brought onto the default branch, UnreviewedMerge when GitLab merged
    another commit, which is then reverted; exit 4 on a red default branch, 3 when the cancel at the deadline is refused."""
    name, cfg, _ = repo
    record = recorded_merges(run).get(name)
    if not record or record.get("merged") == record["reviewed"]:
        return True
    if record.get("merged"):
        raise UnreviewedMerge(unreviewed_line(name, record, unended_revert(run, name)))
    if "auto_merge" not in record:
        hold_for_snapshot(name, wt_of[name], record["reviewed"])
    main = c.get("main_branch", "main")
    deadline = time.time() + float(c.get("merge_minutes", MERGE_MINUTES)) * 60
    locks = merge_locks(project, c, name, t["id"], deadline, lambda waits: note_event(run, "waiting-for-lock", rounds, waits))
    if locks is None:
        return False
    try:
        record = without_lost_auto_merge(run, name, cfg)
        if "auto_merge" not in record:
            if not promotions_ended(run, c, name, cfg, main, deadline):
                return False
            red = "" if is_fix(t) else red_default_branch(name, cfg, main, deadline)
            if red is None:
                return False
            if red:
                die("Merge step %s: the newest pipeline of %s, %s, failed; no merge step opens there until a revert or a "
                    "fix ticket (title `Fix:`) merged" % (name, main, red), 4, "red-default-branch", [name])
            if not onto_default_branch(project, c, t, run, repo, wt_of, rounds):
                return False
        try:
            if "auto_merge" not in record and not arm(run, name, cfg, main, deadline):
                return False
            merged = await_merge(run, name, cfg, main, deadline)
        except LostPlace as e:
            raise MergeFailed("; ".join(filter(None, [str(e), give_up_place(run, name, cfg)]))) from e
        except MergeFailed as e:
            raise MergeFailed("; ".join(filter(None, [str(e), disarmed(name, cfg, record["iid"])]))) from e
        except BaseException:
            disarm_after_error(run, name, cfg)
            raise
        if not merged:
            disarm_at_deadline(run, name, cfg, "merges")
            return False
        problems = compare_merged(run, [repo], main)
        record = recorded_merges(run)[name]
        if record.get("merged") not in (None, record["reviewed"]):
            raise UnreviewedMerge(unreviewed_line(name, record, revert_unreviewed(c, t, run, repo)))
        if problems:
            raise MergeFailed("; ".join(problems))
        return True
    finally:
        for lock in locks:
            lock.release()


def unreviewed_line(name, record, revert):
    return "%s: GitLab merged %s, the checkers judged %s; %s" % (name, record["merged"][:12], record["reviewed"][:12], revert)


def unended_revert(run, name):
    """What the revert of an unreviewed merge left when a command ended inside it, read from its record; a record of an
    earlier merge is not read."""
    done = recorded_merges(run, "reverts").get(name, {})
    if name in taken_back(run):
        return "revert %s merged" % done.get("url")
    started = done.get("of") == recorded_merges(run).get(name, {}).get("merged")
    return "the revert of the script did not end%s; take it back by hand" % (": " + done["url"] if started and done.get("url") else "")


def red_default_branch(name, cfg, main, deadline):
    """The newest pipeline of the default branch, once it ended, as `<id> <address>` when it failed; '' when it did not or
    the branch has none; None at the deadline. Asked every POLL_SECONDS while it has not ended, and while it is not of the
    head (GitLab creates the pipeline of a merge a moment after it), the latter no longer than PIPELINE_APPEARS_SECONDS:
    a head GitLab runs no pipeline for (`[skip ci]`, workflow rules) gets none."""
    api, first = gitlab_api(name, cfg), time.time()
    while True:
        found = gitlab_get("%s/pipelines?ref=%s&order_by=id&sort=desc&per_page=1" % (api, urllib.parse.quote(main, safe="")))
        newest = found[0] if found else {}
        if not newest:
            return ""
        ended = newest.get("status") in ENDED_PIPELINE
        if ended and (newest.get("sha") == default_head(api, main) or time.time() - first >= PIPELINE_APPEARS_SECONDS):
            return "%s %s" % (newest.get("id"), newest.get("web_url", "")) if newest.get("status") == "failed" else ""
        if time.time() >= deadline:
            return None
        print("Merge step %s: waits for %s" % (name, "pipeline %s %s %s of %s" % (
            newest.get("id"), newest.get("status"), newest.get("web_url", ""), main) if not ended else
            "the pipeline of the head of %s" % main), flush=True)
        time.sleep(POLL_SECONDS)


def disarm_at_deadline(run, name, cfg, kind):
    """A merge step that reaches its deadline takes back the auto-merge it set, before its merge locks end, so GitLab
    merges nothing outside them; the record forgets it and the next `start` sets it again. A merge request GitLab merged
    or merges right now keeps `auto_merge` in the record, so the next `start` awaits and compares it. What was done, as
    one line. Exit 3 naming the merge request when GitLab refuses the cancel: it may still merge, and the record keeps
    `auto_merge`."""
    record = recorded_merges(run, kind)[name]
    try:
        cancelled = cancel_auto_merge(name, cfg, record["iid"])
    except MergeFailed as e:
        die("Merge step %s: at the deadline the cancel of auto-merge on %s was refused, it may still merge: %s" % (
            name, record.get("url"), e), 3, "cancel-refused", [name])
    state = "" if cancelled == CANCELLED else gitlab_get(merge_request_url(name, cfg, record["iid"])).get("state")
    if state in ("merged", "locked"):
        return "GitLab shows it %s" % state
    forget_auto_merge(run, name, kind)
    return "auto-merge %s" % cancelled


def without_lost_auto_merge(run, name, cfg):
    """The record of the merge request. Auto-merge an earlier command set and GitLab no longer holds, as after a hand took it
    off, is forgotten while the merge request needs nothing else, so this merge step sets it again."""
    record = recorded_merges(run)[name]
    if record.get("auto_merge") and not record.get("at_once"):
        mr = gitlab_get(merge_request_url(name, cfg, record["iid"]))
        if not holds_auto_merge(mr) and only_lost_its_place(mr, record):
            forget_auto_merge(run, name, "merges")
    return recorded_merges(run)[name]


def release_for_a_round(run, repos):
    """Before a worker changes a ticket no merge request of it may still merge: auto-merge the record holds is taken back.
    Exit 4 when that fails or GitLab merged it."""
    for name, cfg, _ in repos:
        record = recorded_merges(run).get(name, {})
        if not record.get("auto_merge") or record.get("merged"):
            continue
        try:
            outcome = cancel_auto_merge(name, cfg, record["iid"])
        except MergeFailed as e:
            die("The auto-merge of %s is not taken back, GitLab may still merge it: %s" % (record.get("url"), e), 4,
                "cancel-refused", [name])
        state = "" if outcome == CANCELLED else gitlab_get(merge_request_url(name, cfg, record["iid"])).get("state")
        if state in ("merged", "locked"):
            die("GitLab shows %s %s: set the ticket back to %s with `record` and start it again, no round before that" % (
                record.get("url"), state, WAITING_MERGE), 4, "merged-meanwhile", [name])
        forget_auto_merge(run, name, "merges")


def give_up_place(run, name, cfg):
    """Takes auto-merge back from a merge request that only lost its place (LostPlace) and records the commit it stands
    on as `lost_place`, so the next `start` takes the ticket up in the merge step. What was done, as `disarmed` says it;
    a cancel that fails leaves the record as it is."""
    record = recorded_merges(run)[name]
    try:
        outcome = cancel_auto_merge(name, cfg, record["iid"])
    except MergeFailed as e:
        return "auto-merge of !%s may still merge, its cancel failed: %s" % (record["iid"], e)
    forget_auto_merge(run, name, "merges")
    note_merge(run, name, lost_place=record["reviewed"])
    return "" if outcome == NOT_SET else "auto-merge of !%s %s" % (record["iid"], outcome)


def disarm_after_error(run, name, cfg):
    """A merge step that ends by an error or a stop after it set auto-merge takes it back, once, before its merge locks end. The
    ticket stays in waiting-for-merge with what was done as its note. Where GitLab merged it, merges it right now or
    cannot be asked, the record keeps `auto_merge`: the next `start` awaits the merge, and no other run merges into the
    repo meanwhile (running_promotion)."""
    record = recorded_merges(run)[name]
    if not record.get("auto_merge"):
        return
    try:
        outcome = cancel_auto_merge(name, cfg, record["iid"])
        state = "" if outcome == CANCELLED else gitlab_get(merge_request_url(name, cfg, record["iid"])).get("state")
    except (MergeFailed, SystemExit) as e:
        amend_status(run, note="auto-merge of !%s may still merge, its cancel failed: %s" % (record["iid"], e))
        return
    if state in ("merged", "locked"):
        amend_status(run, note="merge step ended early, GitLab shows !%s %s" % (record["iid"], state))
        return
    forget_auto_merge(run, name, "merges")
    amend_status(run, note="merge step ended early, auto-merge of !%s %s" % (record["iid"], outcome))


def merge_locks(project, c, name, owner, deadline, waiting):
    """The locks of the merge step of a repo, taken in this order: merge-<repo>, so one merge request per repo is in its
    merge step, then merge-<other> of every repo whose `promoted_by` names it, so no merge that starts a promotion into
    that repo begins while it is in its merge step. Each is asked for every POLL_SECONDS until the deadline; `waiting` is
    told of each wait. The held locks, or None at the deadline."""
    held = []
    for lock_name in ["merge-" + name] + ["merge-" + other for other, cfg in c["repos"].items()
                                          if name in cfg.get("promoted_by", [])]:
        lock = Lock(project, lock_name)
        if not lock.acquire(owner=owner):
            waiting("lock:" + lock_name)
            while not lock.acquire(owner=owner):
                if time.time() >= deadline:
                    for other in held:
                        other.release()
                    return None
                time.sleep(POLL_SECONDS)
        held.append(lock)
    return held


def promotions_ended(run, c, name, cfg, main, deadline):
    """True once no repo of `promoted_by` may still push a promotion (running_promotion); asked every POLL_SECONDS, False
    at the deadline."""
    unpiped = {}
    while True:
        running = running_promotion(run, c, name, cfg, main, unpiped)
        if not running:
            return True
        if time.time() >= deadline:
            return False
        print("Merge step %s: waits for %s" % (name, running), flush=True)
        time.sleep(POLL_SECONDS)


def running_promotion(run, c, name, cfg, main, unpiped):
    """What may still change the default branch of repo `name` outside its merge locks, with why; '' when nothing. First a
    merge request of another run on the repo itself that kept auto-merge after its step ended by an error. Then the repos
    of `promoted_by` that may still push a promotion: one may while a merge
    request of another run is set to auto-merge on it and GitLab has not merged it yet (a merge step that reached its
    deadline released its locks, not the merge request), while the newest pipeline of its default branch has not ended,
    and while its head has no pipeline yet (a merge whose pipeline GitLab has still to create), but no longer than
    PIPELINE_APPEARS_SECONDS from the first read of that head in `unpiped`: a head GitLab runs no pipeline for (`[skip
    ci]`, workflow rules) gets none."""
    left = armed_merge(run, name, cfg)
    if left:
        return "%s: merge request %s set to auto-merge" % (name, left)
    ref = urllib.parse.quote(main, safe="")
    for other in cfg.get("promoted_by", []):
        armed = armed_merge(run, other, c["repos"][other])
        if armed:
            return "%s: merge request %s set to auto-merge" % (other, armed)
        api = gitlab_api(other, c["repos"][other])
        head = default_head(api, main)
        found = gitlab_get("%s/pipelines?ref=%s&sha=%s&order_by=id&sort=desc&per_page=1" % (api, ref, head))
        if not found and time.time() - unpiped.setdefault((other, head), time.time()) < PIPELINE_APPEARS_SECONDS:
            return "%s: no pipeline yet for %s of %s" % (other, head[:12], main)
        if not found:
            continue
        if found[0].get("status") not in ENDED_PIPELINE:
            return "%s: pipeline %s %s %s" % (other, found[0].get("id"), found[0].get("status"), found[0].get("web_url", ""))
    return ""


def armed_merge(run, name, cfg):
    """The address of a merge request of repo `name`, of a ticket or of its revert, that another run set to auto-merge and
    GitLab still may merge (opened with auto-merge, or locked while it merges); '' when none."""
    for _, st in other_runs(run):
        for kind in ("merges", "reverts"):
            record = (st.get(kind) or {}).get(name)
            if isinstance(record, dict) and record.get("auto_merge") and not record.get("merged"):
                mr = gitlab_get(merge_request_url(name, cfg, record["iid"]))
                if mr.get("state") == "locked" or (mr.get("state") == "opened" and mr.get("merge_when_pipeline_succeeds")):
                    return mr.get("web_url") or str(record["iid"])
    return ""


def other_runs(run):
    """The status.json of every other run of the project, with its ticket ID."""
    for path in sorted(glob.glob(os.path.join(os.path.dirname(run), "*", "status.json"))):
        other = os.path.basename(os.path.dirname(path))
        if other != os.path.basename(run):
            yield other, load_json(path) or {}


def default_head(api, main):
    """The head of the default branch as GitLab holds it."""
    return (gitlab_get("%s/repository/branches/%s" % (api, urllib.parse.quote(main, safe=""))).get("commit") or {}).get(
        "id") or die("GitLab names no head of %s for %s" % (main, api), 1)


def onto_default_branch(project, c, t, run, repo, wt_of, rounds):
    """A ticket branch behind the default branch of the remote is rebased onto it in its worktree and pushed under the same
    name with a lease on the reviewed commit, after acceptance and review judged the new commit, also when its patch is
    the one of before. The pushed head becomes the reviewed commit. True when the branch
    stands on the default branch; MergeFailed for a fetch that fails, a fetched default branch that is not GitLab's, a
    conflict, verdicts that are not clean or a lease that refuses, and then the worktree holds the reviewed commit again,
    the one the remote ticket branch holds, so a restart continues on it."""
    name, cfg, _ = repo
    wt, main, branch = wt_of[name], c.get("main_branch", "main"), ticket_branch(t["id"])
    reviewed = recorded_merges(run)[name]["reviewed"]
    with borrowed(wt) as clean:
        failed = fetch_main(clean, cfg, main, reviewed) or keep_main(clean, wt, main)
        if failed:
            raise MergeFailed("%s: fetch of origin/%s for the merge step failed: %s" % (name, main, failed))
        base = git(clean, "rev-parse", "refs/remotes/origin/" + main)
        if subprocess.run(["git", "-C", clean, "merge-base", "--is-ancestor", base, reviewed]).returncode == 0:
            return True
        if git(wt, "rev-parse", "HEAD") != reviewed:
            raise MergeFailed("%s: the worktree holds %s, not the reviewed %s; no rebase" % (
                name, git(wt, "rev-parse", "HEAD")[:12], reviewed[:12]))
        held = default_head(gitlab_api(name, cfg), main)
        if base != held:
            raise MergeFailed("%s: origin/%s fetched from push_url is %s, GitLab's %s is %s; no rebase onto a base GitLab "
                              "does not hold" % (name, main, base[:12], main, held[:12]))
        how, head = onto_held(clean, reviewed, held, "%s: merge origin/%s" % (t["id"], main), identity(wt))
        if not how:
            raise MergeFailed("%s: rebase onto origin/%s and merge of it failed, git says: %s. The ticket branch keeps %s "
                              "and a restart continues on it: merge origin/%s into the ticket branch, resolve, check, "
                              "commit." % (name, main, head, reviewed[:12], main))
        how = "rebased" if how == "rebased" else "merged origin/" + main
        if subprocess.run(["git", "-C", clean, "merge-base", "--is-ancestor", held, head]).returncode:
            raise MergeFailed("%s: the rebased %s does not stand on GitLab's %s %s" % (name, head[:12], main, held[:12]))
        failed = move_checkout(clean, wt, branch, head, reviewed)
        if failed:
            raise MergeFailed("%s: the worktree cannot take the %s head %s and keeps %s, git says: %s" % (
                name, how, head[:12], reviewed[:12], failed))

        @contextlib.contextmanager
        def back_to_reviewed():
            try:
                yield
            except BaseException as e:
                failed = move_checkout(clean, wt, branch, reviewed, head)
                if failed:
                    raise MergeFailed("%s; the worktree stays at %s, its return to %s failed: %s" % (
                        e, head[:12], reviewed[:12], failed)) from e
                raise

        with back_to_reviewed():
            print("Merge step %s: %s, acceptance and review run again" % (name, how), flush=True)
            problems = recheck(project, c, t, run, wt_of, rounds)
            if problems:
                raise MergeFailed("%s: after the rebase onto origin/%s the check is not clean: %s" % (
                    name, main, "; ".join(problems)))
        with stops_held():
            with back_to_reviewed():
                push_with_lease(name, cfg, wt, branch, head, reviewed)
            note_merge(run, name, reviewed=head, rebased_from=reviewed)
            note_judged(run, t, wt_of)
    return True


@contextlib.contextmanager
def stops_held():
    """SIGTERM, SIGHUP and Ctrl-C take effect after the block, each one held: what a push did and what the record says of it
    stay one step. They are noted, not masked: a program started in the block would inherit the mask. One the script
    ignores (SIGHUP under nohup) stays ignored, also for a program started in the block. Python raises them in the main
    thread only, so any other thread has nothing to hold."""
    if threading.current_thread() is not threading.main_thread():
        yield
        return
    held = []
    before = {number: signal.signal(number, lambda caught, _: held.append(caught))
              for number in STOPS if signal.getsignal(number) is not signal.SIG_IGN}
    try:
        yield
    finally:
        for number, handler in before.items():
            signal.signal(number, handler)
        for number in dict.fromkeys(held):
            signal.raise_signal(number)


def onto_held(clean, start, held, message, env):
    """Brings `start` onto `held` in a worktree of the borrowed repo `clean`, committing as `env` names: rebased, or, when
    the rebase conflicts, `held` merged into it, which keeps a resolution an earlier merge of the default branch holds (a
    rebase drops that merge commit and replays the conflict). ('rebased' or 'merged', the new head), or ('', the end of
    git's output) when both fail."""
    work = os.path.join(clean, "work")
    failed, _ = clean_git(clean, "worktree", "add", "-q", "--detach", work, start)
    if failed:
        return "", failed
    if not clean_git(work, "rebase", "-q", held, env=env)[0]:
        return "rebased", git(work, "rev-parse", "HEAD")
    clean_git(work, "rebase", "--abort")
    failed, _ = clean_git(work, "merge", "-q", "-m", message, held, env=env)
    return ("", failed) if failed else ("merged", git(work, "rev-parse", "HEAD"))


def clean_git(repo, *args, env=None, data="", seconds=None):
    """The one way the merge step and the revert run git to make a commit, a worktree or a ref, or to reach a remote: in
    `repo`, a repo `borrowed` made, a worktree or a view of one, so no setting of the project's repo or of its worktrees
    is read; without hooks and replace refs, with `env` added and `data` as its input. A call to a remote names
    `seconds` and ends after them, its process group killed, ssh included; a local call runs to its end, as a kill
    would leave a checkout half written. The output goes to files, so no pipe a child still holds keeps the wait open.
    ('' or why it failed: the end of git's output, or no answer within `seconds`; and its output). ValueError for a
    repo `borrowed` did not make."""
    if not any(part.startswith(BORROWED) for part in os.path.realpath(repo).split(os.sep)):
        raise ValueError("%s is no repo borrowed made; git runs there with the settings of the repo" % repo)
    with tempfile.TemporaryFile() as given, tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as error:
        given.write(data.encode())
        given.seek(0)
        proc = subprocess.Popen(["git", "-C", repo, "-c", "core.hooksPath=/dev/null"] + list(args), stdin=given,
                                stdout=out, stderr=error, start_new_session=True,
                                env=dict(os.environ, GIT_NO_REPLACE_OBJECTS="1", **(env or {})))
        try:
            code = proc.wait(timeout=seconds)
        except subprocess.TimeoutExpired:
            signal_group(proc.pid, signal.SIGKILL)
            proc.wait()
            return "no answer within %d s" % seconds, ""
        out.seek(0)
        error.seek(0)
        text = out.read().decode(errors="replace")
        failed = " ".join((text + error.read().decode(errors="replace")).split())[-300:] or "exit %d" % code if code else ""
        return failed, text.strip()


def common_dir(path):
    """The git directory the checkouts of the repo of `path` share: its objects, refs and settings."""
    return os.path.realpath(os.path.join(path, git(path, "rev-parse", "--git-common-dir")))


@contextlib.contextmanager
def borrowed(path):
    """An empty repo that borrows the objects of the repo of `path`: no setting, hook or replace ref of that repo, which a
    session can change, plays a part in what is read from it, made in it or sent from it. Not even the refs of that repo
    are listed, git would run `for-each-ref` there and read its settings; a fetch names the commit it starts from."""
    objects = os.path.join(common_dir(path), "objects")
    with tempfile.TemporaryDirectory(prefix=BORROWED) as tmp:
        for args in (("init", "-q", "--bare", "--template="), ("config", "core.alternateRefsCommand", "true")):
            failed, _ = clean_git(tmp, *args)
            if failed:
                die("No borrowed repo for %s: %s" % (path, failed))
        with open(os.path.join(tmp, "objects", "info", "alternates"), "w", encoding="utf-8") as f:
            f.write(objects + "\n")
        yield tmp


def identity(path):
    """The name and email the repo of `path` commits under, as the environment of a commit in a borrowed repo: two values
    read, no setting that runs."""
    name, email = (git(path, "config", key, check=False) for key in ("user.name", "user.email"))
    return {k: v for k, v in (("GIT_AUTHOR_NAME", name), ("GIT_COMMITTER_NAME", name), ("GIT_AUTHOR_EMAIL", email),
                              ("GIT_COMMITTER_EMAIL", email)) if v}


def adopt(clean, path, sha):
    """What the borrowed repo `clean` holds of `sha` and the repo of `path` lacks, written into that repo as a pack git
    made in `clean`: '' or why not."""
    counts = dict(line.split(": ") for line in git(clean, "count-objects", "-v").splitlines())
    if counts["count"] == "0" and counts["in-pack"] == "0":
        return ""
    return clean_git(clean, "pack-objects", "-q", "--revs", "--local",
                     os.path.join(common_dir(path), "objects", "pack", "pack"), data=sha + "\n")[0]


def view(clean, path):
    """A git directory in the borrowed repo `clean` that holds the refs of the repo of `path`, its local exclude file and
    borrows its objects, but none of its settings: where a ref of that repo is moved. Only moved, never deleted: a
    deletion would write the packed-refs of the view, not of the repo. MergeFailed for refs in a reftable, which the view
    does not hold."""
    common, at = common_dir(path), os.path.join(clean, "view")
    if os.path.isdir(os.path.join(common, "reftable")):
        raise MergeFailed("%s keeps its refs in a reftable; the script moves refs of the files backend only" % path)
    if not os.path.isdir(at):
        failed, _ = clean_git(clean, "init", "-q", "--bare", "--template=", at)
        if failed:
            raise MergeFailed("No view of the refs of %s: %s" % (path, failed))
        with open(os.path.join(at, "objects", "info", "alternates"), "w", encoding="utf-8") as f:
            f.write(os.path.join(common, "objects") + "\n")
        shutil.rmtree(os.path.join(at, "refs"))
        os.symlink(os.path.join(common, "refs"), os.path.join(at, "refs"))
        if os.path.exists(os.path.join(common, "packed-refs")):
            os.symlink(os.path.join(common, "packed-refs"), os.path.join(at, "packed-refs"))
        if os.path.exists(os.path.join(common, "info", "exclude")):
            os.makedirs(os.path.join(at, "info"), exist_ok=True)
            os.symlink(os.path.join(common, "info", "exclude"), os.path.join(at, "info", "exclude"))
    return at


def index_of(path):
    return git(path, "rev-parse", "--path-format=absolute", "--git-path", "index")


def at_checkout(clean, path):
    """The view of the repo of `path` with its HEAD at the commit checked out at `path`, and the environment that makes
    git read and write the index of that checkout: where its files are read or written and no setting of the repo
    runs."""
    at = view(clean, path)
    failed, _ = clean_git(at, "update-ref", "--no-deref", "HEAD", git(path, "rev-parse", "HEAD"))
    if failed:
        die("No view of the checkout %s: %s" % (path, failed))
    return at, {"GIT_INDEX_FILE": index_of(path)}


def move_checkout(clean, path, branch, sha, old):
    """Moves `branch`, checked out at `path`, from `old` to `sha` with the index and the files of that checkout, as
    `git reset --keep` does: through the view, so no filter, fsmonitor or hook of the repo runs. A branch that no longer
    stands on `old` keeps the commit it gained and nothing moves. '' or git's reason, and then nothing moved."""
    failed = adopt(clean, path, sha)
    if failed:
        return failed
    at = view(clean, path)
    ref = "refs/heads/" + branch
    failed = clean_git(at, "update-ref", "--stdin", data="verify %s %s\n" % (ref, old))[0] or \
        clean_git(at, "symbolic-ref", "HEAD", ref)[0]
    return failed or clean_git(at, "--work-tree=" + path, "reset", "-q", "--keep", sha,
                               env={"GIT_INDEX_FILE": index_of(path)})[0]


def keep_main(clean, path, main):
    """origin/<main> of the repo of `path` set to what the borrowed repo `clean` fetched: '' or why not."""
    sha = git(clean, "rev-parse", "refs/remotes/origin/" + main)
    return adopt(clean, path, sha) or clean_git(view(clean, path), "update-ref", "refs/remotes/origin/" + main, sha)[0]


def recheck(project, c, t, run, wt_of, rounds):
    """Acceptance and review once more, in the last round of the ticket (`rounds` as status.json holds it), on the heads
    of the worktrees after a rebase: no verdict of before is kept. Their cost is added to the
    run's. Their session rows say `recheck`, their verdicts are kept as <verdict>-r<N>-recheck.json. The problems of the
    gate, [] when both verdicts are clean; SessionAborted when a session aborted."""
    _, *checkers = session_choices(t, c, project=project)
    refuse_unlisted(c, zip(("acceptance", "review"), [model for model, _ in checkers]))
    wt_repos = [(name, cfg, wt_of[name]) for name, cfg, _ in ticket_repos(t, c, project)]
    sessions = Sessions(wt_repos[0][2], project, run, [cfg for _, cfg, _ in wt_repos], c, recheck=True,
                        reads=checker_reads(project, c, t, [path for _, _, path in wt_repos]), limits=session_limits(c, t))
    round_no = int(rounds) if str(rounds).isdigit() else 1
    ptr = pointers(project, c, t, wt_repos, "origin/" + c.get("main_branch", "main"))
    started = time.time()
    problems, _, _, _, aborted = sessions.check(
        CHECK.format(round=round_no, **ptr), round_no, {}, checkers, wt_repos, len(acceptance_items(t)), ptr["bases"])
    st = load_json(os.path.join(run, "status.json")) or {}
    spent, counted = counted_cost(st, session_rows(run))
    unreported = st.get("unreported_cost") or sessions.total.get("unreported_cost")
    fields = {"unreported_cost": True} if unreported else {}
    amend_status(run, usd=(spent or None) if unreported else spent, counted_sessions=counted,
                 minutes=int(st.get("minutes", 0) + (time.time() - started) // 60), **fields)
    if aborted:
        raise SessionAborted(aborted, sessions)
    return problems


def push_with_lease(name, cfg, wt, branch, sha, expected):
    """The one forced push of the workflow, made by the merge step and nowhere else: the rebased head goes under the same
    branch name to push_url, only while the remote branch is still at `expected`, the head the script judged and read.
    It is sent from an empty repo that borrows the objects of the worktree, without hooks, so no setting of the worktree
    redirects it, and like every call to a remote it ends after FETCH_SECONDS. MergeFailed with both commits when the
    lease or the remote refuses it."""
    ref = "refs/heads/" + branch
    with borrowed(wt) as tmp:
        failed, _ = clean_git(tmp, "push", "-q", "--force-with-lease=%s:%s" % (ref, expected), "--", cfg["push_url"],
                              "%s:%s" % (sha, ref), seconds=FETCH_SECONDS)
        if failed:
            unread, listed = clean_git(tmp, "ls-remote", "--", cfg["push_url"], ref, seconds=FETCH_SECONDS)
            raise MergeFailed("%s: the push of the rebased %s to %s was refused, its lease expected %s, the remote holds %s: %s"
                              % (name, sha[:12], branch, expected[:12],
                                 "unread (%s)" % unread if unread else listed.split("\t")[0][:12] or "no branch", failed))


def arm(run, name, cfg, main, deadline):
    """Sets auto-merge on the merge request of the repo, bound by `sha` to the reviewed commit, once GitLab shows that
    commit as its head after a rebase, and records GitLab's head of the default branch as `base`: a fast-forward merges
    only onto it, and the locks keep it from moving, so it is the default branch before the merge. False when GitLab does
    not show the reviewed commit by the deadline."""
    record = recorded_merges(run)[name]
    url = merge_request_url(name, cfg, record["iid"])
    if "rebased_from" in record and shown_head(url, gitlab_get(url), record["reviewed"], deadline).get("sha") != record["reviewed"]:
        return False
    note_merge(run, name, base=default_head(gitlab_api(name, cfg), main))
    set_auto_merge(run, name, url, record["reviewed"])
    print("Merge request %s: %s auto-merge on %s" % (name, record.get("url"), record["reviewed"][:12]))
    return True


def set_auto_merge(run, name, url, reviewed):
    """The one write that sets auto-merge, bound by `sha` to the reviewed commit, and what GitLab answered to it. A write
    whose answer is lost (no answer, a status of 500 or above) may have been applied: the merge request is read instead.
    The record holds `auto_merge` from before the write until GitLab is known not to have set it, so a command that ends
    in between leaves nothing GitLab may merge unseen; a refused write leaves the record as it was."""
    held_before = recorded_merges(run)[name].get("auto_merge")
    note_merge(run, name, auto_merge=True)
    try:
        answer = gitlab_write("PUT", url + "/merge", {"sha": reviewed, "auto_merge": True})
    except GitLabRefused as e:
        answer = None if e.status.startswith("4") else gitlab_get(url)
        if not answer or not may_have_been_armed(answer, reviewed):
            if not held_before:
                forget_auto_merge(run, name, "merges")
            raise
    note_auto_merge(run, name, "merges", answer)


def may_have_been_armed(mr, reviewed):
    """Whether a merge request read after a PUT without an answer shows that it was applied, or may: one whose pipeline has
    passed merges at once in the background without auto-merge."""
    return (holds_auto_merge(mr) or mr.get("state") in ("merged", "locked")
            or mr.get("state") == "opened" and mr.get("sha") == reviewed
            and (mr.get("head_pipeline") or {}).get("status") == "success")


def refused_merge(mr, record, main):
    """Why GitLab will not merge a merge request that is not merged yet, or '' while it may still merge. Auto-merge counts
    as taken back only where the answer to its PUT had set it (`at_once` false): a merge request that could merge at once
    is merged in the background without it, and a locked one is being merged. While its branch pipeline runs again after
    GitLab took auto-merge back, the missing auto-merge is no reason: it is set again once the pipeline passed."""
    pipeline = mr.get("head_pipeline") or {}
    if mr.get("state") == "locked":
        return ""
    if mr.get("state") == "closed":
        reason = "closed"
    elif pipeline.get("status") in ("failed", "canceled"):
        reason = "not merged: branch pipeline %s %s %s" % (
            pipeline.get("id"), pipeline.get("status"), pipeline.get("web_url", ""))
    elif mr.get("detailed_merge_status") == "need_rebase":
        reason = "not merged: the branch fell behind %s after its merge step brought it onto it" % main
    elif mr.get("detailed_merge_status") == "conflict":
        reason = "not merged: the branch conflicts with %s" % main
    elif record.get("auto_merge") and not record.get("at_once") and not mr.get("merge_when_pipeline_succeeds") \
            and not run_again_status(record, mr, "merges"):
        reason = "not merged: GitLab took auto-merge back (detailed_merge_status %s)" % mr.get("detailed_merge_status")
    elif mr.get("merge_error"):
        reason = "not merged"
    else:
        return ""
    return reason + ("; " + mr["merge_error"] if mr.get("merge_error") else "")


def run_again_status(record, mr, kind):
    """The status of the branch pipeline of a merge request of the ticket after the script ran it again, while the
    merge request is still opened on the reviewed commit and auto-merge was not set again: 'success' once it passed,
    a running status while it runs; '' when the pipeline was not run again, auto-merge was set again already, the
    merge request moved or the pipeline ended any other way. GitLab takes auto-merge back by itself after a failed
    pipeline (sitting MAN-50), so a pipeline that passed on run again merges nothing until it is set again."""
    pipeline = mr.get("head_pipeline") or {}
    reviewed = record.get("reviewed")
    again = (kind == "merges" and "rerun" in record and "rearmed" not in record and mr.get("state") == "opened"
             and reviewed and mr.get("sha") == reviewed and pipeline.get("sha") == reviewed
             and pipeline.get("id") == record["rerun"])
    return pipeline.get("status") if again and pipeline.get("status") in RUNNING_PIPELINE + ("success",) else ""


def rearmed(run, name, url, reviewed):
    """Sets auto-merge again; False when GitLab refused the write because the merge request is already merged or being
    merged (it merged the reviewed commit by itself), so the poll reads the merge; any other refusal ends the ticket."""
    try:
        set_auto_merge(run, name, url, reviewed)
    except GitLabRefused:
        if gitlab_get(url).get("state") not in ("merged", "locked"):
            raise
        return False
    return True


def await_merge(run, name, cfg, main, deadline, kind="merges"):
    """Asks the merge request of the repo (of the ticket, or of its revert by `kind`) every POLL_SECONDS until GitLab
    merged it, at most until the deadline. True when merged, False at the deadline; MergeFailed when GitLab does not
    merge it. A branch pipeline that failed while another ticket was between its first and its last merge is run again
    once and the wait goes on; when that pipeline passes, auto-merge is set again on the reviewed commit, once: a second
    failed pipeline, a refused write or a moved branch ends the ticket with the merge request in its note."""
    url = merge_request_url(name, cfg, recorded_merges(run, kind)[name]["iid"])
    while True:
        mr, record = gitlab_get(url), recorded_merges(run, kind)[name]
        if mr.get("state") == "merged":
            return True
        again = run_again_status(record, mr, kind)
        refusal = refused_merge(mr, record, main)
        pipeline = mr.get("head_pipeline") or {}
        other = "" if not refusal or "rerun" in record else failed_between_merges(run, pipeline)
        if again == "success" and not refusal:
            note_merge(run, name, rearmed=True)
            if not rearmed(run, name, url, record["reviewed"]):
                continue
            print("Merge step %s: branch pipeline %s passed run again, auto-merge set again on %s" % (
                name, pipeline["id"], record["reviewed"][:12]), flush=True)
        elif other:
            gitlab_write("POST", "%s/pipelines/%s/retry" % (gitlab_api(name, cfg), pipeline["id"]), {})
            note_merge(run, name, kind, rerun=pipeline["id"])
            print("Merge step %s: branch pipeline %s failed while %s was between its merges, run again" % (
                name, pipeline["id"], other), flush=True)
        elif refusal:
            raise (LostPlace if kind == "merges" and only_lost_its_place(mr, record) else MergeFailed)(
                "%s: %s %s" % (name, mr.get("web_url"), refusal))
        elif time.time() >= deadline:
            return False
        time.sleep(POLL_SECONDS)


def only_lost_its_place(mr, record):
    """Whether a merge request GitLab will not merge needs no other commit: opened on the reviewed commit, without a
    failed pipeline, a conflict or an error of the merge."""
    return (mr.get("state") == "opened" and mr.get("sha") == record["reviewed"] and not mr.get("merge_error")
            and mr.get("detailed_merge_status") != "conflict"
            and (mr.get("head_pipeline") or {}).get("status") not in ("failed", "canceled"))


def disarmed(name, cfg, iid):
    """Takes auto-merge back from the merge request of a ticket that fails after its merge step set it, so GitLab merges
    nothing of it later (after a retried job) and no promoted repo waits for it. The line that says whether it worked,
    short so the cut of the note keeps it; '' when the merge request is not set to auto-merge."""
    try:
        outcome = cancel_auto_merge(name, cfg, iid)
        return "" if outcome == NOT_SET else "auto-merge of !%s %s" % (iid, outcome)
    except MergeFailed as e:
        return "auto-merge of !%s may still merge, its cancel failed: %s" % (iid, e)


def holds_auto_merge(mr):
    """Whether GitLab holds the merge request as opened and set to auto-merge: one that merged keeps
    `merge_when_pipeline_succeeds` true, so the state counts."""
    return mr.get("state") == "opened" and bool(mr.get("merge_when_pipeline_succeeds"))


def cancel_auto_merge(name, cfg, iid):
    """Cancels auto-merge on a merge request GitLab holds as opened and set to auto-merge; asked once, as no write is
    repeated. CANCELLED, also when the answer is lost and the merge request read again is opened without auto-merge,
    NOT_SET when it was not set, TAKEN_BACK when GitLab answered the cancel with 409 and the merge
    request read again is opened without auto-merge (GitLab takes it back by itself after a failed pipeline and after the
    branch fell behind); MergeFailed when GitLab refuses the cancel, also with a 409 while the merge request still holds
    auto-merge or is no longer opened (merged, locked, closed)."""
    url = merge_request_url(name, cfg, iid)
    if not holds_auto_merge(gitlab_get(url)):
        return NOT_SET
    try:
        gitlab_write("POST", url + "/cancel_auto_merge", {})
    except GitLabRefused as e:
        reread = gitlab_get(url)
        refused = e.status.startswith("4") and e.status != "409"
        if refused or reread.get("state") != "opened" or holds_auto_merge(reread):
            raise
        return TAKEN_BACK if e.status == "409" else CANCELLED
    return CANCELLED


def failed_between_merges(run, pipeline):
    """The other ticket of the project whose merge requests were between their first and their last merge, as the script
    recorded their `merged_at`, when the branch pipeline failed; '' when none was or the pipeline did not fail. A ticket
    still in waiting-for-merge is between them until now."""
    if pipeline.get("status") != "failed" or not pipeline.get("finished_at"):
        return ""
    failed = gitlab_time(pipeline["finished_at"])
    for other, st in other_runs(run):
        times = sorted(gitlab_time(m["merged_at"]) for m in (st.get("merges") or {}).values()
                       if isinstance(m, dict) and m.get("merged_at"))
        if times and times[0] <= failed <= (
                datetime.datetime.now(datetime.timezone.utc) if st.get("status") == WAITING_MERGE else times[-1]):
            return other
    return ""


def merged_commit(mr):
    """The commit GitLab put on the target branch: the merge or squash commit where it made one, else the head of the
    source branch, which a fast-forward merge puts there."""
    return mr.get("merge_commit_sha") or mr.get("squash_commit_sha") or mr.get("sha")


def compare_merged(run, requested, main):
    """Reads every merge request again and records the commit GitLab merged for each one merged; returns one line per repo
    where it is not the reviewed commit or not read on the main branch of the remote."""
    merges = recorded_merges(run)
    differ = []
    for name, cfg, path in [r for r in requested if r[0] in merges]:
        mr = gitlab_get(merge_request_url(name, cfg, merges[name]["iid"]))
        if mr.get("state") != "merged":
            continue
        merged, reviewed = str(merged_commit(mr)), merges[name]["reviewed"]
        note_merge(run, name, merged=merged, merged_at=mr.get("merged_at"), **({"pipeline": {
            key: mr["head_pipeline"].get(key) for key in ("id", "status", "finished_at")}} if mr.get("head_pipeline") else {}))
        print("Merge request %s: %s merged %s" % (name, mr.get("web_url"), merged[:12]))
        if merged != reviewed:
            differ.append("%s: GitLab merged %s, the checkers judged %s (%s)" % (
                name, merged[:12], reviewed[:12], mr.get("web_url")))
        else:
            differ += filter(None, [remote_main_problem(name, cfg, path, main, merged, mr.get("web_url"))])
    return differ


PIPELINE_MARKERS = ("full-proof", "gate-proof", "full-chain", "cloud-smoke", "cloud-measure")


def revert_message(sha, subject):
    """The message of the commit that reverts `sha`: git's own, with the subject quoted without the brackets of a marker
    a pipeline rule matches (`[full-proof]` is quoted as `full-proof`), so the revert starts no job of its own."""
    return 'Revert "%s"\n\nThis reverts commit %s.\n' % (without_marker_brackets(subject), sha)


def without_marker_brackets(text):
    """`text` with the brackets of every marker a pipeline rule matches taken off (`[full-proof]` is `full-proof`), so
    what quotes it starts no job of its own."""
    bracketed = re.compile(r"\[(%s)\]" % "|".join(map(re.escape, PIPELINE_MARKERS)), re.I)
    while bracketed.search(text):
        text = bracketed.sub(r"\1", text)
    return text


def revert_commit(work, sha, env):
    """Reverts `sha` in the worktree `work` of a borrowed repo as one commit whose message `revert_message` writes: ''
    or why it failed (the end of git's output)."""
    failed, _ = clean_git(work, "revert", "--no-edit", sha, env=env)
    return failed or clean_git(work, "commit", "--amend", "-q", "-m", revert_message(sha, git(work, "log", "-1", "--format=%s", sha)),
                               env=env)[0]


def revert_branch(tid):
    """The branch that takes the merge of a ticket back, in every repo of it."""
    return "revert/" + tid


@contextlib.contextmanager
def revert_worktree(name, cfg, path, main, record, tid):
    """The revert of the merge of a ticket in a worktree of a borrowed repo of `path`, so no setting of the project's repo
    runs or shapes it: made from the default branch fetched just now from push_url and only when GitLab holds it as its
    head, with every commit of the range the merge step recorded (`base` to `merged`) reverted, the newest first, as the
    repo commits; a commit that changes nothing has nothing to revert and is left out. Yields the worktree and its head
    once its tree is the tree of `base` but where a later commit, between `merged` and the head of GitLab, changed a
    path, and whether the branch of the revert stands on push_url already: then it yields the commit that branch holds,
    taken up when it holds what the revert makes (the same tree on the same base); removed after. MergeFailed when the
    fetch fails, GitLab holds another head, the head no longer holds the merged commit, the range holds a merge commit, a
    revert conflicts (its files named), a path differs from `base` that no later commit explains (both trees named) or
    the branch holds anything else (both commits named)."""
    if "base" not in record:
        raise MergeFailed("%s: no range was recorded at its merge (merged before MAN-49); revert it by hand" % name)
    base, merged = record["base"], record["merged"]
    with borrowed(path) as clean:
        failed = fetch_main(clean, cfg, main, merged)
        if failed:
            raise MergeFailed("%s: fetch of origin/%s for the revert failed: %s" % (name, main, failed))
        held = default_head(gitlab_api(name, cfg), main)
        if git(clean, "rev-parse", "refs/remotes/origin/" + main) != held:
            raise MergeFailed("%s: origin/%s fetched from push_url is not GitLab's head %s; no revert on it" % (
                name, main, held[:12]))
        if subprocess.run(["git", "-C", clean, "merge-base", "--is-ancestor", merged, held]).returncode or \
                subprocess.run(["git", "-C", clean, "merge-base", "--is-ancestor", base, merged]).returncode:
            raise MergeFailed("%s: GitLab's %s %s does not hold the range %s..%s" % (name, main, held[:12], base[:12], merged[:12]))
        if git(clean, "rev-list", "--merges", "%s..%s" % (base, merged)):
            raise MergeFailed("%s: the range %s..%s holds a merge commit; revert it by hand" % (name, base[:12], merged[:12]))
        commits = [sha for sha in git(clean, "rev-list", "%s..%s" % (base, merged)).split()
                   if subprocess.run(["git", "-C", clean, "diff-tree", "--quiet", sha + "^", sha]).returncode]
        work, env = os.path.join(clean, "work"), identity(path)
        failed, _ = clean_git(clean, "worktree", "add", "-q", "--detach", work, held)
        if failed:
            raise MergeFailed("%s: no worktree for the revert: %s" % (name, failed))
        for sha in commits:
            failed = revert_commit(work, sha, env)
            if failed:
                files = git(work, "diff", "--name-only", "--diff-filter=U").split()
                raise MergeFailed("%s: the revert of %s %s; nothing is pushed" % (name, sha[:12], (
                    "conflicts in " + ", ".join(files)) if files else "failed, git says: " + failed))
        head = git(work, "rev-parse", "HEAD")
        differ = unexplained(clean, record, held, head)
        if differ:
            raise MergeFailed("%s: the reverting head %s holds the tree %s, not the tree %s of %s before the merge, in %s, "
                              "which no later commit changed; nothing is pushed" % (
                                  name, head[:12], git(clean, "rev-parse", head + "^{tree}")[:12],
                                  git(clean, "rev-parse", base + "^{tree}")[:12], base[:12], ", ".join(differ)))
        standing = standing_revert(name, cfg, clean, revert_branch(tid), held, head)
        yield work, standing or head, bool(standing)


def standing_revert(name, cfg, clean, branch, held, head):
    """The commit the branch of the revert holds on push_url, read now, when it holds exactly the reverting commits the
    command made in `clean` (`head` on `held`): the same commits one by one, each with the same tree and message, on
    `held`. '' when the remote has no such branch. MergeFailed when it cannot be read or holds anything else, naming both commits; the branch is never
    deleted."""
    ref = "refs/heads/" + branch
    failed, listed = clean_git(clean, "ls-remote", "--", cfg["push_url"], ref, seconds=FETCH_SECONDS)
    if failed:
        raise MergeFailed("%s: the read of %s on the remote failed: %s; nothing is pushed" % (name, branch, failed))
    if not listed:
        return ""
    failed, _ = clean_git(clean, "fetch", "-q", "--", cfg["push_url"], "%s:refs/remotes/origin/%s" % (ref, branch),
                          seconds=FETCH_SECONDS)
    if failed:
        raise MergeFailed("%s: the fetch of %s failed: %s; nothing is pushed" % (name, branch, failed))
    there = git(clean, "rev-parse", "refs/remotes/origin/" + branch)
    same_base = not clean_git(clean, "merge-base", "--is-ancestor", held, there)[0]

    def commits(tip):
        return git(clean, "log", "--reverse", "--format=%T%n%B%x00", "%s..%s" % (held, tip))

    if not same_base or git(clean, "rev-list", "--count", "--merges", "%s..%s" % (held, there)) != "0" or \
            commits(there) != commits(head):
        raise MergeFailed("%s: %s on the remote holds %s, not what the command would make: would make %s on %s; nothing is "
                          "pushed and nothing is deleted, remove the branch by hand if it is no longer wanted" % (
                              name, branch, there[:12], head[:12], held[:12]))
    return there


def unexplained(clean, record, held, head):
    """The paths where the tree of `head`, the reverting head, is not the tree of `base` and no later commit, between
    `merged` and `held`, changed them: read in the borrowed repo `clean`, where no setting of a session reaches."""
    def changed(old, new):
        return set(git(clean, "diff-tree", "-r", "-z", "--name-only", "--no-renames", old, new).split("\0")) - {""}
    return sorted(changed(record["base"], head) - changed(record["merged"], held))


def revert_merge(c, t, run, repo, reason, deadline):
    """The revert of the merge of one repo, made under its merge locks, which the caller holds, once the promotions into
    the repo ended: revert/<ID> pushed as a new branch, its merge request opened (no squash, the branch removed after the
    merge) and set to auto-merge, both bound to the reverting commit, then awaited as a merge step awaits its merge. The
    address once GitLab merged that commit; MergeFailed with what was done when a step fails or a GitLab read ends the
    command, auto-merge taken back where it was set."""
    name, cfg, path = repo
    main, branch = c.get("main_branch", "main"), revert_branch(t["id"])
    if not promotions_ended(run, c, name, cfg, main, deadline):
        raise MergeFailed("%s: the promotions into %s did not end by the deadline; nothing is pushed" % (name, main))
    with revert_worktree(name, cfg, path, main, recorded_merges(run)[name], t["id"]) as (wt, sha, standing):
        if not standing:
            push_new_branch(name, cfg, wt, branch, sha)
    begin_revert_record(run, name, sha)
    done = ["%s %s at %s" % (branch, "taken up" if standing else "pushed", sha[:12])]
    try:
        mr, opened = open_revert_request(name, cfg, branch, main, {
            "source_branch": branch, "target_branch": main, "title": "Revert %s: %s" % (t["id"], without_marker_brackets(reason)), "squash": False,
            "remove_source_branch": True})
        url = mr.get("web_url")
        note_merge(run, name, "reverts", iid=mr.get("iid"), url=url)
        done.append("opened" if opened else "merge request taken up")
        if mr.get("sha") != sha:
            raise MergeFailed("%s: %s shows head %s; no auto-merge" % (name, url, str(mr.get("sha"))[:12]))
        note_auto_merge(run, name, "reverts", gitlab_write(
            "PUT", merge_request_url(name, cfg, mr.get("iid")) + "/merge", {"sha": sha, "auto_merge": True}))
        done.append("auto-merge set")
        try:
            in_time = await_merge(run, name, cfg, main, deadline, "reverts")
        except MergeFailed as e:
            raise MergeFailed("; ".join(filter(None, [str(e), disarmed(name, cfg, mr.get("iid"))]))) from e
        if not in_time:
            raise MergeFailed("%s: %s not merged by the deadline, %s" % (name, url, disarm_at_deadline(run, name, cfg, "reverts")))
        merged = str(merged_commit(gitlab_get(merge_request_url(name, cfg, mr.get("iid")))))
        note_merge(run, name, "reverts", merged=merged)
        if merged != sha:
            raise MergeFailed("%s: %s merged %s, not the reverting %s" % (name, url, merged[:12], sha[:12]))
    except (MergeFailed, Refused) as e:
        raise MergeFailed("%s (done: %s)" % (e, ", ".join(done))) from e
    print("Revert %s: %s merged %s" % (name, url, sha[:12]), flush=True)
    return url


def open_revert_request(name, cfg, branch, main, body):
    """The merge request of the revert that stands open from `branch` to `main`, as a stopped revert left it, and False;
    else a new one and True."""
    listed = gitlab_get(gitlab_api(name, cfg) + "/merge_requests?" + urllib.parse.urlencode(
        {"source_branch": branch, "target_branch": main, "state": "opened"}))
    if listed:
        return listed[0], False
    return gitlab_write("POST", gitlab_api(name, cfg) + "/merge_requests", body), True


def push_new_branch(name, cfg, wt, branch, sha):
    """Pushes `sha` as the new branch `branch` to push_url, never forced, as the push wrapper pushes a ticket branch: from
    an empty repo that borrows the objects of the worktree, without hooks, ending after FETCH_SECONDS. MergeFailed with
    git's error when the remote refuses it."""
    with borrowed(wt) as tmp:
        failed, _ = clean_git(tmp, "push", "-q", "--", cfg["push_url"], "%s:refs/heads/%s" % (sha, branch),
                              seconds=FETCH_SECONDS)
    if failed:
        raise MergeFailed("%s: the push of %s to %s was refused: %s" % (name, sha[:12], branch, failed))


def revert_unreviewed(c, t, run, repo):
    """The revert the merge step runs by itself when GitLab merged another commit than the reviewed one, under the merge
    locks it holds and with a deadline of merge_minutes of its own, as `ar revert` gives each repo: the line of the note
    that says what it did, also when a GitLab read ended it."""
    record = recorded_merges(run)[repo[0]]
    try:
        url = revert_merge(c, t, run, repo, "GitLab merged %s, not the reviewed %s" % (
            record["merged"][:12], record["reviewed"][:12]), time.time() + float(c.get("merge_minutes", MERGE_MINUTES)) * 60)
        return "revert %s merged" % url
    except (MergeFailed, Refused) as e:
        return "revert %s" % e


def fetch_main(clean, cfg, main, known):
    """Fetches the default branch into the borrowed repo `clean` as origin/<main>: from push_url, which the owner wrote
    into the contract, not from the origin of a checkout, a setting a session can change; `known`, a commit, is where the
    fetch starts when the borrowed objects hold it, else it starts from nothing. '' or why not. A fetch is idempotent: one that fails is tried again every
    POLL_SECONDS until GITLAB_RETRY_MINUTES have passed, and the last reason is returned."""
    deadline = time.time() + GITLAB_RETRY_MINUTES * 60
    while True:
        failed = fetch_main_once(clean, cfg, main, known)
        if not failed or time.time() >= deadline:
            return failed
        print("Fetch of origin/%s failed, again in %d s: %s" % (main, POLL_SECONDS, failed), file=sys.stderr, flush=True)
        time.sleep(POLL_SECONDS)


def fetch_main_once(clean, cfg, main, known):
    """One fetch of origin/<main> into the borrowed repo `clean`: '' or why not."""
    held = not subprocess.run(["git", "-C", clean, "cat-file", "-e", known + "^{commit}"], capture_output=True).returncode
    return clean_git(clean, "fetch", "-q", *["--negotiation-tip=" + known] * held, "--", cfg["push_url"],
                     "refs/heads/%s:refs/remotes/origin/%s" % (main, main), seconds=FETCH_SECONDS)[0]


def remote_main_problem(name, cfg, path, main, sha, url):
    """'' when origin/<main>, fetched just now, holds the commit; else whether it was read and found missing or not read."""
    with borrowed(path) as clean:
        failed = fetch_main(clean, cfg, main, sha)
        if failed:
            return "%s: fetch of origin/%s failed: %s; whether it holds %s is unread (%s)" % (name, main, failed, sha[:12], url)
        if subprocess.run(["git", "-C", clean, "merge-base", "--is-ancestor", sha, "refs/remotes/origin/" + main],
                          capture_output=True).returncode:
            return "%s: GitLab reports %s merged, origin/%s does not hold it (%s)" % (name, sha[:12], main, url)
    return ""


def follow_default_branch(name, cfg, path, main):
    """Fetches the default branch GitLab merged into and fast-forwards the main checkout to it, both through a borrowed
    repo, so no setting of the repo runs: the script pushes no default branch of a merge-request repo. '' or what stops
    it."""
    with borrowed(path) as clean:
        old = git(path, "rev-parse", "HEAD")
        failed = fetch_main(clean, cfg, main, old) or keep_main(clean, path, main)
        if failed:
            return "Repo %s: fetch of origin/%s for the main checkout failed: %s; bring it there by hand" % (name, main, failed)
        new = git(clean, "rev-parse", "refs/remotes/origin/" + main)
        if git(path, "rev-parse", "--abbrev-ref", "HEAD", check=False) == main and not subprocess.run(
                ["git", "-C", clean, "merge-base", "--is-ancestor", old, new]).returncode and \
                not move_checkout(clean, path, main, new, old):
            return ""
    return "Repo %s: `%s` of the main checkout cannot be fast-forwarded to origin/%s; bring it there by hand" % (
        name, main, main)


def take_up_merge(project, c, t):
    """The wait of a ticket in waiting-for-merge, from `start` right after the merge requests are open or from a later
    `start`: the merge, the comparison with the reviewed commit, the local merges of the other repos, the main checkouts
    fast-forwarded. Exits 0 merged, 3 failed or still waiting at the deadline, 4 when a main checkout cannot follow."""
    lock = Lock(project, "merge-wait-" + t["id"])
    if not lock.acquire(owner=t["id"]):
        die("Ticket %s: another `start` waits for its merge already" % t["id"], 4, "lock", [t["id"]])
    use_reads_log(project)
    run, main, branch = os.path.join(project, ".agentic-run", t["id"]), c.get("main_branch", "main"), ticket_branch(t["id"])
    st = load_json(os.path.join(run, "status.json")) or {}
    repos, rounds = ticket_repos(t, c, project), st.get("rounds", "–")
    requested = merge_sequence(c, [r for r in repos if requests_merge(r[1])])
    wt_of = {name: os.path.join(project, ".agentic-run", "wt", t["id"], name) for name, _, _ in repos}
    commits, problems, unreviewed = st.get("commit", "").split(), [], False
    note_event(run, WAITING_MERGE, rounds, "merge")
    try:
        to_merge = {name: merge["reviewed"] for name, merge in recorded_merges(run).items() if not merge.get("merged")}
        for repo in markers_first(requested, to_merge, main):
            if not merge_step(project, c, t, run, repo, wt_of, rounds):
                note_event(run, WAITING_MERGE, rounds, "master")
                print("TICKET %s: STILL WAITING (%s) after %s min" % (
                    t["id"], WAITING_MERGE, c.get("merge_minutes", MERGE_MINUTES)))
                sys.exit(3)
    except MergeFailed as e:
        unreviewed = isinstance(e, UnreviewedMerge)
        problems = [str(e)] + sequence_state(run, requested) if unreviewed else sequence_state(run, requested) + [str(e)]
    except SessionAborted as e:
        close_run(project, c, t, run, WAITING_MERGE, st.get("model", "–"), rounds, commits, "Session aborted: %s" % e, [])
        note_event(run, WAITING_MERGE, rounds, "master")
        print("TICKET %s: ABORTED (%s)\nOpen: Session aborted: %s" % (t["id"], WAITING_MERGE, e), flush=True)
        wait_for_reset(e.sessions, str(e))
        sys.exit(5)
    merges = recorded_merges(run)
    behind = [p for p in (follow_default_branch(name, cfg, path, main) for name, cfg, path in requested
                          if merges.get(name, {}).get("merged")) if p]
    for i, (name, cfg, path) in enumerate(repos):
        if problems:
            break
        if requests_merge(cfg):
            commits[i] = merges[name]["merged"][:7] if name in merges else commits[i]
            drop_worktree(path, wt_of[name], branch)
            continue
        sha, problem, gate_note = locked_merge(project, name, t["id"], path, wt_of[name], main, branch,
                                                merge_message(t, load_json(os.path.join(run, "result.json")) or {}),
                                                cfg.get("check"), note=lambda state, waits: note_event(run, state, rounds, waits))
        problems += [name + ": " + problem] if problem else []
        commits[i] = sha or commits[i]
        if gate_note:
            print("Merge gate %s: %s" % (name, gate_note))
    status = "failed" if problems else WAITING if any(cfg.get("pipeline", True) is not False for _, cfg, _ in repos) else DONE
    extra = [os.path.relpath(t["path"], project)] + list(filter(None, [defer_proof(project, c, t)])) if status == DONE else []
    close_run(project, c, t, run, status, st.get("model", "–"), rounds, commits, "; ".join(problems) or st.get("note", ""),
              extra)
    note_event(run, status, rounds, "none" if status == DONE else "master")
    print("TICKET %s: %s (%s)" % (t["id"], "NOT PASSED" if problems else "MERGED", status))
    for line in problems:
        print("Open: " + line)
    if unreviewed:
        print("FIX TICKET NEEDED %s" % t["id"])
    for line in behind:
        print("ERROR: " + line, file=sys.stderr)
    sys.exit(3 if problems else 4 if behind else 0)


def sequence_state(run, requested):
    """After a failure in the merge steps of a ticket of several merge requests, once one of them merged: which merged,
    which did not, and which the script reverted (only an unreviewed merge is reverted by itself)."""
    merges = recorded_merges(run)
    merged = ["%s (%s)" % (name, merges[name]["merged"][:12]) for name, _, _ in requested if merges.get(name, {}).get("merged")]
    unmerged = [name for name, _, _ in requested if name in merges and not merges[name].get("merged")]
    reverted = [name for name, _, _ in requested if name in taken_back(run)]
    return ["merged: %s; not merged: %s; %s" % (", ".join(merged), ", ".join(unmerged), "reverted: " + ", ".join(reverted)
                                                if reverted else "nothing is reverted")] if merged and unmerged else []


def cmd_revert(a):
    """Takes the merge of a ticket back in each merge-request repo of it (or the one --repo names), consumers before
    producers: every range is tried first, so a conflict pushes nothing; then per repo under its merge locks, on a red
    default branch too, revert_merge. One line `<date> · revert <addresses> · <reason>` goes to `## Changes` of the ticket
    and to the note of its status, which stays; the Result stays as it is. Exit 0 merged, 3 for a conflict or a step that
    failed, 4 when there is nothing recorded to revert."""
    project = os.path.abspath(a.project)
    c = load_contract(project)
    t = load_tickets(project, c).get(a.ticket) or die("Ticket %s not found" % a.ticket, 4)
    reason = " ".join(a.reason.split()) or die("--reason names why the merge is taken back", 4)
    use_reads_log(project)
    run = os.path.join(project, ".agentic-run", t["id"])
    merges = recorded_merges(run)
    repos = [r for r in ticket_repos(t, c, project) if requests_merge(r[1]) and a.repo in (None, r[0])]
    merged = [r for r in repos if merges.get(r[0], {}).get("merged")]
    if not merged:
        die("Ticket %s: no merge of %s recorded to revert" % (t["id"], a.repo or "a merge-request repo"), 4)
    taken = taken_back(run)
    order = [r for r in reversed(merge_sequence(c, merged)) if r[0] not in taken]
    if not order:
        die("Ticket %s: the merge is taken back already in %s" % (t["id"], ", ".join(sorted(taken))), 4)
    main = c.get("main_branch", "main")
    try:
        for name, cfg, path in order:
            with revert_worktree(name, cfg, path, main, merges[name], t["id"]):
                pass
    except MergeFailed as e:
        die(str(e), 3)
    amend_status(run, reverts=taken)
    failed = ""
    for repo in order:
        deadline = time.time() + float(c.get("merge_minutes", MERGE_MINUTES)) * 60
        locks = merge_locks(project, c, repo[0], t["id"], deadline, lambda waits: print("Revert %s: waits for %s" % (
            repo[0], waits), flush=True))
        if locks is None:
            failed = "%s: the merge locks were not free within merge_minutes" % repo[0]
            break
        try:
            revert_merge(c, t, run, repo, reason, deadline)
        except MergeFailed as e:
            failed = str(e)
            break
        finally:
            for lock in locks:
                lock.release()
    opened = [m["url"] for _, m in sorted(recorded_merges(run, "reverts").items()) if m.get("url")]
    if opened:
        note_revert(project, c, t, run, "%s · revert %s · %s" % (datetime.date.today().isoformat(), " ".join(opened), reason))
    if failed:
        die("Revert of %s: %s" % (t["id"], failed), 3)
    print("TICKET %s: REVERTED" % t["id"])
    sys.exit(0)


def note_revert(project, c, t, run, line):
    """The line of a revert under `## Changes` of the ticket and as the note of its status, which stays; committed."""
    with open(t["path"], encoding="utf-8") as f:
        text = f.read()
    m = re.search(r"^## Changes\n(.*?)(?=^## |^---\n\*|\Z)", text, re.S | re.M)
    if m:
        rest = text[m.end(1):]
        text = text[:m.start(1)] + m.group(1).rstrip("\n") + "\n- " + line + ("\n\n" if rest else "\n") + rest
    else:
        at = re.search(r"^## Result\n|^---\n\*|\Z", text, re.M).start()
        text = text[:at].rstrip("\n") + "\n\n## Changes\n\n- " + line + "\n" + ("\n" + text[at:] if text[at:] else "")
    with open(t["path"], "w", encoding="utf-8") as f:
        f.write(text)
    status = (load_json(os.path.join(run, "status.json")) or {}).get("status") or status_of(read_state(project, c), t["id"])
    record(project, c, t["id"], status, note=line, extra=[os.path.relpath(t["path"], project)])


def cmd_gate(a):
    """After the master pushed: the ticket is done when the pipeline of the pushed commit is green in every repo."""
    project = os.path.abspath(a.project)
    c = load_contract(project)
    t = load_tickets(project, c).get(a.ticket) or die("Ticket %s not found" % a.ticket, 4)
    use_reads_log(project)
    run = os.path.join(project, ".agentic-run", t["id"])
    st = load_json(os.path.join(run, "status.json")) or {}
    if st.get("status") != WAITING:
        die("Ticket %s does not wait at the pipeline gate (status %s)" % (t["id"], st.get("status", "open")), 4)
    state = read_state(project, c)
    rounds = int(st["rounds"]) if str(st.get("rounds")).isdigit() else None
    main, repos, commits = c.get("main_branch", "main"), ticket_repos(t, c, project), st.get("commit", "").split()
    if len(commits) != len(repos):
        die("Ticket %s: status.json names %d commits for %d repos" % (t["id"], len(commits), len(repos)), 4)
    pending = {}
    for (name, cfg, path), short in zip(repos, commits):
        if cfg.get("pipeline", True) is False:
            print("Pipeline gate %s: no pipeline (contract)" % name)
            continue
        ordered = cfg.get("required_jobs", [])
        jobs = ordered + (as_list(t.get("jobs", "")) if name == repos[0][0] else [])
        merged = (st.get("merges") or {}).get(name, {}).get("merged") if requests_merge(cfg) else None
        pending[name] = (gitlab_api(name, cfg), merged or pushed_commit(name, path, short, main), jobs, ordered)
    verdicts, deadline = {name: ("wait", "", None) for name in pending}, time.time() + GATE_MINUTES * 60
    note_event(run, "gating", rounds, "pipeline")
    while True:
        for name in [n for n, v in verdicts.items() if v[0] == "wait"]:
            api, sha, jobs, ordered = pending[name]
            verdicts[name] = pipeline_verdict(api, sha, main, jobs, ordered)
        states = [v[0] for v in verdicts.values()]
        if "red" in states or "wait" not in states or time.time() >= deadline:
            break
        time.sleep(POLL_SECONDS)
    for name, (_, text, _) in verdicts.items():
        print("Pipeline gate %s: %s" % (name, text))
    amend_status(run, pipelines=[pipeline_record(name, p) for name, (_, _, p) in verdicts.items() if p])
    model, rounds_text, note = st.get("model", "–"), st.get("rounds", "–"), st.get("note", "–")
    red = ["%s %s" % (name, text) for name, (verdict, text, _) in verdicts.items() if verdict == "red"]
    if red:
        red_times = [p["updated_at"] for verdict, _, p in verdicts.values() if verdict == "red" and p.get("updated_at")]
        if red_times:
            amend_status(run, red_at=min(red_times))
        record(project, c, t["id"], "failed", model, rounds_text, st["commit"], PIPELINE_RED + "; ".join(red))
        note_event(run, "failed", rounds, "master")
        print("TICKET %s: NOT PASSED (failed)" % t["id"])
        sys.exit(3)
    if "wait" in [v[0] for v in verdicts.values()]:
        note_event(run, WAITING, rounds, "master")
        print("TICKET %s: STILL WAITING (%s) after %d min" % (t["id"], WAITING, GATE_MINUTES))
        sys.exit(3)
    record(project, c, t["id"], DONE, model, rounds_text, st["commit"], note)
    write_result(t, run, DONE, model, rounds_text, commits, "" if note == "–" else note)
    extra = [os.path.relpath(t["path"], project)] + list(filter(None, [defer_proof(project, c, t)]))
    record(project, c, t["id"], DONE, model, rounds_text, st["commit"], note, extra=extra)
    merged_at = git(repos[0][2], "log", "-1", "--format=%cI", commits[0], check=False)
    for dep in [d for d in t["deps"] if is_fix(t) and red_at_gate(state, d) and merged_at]:
        amend_status(os.path.join(project, ".agentic-run", dep), fixed_at=merged_at)
    note_event(run, DONE, rounds, "none")
    print("TICKET %s: DONE (done)" % t["id"])
    sys.exit(0)


def cmd_pipeline(a):
    """For the pushed head of the ticket branch in every repo of the ticket: its newest pipeline and one line per job,
    with --trace the log of that job. Exit 0 when every pipeline is success, 3 otherwise (also while a pipeline is
    missing), 4 when every pipeline was read and none has the traced job."""
    project = os.path.abspath(a.project)
    c = load_contract(project)
    t = load_tickets(project, c).get(a.ticket) or die("Ticket %s not found" % a.ticket, 4)
    use_reads_log(project)
    branch, green, traced, read_repos, missing = ticket_branch(t["id"]), True, False, [], False
    for name, cfg, path in ticket_repos(t, c, project):
        if cfg.get("pipeline", True) is False:
            print("Pipeline %s: no pipeline (contract)" % name)
            continue
        api = gitlab_api(name, cfg)
        head = git(path, "rev-parse", "--verify", "-q", branch, check=False) or die(
            "Repo %s has no branch %s" % (name, branch), 4)
        found = [p for p in gitlab_get("%s/pipelines?sha=%s&order_by=id&sort=desc&per_page=100" % (api, head))
                 if re.fullmatch(re.escape(branch) + r"(?:-r\d+)?", p.get("ref") or "")]
        if not found:
            print("Pipeline %s: no pipeline for %s" % (name, head[:12]))
            green, missing = False, True
            continue
        p = found[0]
        read_repos.append(name)
        print("Pipeline %s: pipeline %s %s %s" % (name, p.get("id"), p.get("status"), p.get("web_url", "")))
        green = green and p.get("status") == "success"
        for j in gitlab_get("%s/pipelines/%s/jobs?per_page=100" % (api, p["id"])):
            print("  %s %s" % (j.get("name"), j.get("status")))
            if j.get("name") == a.trace:
                traced = True
                print(gitlab_read("%s/jobs/%s/trace" % (api, j["id"])), end="")
    if a.trace and not traced and not missing:
        die("no job %s in the pipeline of %s" % (a.trace, ", ".join(read_repos) or "any repo"), 4)
    sys.exit(0 if green else 3)


def cmd_cleanup(a):
    """Delete the branches of done tickets and their clean worktrees, locally and on push_url of the contract: only the
    default branch is left. The remote is read and written from a borrowed repo, worktrees are read through its view and
    local branches and worktrees deleted without hooks, so no setting of the repo runs."""
    project = os.path.abspath(a.project)
    c = load_contract(project)
    state, main = read_state(project, c), c.get("main_branch", "main")

    def done(branch):
        tid = re.match(r"ticket/([A-Za-z]+-\d+)", branch)
        return bool(tid) and status_of(state, tid.group(1)) == DONE

    for name, cfg in sorted(c["repos"].items()):
        path = os.path.normpath(os.path.join(project, cfg.get("path", ".")))
        for tree, branch in re.findall(r"^worktree (.+)\n(?:.+\n)*?branch refs/heads/(ticket/.+)$",
                                       git(path, "worktree", "list", "--porcelain", check=False), re.M):
            if done(branch) and os.path.realpath(tree) != os.path.realpath(path) and os.path.isdir(tree) \
                    and not dirty(tree, project, c):
                remove_worktree(path, tree)
        in_use = set(re.findall(r"^branch refs/heads/(.+)$", git(path, "worktree", "list", "--porcelain", check=False), re.M))
        local, kept = 0, 0
        for branch in git(path, "for-each-ref", "--format=%(refname:short)", "refs/heads/ticket/", check=False).split():
            if done(branch) and branch not in in_use:
                drop_branch(path, branch)
                local += 1
            else:
                kept += 1
        remote, kept_there, note = delete_remote_branches(path, cfg["push_url"], main, done) if cfg.get("push_url") \
            else (0, 0, "")
        print("%-26s deleted %d local, %d remote, kept %d%s" % (name, local, remote, kept + kept_there, note))


def delete_remote_branches(path, push_url, main, done):
    """Deletes the ticket branches on `push_url` that `done` names, while it holds the `main` of `path`, from a borrowed
    repo, each push ending after FETCH_SECONDS. (deleted, kept, '' or why remote branches stay)."""
    with borrowed(path) as clean:
        failed, listed = clean_git(clean, "ls-remote", "--", push_url, seconds=FETCH_SECONDS)
        if failed:
            return 0, 0, "  (push_url unread: %s; remote branches stay)" % failed
        heads = {ref[len("refs/heads/"):]: sha for sha, ref in (line.split("\t") for line in listed.splitlines())
                 if ref.startswith("refs/heads/")}
        unpushed = heads.get(main) != git(path, "rev-parse", main, check=False)
        tickets = sorted(b for b in heads if b.startswith("ticket/"))
        kept = [branch for branch in tickets if unpushed or not done(branch) or clean_git(
            clean, "push", "-q", "--", push_url, ":refs/heads/" + branch, seconds=FETCH_SECONDS)[0]]
    return len(tickets) - len(kept), len(kept), "  (%s is not pushed: remote branches stay)" % main if unpushed else ""


def cmd_capacity(a):
    project = os.path.abspath(a.project)
    cap = capacity(project, load_contract(project))
    print("Free lanes: software=%d platform=%d" % (cap["software"], cap["platform"]))
    print("Docker %.1f of %.1f GiB free, load %.1f on %d CPUs, running: %s" % (
        cap["docker_gib_free"], cap["docker_gib_total"], cap["load"], cap["cpus"],
        ", ".join("%s(%s)" % kv for kv in cap["running"].items()) or "none"))


PROMOTION_TITLE = "Promote (?:%s) to [0-9a-f]{7,40}"
LEFTOVER_ENTRY = re.compile(r"^## (\S+) · .*\n- ", re.M)
INBOX_ENTRY = re.compile(r"^## [^·\n]*· ([^·\n]*) ·", re.M)
SUPPLIES = (("pool hours", "runner_hours"), ("money", "usd_left"))
DECLARED_IN_TICKET = ("inputs", "probes")
NO_NEW_RUN = (DONE, "in-progress", WAITING_MERGE, WAITING)


def digest(*paths):
    """The first 12 hex digits of the SHA-256 over the bytes of those of the files that exist, in order."""
    h = hashlib.sha256()
    for path in filter(os.path.isfile, paths):
        with open(path, "rb") as f:
            h.update(f.read())
    return h.hexdigest()[:12]


def factory_version(project):
    """The version of the Factory that runs, as `ar admit` prints it, and whether this script is the installed one: the copy in
    ~/.claude."""
    return {"cli": digest(os.path.abspath(__file__)), "rules": digest(os.path.join(project, CONTRACT), DEFAULTS),
            "installed": os.path.realpath(__file__).startswith(os.path.realpath(os.path.join(HOME, ".claude")) + os.sep)}


def read_now(url):
    """A read of the preflight: one without a connection ends at once (cause no-answer) instead of being asked again
    for GITLAB_RETRY_MINUTES; the bounded repetition of a timeout or a 5xx stays."""
    return gitlab_get(url, 0)


def default_branches(c, main):
    """(text, hold) of the default branch of every repo of the contract, and the state of the first one GitLab gave
    no answer for, or None: the repos after it are not asked."""
    states, offline = {}, None
    for name, cfg in c["repos"].items():
        try:
            states[name] = offline or default_branch_state(name, cfg, main)
        except Refused as e:
            offline = states[name] = ("API unavailable (no answer: %s)" % e, "unknown")
    return states, offline


def default_branch_state(name, cfg, main):
    """(text, hold) of the default branch of a repo: hold None when it admits, 'red' for a failed pipeline (a fix ticket is
    not held by it, as in the merge step), 'unknown' when the state cannot be shown or the merge step would wait for a
    pipeline that does not run. Refused only for a read without an answer."""
    if cfg.get("pipeline", True) is False:
        return "no pipeline (contract)", None
    problem = gitlab_api_problem(name, cfg)
    if problem:
        return "unreadable (%s)" % problem, "unknown"
    try:
        return branch_verdict(gitlab_api(name, cfg), cfg, main)
    except Refused as e:
        if e.cause == "no-answer":
            raise
        return "API unavailable (%s)" % e, "unknown"


def branch_verdict(api, cfg, main):
    """The newest pipeline of the default branch judges its head, as in the merge step (red_default_branch). A branch
    without any pipeline has none to wait for. A head without its own pipeline above that pipeline's commit by promotion
    commits only is a promotion-only tip, judged by that pipeline; any other head without its own pipeline is a missing
    pipeline."""
    ref = urllib.parse.quote(main, safe="")
    head = (read_now("%s/repository/branches/%s" % (api, ref)).get("commit") or {}).get("id")
    if not head:
        return "unreadable (GitLab names no head of %s)" % main, "unknown"
    found = read_now("%s/pipelines?ref=%s&order_by=id&sort=desc&per_page=1" % (api, ref))
    newest = found[0] if found else {}
    if not newest:
        return "no pipeline of %s at %s" % (main, head[:12]), None
    if newest.get("sha") == head:
        return pipeline_state("", head, newest)
    if not only_promotions(api, cfg, newest.get("sha"), head):
        return "missing pipeline at %s (newest pipeline %s is of %s)" % (head[:12], newest.get("id"), str(newest.get("sha"))[:12]), "unknown"
    return pipeline_state("promotion-only tip", head, newest)


def pipeline_state(label, head, p):
    """Only a failed pipeline is red; one that ended otherwise holds nothing; one that neither runs nor ended (manual) is
    waited for by the merge step until its deadline, so it holds."""
    status = p.get("status")
    kind = "green" if status == "success" else "red" if status == "failed" else "running" if status in RUNNING_PIPELINE \
        else "ended" if status in ENDED_PIPELINE else "waits"
    text = "%s at %s (pipeline %s %s %s%s)" % (label or kind, head[:12], p.get("id"), status, p.get("web_url", ""),
                                             " of %s" % p["sha"][:12] if label else "")
    if kind == "waits":
        return text + ": the merge step waits for it to end", "unknown"
    return text, "red" if kind == "red" else None


def only_promotions(api, cfg, base, head):
    """True when every commit from `base` to `head` is a promotion commit of a repo of `promoted_by`, titled
    `Promote <repo> to <commit>` as the promotion job of the project writes it."""
    names = cfg.get("promoted_by", [])
    if not names or not base:
        return False
    compared = read_now("%s/repository/compare?from=%s&to=%s&straight=true" % (api, base, head))
    title = PROMOTION_TITLE % "|".join(map(re.escape, names))
    commits = compared.get("commits") or []
    return bool(commits) and not compared.get("compare_timeout") and all(
        re.fullmatch(title, str(commit.get("title"))) for commit in commits)


def read_text(path):
    """The text of a file, '' when it does not exist, None when it exists and cannot be read."""
    if not os.path.exists(path):
        return ""
    try:
        with open(path, encoding="utf-8") as f:
            return f.read()
    except (OSError, UnicodeDecodeError):
        return None


def ticket_commands(t, c):
    """(where, command) of what a run of the ticket runs: its check and proof, the check of each of its repos and, with a
    proof, the proof setup of the contract."""
    found = [("check", t.get("check")), ("proof", t.get("proof"))]
    found += [("check of repo " + name, c["repos"].get(name, {}).get("check")) for name in repo_names(t)]
    found += [("proof_setup", c.get("proof_setup"))] if t.get("proof") else []
    return [(where, command) for where, command in found if command]


def start_reasons(t, ctx):
    """Every refusal `start` would meet before a run, as one line each, and a status `start` begins no new run in."""
    refusals = list(ticket_refusals(ctx.c, ctx.ts, ctx.state, t)) + list(run_refusals(ctx.project, ctx.c, t, None))
    reasons = [message.replace(":\n  ", ": ").replace("\n  ", "; ") for message, _, _ in refusals]
    status = status_of(ctx.state, t["id"])
    return reasons + (["status %s: it must not start" % status] if status in NO_NEW_RUN else [])


def repo_reasons(t, ctx):
    held = [(name, ctx.branches[name]) for name in repo_names(t) if name in ctx.branches]
    return ["repo %s: %s" % (name, text) for name, (text, hold) in held if hold == "unknown" or (hold == "red" and not is_fix(t))]


def authority_reasons(t, ctx):
    """The owner's word the ticket lacks: a ticket set to wait for the owner, an open question in the owner inbox whose
    heading names it among its tickets."""
    reasons = ["authority: waits for the owner (status waiting-for-owner)"] if status_of(ctx.state, t["id"]) == "waiting-for-owner" else []
    if ctx.inbox is None:
        return reasons + ["authority: the owner inbox %s cannot be read" % ctx.c["decisions"]]
    named = re.compile(r"(?<![\w-])%s(?![\w-])" % re.escape(t["id"]))
    if any(named.search(ids) for ids in INBOX_ENTRY.findall(ctx.inbox)):
        reasons.append("authority: open question in %s" % ctx.c["decisions"])
    return reasons


def credential_reasons(t, ctx):
    return ["%s reads an owner credential; needs the independent supervisor check" % where
            for where, command in ticket_commands(t, ctx.c) if reads_owner_credential(command)]


def leftover_reasons(t, ctx):
    """Leftovers in leftovers.md of the ticket itself or of one of its deps: the master has not given them an owner."""
    if ctx.leftovers is None:
        return ["leftovers: %s cannot be read" % ctx.leftovers_file]
    return ["leftovers of %s in %s have no owner" % (tid, ctx.leftovers_file)
            for tid in [t["id"]] + t["deps"] if tid in ctx.leftovers]


def probe_reasons(t, ctx):
    """Each probe of the header `probes`, `<repo> <job> <seconds>`: its newest run on the default branch of that repo
    that succeeded or failed, among the last 100 such jobs GitLab lists, must have succeeded within its budget."""
    reasons = []
    for probe in as_list(t.get("probes", "")):
        parts = probe.split()
        if len(parts) != 3 or not re.fullmatch(r"\d+", parts[2]):
            reasons.append("probe '%s' is not '<repo> <job> <seconds>'" % probe)
        elif parts[0] not in ctx.c["repos"]:
            reasons.append("probe '%s': repo %s is not in the contract" % (probe, parts[0]))
        else:
            reasons += probe_reason(ctx, *parts)
    return reasons


def probe_reason(ctx, repo, job, budget):
    jobs = probe_jobs(ctx, repo)
    if isinstance(jobs, str):
        return ["probe %s %s: %s" % (repo, job, jobs)]
    ran = next((j for j in jobs if j.get("name") == job and j.get("ref") == ctx.main and j.get("status") in ("success", "failed")), None)
    if not ran:
        return ["probe %s %s: no successful or failed run on %s among the last 100 jobs" % (repo, job, ctx.main)]
    if ran["status"] == "failed":
        return ["probe %s %s failed in its newest run on %s, job %s" % (repo, job, ctx.main, ran.get("id"))]
    if not (ran.get("started_at") and ran.get("finished_at")):
        return ["probe %s %s: job %s names no start or end" % (repo, job, ran.get("id"))]
    seconds = (gitlab_time(ran["finished_at"]) - gitlab_time(ran["started_at"])).total_seconds()
    if seconds > int(budget):
        return ["probe %s %s took %d s in job %s, more than its budget of %s s" % (repo, job, seconds, ran.get("id"), budget)]
    return []


def probe_jobs(ctx, repo):
    """The last 100 successful or failed jobs of a repo, newest first, read once per command; why not as text."""
    if repo not in ctx.jobs:
        problem = ctx.offline[0] if ctx.offline else gitlab_api_problem(repo, ctx.c["repos"][repo])
        try:
            jobs = problem or read_now("%s/jobs?scope%%5B%%5D=success&scope%%5B%%5D=failed&per_page=100" % gitlab_api(
                repo, ctx.c["repos"][repo]))
        except Refused as e:
            jobs = "API unavailable (%s)" % e
        ctx.jobs[repo] = jobs if isinstance(jobs, (list, str)) else "unreadable (GitLab answered no list of jobs)"
    return ctx.jobs[repo]


def supply_reasons(t, ctx):
    """(reasons, not declared) for pool hours and money: what the ticket needs (header `pool_hours`, the budget of its
    effort) against what is left. Not declared when the ticket names no need or the contract no supply."""
    needs = {"pool hours": float(t["pool_hours"]) if NUMBER.fullmatch(t.get("pool_hours", "")) else None,
             "money": ctx.c.get("budget_usd", {}).get(t.get("effort"))}
    reasons, undeclared = [], []
    for label, _ in SUPPLIES:
        value, problem = ctx.supply[label]
        if needs[label] is None or (value is None and not problem):
            undeclared.append(label)
        elif problem:
            reasons.append("%s: unreadable, %s" % (label, problem))
        elif needs[label] > ctx.left[label]:
            reasons.append("%s: needs %g, %g left" % (label, needs[label], ctx.left[label]))
    return reasons, undeclared, needs


def admission_of(t, ctx):
    """(reasons, not declared) of one ticket; what an admitted ticket needs of pool hours and money is no longer left for
    the next ticket of the set."""
    reasons = start_reasons(t, ctx) + repo_reasons(t, ctx) + authority_reasons(t, ctx) + credential_reasons(t, ctx)
    reasons += leftover_reasons(t, ctx) + probe_reasons(t, ctx)
    supply, undeclared, needs = supply_reasons(t, ctx)
    reasons += supply
    if not reasons:
        for label in needs:
            if needs[label] is not None and ctx.left[label] is not None:
                ctx.left[label] -= needs[label]
    return reasons, undeclared + [key for key in DECLARED_IN_TICKET if not t.get(key)]


def admission_context(project, c, ts):
    """What every ticket of the set is held against, each read once: the default branch of every repo of the contract,
    the supplies, the owner inbox and the leftovers."""
    main = c.get("main_branch", "main")
    branches, offline = default_branches(c, main)
    ctx = SimpleNamespace(project=project, c=c, ts=ts, main=main, state=read_state(project, c), jobs={}, branches=branches,
                          offline=offline, supply={label: number_from(c, project, key) for label, key in SUPPLIES},
                          inbox=read_text(os.path.join(project, c["decisions"])),
                          leftovers_file=os.path.join(os.path.dirname(c["decisions"]), "leftovers.md"))
    ctx.left = {label: value for label, (value, _) in ctx.supply.items()}
    text = read_text(os.path.join(project, ctx.leftovers_file))
    ctx.leftovers = None if text is None else set(LEFTOVER_ENTRY.findall(text))
    return ctx


def cmd_admit(a):
    """Which of the tickets asked for can be admitted now, and every reason one cannot. Reads only: GitLab by GET, the
    project's files and git, and the contract commands runner_hours and usd_left, which must only print; it writes
    nothing and launches nothing. Exit 0 when every ticket can be admitted, 4 when one is held."""
    project = os.path.abspath(a.project)
    c = load_contract(project)
    ts = load_tickets(project, c)
    print("Versions: cli %(cli)s, rules %(rules)s" % factory_version(project))
    ctx = admission_context(project, c, ts)
    for name, (text, _) in ctx.branches.items():
        print("Project %s: %s" % (name, text))
    for label, key in SUPPLIES:
        value, problem = ctx.supply[label]
        print("%s: %s" % (label.capitalize(), "%g left" % value if value is not None else "unreadable, " + problem if problem
                          else "not declared (no %s in the contract)" % key))
    held = False
    for tid in a.tickets:
        reasons, undeclared = admission_of(ts[tid], ctx) if tid in ts else (["Ticket %s not found" % tid], [])
        for reason in reasons:
            print("%s held: %s" % (tid, reason))
        if not reasons:
            print("%s admitted" % tid)
        if undeclared:
            print("%s not declared: %s" % (tid, ", ".join(undeclared)))
        held = held or bool(reasons)
    sys.exit(4 if held else 0)


def setup_stamp(project):
    return os.path.join(project, ".agentic-run", "proofs", "setup.stamp")


def drop_setup_stamp(project):
    """The cluster may have changed (a run took a resource lock, or `down` stopped it): the next proof round sets up again."""
    if os.path.exists(setup_stamp(project)):
        os.remove(setup_stamp(project))


def setup_state(project, c):
    """What a proof setup is valid for: the setup command and the main commit of every repo of the contract."""
    main = c.get("main_branch", "main")
    return {"setup": c.get("proof_setup"), "main": {
        name: git(os.path.normpath(os.path.join(project, cfg.get("path", "."))), "rev-parse", "--verify", "-q", main, check=False)
        for name, cfg in c["repos"].items()}}


BOOK_PROOFS = "agentic-run: proofs checked"


def cmd_proofs(a):
    """Run the deferred e2e proofs against main under the k3d lock. Passed rows leave proofs.md. The same command in the
    same directory runs once per round. Rows of other tickets (--only), red and skipped rows stay. The bookkeeping commit of
    the round moves main of the project repo without a deployment, so the setup stamp is renewed when that commit is all
    that moved since the setup. The cluster stays up; `down` stops it."""
    project = os.path.abspath(a.project)
    c = load_contract(project)
    ts = load_tickets(project, c)
    path = os.path.join(project, os.path.dirname(c["decisions"]), "proofs.md")
    lines = []
    if os.path.isfile(path):
        with open(path, encoding="utf-8") as f:
            lines = f.read().split("\n")
    rows, due = set(), []
    for i, line in enumerate(lines):
        cells = [x.strip() for x in line.strip().strip("|").split("|")]
        if line.startswith("|") and len(cells) == 4 and cells[0] in ts:
            rows.add(i)
            if not a.only or cells[0] == a.only:
                due.append((i, cells[0], cells[1], cells[2].strip("`")))
    if not due:
        print("No deferred proofs.")
        return
    long = [] if a.long else c.get("long_proofs", [])
    todo = [r for r in due if r[3] not in long]
    for _, tid, _, cmd in due:
        if cmd in long:
            print("%-8s %s  %s  (long proof, runs with --long)" % ("SKIPPED", tid, cmd), flush=True)
    skipped = ", %d skipped" % (len(due) - len(todo)) if len(due) > len(todo) else ""
    if not todo:
        print("Proofs: 0 green, 0 red" + skipped)
        return
    refuse_forbidden(c, resource_command(c, "k3d", "start"), c.get("proof_setup"), *[r[3] for r in todo])
    lock = Lock(project, "k3d")
    if not lock.acquire(owner="proofs"):
        die("k3d is locked by %s" % lock.holder(), 4)
    try:
        out_dir, setup, state = os.path.dirname(setup_stamp(project)), c.get("proof_setup"), setup_state(project, c)
        os.makedirs(out_dir, exist_ok=True)
        fresh = all(state["main"].values()) and load_json(setup_stamp(project)) == state
        sets_up = setup and (a.setup or not (fresh or a.skip_setup))
        if not sets_up and not resource_up(project, c, "k3d"):
            die("k3d could not be started", 4)
        if sets_up:
            drop_setup_stamp(project)
            if subprocess.run(setup, shell=True, cwd=project).returncode != 0:
                die("Setup failed: " + setup, 1)
            with open(setup_stamp(project), "w", encoding="utf-8") as f:
                json.dump(state, f, indent=1)
            fresh = True
        elif setup:
            print("Setup skipped (%s): %s" % ("it ran for the current main commits" if fresh else "--skip-setup", setup),
                  flush=True)
        state_rows = read_state(project, c)
        ran, logged, passed, extra = {}, set(), set(), [os.path.relpath(path, project)]
        for i, tid, repo, cmd in todo:
            cwd = os.path.normpath(os.path.join(project, c["repos"].get(repo, {}).get("path", ".")))
            log = os.path.join(out_dir, tid + ".log")
            with open(log, "a" if tid in logged else "w", encoding="utf-8") as f:
                f.write("$ %s  (in %s)\n" % (cmd, cwd))
                f.flush()
                same = ""
                if (cmd, cwd) in ran:
                    same = ", same run as " + os.path.basename(ran[(cmd, cwd)][2])[:-4]
                    f.write("same run as %s\n" % ran[(cmd, cwd)][2])
                else:
                    start, began = os.path.getsize(log), time.time()
                    code = subprocess.run(cmd, shell=True, cwd=cwd, stdout=f, stderr=subprocess.STDOUT).returncode
                    with open(log, "rb") as g:
                        g.seek(start)
                        tail = g.read().decode("utf-8", "replace").strip()[-300:]
                    ran[(cmd, cwd)] = (code == 0, time.time() - began, log, tail)
            logged.add(tid)
            ok, secs, log, tail = ran[(cmd, cwd)]
            print("%-8s %s  %s  (%d s%s)" % ("OK" if ok else "RED", tid, cmd, secs, same), flush=True)
            if ok:
                passed.add(i)
            else:
                print("   log: %s\n   %s" % (os.path.relpath(log, project), tail.replace("\n", "\n   ")), flush=True)
            st_path = os.path.join(project, ".agentic-run", tid, "status.json")
            st = load_json(st_path) or {}
            st.setdefault("status", status_of(state_rows, tid))
            os.makedirs(os.path.dirname(st_path), exist_ok=True)
            st.setdefault("e2e", []).append({"proof": cmd, "result": "passed" if ok else "failed",
                                             "date": datetime.date.today().isoformat(), "minutes": round(secs / 60, 1)})
            with open(st_path, "w", encoding="utf-8") as f:
                json.dump(st, f, ensure_ascii=False, indent=1)
            t, r2 = ts[tid], state_rows.get(tid)
            if r2 and r2[1] == DONE:
                write_result(t, os.path.join(project, ".agentic-run", tid), r2[1], r2[3], r2[4],
                             [x for x in r2[5].split() if x != "–"], date=r2[2])
                extra.append(os.path.relpath(t["path"], project))
        if rows - passed:
            with open(path, "w", encoding="utf-8") as f:
                f.write("\n".join(l for i, l in enumerate(lines) if i not in passed))
        else:
            os.remove(path)
        record(project, c, "proofs", "checked", extra=extra)
        now, main = setup_state(project, c), c.get("main_branch", "main")
        moved = [n for n in now["main"] if now["main"][n] != state["main"][n]]
        if fresh and moved and all(
                os.path.normpath(os.path.join(project, c["repos"][n].get("path", "."))) == project
                and git(project, "rev-parse", main + "~1", check=False) == state["main"][n]
                and git(project, "log", "-1", "--format=%s", main, check=False) == BOOK_PROOFS for n in moved):
            with open(setup_stamp(project), "w", encoding="utf-8") as f:
                json.dump(now, f, indent=1)
        red = len(todo) - len([r for r in todo if r[0] in passed])
        print("Proofs: %d green, %d red%s" % (len(todo) - red, red, skipped))
        sys.exit(0 if not red else 3)
    finally:
        lock.release()


REPORT = "%-10s %-18s %-14s %6s %6s %8s  %s"
NOT_RECORDED = "not recorded"


def from_ticket_session():
    return bool(os.environ.get("AGENTIC_RUN_ID"))


def read_jsonl(path):
    """The lines of a .jsonl record as dicts; None without the file. A line a crash cut short, also in
    the middle of a character, is no record, nor is a line that holds no object."""
    if not os.path.isfile(path):
        return None
    rows = []
    with open(path, "rb") as f:
        for line in f:
            try:
                row = json.loads(line)
            except ValueError:
                continue
            rows += [row] if isinstance(row, dict) else []
    return rows


def receipt_key(row, sessions):
    """What names a line of a record: its `id`; for a line of sessions.jsonl written before the ids its session, role, round
    and recheck, as a resumed session keeps its id over its rounds; None for any other line, which then always counts."""
    if "id" in row:
        return "id", str(row["id"])
    if sessions and row.get("session"):
        return "session", str(row["session"]), str(row.get("role")), str(row.get("round")), bool(row.get("recheck"))
    return None


def receipts(path):
    """The lines of a record, a line replayed counted once: the first line of each key (receipt_key), every line that has
    none. None without the file."""
    rows = read_jsonl(path)
    if rows is None:
        return None
    sessions, seen, kept = os.path.basename(path) == "sessions.jsonl", set(), []
    for row in rows:
        key = receipt_key(row, sessions)
        kept += [row] if key is None or key not in seen else []
        seen.add(key)
    return kept


def run_records(project, tickets, name):
    """The lines of one record file per ticket of the scope, None for a ticket without the file."""
    return {t["id"]: receipts(os.path.join(project, ".agentic-run", t["id"], name)) for t in tickets}


def recorded(per_ticket):
    """Every line of the tickets that have the file, or None when no ticket has it."""
    found = [rows for rows in per_ticket.values() if rows is not None]
    return [row for rows in found for row in rows] if found else None


def counted(counts, order=None):
    return ", ".join("%s %d" % (k, counts[k]) for k in (order or sorted(counts)) if counts.get(k))


def first_round_findings(sessions_by_ticket):
    """Blockers and majors the reviewer found in round 1 as {(checklist, model): n}, or None before any review recorded them.
    The model is the one the provider resolved for the worker of round 1, else the name asked for."""
    counts, seen = {}, False
    for rows in filter(None, sessions_by_ticket.values()):
        reviews = [e for e in rows if e.get("role") == "review" and e.get("round") == 1 and "findings" in e
                   and not e.get("recheck")]
        workers = [e for e in rows if e.get("role") == "worker" and e.get("round") == 1]
        if reviews and workers:
            seen = True
            model = ",".join(workers[0].get("resolved") or []) or str(workers[0].get("model"))
            for f in reviews[-1]["findings"]:
                key = "%s/%s" % (f.get("checklist"), model)
                counts[key] = counts.get(key, 0) + 1
    return counts if seen else None


def red_to_fix_minutes(project, tickets):
    """Per ticket whose status file holds both times: the minutes from the red default-branch pipeline to the merged fix."""
    out = []
    for t in tickets:
        st = load_json(os.path.join(project, ".agentic-run", t["id"], "status.json")) or {}
        if st.get("red_at") and st.get("fixed_at"):
            out.append("%s %d" % (t["id"], round((gitlab_time(st["fixed_at"]) - gitlab_time(st["red_at"])).total_seconds() / 60)))
    return out


def unrecorded(reason):
    return "%s (%s)" % (NOT_RECORDED, reason)


NO_EFFORT = unrecorded("no session of the scope carries effort")
NO_EVENTS = unrecorded("no events.jsonl in a run folder of the scope")
NO_STARTS = unrecorded("no .agentic-run/starts.jsonl")
NO_COMMANDS = unrecorded("no .agentic-run/_master/commands.jsonl")
NO_PIPELINES = unrecorded("no status.json of the scope holds pipelines")
NO_HOURS = unrecorded("no start recorded runner_hours")


def measures(project, scope):
    """The ten measures of the premortem (spec m6, 5.11) as printed lines: a number, or `not recorded` with the reason where
    nothing was recorded. A measure that counts sessions counts only when sessions of this script version (those with
    `effort`) exist."""
    ids = {t["id"] for t in scope}
    sessions_by_ticket = run_records(project, scope, "sessions.jsonl")
    sessions = recorded(sessions_by_ticket) or []
    era = any("effort" in e for e in sessions)
    events = recorded(run_records(project, scope, "events.jsonl"))
    starts = receipts(os.path.join(project, ".agentic-run", "starts.jsonl"))
    starts = None if starts is None else [r for r in starts if r.get("ticket") in ids]
    commands = receipts(os.path.join(project, ".agentic-run", "_master", "commands.jsonl"))
    fixes = [t for t in scope if is_fix(t) and "found" in t]
    first = first_round_findings(sessions_by_ticket)
    pauses = [e["pause_minutes"] for e in sessions if "pause_minutes" in e]
    statuses = [load_json(os.path.join(project, ".agentic-run", t["id"], "status.json")) or {} for t in scope]
    pipelines = [x for st in statuses for x in st.get("pipelines", [])] if any("pipelines" in st for st in statuses) else None
    hours = sorted((h for st in statuses for h in st.get("runner_hours", [])), key=lambda h: h["time"])
    patches = sum(os.path.isfile(os.path.join(project, ".agentic-run", t["id"], "round1.patch")) for t in scope)
    fixed = red_to_fix_minutes(project, scope)
    rows = [
        ("state changes recorded", NO_EVENTS if events is None else len(events)),
        ("worker rounds caused by a verdict", sum(e.get("cause", ["none"]) != ["none"] for e in sessions) if era else NO_EFFORT),
        ("starts recorded", NO_STARTS if starts is None else "%d (%s)" % (len(starts), ", ".join(
            "%s %d" % (o, sum(r.get("outcome") == o for r in starts)) for o in ("started", "refused", "blocked")))),
        ("fix tickets with found", "%d of %d (%s)" % (len(fixes), sum(is_fix(t) for t in scope), counted(
            {f: sum(t["found"] == f for t in fixes) for f in FOUNDS}, FOUNDS)) if fixes
         else unrecorded("no fix ticket of the scope carries found")),
        ("first-round majors and blockers", unrecorded("no first-round review recorded findings") if first is None
         else "%d (%s)" % (sum(first.values()), counted(first))),
        ("first-round diffs kept", patches if era else NO_EFFORT),
        ("commands outside ticket sessions recorded", NO_COMMANDS if commands is None else len(commands)),
        ("pauses on a usage limit", "%d (%d min)" % (len(pauses), sum(pauses)) if era else NO_EFFORT),
        ("pipelines read: %s, runner hours left at the last start" % (NO_PIPELINES if pipelines is None else len(pipelines)),
         hours[-1]["hours"] if hours else NO_HOURS),
        ("minutes from a red default-branch pipeline to its fix",
         ", ".join(fixed) or unrecorded("no status.json of the scope holds red_at and fixed_at"))]
    return ["Measures"] + ["%2d %s: %s" % (n, label, value) for n, (label, value) in enumerate(rows, 1)]


def minutes_of(spans):
    """(cumulative, wall) minutes of (start, end) spans: the sum of their lengths, and the length of their union, which
    counts a minute that several spans share once."""
    total = wall = 0.0
    reach = None
    for begin, end in sorted(spans):
        total += (end - begin).total_seconds()
        wall += max((end - max(begin, reach or begin)).total_seconds(), 0)
        reach = max(end, reach or end)
    return round(total / 60), round(wall / 60)


WAITS = ("session", "lock", "merge", "pipeline", "master", "owner")


def waits(events_by_ticket):
    """Seconds the runs spent per kind of wait, the part of `waiting_for` before its colon: each event of a run lasts until
    its next one; the last event of a run is still open and not counted."""
    spent = dict.fromkeys(WAITS, 0.0)
    for rows in filter(None, events_by_ticket.values()):
        timed = sorted((datetime.datetime.fromisoformat(e["time"]), str(e.get("waiting_for")).split(":")[0])
                       for e in rows if e.get("time"))
        for (begin, kind), (end, _) in zip(timed, timed[1:]):
            if kind in spent:
                spent[kind] += (end - begin).total_seconds()
    return spent


TOKEN_NAMES = ("input", "cache new", "cache read", "output")


def span_seconds(e):
    return (datetime.datetime.fromisoformat(e["end"]) - datetime.datetime.fromisoformat(e["start"])).total_seconds()


def token_counts(sessions):
    """Per kind of TOKEN_KEYS: the sum the sessions reported and how many of them reported no number for it. Each kind is its
    own count, so a cached token is counted once, as cache new or cache read, and never again as input."""
    values = [[(e.get("tokens") or {}).get(key) for e in sessions] for key in TOKEN_KEYS]
    return [(sum(v for v in kind if v is not None), sum(v is None for v in kind)) for kind in values]


def usage_lines(keyed):
    """Per key, a tuple of names, of the (key, session) pairs: sessions, minutes, tokens and cost. Tokens or a cost that no
    session of the key reported are `not reported`, never 0; sessions without a number for each kind of token or without a
    cost are counted and named (a provider that reports no cost)."""
    groups = collections.defaultdict(list)
    for key, e in keyed:
        groups[key].append(e)
    for key, rows in sorted(groups.items()):
        n, costs = len(rows), [e["usd"] for e in rows if e.get("usd") is not None]
        cost = "cost not reported" if not costs else "$%.2f" % sum(costs) + (
            ", %d without a reported cost" % (n - len(costs)) if len(costs) < n else "")
        untold = sum(any((e.get("tokens") or {}).get(k) is None for k in TOKEN_KEYS) for e in rows)
        told = "tokens not reported" if untold == n else "tokens %s" % ", ".join(
            "%s %d" % (name, total) for name, (total, _) in zip(TOKEN_NAMES, token_counts(rows))) + (
            ", %d without tokens" % untold if untold else "")
        yield " usage %s: %d sessions, %d min, %s, %s" % (
            "/".join(key), n, round(sum(span_seconds(e) for e in rows) / 60), told, cost)


def throughput(project, scope):
    """The block Throughput: cumulative and wall minutes of the sessions and of the pauses on a usage limit, the run time by
    what the runs waited for (the lead time of measure 1 split), usage by model, effort and role, pool hours and pipelines,
    the master, the owner, refused starts by cause and the scope. A field no record holds says so and why; it is never 0."""
    sessions = recorded(run_records(project, scope, "sessions.jsonl")) or []
    era = any("effort" in e for e in sessions)
    measured = [e for e in sessions if "effort" in e and e.get("start") and e.get("end")]
    pauses = [e for e in sessions if "pause_minutes" in e and e.get("start")]
    events = run_records(project, scope, "events.jsonl")
    statuses = [load_json(os.path.join(project, ".agentic-run", t["id"], "status.json")) or {} for t in scope]
    hours = sorted((h for st in statuses for h in st.get("runner_hours", [])), key=lambda h: h["time"])
    pipelines = [x for st in statuses for x in st.get("pipelines", [])] if any("pipelines" in st for st in statuses) else None
    ids = {t["id"] for t in scope}
    starts = receipts(os.path.join(project, ".agentic-run", "starts.jsonl"))
    commands = receipts(os.path.join(project, ".agentic-run", "_master", "commands.jsonl"))
    spans = [(datetime.datetime.fromisoformat(e["start"]), datetime.datetime.fromisoformat(e["end"])) for e in measured]
    paused = [(datetime.datetime.fromisoformat(e["start"]), datetime.datetime.fromisoformat(e["start"])
               + datetime.timedelta(minutes=e["pause_minutes"])) for e in pauses]
    spent = waits(events)
    lines = ["Throughput",
             " sessions: " + ("%d, cumulative %d min, wall %d min" % ((len(spans),) + minutes_of(spans)) if measured else NO_EFFORT),
             " pauses on a usage limit: " + ("%d, cumulative %d min, wall %d min" % ((len(paused),) + minutes_of(paused))
                                             if era else NO_EFFORT),
             " run time by wait: " + (", ".join("%s %d min" % (k, round(spent[k] / 60)) for k in WAITS)
                                      if recorded(events) is not None else NO_EVENTS)]
    lines += list(usage_lines(((str(e.get("model")), str(e.get("effort")), str(e.get("role"))), e) for e in measured)) or [
        " usage by model, effort and role: " + NO_EFFORT]
    lines += [" pool: %s; pipelines: %s" % (pool_use(hours), NO_PIPELINES if pipelines is None else pipeline_minutes(pipelines)),
              " wake use: " + unrecorded("no record of the installation holds a wake"),
              " master: %s; its own sessions: %s" % ("commands " + NO_COMMANDS if commands is None else
                                                     "%d commands outside ticket sessions" % len(commands),
                                                     unrecorded("they run outside the script")),
              " owner: its own minutes: " + unrecorded("no record holds them"),
              " capacity: " + (NO_STARTS if starts is None else "starts refused by cause: " + (counted(collections.Counter(
                  str(r.get("cause")) for r in starts if r.get("ticket") in ids and r.get("outcome") == "refused")) or "none")),
              " scope: %d tickets, %s" % (len(scope), counted({e: sum(t.get("effort") == e for t in scope) for e in EFFORTS},
                                                               EFFORTS))]
    return lines


def pool_use(hours):
    """The runner hours used between the readings of the hours left: each fall counts; a rise, such as the reset of a month,
    is no use and is named."""
    if not hours:
        return NO_HOURS
    left = [h["hours"] for h in hours]
    rises = sum(later > earlier for earlier, later in zip(left, left[1:]))
    return "%g runner hours used, %g left at the first start, %g at the last%s" % (
        sum(max(earlier - later, 0) for earlier, later in zip(left, left[1:])), left[0], left[-1],
        ", %d rise%s not counted as use" % (rises, "" if rises == 1 else "s") if rises else "")


def pipeline_minutes(pipelines):
    """The pipelines the gate read and their minutes; one without a duration adds none and is named."""
    timed = [p["seconds"] for p in pipelines if isinstance(p.get("seconds"), (int, float))]
    if not timed:
        return "%d read, duration not recorded" % len(pipelines)
    return "%d read, %d min%s" % (len(pipelines), round(sum(timed) / 60), ", %d without a recorded duration" % (
        len(pipelines) - len(timed)) if len(timed) < len(pipelines) else "")


FORECAST_AFTER = 5


def forecast(c, scope, state, figures):
    """The block Forecast, triggered by the fifth distinct completed ticket of the scope and due once a day after it: the
    pace, the medians of minutes and cost per effort of the completed tickets, what the remaining tickets take at them, and
    the reference of the contract (`forecast_reference`), printed once and added to no total. No cost is derived from the
    tokens of a provider that reports no cost. A ticket counts once however often its records repeat, on the day of its
    Result or today, whichever is earlier; one without recorded minutes or a reported cost is left out of that median and
    named."""
    today = datetime.date.today()
    done = sorted((min(state[t["id"]][2], today.isoformat()), t["id"]) for t in scope if status_of(state, t["id"]) == DONE)
    if len(done) < FORECAST_AFTER:
        return ["Forecast", " not triggered: %d of %d distinct completed tickets" % (len(done), FORECAST_AFTER)]
    first, fifth = (datetime.date.fromisoformat(done[i][0]) for i in (0, FORECAST_AFTER - 1))
    days = (today - first).days + 1
    pace = len(done) / days
    efforts = {t["id"]: t.get("effort") for t in scope}
    medians, notes = {}, []
    for effort in EFFORTS:
        sample = [figures[tid] for _, tid in done if efforts[tid] == effort]
        timed = [f["minutes"] for f in sample if f["minutes"] is not None]
        costs = [f["cost"] for f in sample if f["cost"] and not f["unreported"]]
        if timed:
            medians[effort] = (statistics.median(timed), statistics.median(costs) if costs else None)
            notes.append("%s %d min %s (%d tickets%s%s)" % (
                effort, medians[effort][0], "$%.2f" % medians[effort][1] if costs else "cost not reported", len(sample),
                ", %d without recorded minutes" % (len(sample) - len(timed)) if len(timed) < len(sample) else "",
                ", %d without a reported cost" % (len(sample) - len(costs)) if len(costs) < len(sample) else ""))
        elif sample:
            notes.append("%s minutes not recorded (%d tickets)" % (effort, len(sample)))
    left = [efforts[t["id"]] for t in scope if status_of(state, t["id"]) != DONE]
    unsampled = collections.Counter(e for e in left if e not in medians)
    unpriced = collections.Counter(e for e in left if e in medians and medians[e][1] is None)
    ref = c.get("forecast_reference")
    return ["Forecast",
            " trigger: the fifth distinct completed ticket on %s, daily since: %d forecasts to %s" % (
                fifth, (today - fifth).days + 1, today.isoformat()),
            " pace: %d completed in %d days, %.2f a day" % (len(done), days, pace),
            " medians: " + ", ".join(notes),
            " remaining: %d tickets (%s): %d min, $%.2f at the medians of their effort, about %d days at the pace%s" % (
                len(left), counted(collections.Counter(left), EFFORTS), sum(medians[e][0] for e in left if e in medians),
                sum(medians[e][1] or 0 for e in left if e in medians), math.ceil(len(left) / pace),
                ("; no completed sample: " + counted(unsampled, EFFORTS) if unsampled else "")
                + ("; no reported cost: " + counted(unpriced, EFFORTS) if unpriced else "")),
            " reference: " + ("USD %.2f, %s; counted once, added to no total, never a price of a provider that reports no "
                              "cost" % (ref["usd"], ref["source"]) if ref else "not declared (no forecast_reference in the contract)")]


SAMPLES = 3
INCOMPLETE = "incomplete sample (a session without its times or tokens)"


def counted_runs(c, project, scope, state, starts):
    """(counted, skipped): [(id, cli digest)] of the completed tickets of the scope, in the order they completed, whose last run
    the installed Factory started with its version recorded, which passed and whose gate read a green pipeline of every repo;
    (id, why) of every other completed ticket."""
    last = {r.get("ticket"): r for r in starts if r.get("outcome") == "started"}
    counted, skipped = [], []
    tickets = {t["id"]: t for t in scope if status_of(state, t["id"]) == DONE}
    for _, tid in sorted((state[tid][2], tid) for tid in tickets):
        run, st = last.get(tid), load_json(os.path.join(project, ".agentic-run", tid, "status.json")) or {}
        version = (run or {}).get("version")
        why = ("no run of the Factory recorded" if run is None else
               "its last run recorded no version of the Factory" if not isinstance(version, dict) else
               "its last run was not started by the installed Factory" if version.get("installed") is not True else
               "its last run ended %s" % run.get("cause") if run.get("cause") != "passed" else
               "its gate read no green pipeline" if any(gate_problem(c, st, repo) for repo in repo_names(tickets[tid])) else "")
        if why:
            skipped.append((tid, why))
        else:
            counted.append((tid, str(version.get("cli"))))
    return counted, skipped


def sample_of(rows):
    """Minutes, tokens per kind and cost of the sessions of one ticket, and whether they form a complete sample: every
    session with its start, end and a number for each kind of token. The cost is None unless every session reported one."""
    ran = [e for e in rows if "pause_minutes" not in e]
    timed = [e for e in ran if e.get("start") and e.get("end")]
    counts = token_counts(ran)
    costs = [e.get("usd") for e in ran]
    return {"minutes": sum(span_seconds(e) for e in timed) / 60, "tokens": [total for total, _ in counts],
            "cost": None if None in costs else sum(costs), "complete": bool(ran) and len(timed) == len(ran) and not any(
                missing for _, missing in counts), "ids": {e.get("session") for e in ran} - {None}}


def minutes_label(sessions):
    """The cumulative minutes of the sessions with both times, naming those without; `minutes not recorded` when none has
    them, never 0."""
    timed = [e for e in sessions if e.get("start") and e.get("end")]
    if not timed:
        return "minutes " + NOT_RECORDED
    untimed = len(sessions) - len(timed)
    return "%d min" % round(sum(span_seconds(e) for e in timed) / 60) + (
        " (%d sessions without times)" % untimed if untimed else "")


def overrun_of(c, size, median, holdout):
    """Whether the median of the samples foresaw the holdout going over overrun_factor times the budget of its size."""
    budget, factor = c.get("budget_usd", {}).get(size), c.get("overrun_factor")
    if median is None or holdout is None:
        return "overruns not judged: cost not reported"
    if budget is None or factor is None:
        return "overruns not judged: no budget for %s" % size
    over = over_budget(c, size, holdout)
    return "holdout $%.2f %s %s times the budget $%.2f, the median %s: %s" % (
        holdout, "over" if over else "within", factor, budget, "over" if over_budget(c, size, median) else "not",
        "a missed overrun" if over and not over_budget(c, size, median) else "no missed overrun")


def estimate(c, cell, tickets, samples_of):
    """One line for a cell (version, route, size): the medians of at least SAMPLES complete comparable tickets, judged against
    a holdout that is the last of the cell and no sample, so no holdout serves twice; else why the cell supports none."""
    label = "/".join(cell)
    if len(tickets) < SAMPLES + 1:
        return (" estimate %s: not supported, %d complete comparable tickets of the %d samples and the distinct holdout it "
                "needs" % (label, len(tickets), SAMPLES))
    samples, holdout = [samples_of[t] for t in tickets[:-1]], samples_of[tickets[-1]]
    costs = [x["cost"] for x in samples]
    median = None if None in costs else statistics.median(costs)
    largest = max(x["minutes"] for x in samples)
    above = holdout["minutes"] > largest
    return (" estimate %s: samples %s, holdout %s; median %d min, tokens %s, %s; holdout %d min, %s the largest sample of %d "
            "min: %s; %s" % (
                label, ", ".join(tickets[:-1]), tickets[-1], round(statistics.median(x["minutes"] for x in samples)),
                ", ".join("%s %d" % (name, round(statistics.median(x["tokens"][i] for x in samples)))
                          for i, name in enumerate(TOKEN_NAMES)),
                "cost not reported" if median is None else "$%.2f" % median, round(holdout["minutes"]),
                "above" if above else "within", round(largest),
                "an early stop at a limit there" if above else "no early stop at a limit there",
                overrun_of(c, cell[2], median, holdout["cost"])))


def interruptions(starts, counted_ids):
    """Per cli digest: the refused starts, and the runs of tickets not counted that were blocked or did not pass."""
    found = collections.defaultdict(lambda: collections.defaultdict(collections.Counter))
    for r in starts:
        version, outcome = r.get("version"), r.get("outcome")
        if isinstance(version, dict) and (outcome == "refused" or r.get("ticket") not in counted_ids and (
                outcome == "blocked" or outcome == "started" and r.get("cause") != "passed")):
            found[str(version.get("cli"))][outcome][str(r.get("cause"))] += 1
    return [" refusals and interruptions %s: %s" % (cli, ", ".join(
        "%s %d (%s)" % (o, sum(found[cli][o].values()), counted(found[cli][o])) for o in ("refused", "started", "blocked")
        if found[cli][o])) for cli in sorted(found)]


def analysis(c, project, scope, state):
    """The block Analysis (MAN-94), read only: triggered once by the fifth counted completed ticket (counted_runs), then the
    counted tickets by version and size, the refusals and interruptions apart from them, usage by version, provider, size,
    role, model and effort, and per cell an estimate where its samples support one. The completed tickets that do not count
    are named by their reason. The provider of a session is `claude` where its line names none, as the script writes it."""
    starts = sorted(receipts(os.path.join(project, ".agentic-run", "starts.jsonl")) or [], key=lambda r: str(r.get("time")))
    counted_list, skipped = counted_runs(c, project, scope, state, starts)
    version_of = dict(counted_list)
    if len(counted_list) < FORECAST_AFTER:
        head = " not triggered: %d of %d distinct counted completed tickets" % (len(counted_list), FORECAST_AFTER)
    else:
        fifth = counted_list[FORECAST_AFTER - 1][0]
        head = " trigger: the fifth counted completed ticket %s on %s, once" % (fifth, state[fifth][2])
    reasons = collections.defaultdict(list)
    for tid, why in skipped:
        reasons[why].append(tid)
    lines = ["Analysis", head] + [" not counted, %s: %s" % (why, ", ".join(tids)) for why, tids in reasons.items()]
    if len(counted_list) < FORECAST_AFTER:
        return lines
    sizes = {t["id"]: str(t.get("effort")) for t in scope}
    rows = {tid: found or [] for tid, found in run_records(
        project, [t for t in scope if t["id"] in version_of], "sessions.jsonl").items()}
    attempts = collections.defaultdict(collections.Counter)
    for r in starts:
        if r.get("ticket") in version_of and r.get("outcome") in ("started", "blocked"):
            attempts[r["ticket"]][str(r.get("cause"))] += 1
    groups = collections.defaultdict(list)
    for tid, _ in counted_list:
        groups[(version_of[tid], sizes[tid])].append(tid)
    for (version, size), tids in sorted(groups.items()):
        ran = [e for t in tids for e in rows[t] if "pause_minutes" not in e]
        pauses = [e["pause_minutes"] for t in tids for e in rows[t] if "pause_minutes" in e]
        tried = sum((attempts[t] for t in tids), collections.Counter())
        lines.append(" completed %s/%s: %d tickets, %d attempts (%s), %d worker rounds, %s, %d pauses (%d min)" % (
            version, size, len(tids), sum(tried.values()), counted(tried), sum(e.get("role") == "worker" for e in ran),
            minutes_label(ran), len(pauses), sum(pauses)))
    lines += interruptions(starts, set(version_of))
    lines += list(usage_lines(((version_of[tid], e.get("provider") or "claude", sizes[tid], str(e.get("role")),
                                str(e.get("model")), str(e.get("effort"))), e)
                               for tid, found in rows.items() for e in found
                               if "pause_minutes" not in e and e.get("start") and e.get("end")))
    samples_of, owner_of, twin_of, cells = {}, {}, {}, collections.defaultdict(list)
    for tid, version in counted_list:
        samples_of[tid] = sample_of(rows[tid])
        twin_of[tid] = next((owner_of[i] for i in sorted(samples_of[tid]["ids"]) if i in owner_of), None)
        owner_of.update({i: tid for i in samples_of[tid]["ids"] if i not in owner_of})
        route = "+".join(sorted({e.get("provider") or "claude" for e in rows[tid] if "pause_minutes" not in e}))
        cells[(version, route or "not reported", sizes[tid])].append(tid)
    for cell, tids in sorted(cells.items()):
        complete = []
        for tid in tids:
            why = "duplicate of %s" % twin_of[tid] if twin_of[tid] else "" if samples_of[tid]["complete"] else INCOMPLETE
            if why:
                lines.append(" estimate %s: %s rejected, %s" % ("/".join(cell), tid, why))
            else:
                complete.append(tid)
        lines.append(estimate(c, cell, complete, samples_of))
    return lines


def ticket_figures(project, t, state):
    """Status, worker models in the order they ran, rounds, minutes, cost and e2e results of a ticket, from its run folder,
    else from its Result line, which keeps minutes and cost of a done ticket."""
    run, row = os.path.join(project, ".agentic-run", t["id"]), state.get(t["id"])
    st = load_json(os.path.join(run, "status.json")) or {}
    workers, spent = [], 0.0
    unreported = st.get("unreported_cost", False)
    for e in receipts(os.path.join(run, "sessions.jsonl")) or []:
        workers += [e.get("model")] if e.get("role") == "worker" and "pause_minutes" not in e else []
        spent += e.get("usd") or 0
        unreported = unreported or "pause_minutes" not in e and e.get("usd") is None
    with open(t["path"], encoding="utf-8") as f:
        m = re.search(r"^## Result\n\n- .* · (\d+) min · (?:\$([\d.]+)(?: recorded, some cost )?)?(not reported)?$",
                      f.read(), re.M)
    return {"status": status_of(state, t["id"]),
            "workers": ">".join(dict.fromkeys(filter(None, workers))) or (row[3] if row else "–"),
            "rounds": len(workers) or (row[4] if row else "–"), "minutes": st.get("minutes") or (int(m.group(1)) if m else None),
            "cost": st.get("usd") or (float(m.group(2)) if m and m.group(2) else spent),
            "unreported": unreported or bool(m and m.group(3)),
            "e2e": [e for e in st.get("e2e", []) if isinstance(e, dict)]}


def merged_lines(project, scope, state):
    """Per merge request GitLab merged: the reviewed and the merged commit; then the tickets where the two differ."""
    pairs = [(t["id"], name, m["reviewed"], m["merged"]) for t in scope
             for name, m in recorded_merges(os.path.join(project, ".agentic-run", t["id"])).items() if m.get("merged")]
    for tid, name, reviewed, merged in pairs:
        print("  merge request %s %s (%s): reviewed %s, merged %s" % (
            tid, name, status_of(state, tid), reviewed[:12], merged[:12]))
    if pairs:
        print("Merged is not reviewed: %d of %d tickets" % (
            len({p[0] for p in pairs if p[2] != p[3]}), len({p[0] for p in pairs})))


EVIDENCE_STATES = ("checked", WAITING_MERGE, WAITING, DONE)


def binding_refusals(run, t, st, judged):
    """Why the verdicts of the run folder are not bound to the ticket and to the commits the record says they judged: a
    record of another ticket, criteria reworded since, a verdict file other than the one recorded as clean, a verdict of
    another commit. A record from before `judged_id` and `judged_criteria` is bound by the ticket text (text_unproven)."""
    if st.get("judged_id") not in (None, t["id"]):
        return ["the record is of ticket %s" % st["judged_id"]]
    if st.get("judged_criteria") and st["judged_criteria"] != criteria_digest(t):
        return ["the criteria changed since the verdicts judged them"]
    refusals, repos = [], repo_names(t)
    for name in VERDICTS:
        verdict = read_verdict(os.path.join(run, name))
        if not verdict or verdict[0] != (st.get("judged_verdicts") or {}).get(name):
            refusals.append("%s is not the verdict recorded as clean" % name)
            continue
        sha = (parsed(verdict) or {}).get("sha")
        for repo in [r for r in repos if r in judged]:
            seen = sha.get(repo) if isinstance(sha, dict) else sha if len(repos) == 1 else None
            if seen != judged[repo]:
                cut = 12 if str(seen)[:12] != judged[repo][:12] else None
                refusals.append("%s judged %s of %s, the record %s" % (name, str(seen or "nothing")[:cut], repo, judged[repo][:cut]))
    return refusals


def text_unproven(t, st):
    """A record without the hash of the criteria binds its verdicts by the hash of the whole ticket text, which a later line
    under `## Changes` moves too: then what the verdicts judged cannot be told."""
    if st.get("judged_criteria") or st.get("judged_ticket") == ticket_digest(t):
        return []
    return ["the ticket changed since the verdicts and the record holds no hash of its criteria"]


def merge_refusals(st, repo, judged):
    """An unexplained change of the commit between the verdicts and the merge request, or GitLab's merge; a branch pipeline
    GitLab merged on that was skipped, had not ended success at the merge or ended after it (a late retry). A rebase of the
    merge step is explained: it moves `reviewed` and `judged` together; one from before it did leaves `judged` at
    `rebased_from`, which landing names unproven."""
    m = (st.get("merges") or {}).get(repo) or {}
    p, at = m.get("pipeline") or {}, m.get("merged_at")
    if not m.get("merged"):
        return []
    rebased = m.get("rebased_from") == judged != m.get("reviewed")
    if m.get("reviewed") != judged and not rebased:
        return ["unexplained change: the merge request of %s was reviewed at %s, the verdicts judged %s" % (
            repo, str(m.get("reviewed"))[:12], judged[:12])]
    if m["merged"] != m["reviewed"]:
        return ["unexplained change: %s landed %s, %s %s" % (
            repo, m["merged"][:12], "the rebase made" if rebased else "the verdicts judged", m["reviewed"][:12])]
    if p.get("id") is None:
        return []
    if p.get("status") == "skipped":
        return ["skipped branch pipeline: %s of %s before the merge at %s" % (p["id"], repo, at)]
    if p.get("status") in RUNNING_PIPELINE or p.get("status") == "success" and not p.get("finished_at"):
        return ["late retry: branch pipeline %s of %s was %s at the merge at %s" % (p["id"], repo, p.get("status"), at)]
    if p.get("status") != "success":
        return ["branch pipeline %s of %s was %s at the merge at %s" % (p["id"], repo, p.get("status"), at)]
    if at and gitlab_time(p["finished_at"]) > gitlab_time(at):
        return ["late retry: branch pipeline %s of %s ended at %s, after the merge at %s" % (p["id"], repo, p["finished_at"], at)]
    return []


def required_jobs(c, t, repo):
    return c["repos"].get(repo, {}).get("required_jobs", []) + (as_list(t.get("jobs", "")) if repo == t.get("repo") else [])


def job_refusals(c, t, st, repo):
    """A required job of the repo (contract `required_jobs`, header `jobs`) that a green pipeline the gate read holds as
    anything but success, or does not hold. A red pipeline is no success anyway (repo_evidence), and a record from before
    the gate kept its jobs says nothing of them."""
    refusals = []
    for p in [p for p in st.get("pipelines", []) if p.get("repo") == repo and p.get("status") == "success" and "jobs" in p]:
        ran = {j.get("name"): j.get("status") for j in p["jobs"]}
        refusals += ["skipped required job: %s of %s %s pipeline %s" % (job, repo, "%s in" % ran[job] if job in ran else "not in",
                                                                       p.get("id"))
                     for job in required_jobs(c, t, repo) if ran.get(job) != "success"]
    return refusals


def landing(c, t, st, repo, judged):
    """(text, why it is no success) of how the commit of a repo reached its default branch: a merge request GitLab merged,
    a repo the merge step found no commit of its own in, the squash commit of the local merge, or nothing yet; a revert
    that took the merge back. A merge GitLab named no branch pipeline for is proven by the pipeline of the default branch
    the gate read (repo_evidence)."""
    cfg, m = c["repos"].get(repo, {}), (st.get("merges") or {}).get(repo) or {}
    if not requests_merge(cfg):
        commits = str(st.get("commit", "")).split()
        i = repo_names(t).index(repo)
        merged = st.get("status") in (WAITING, DONE) or str(st.get("note", "")).startswith(PIPELINE_RED)
        if not merged or i >= len(commits):
            return "not landed, no branch pipeline", ["%s: not landed" % repo]
        if judged.startswith(commits[i]):
            return "no commit of its own, %s stays at %s" % (c.get("main_branch", "main"), commits[i]), []
        return "landed %s by squash merge, no branch pipeline" % commits[i], []
    if repo in st.get("nothing_to_merge", []):
        return "no commit of its own, nothing to merge", []
    if not m.get("merged"):
        return "not landed", ["%s: merge request !%s did not land" % (repo, m.get("iid")) if m else "%s: no merge recorded" % repo]
    p, back = m.get("pipeline") or {}, reverted(st).get(repo)
    text = "landed %s by merge request !%s%s, %s" % (
        m["merged"][:12], m.get("iid"), " after a rebase from %s" % m["rebased_from"][:12] if m.get("rebased_from") else "",
        "branch pipeline %s %s" % (p["id"], p.get("status")) if p.get("id") is not None else "no branch pipeline recorded")
    stale = m.get("rebased_from") == judged != m.get("reviewed")
    return text, (["%s: rebased to %s after the verdicts judged %s" % (repo, str(m.get("reviewed"))[:12], judged[:12])]
                  if stale else []) + (
        ["%s: reverted by %s" % (repo, back.get("url") or "!%s" % back.get("iid"))] if back else [])


def gate_problem(c, st, repo):
    """Why the pipeline of a repo the gate read last is no success, "" where it is one or the contract has the repo without a
    pipeline."""
    if c["repos"].get(repo, {}).get("pipeline", True) is False:
        return ""
    read = [p for p in st.get("pipelines", []) if p.get("repo") == repo]
    if not read:
        return "%s: no pipeline read by the gate" % repo
    return "" if read[-1].get("status") == "success" else "%s: pipeline %s %s" % (repo, read[-1].get("id"), read[-1].get("status"))


def repo_evidence(c, t, st, repo, judged):
    """(text, why it is no success) of the part of a row that belongs to a repo: the reviewed commit, how it landed, and the
    pipeline of the default branch the gate read last, with the IDs of its named jobs; a repo whose gate did not read a
    green pipeline is no success, one without a pipeline in the contract needs none."""
    cfg = c["repos"].get(repo, {})
    landed, why = landing(c, t, st, repo, judged)
    gated = [p for p in st.get("pipelines", []) if p.get("repo") == repo]
    if cfg.get("pipeline", True) is False:
        pipeline = "no pipeline (contract)"
    elif not gated:
        pipeline = "pipeline not read yet"
    else:
        last = gated[-1]
        jobs = ", ".join("%s %s %s" % (j.get("name"), j.get("id"), j.get("status")) for j in last.get("jobs", [])) or (
            "jobs not recorded" if "jobs" not in last and required_jobs(c, t, repo) else "")
        pipeline = "pipeline %s %s%s" % (last.get("id"), last.get("status"), " (%s)" % jobs if jobs else "")
    problem = gate_problem(c, st, repo)
    why += [problem] if problem else []
    return "reviewed %s, %s, %s" % (judged[:12], landed, pipeline), why


def merge_day(run, st):
    """The day the ticket merged, the latest of its merges: `merged_at` of each merge request GitLab merged and the
    `merging` events of the local merge; None without either."""
    days = [m["merged_at"][:10] for m in (st.get("merges") or {}).values() if isinstance(m, dict) and m.get("merged_at")]
    days += [e["time"][:10] for e in receipts(os.path.join(run, "events.jsonl")) or []
             if e.get("state") == "merging" and e.get("time")]
    return max(days, default=None)


def criterion_evidence(t, st, item, verdict, merged_on=None):
    """(stage, command, outcome, why it is unproven or '') of one criterion. A criterion marked [proof] is proven only by a
    passed run of the ticket's proof in the proof round on or after the day it merged (`merged_on`); any other one by its
    acceptance, which the verdicts recorded as clean passed."""
    if not item.endswith("[proof]"):
        return "check", t.get("check") or "none in the header", "passed: " + " ".join(str(verdict.get("evidence", "")).split()), ""
    runs = [e for e in st.get("e2e", []) if isinstance(e, dict) and e.get("proof") == t.get("proof")]
    why = "waits for the proof round"
    if runs and runs[-1].get("result") == "passed":
        ran = str(runs[-1].get("date"))
        if not merged_on or ran >= merged_on:
            return "proof", t.get("proof"), "passed in the proof round %s" % ran, ""
        why = "run in the proof round on %s, before the merge on %s" % (ran, merged_on)
    return "proof", t.get("proof") or "none in the header", "unproven: " + why, why


def ticket_evidence(project, c, t, state):
    """(lines, refusals, unproven) of a ticket: one row per criterion and repo, every finding and every check the review
    left unproven, read only from verdicts bound to the commits they judged and judged again by verdict_problems."""
    run = os.path.join(project, ".agentic-run", t["id"])
    st = load_json(os.path.join(run, "status.json")) or {}
    judged = st.get("judged")
    if not isinstance(judged, dict) or not judged:
        return [], ["the run recorded no commit the verdicts judged"], []
    refusals = binding_refusals(run, t, st, judged)
    if refusals:
        return [], refusals, []
    acc, rev = (parsed(read_verdict(os.path.join(run, name))) or {} for name in VERDICTS)
    items, crit = acceptance_items(t), acc.get("criteria") if isinstance(acc.get("criteria"), list) else []
    refusals = ["missing row: %s has no judged commit" % repo for repo in repo_names(t) if repo not in judged]
    if len(crit) != len(items):
        refusals.append("missing row: acceptance.json holds %d criteria for the %d of the ticket" % (len(crit), len(items)))
    problems = [] if refusals else verdict_problems(rev, acc, len(items))[0]
    refusals += ["the recorded verdicts do not pass the gate: " + "; ".join(problems)] if problems else []
    for repo in [r for r in repo_names(t) if r in judged]:
        refusals += merge_refusals(st, repo, judged[repo]) + job_refusals(c, t, st, repo)
    if refusals:
        return [], refusals, []
    findings, omitted = rev.get("findings") or [], rev.get("unproven") or []
    parts = {repo: repo_evidence(c, t, st, repo, judged[repo]) for repo in repo_names(t)}
    lines, unproven, merged_on = [], text_unproven(t, st), merge_day(run, st)
    for n, (item, verdict) in enumerate(zip(items, crit), 1):
        stage, command, outcome, why = criterion_evidence(t, st, item, verdict, merged_on)
        unproven += ["criterion %d %s" % (n, why)] if why else []
        lines += ["%s %d %s: %s, stage %s, command %s, findings %d, omitted %d, %s" % (
            t["id"], n, repo, parts[repo][0], stage, command, len(findings), len(omitted), outcome) for repo in repo_names(t)]
    lines += ["%s finding %s %s:%s: %s" % (t["id"], f.get("severity"), f.get("file"), f.get("line"), f.get("problem"))
              for f in findings]
    lines += ["%s omitted: %s" % (t["id"], text) for text in omitted]
    status = status_of(state, t["id"])
    return lines, [], unproven + [why for repo in repo_names(t) for why in parts[repo][1]] + (
        [] if status == DONE else ["status " + status])


def print_evidence(project, c, scope, state, named):
    """The view `--evidence`: per ticket its rows, then each reason it is refused or unproven, then its verdict, which names
    the hashes of both verdicts. The tickets named, else every ticket of the scope that was checked or merged. Exit 3 unless
    every ticket shown is proven."""
    missing = sorted(set(named) - {t["id"] for t in scope})
    if missing:
        die("Ticket %s not found in the scope" % missing[0], 4)
    shown = [t for t in scope if t["id"] in named] if named else [
        t for t in scope if status_of(state, t["id"]) in EVIDENCE_STATES or red_at_gate(state, t["id"])]
    print("Evidence")
    tally = collections.Counter()
    for t in shown:
        lines, refusals, unproven = ticket_evidence(project, c, t, state)
        hashes = (read_verdict(os.path.join(project, ".agentic-run", t["id"], name)) for name in VERDICTS)
        verdict = "refused" if refusals else "not proven" if unproven else "proven"
        tally[verdict] += 1
        print("\n".join(lines + ["%s refused: %s" % (t["id"], why) for why in refusals] +
                        ["%s unproven: %s" % (t["id"], why) for why in unproven] +
                        ["%s: %s" % (t["id"], verdict) + ("" if refusals else ", acceptance %s and review %s judged the reviewed "
                                                          "commits" % tuple(h[0][:12] for h in hashes))]))
    print("Evidence: %d proven, %d not proven, %d refused" % (tally["proven"], tally["not proven"], tally["refused"]))
    if tally["proven"] != len(shown):
        sys.exit(3)


def cmd_report(a):
    """Per ticket and in total, then the blocks Throughput, Forecast, Analysis and Measures; with --evidence only the rows of
    the evidence. Its data comes from the files of the run folders and the tickets; the records of the measures are in the format
    file, section "Records for the measures of the premortem"."""
    project = os.path.abspath(a.project)
    c = load_contract(project)
    ts, state = load_tickets(project, c), read_state(project, c)
    wanted = milestones(a.milestone) if a.milestone else None
    scope = [t for t in sorted(ts.values(), key=sort_key) if not wanted or t.get("milestone") in wanted]
    if a.evidence is not None:
        return print_evidence(project, c, scope, state, a.evidence)
    print(REPORT % ("ticket", "status", "worker", "rounds", "min", "usd", "e2e result(minutes)"))
    figures = {t["id"]: ticket_figures(project, t, state) for t in scope}
    by_effort = {}
    for t in scope:
        f = figures[t["id"]]
        if f["cost"] and not f["unreported"] and t.get("effort") in EFFORTS:
            by_effort.setdefault(t["effort"], []).append(f["cost"])
        print(REPORT % (t["id"], f["status"], f["workers"], f["rounds"], "–" if f["minutes"] is None else f["minutes"],
                        cost_label(f["cost"], True) if f["unreported"] else "%.2f" % f["cost"],
                        " ".join("%s(%s)" % (e.get("result"), e.get("minutes", "–")) for e in f["e2e"]) or "–"))
    counts = collections.Counter(f["status"] for f in figures.values())
    print("Tickets: %d (%s)" % (len(scope), ", ".join("%s=%d" % kv for kv in sorted(counts.items()))))
    print("Minutes: %d in runs, %.1f in proofs" % (sum(f["minutes"] or 0 for f in figures.values()), sum(
        e.get("minutes") or 0 for f in figures.values() for e in f["e2e"])))
    print("Cost: " + cost_label(sum(f["cost"] for f in figures.values()), any(f["unreported"] for f in figures.values())))
    for effort in [e for e in EFFORTS if e in by_effort]:
        costs, budget = by_effort[effort], c.get("budget_usd", {}).get(effort)
        line = "Effort %s: %d tickets with cost, median $%.2f, " % (effort, len(costs), statistics.median(costs))
        print(line + ("no budget" if budget is None or "overrun_factor" not in c else "budget $%.2f, %d over %s times the budget"
                      % (budget, sum(over_budget(c, effort, x) for x in costs), c["overrun_factor"])))
    merged_lines(project, scope, state)
    fixes = [t for t in scope if is_fix(t)]
    print("Fix tickets: %d" % len(fixes))
    for t in fixes:
        print("  %-10s %-18s %s" % (t["id"], status_of(state, t["id"]), t["title"]))
    print("\n".join(throughput(project, scope) + forecast(c, scope, state, figures) + analysis(c, project, scope, state)
                    + qa_runs(project) + measures(project, scope)))
    log, entries = changelog_entries(project, c)
    if entries is not None:
        print("Changelog: %d entries, %d functional waiting for the owner, in %s" % (
            len(entries), entries.count(FUNCTIONAL_WAITS), os.path.relpath(log, project)))


FUNCTIONAL_WAITS = "functional, waits for the owner"


def changelog_entries(project, c):
    """The path of changelog.md beside the owner inbox and the kind of each of its entries, None without the file."""
    log = os.path.join(project, os.path.dirname(c["decisions"]), "changelog.md")
    if not os.path.isfile(log):
        return log, None
    with open(log, encoding="utf-8") as f:
        return log, re.findall(r"^- \*\*([a-z, ]+)\*\*", f.read().partition("\n## ")[2], re.M)


def cmd_record(a):
    project = os.path.abspath(a.project)
    c = load_contract(project)
    if a.ticket not in load_tickets(project, c):
        die("Ticket %s not found" % a.ticket, 4)
    record(project, c, a.ticket, a.status, note=a.note)
    note_event(os.path.join(project, ".agentic-run", a.ticket), a.status, None,
               {"waiting-for-owner": "owner", DONE: "none"}.get(a.status, "master"))
    print("%s: %s" % (a.ticket, a.status))


def cmd_result(a):
    """Write the Result section for done tickets from the run log and acceptance.json. Commits nothing."""
    project = os.path.abspath(a.project)
    c = load_contract(project)
    ts, rows = load_tickets(project, c), read_state(project, c)
    ids = a.tickets or [i for i, r in rows.items() if r[1] == DONE]
    for tid in ids:
        t, r = ts.get(tid), rows.get(tid)
        run = os.path.join(project, ".agentic-run", tid)
        if not t or not r or r[1] != DONE:
            print("%s: skipped (not done)" % tid)
            continue
        commits = [x for x in r[5].split() if x != "–"]
        print(write_result(t, run, r[1], r[3], r[4], commits, r[6] if r[6] != "–" else "", date=r[2]))


def qa_stories(project):
    """The stories of docs/stories.md as {id: {"title", "as", "journey"}} in file order: only what a blind reader may see, the
    story sentence and its journey. Needs, Source, Risk and Known today of a story name code, spec sections and defects."""
    path = os.path.join(project, QA_STORIES)
    if not os.path.isfile(path):
        die("No %s: the QA pass tests the stories of that file" % QA_STORIES, 4)
    with open(path, encoding="utf-8") as f:
        parts = STORY_HEADING.split(f.read())
    stories = {}
    for sid, title, body in zip(parts[1::3], parts[2::3], parts[3::3]):
        sentence, _, rest = body.split("\n## ", 1)[0].partition("**Journey:**")
        journey = rest.split("\n**", 1)[0].strip()
        if not journey:
            die("Story %s of %s has no **Journey:**" % (sid, QA_STORIES), 4)
        stories[sid] = {"title": title.strip(), "as": sentence.strip(), "journey": journey}
    return stories


def qa_scope(arg, stories):
    """(name of the scope, story IDs): `milestone` is every story, otherwise a comma list of IDs of the file."""
    if arg == "milestone":
        return arg, list(stories)
    ids = list(dict.fromkeys(arg.split(",")))
    unknown = [i for i in ids if i not in stories]
    if unknown:
        die("Unknown story ID %s; %s holds %s" % (", ".join(map(repr, unknown)), QA_STORIES, ", ".join(stories)), 4)
    return "+".join(ids), ids


def qa_origins(hosts):
    """The origins a pass may reach: a host with an optional port, http for a loopback name, https for the rest."""
    for host in hosts:
        if not re.fullmatch(r"[A-Za-z0-9.-]+(:\d{1,5})?", host) or not 1 <= int(host.partition(":")[2] or 1) <= 65535:
            die("--hosts: '%s' is no host (a name with an optional port of 1 to 65535, comma separated)" % host, 4)
    return [("http" if h.partition(":")[0] in QA_LOOPBACK else "https") + "://" + h for h in hosts]


def qa_brief(stories, ids, base_url, origins):
    """The blind parts of the task: story text, expected behaviour, approved targets. Nothing else of the project reaches the reader."""
    return {"stories": "\n\n".join("%s · %s\n%s" % (i, stories[i]["title"], stories[i]["as"]) for i in ids),
            "expected": "\n\n".join("%s\n%s" % (i, stories[i]["journey"]) for i in ids),
            "targets": "Base URL: %s\nOrigins: %s" % (base_url, ", ".join(origins))}


def qa_task(stories, ids, base_url, origins, actions, minutes, folder):
    """The whole task, the five parts QA_TASK_PARTS: the blind ones and the two parameters of the run."""
    return dict(qa_brief(stories, ids, base_url, origins), budget="%d actions and %g minutes" % (actions, minutes), folder=folder)


def qa_prompt(task):
    return "Test this scope of the running system.\n\n" + "\n\n".join(
        "%s:\n%s" % (QA_TASK_HEADINGS[part], task[part]) for part in QA_TASK_PARTS) + "\n"


def tunnel(client, upstream):
    with upstream:
        sockets = [client, upstream]
        while True:
            ready = select.select(sockets, [], [], 60)[0]
            if not ready:
                return
            for source in ready:
                data = source.recv(65536)
                if not data:
                    return
                (upstream if source is client else client).sendall(data)


HOP_BY_HOP = ("connection", "proxy-connection", "keep-alive", "transfer-encoding", "te", "upgrade", "content-length")


@contextlib.contextmanager
def origin_proxy(origins):
    """A forward proxy on a free loopback port that passes only the origins named and answers 403 to every other, a redirect
    to one included: the browser asks it again for each hop. A tunnel (CONNECT) is opened only to a https origin, a plain
    request only to a http one. It runs as a thread of the command, for the life of the session; the port is yielded."""
    parsed = [urllib.parse.urlsplit(o) for o in origins]
    allowed = {(u.scheme, u.hostname.lower(), u.port or (443 if u.scheme == "https" else 80)) for u in parsed}

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_CONNECT(self):
            host, _, port = self.path.rpartition(":")
            if not (host and port.isdigit() and 1 <= int(port) <= 65535):
                return self.send_error(400, "a tunnel needs host:port")
            if ("https", host.lower(), int(port)) not in allowed:
                return self.send_error(403, "%s is not an approved origin" % self.path)
            try:
                upstream = socket.create_connection((host, int(port)), timeout=10)
            except OSError:
                return self.send_error(502)
            self.send_response(200, "Connection established")
            self.end_headers()
            tunnel(self.connection, upstream)

        def forward(self):
            target = urllib.parse.urlsplit(self.path)
            if (target.scheme, (target.hostname or "").lower(), target.port or 80) not in allowed:
                return self.send_error(403, "%s is not an approved origin" % self.path)
            body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
            headers = {k: v for k, v in self.headers.items() if k.lower() not in HOP_BY_HOP}
            upstream = http.client.HTTPConnection(target.hostname, target.port or 80, timeout=30)
            upstream.request(self.command, (target.path or "/") + ("?" + target.query if target.query else ""), body, headers)
            answer = upstream.getresponse()
            data = answer.read()
            self.send_response(answer.status, answer.reason)
            for name, value in answer.getheaders():
                if name.lower() not in HOP_BY_HOP:
                    self.send_header(name, value)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = do_HEAD = do_OPTIONS = forward

        def log_message(self, *args):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield server.server_address[1]
    finally:
        server.shutdown()
        server.server_close()


def download(url):
    with urllib.request.urlopen(url, timeout=60) as answer:
        return answer.read(32 * 1024 * 1024)


def axe_script(tarball, integrity):
    """axe.min.js of the pinned axe-core package (MPL-2.0), taken from the tarball of the npm registry once its sha512 is the one
    pinned in the script; any other bytes are exit 4. The browser loads the file into every page before the page's own scripts."""
    if "sha512-" + base64.b64encode(hashlib.sha512(tarball).digest()).decode() != integrity:
        die("axe-core: the package downloaded is not the pinned one (%s)" % integrity, 4)
    with tarfile.open(fileobj=io.BytesIO(tarball), mode="r:gz") as archive:
        return archive.extractfile("package/axe.min.js").read().decode("utf-8")


def write_qa_mcp(control, origins, port, axe):
    """The only MCP server of the session: the browser, with the allowed origins as its own option, the proxy of the script in
    front and axe-core as an init script of every page. Playwright sends loopback through a proxy by itself (its source,
    chromium.ts, shouldProxyLoopback), and refuses file: addresses and files outside its workspace unless told otherwise."""
    script = os.path.join(control, "axe.min.js")
    with open(script, "w", encoding="utf-8") as f:
        f.write(axe)
    config = os.path.join(control, "qa-playwright.json")
    with open(config, "w", encoding="utf-8") as f:
        json.dump({"browser": {"launchOptions": {"args": list(QA_BROWSER_ARGS)}}}, f, indent=2)
    args = list(QA_BROWSER[1:]) + ["--isolated", "--headless", "--allowed-origins", ";".join(origins), "--proxy-server",
                                   "http://127.0.0.1:%d" % port, "--init-script", script, "--config", config]
    path = os.path.join(control, "qa-mcp.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"mcpServers": {"browser": {"command": QA_BROWSER[0], "args": args}}}, f, indent=2)
    return path


def agent_file(agent):
    """The front matter and the body of the role file of the installation."""
    with open(os.path.join(SKILL, "..", "..", "agents", agent + ".md"), encoding="utf-8") as f:
        return f.read().split("\n---\n", 1)


def qa_agents():
    """The role of the QA session as the value of `--agents`: the restricted mode loads no agent of the user scope, so the role
    comes from the file of the installation itself, its description and its body."""
    head, body = agent_file(QA_AGENT)
    description = re.search(r"^description: (.+)$", head, re.M).group(1)
    return json.dumps({QA_AGENT: {"description": description, "prompt": body.strip()}})


class QaSessions(Sessions):
    """The session of the role `qa`: its own working folder, no project folder, only the browser as an MCP server. It has no shell
    and no tool but the ones of QA_TOOLS: the command line names them (`--tools`, `--allowedTools`, `--disallowedTools`) and
    denies the rest whatever permission mode the contract names (`dontAsk`), and the guard, hooked to every tool, refuses any
    other again. The run of the session (its records, its settings, the browser's configuration) lies in the control folder,
    which no tool of the session writes. Its process group ends with the pass and takes the browser with it."""

    def role_of(self, agent):
        return "qa"

    def __init__(self, folder, control, project, c, actions):
        super().__init__(folder, project, control, [{}], c)
        self.env.update(AGENTIC_RUN_QA_DIR=folder, AGENTIC_RUN_QA_CONTROL=control, AGENTIC_RUN_QA_ACTIONS=str(actions))

    def claude_command(self, cli, prompt, agent, model, extra, effort, private):
        settings = session_settings(self.cfgs, self.c)
        settings["hooks"]["PreToolUse"] = [{"matcher": ".*", "hooks": [{"type": "command", "command": GUARD}]}]
        cmd = [cli, "-p", prompt, "--agent", agent, "--model", model, "--permission-mode", "dontAsk", "--restricted",
               "--agents", qa_agents(), "--disable-slash-commands", "--tools", ",".join(QA_BUILTIN_TOOLS), "--allowedTools", ",".join(QA_TOOLS),
               "--disallowedTools", ",".join(QA_REFUSED_TOOLS), "--output-format", "json", "--settings", json.dumps(settings),
               "--strict-mcp-config", "--mcp-config", os.path.join(self.run, "qa-mcp.json")]
        return cmd + (["--effort", effort] if effort else [])


def cmd_models(a):
    """Every provider and model of the installation: on or off, harness, roles, price, ready or what is missing, and the
    combination; with `on`, `off` or `use` first the change in the local file. Starts no session, calls no provider and
    reads no secret."""
    if a.action and (os.environ.get("AGENTIC_RUN_SESSION") or os.environ.get("AGENTIC_RUN_ROLE")):
        die("A session of a ticket changes no switch and no combination of the owner", 4)
    c = model_config(load_json(DEFAULTS) or {})
    if "models" not in c:
        die("No 'models' list in %s or %s" % (DEFAULTS, local_path()), 4)
    if a.action == "prove":
        prove(c, a.names)
    elif a.action:
        with local_held():
            if a.action == "use":
                combine(c, a.names, a.size, a.reset)
            else:
                switch(c, a.action, a.names)
    if a.action:
        c = model_config(load_json(DEFAULTS) or {})
    print_models(c)


def switch(c, action, names):
    unknown = [n for n in names if n not in c["models"] and n not in c.get("providers", {})]
    if not names or unknown:
        die("ar models %s takes the names of providers or models that ar models lists%s" % (
            action, ", not " + ", ".join(unknown) if unknown else ""), 4)
    local = local_choices()
    off = [n for n in local.get("off", []) if n not in names] + (list(names) if action == "off" else [])
    write_local(dict(local, off=off) if off else {k: v for k, v in local.items() if k != "off"})


def combine(c, words, size, reset):
    local = local_choices()
    use = dict(local.get("use", {}))
    if reset:
        use = {k: v for k, v in use.items() if size and k != size}
    else:
        picks = {}
        for word in words:
            role, _, choice = word.partition("=")
            model, _, level = choice.partition(":")
            if role not in SESSION_ROLES.values():
                die("ar models use takes worker=, acceptance= and review=<model>[:<effort level>], not %s" % word, 4)
            problem = role_problem(c, role, model)
            if problem:
                die("%s; the combination is unchanged" % problem[0], 4, problem[1])
            efforts = efforts_of(c, model)[0]
            if level and level not in efforts:
                die("Model '%s' takes no effort level '%s'; it takes %s" % (model, level, ", ".join(efforts)), 4)
            picks[role] = [model, level]
        if not picks:
            die("ar models use takes worker=, acceptance= and review=<model>[:<effort level>], or --reset", 4)
        use[size or "all"] = dict(use.get(size or "all", {}), **picks)
    write_local(dict(local, use=use) if use else {k: v for k, v in local.items() if k != "use"})


def prove(c, names):
    """Runs the proof of prove_agy.py against the installed agy and, when every check passes and the binary is still the
    one it hashed first, writes the version the proof read and that hash as proved into the local file."""
    cli = shutil.which(c.get("providers", {}).get("agy", {}).get("cli", ""))
    if names != ["agy"] or not cli:
        die("ar models prove takes agy, installed and listed under 'providers'", 4)
    if not agy_harness.PROVABLE:
        die(agy_harness.problem(cli, None), 4, "harness-not-ready")
    digest = agy_harness.digest(cli)
    failed, version = prove_agy.prove(cli)
    if failed:
        die("agy %s (sha256 %s) is not proved:\n%s" % (version, digest[:12], "\n".join(failed)), 1, "harness-not-ready")
    if agy_harness.digest(cli) != digest:
        die("agy changed during its proof; nothing is written: ar models prove agy once more", 1, "harness-not-ready")
    with local_held():
        local = local_choices()
        write_local(dict(local, proved=dict(local.get("proved", {}), agy={"version": version, "sha256": digest})))


def print_models(c):
    """Short lines, for the width of a phone."""
    off = c.get("off", [])
    for name, provider in sorted(c.get("providers", {}).items()):
        print("%s: %s, %s" % (name, "off" if name in off else "on",
                              {"pi": "Pi in Docker", "agy": "Antigravity CLI"}.get(name, "Claude Code")))
        if "address" in provider:
            print("  " + str(provider["address"]))
        print("  " + provider_state(c, name, provider))
        for model in sorted(m for m, entry in c["models"].items() if entry.get("provider") == name):
            entry = c["models"][model]
            print("  %s: %s" % (model, "off" if model in off else "off with %s" % name if name in off else "on"))
            print("    roles " + ", ".join(playable_roles(c, model)))
            price = entry.get("usd_per_million_tokens")
            print("    " + ("USD/Mtok in %(input)g out %(output)g, cache %(cache_read)g" % price if isinstance(price, dict)
                            and set(price) == set(PRICED_TOKENS) else "price as %s reports it" % name if name == "claude"
                            else "price not reported" if name in REVIEW_ONLY else "no price: refused"))
    for scope, roles in sorted(c.get("use", {}).items()):
        print("Combination, %s:" % ("all sizes" if scope == "all" else "size %s (first)" % scope))
        for role, (model, level) in roles.items():
            problem = role_problem(c, role, model)
            print("  %s %s%s" % (role, " ".join(filter(None, (model, level))),
                                 ": refused, %s" % problem[0] if problem else ""))


def provider_state(c, name, provider):
    """Ready, or what this machine lacks for the provider; a key is looked up without its secret."""
    cli = provider.get("cli", "")
    if not isinstance(cli, str) or not shutil.which(cli):
        return "missing: CLI %s" % cli
    if name == "pi":
        return "missing: " + pi_harness.problem() if pi_harness.problem() else "ready"
    if name == "agy":
        problem = agy_problem(c, cli)
        return "missing: " + problem if problem else (
            "ready, agy %s proved; sign-in and model IDs not checked (agy models)" % c["proved"]["agy"]["version"])
    if "address" not in provider:
        return "ready; sign-in not checked"
    problem = key_problem(c["providers"], name)
    found = None if problem else entry_exists(provider["key"])
    return "refused: " + problem if problem else "ready, key %s there" % provider["key"] if found else \
        "missing: key %s" % provider["key"] if found is False else "key %s not checked" % provider["key"]


def signal_group(pid, number):
    """Whether a process of the group took the signal. A group of exited processes nobody has collected yet takes none: macOS
    answers it with EPERM, Linux takes it until they are collected."""
    try:
        os.killpg(pid, number)
    except (ProcessLookupError, PermissionError):
        return False
    return True


def signal_process(pid, number):
    """Whether the process took the signal."""
    try:
        os.kill(pid, number)
    except (ProcessLookupError, PermissionError):
        return False
    return True


def process_table():
    """{pid: (parent pid, process group)} of every process `ps` lists; {} with a line on standard error where it lists none."""
    try:
        listed = subprocess.run(["ps", "-A", "-o", "pid=", "-o", "ppid=", "-o", "pgid="], capture_output=True, text=True,
                                timeout=PS_SECONDS, check=True).stdout
    except (OSError, subprocess.SubprocessError) as e:
        print("ps lists no processes (%s): only the process groups of the sessions are ended" % e, file=sys.stderr, flush=True)
        return {}
    return {int(pid): (int(ppid), int(pgid)) for pid, ppid, pgid in (line.split() for line in listed.splitlines())}


def session_processes(leaders, known):
    """{pid: process group} of the processes of the sessions led by `leaders`: what `known` holds that still runs in the same
    group, what runs in the group of a leader, and every descendant of one of those, by parent pid, as `ps` lists them now."""
    table = process_table()
    found = {pid: pgid for pid, pgid in known.items() if table.get(pid, (0, None))[1] == pgid}
    below = set(leaders) | set(found)
    while True:
        new = {pid: pgid for pid, (ppid, pgid) in table.items() if (ppid in below or pgid in leaders)
               and pid not in found and pid != os.getpid()}
        if not new:
            return found
        found.update(new)
        below |= set(new)


def signal_sessions(leaders, found, number):
    """Sends the signal to the process group of each leader and to every group a process of `found` leads, else to that
    process alone, never to the group of the script. Whether any took it."""
    groups = (set(leaders) | {pgid for pgid in found.values() if pgid in found}) - {os.getpgrp()}
    took = [g for g in groups if signal_group(g, number)]
    took += [pid for pid, pgid in found.items() if pgid not in groups and signal_process(pid, number)]
    return bool(took)


def end_sessions(procs):
    """Ends the sessions whole and together: SIGTERM, which lets a browser close itself, to the process group of each and to
    the groups of its descendants, found by parent pid (Claude Code runs each shell command in a session of its own); what
    still lives after SESSION_GRACE_SECONDS gets SIGKILL, its descendants looked up again first, and is waited for as long,
    so that nothing writes on when the script goes on. Never the group of the script, never a process outside the sessions:
    the number of a leader that was collected may belong to another program by then. What left their tree before the first
    look is not found."""
    leaders, found = [proc.pid for proc in procs], {}
    for number in (signal.SIGTERM, signal.SIGKILL):
        found = session_processes(leaders, found)
        if not signal_sessions(leaders, found, number):
            return
        deadline = time.monotonic() + SESSION_GRACE_SECONDS
        while time.monotonic() < deadline:
            for proc in procs:
                proc.poll()
            if not signal_sessions(leaders, found, 0):
                return
            time.sleep(0.05)
        leaders = [proc.pid for proc in procs if proc.returncode is None]
        for proc in procs:
            if proc.returncode is not None:
                found.pop(proc.pid, None)


def remove_private(proc):
    """Removes the private folder of a Claude session, which holds its rules and MCP servers, and lets its lock go."""
    if getattr(proc, "tr_private", None):
        session_folder.remove(*proc.tr_private)


def end_running_sessions():
    """Ends every session the script started and did not see end, and gives each session without its line in
    `sessions.jsonl` one that says the script ended it and that what it used is not reported."""
    end_sessions(list(Sessions.running))
    for proc in Sessions.running | Sessions.unrecorded:
        remove_private(proc)
    Sessions.running.clear()
    for proc in sorted(Sessions.unrecorded, key=lambda proc: proc.tr_start):
        append_record(os.path.join(proc.tr_run, "sessions.jsonl"), {
            "role": proc.tr_role, "round": proc.tr_round, "model": proc.tr_model,
            "start": datetime.datetime.fromtimestamp(proc.tr_start).isoformat(timespec="seconds"), "end": stamp(),
            "turns": None, "usd": None, "effort": proc.tr_effort, "resolved": [], "effective": NOT_REPORTED,
            "provider": proc.tr_provider, "error": True, "session": None,
            "message": "ended by the script when it stopped; what the session used is not reported",
            "tokens": {k: None for k in TOKEN_KEYS}})
    Sessions.unrecorded.clear()


def rest_of_output(proc):
    """What the session wrote, read for at most SESSION_GRACE_SECONDS more; then its pipes are closed, as a process outside its
    tree may hold them open."""
    try:
        return proc.communicate(timeout=SESSION_GRACE_SECONDS)
    except subprocess.TimeoutExpired as e:
        for pipe in (proc.stdout, proc.stderr):
            pipe.close()
        proc.wait()
        return tuple((data or b"").decode(errors="replace") for data in (e.output, e.stderr))


def run_until(proc, minutes):
    """Wait for the session; at the minute budget, if there is one, end it. Returns (out, err, ended by the budget). Once its
    leader has ended the session is over, also while something it left holds its output open: that is ended too. The budget
    runs on the monotonic clock, which stands still while the machine sleeps, as the session does."""
    deadline = time.monotonic() + minutes * 60 if minutes else math.inf
    while True:
        try:
            return (*proc.communicate(timeout=SESSION_POLL_SECONDS), False)
        except subprocess.TimeoutExpired:
            if proc.poll() is not None:
                end_sessions([proc])
                return (*rest_of_output(proc), False)
            if time.monotonic() >= deadline:
                end_sessions([proc])
                return (*rest_of_output(proc), True)


def qa_budget(sessions, control, actions, started, ended):
    """What the script observed of the session: the browser calls its guard counted (at most the ceiling), the elapsed time,
    and model, effort, tokens and cost of the session record. What nobody reported is "unknown", never zero."""
    entry = read_jsonl(os.path.join(control, "sessions.jsonl"))[-1]
    calls = len(read_jsonl(os.path.join(control, "actions.jsonl")) or [])
    cost = entry["usd"] if entry["usd"] is not None and not sessions.total.get("unreported_cost") else QA_UNKNOWN_COST
    return {"actions": min(calls, actions), "minutes": round((ended - started) / 60, 1), "usd": cost,
            "model": ",".join(entry["resolved"]) or entry["model"], "effort": entry["effort"],
            "tokens": QA_UNKNOWN_COST if cost == QA_UNKNOWN_COST or None in entry["tokens"].values() else entry["tokens"]}


def earlier_findings(project):
    """{fingerprint: (rank of the severity, "<run folder>/<finding id>")} of the verdicts the script accepted in earlier runs (the
    copies in the control folders, which no tool of a session writes), the most severe finding of a fingerprint, the oldest
    first among equals."""
    found = {}
    for path in sorted(glob.glob(os.path.join(project, ".agentic-run", "qa", ".control", "*", "accepted.json")), key=os.path.getmtime):
        verdict = load_json(path)
        for f in verdict.get("findings", []) if isinstance(verdict, dict) and isinstance(verdict.get("findings"), list) else []:
            if isinstance(f, dict) and isinstance(f.get("fingerprint"), str) and f.get("severity") in QA_SEVERITIES:
                entry = (QA_SEVERITIES.index(f["severity"]), "%s/%s" % (os.path.basename(os.path.dirname(path)), f.get("id")))
                found[f["fingerprint"]] = min(found.get(f["fingerprint"], entry), entry, key=lambda e: e[0])
    return found


def one_line(text):
    """A text on one line without control and format characters, so no escape sequence or bidi override reaches a terminal."""
    return " ".join("".join(" " if unicodedata.category(ch)[0] == "C" else ch for ch in str(text)).split())


def inert(text):
    """A text of the page as one line that renders as plain text in Markdown: no link, image, tag, address or code span."""
    text = re.sub(r"[\\`*_\[\]<>!|@]", lambda m: "\\" + m.group(), one_line(text))
    return text.replace("://", ":\\/\\/").replace("www.", "www\\.")


def print_draft(f):
    print("DRAFT %s (%s) UNVERIFIED QA OUTPUT: Fix: %s %s: %s" % (f["id"], f["becomes"], f["story"], f["class"], inert(f["actual"])[:80]))
    print("  Steps: " + " ".join("%d. %s" % (n, inert(step)) for n, step in enumerate(f["steps"], 1)))
    print("  Expected: " + inert(f["expected"]))
    print("  Actual: " + inert(f["actual"]))
    print("  Oracle: " + inert(f["oracle"]))


def cmd_qa(a):
    """One QA pass: validate the call, start the session of the role agentic-qa with a blind brief behind an origin proxy, end it
    at the minute budget, then judge qa.json. Exit 0 with no blocker or major of its own, 3 with one, 4 for a refused call or an
    unusable verdict, 5 when the session itself failed."""
    project = os.path.abspath(a.project)
    c = load_contract(project)
    if c["qa"] != "batch":
        die("The contract says qa: %s; a QA pass runs only with qa: batch" % c["qa"], 4)
    if not a.model:
        die("ar qa needs --model: the master names the calibrated model", 4)
    refuse_unlisted(c, (("qa", a.model),))
    if a.effort and a.effort not in CLAUDE_EFFORTS:
        die(CLAUDE_EFFORT_REFUSAL % a.effort, 4)
    stories = qa_stories(project)
    scope, ids = qa_scope(a.scope, stories)
    origins = qa_origins(a.hosts.split(","))
    base = urllib.parse.urlsplit(a.base_url)
    if "%s://%s" % (base.scheme, base.netloc) not in origins:
        die("--base-url %s: its origin is not among those of --hosts (%s)" % (a.base_url, ", ".join(origins)), 4)
    env = a.env or ("stack" if base.hostname in QA_LOOPBACK else None) or die(
        "--env is needed (%s): only a loopback base URL is a stack" % ", ".join(QA_ENVS), 4)
    default_actions, default_minutes = QA_BUDGETS["milestone" if a.scope == "milestone" else "list"]
    actions, minutes = a.actions or default_actions, a.minutes or default_minutes
    shas = {name: git(os.path.normpath(os.path.join(project, cfg.get("path", "."))), "rev-parse", "HEAD")
            for name, cfg in c["repos"].items()}
    try:
        axe = axe_script(download(QA_AXE["url"]), QA_AXE["integrity"])
    except OSError as error:
        die("axe-core %s could not be fetched (%s); the pass needs it in every page" % (QA_AXE["version"], error), 4)
    runs = os.path.join(project, ".agentic-run", "qa")
    old = [base for base in (runs, os.path.join(runs, ".control")) if os.path.isdir(os.path.join(base, scope))]
    stamp = time.strftime("%Y%m%dT%H%M%S", time.gmtime(os.path.getmtime(os.path.join(old[0], scope)))) if old else ""
    names = itertools.chain(["%s-%s" % (scope, stamp)], ("%s-%s-%d" % (scope, stamp, n) for n in itertools.count(2)))
    kept = next(name for name in names
                if not any(os.path.exists(os.path.join(base, name)) for base in (runs, os.path.join(runs, ".control"))))
    for base in old:
        os.rename(os.path.join(base, scope), os.path.join(base, kept))
    folder, control = (os.path.join(base, scope) for base in (runs, os.path.join(runs, ".control")))
    os.makedirs(folder)
    os.makedirs(control)
    folder, control = os.path.realpath(folder), os.path.realpath(control)
    task = qa_task(stories, ids, a.base_url, origins, actions, minutes, folder)
    prompt = qa_prompt(task)
    sessions = QaSessions(folder, control, project, c, actions)
    started = time.time()
    with origin_proxy(origins) as port:
        write_qa_mcp(control, origins, port, axe)
        proc = sessions.start(prompt, QA_AGENT, a.model, effort=a.effort or "", role="qa", round_no=1)
        try:
            out, err, over = run_until(proc, minutes)
        finally:
            end_sessions([proc])
            Sessions.running.discard(proc)
    proc.tr_out, proc.tr_end = (out, err), time.time()
    message = sessions.finish(proc, "qa", 1)
    if over:
        print("QA %s: the session was ended at the minute budget of %g minutes" % (scope, minutes))
    elif message:
        die("QA %s: the session itself failed: %s" % (scope, message), 5)
    verdict = load_json(os.path.join(folder, "qa.json"))
    if not os.path.isfile(os.path.join(folder, "qa.json")):
        die("qa.json is missing in %s%s" % (folder, " (the session was ended at the minute budget)" if over else ""), 4)
    if not isinstance(verdict, dict):
        die("qa.json is not JSON in %s" % folder, 4)
    verdict.update(sha=shas, env=env, base_url=a.base_url, budget=qa_budget(sessions, control, actions, started, proc.tr_end))
    earlier = earlier_findings(project)
    for f in verdict["findings"] if isinstance(verdict.get("findings"), list) else []:
        if isinstance(f, dict):
            f["duplicate_of"] = None
    problems = qa_problems(verdict, ids)
    if problems:
        die("\n".join("qa.json: " + problem for problem in problems), 4)
    for f in verdict["findings"]:
        rank, name = earlier.get(f["fingerprint"], (len(QA_SEVERITIES), None))
        f["duplicate_of"] = name if rank <= QA_SEVERITIES.index(f["severity"]) else None
    for path in (os.path.join(folder, "qa.json"), os.path.join(control, "accepted.json")):
        with open(path, "w", encoding="utf-8") as f:
            json.dump(verdict, f, indent=2)
            f.write("\n")
    findings = verdict["findings"]
    for f in findings:
        line = "\t".join([f["severity"], f["class"], f["story"], f["becomes"], f["fingerprint"]])
        print(line + ("\tduplicate of " + f["duplicate_of"] if f["duplicate_of"] else ""))
    new = [f for f in findings if not f["duplicate_of"]]
    owners = [f for f in new if f["severity"] == "owner"]
    if owners:
        inbox = os.path.join(project, c["decisions"])
        with open(inbox, "a", encoding="utf-8") as f:
            f.write("\n## %s · QA %s\n" % (datetime.date.today().isoformat(), scope) + "".join(
                "- unverified QA output: %s · %s: %s (expected: %s; oracle: %s)\n" % (
                    o["fingerprint"], o["story"], inert(o["actual"]), inert(o["expected"]), inert(o["oracle"])) for o in owners))
    for f in new:
        if f["becomes"] in ("test", "ticket"):
            print_draft(f)
    done = {s["id"] for s in verdict["stories"] if s["result"] in ("pass", "fail")}
    unfinished = [i for i in ids if i not in done]
    if unfinished:
        print("Unfinished stories: " + ", ".join(unfinished))
    counts = {s: sum(f["severity"] == s for f in findings) for s in QA_SEVERITIES}
    print("QA %s: %s, %d actions, %s min, %s" % (scope, ", ".join("%d %s" % (n, s) for s, n in counts.items()),
                                                 verdict["budget"]["actions"], verdict["budget"]["minutes"],
                                                 "cost unknown" if verdict["budget"]["usd"] == QA_UNKNOWN_COST else "$%.2f" % verdict["budget"]["usd"]))
    sys.exit(3 if any(f["severity"] in ("blocker", "major") for f in new) else 0)


def qa_runs(project):
    """One line per QA run of the project: scope (the folder), date, model, minutes, cost, findings by severity, how many
    became a ticket."""
    lines = []
    for path in sorted(glob.glob(os.path.join(project, ".agentic-run", "qa", ".control", "*", "accepted.json"))):
        verdict, control = load_json(path), os.path.dirname(path)
        if not (isinstance(verdict, dict) and not qa_problems(verdict)):
            continue
        folder = os.path.basename(control)
        started = ((read_jsonl(os.path.join(control, "sessions.jsonl")) or [{}])[0].get("start") or "–")[:10]
        budget, findings = verdict["budget"], verdict["findings"]
        lines.append("QA %s · %s · %s · %s min · %s · %s · %d became a ticket" % (
            folder, started, budget["model"], budget["minutes"],
            "unknown" if budget["usd"] == QA_UNKNOWN_COST else "$%.2f" % budget["usd"],
            ", ".join("%s %d" % (s, sum(f["severity"] == s for f in findings)) for s in QA_SEVERITIES),
            sum(f["becomes"] == "ticket" for f in findings)))
    return lines


VIEW_WAITING = ("checked", WAITING_MERGE, WAITING, "waiting-for-owner", "blocked", "failed")
VIEW_WAITS_FOR = {"checked": "master", WAITING_MERGE: "merge", WAITING: "pipeline", "waiting-for-owner": "owner"}
VIEW_WHO = {"owner": "you", "merge": "merge request"}
VIEW_LABEL = 9
VIEW_CLEAR = "\x1b[H\x1b[2J"


def last_event(project, tid):
    events = receipts(os.path.join(project, ".agentic-run", tid, "events.jsonl")) or []
    return events[-1] if events else {}


def waited_for(waiting_for):
    """What a run waits for, in the words of the view, from `waiting_for` of its last event."""
    kind, _, name = str(waiting_for).partition(":")
    if kind == "session":
        return ", ".join(part.partition(":")[2] for part in str(waiting_for).split(","))
    return "lock " + name if kind == "lock" else VIEW_WHO.get(kind, kind)


def running_lines(project, ts, state, now):
    for tid in [t for t in ts if status_of(state, t) == "in-progress"]:
        e = last_event(project, tid)
        doing = waited_for(e.get("waiting_for"))
        since = datetime.datetime.fromisoformat(e["time"]) if isinstance(e.get("time"), str) else None
        yield "%s %s · round %s · %s min · %s · %s" % (
            tid, doing if str(e.get("waiting_for")).startswith("session") else "waits for " + doing, e.get("round") or "–",
            "–" if since is None else int((now - since).total_seconds() // 60), state[tid][3], ts[tid].get("title", ""))


def waiting_lines(project, ts, state):
    """Tickets that wait for someone, the owner's first, each with whom it waits for and the note of its status."""
    rows = []
    for tid in ts:
        status = status_of(state, tid)
        if status in VIEW_WAITING or status == "open" and tid in state and state[tid][6].startswith("Session aborted"):
            who = waited_for(last_event(project, tid).get("waiting_for") or VIEW_WAITS_FOR.get(status, "master"))
            rows.append((who != "you", "%s %s · %s: %s" % (tid, status, who, state[tid][6])))
    return [line for _, line in sorted(rows, key=lambda row: row[0])]


def verdict_line(project):
    """The newest verdict file of any run folder: its ticket and round, the criteria passed and the findings by severity. A run
    sets its verdicts aside meanwhile, so a file may be gone once it was found."""
    written = {}
    for path in (p for name in VERDICTS for p in glob.glob(os.path.join(project, ".agentic-run", "*", name))):
        with contextlib.suppress(FileNotFoundError):
            written[path] = os.path.getmtime(path)
    if not written:
        return "none recorded"
    run = os.path.dirname(max(written, key=written.get))
    acc, rev = (parsed(read_verdict(os.path.join(run, name))) or {} for name in VERDICTS)
    parts = ["%s round %s" % (os.path.basename(run), rev.get("round", acc.get("round", "–")))]
    criteria = [k for k in acc.get("criteria", []) if isinstance(k, dict)] if isinstance(acc.get("criteria"), list) else []
    if acc:
        parts.append("acceptance %d of %d passed" % (sum(k.get("passed") is True for k in criteria), len(criteria)))
    findings = [f for f in rev.get("findings", []) if isinstance(f, dict)] if isinstance(rev.get("findings"), list) else []
    if rev:
        parts.append("review " + (counted(collections.Counter(str(f.get("severity")) for f in findings)) or "clean"))
    return " · ".join(parts + [datetime.datetime.fromtimestamp(
        max(at for p, at in written.items() if os.path.dirname(p) == run)).strftime("%Y-%m-%d %H:%M")])


def cost_text(project, ts, state):
    figures = {tid: ticket_figures(project, t, state) for tid, t in ts.items()}
    unreported = [tid for tid, f in figures.items() if f["unreported"]]
    return "%s · not reported: %s" % (cost_label(sum(f["cost"] for f in figures.values()), bool(unreported)),
                                      ", ".join(unreported) or "none")


def owner_lines(project, c):
    """The headings of the owner inbox, each an open question, and the functional changelog entries that wait for the owner."""
    path = os.path.join(project, c["decisions"])
    questions = []
    if os.path.isfile(path):
        with open(path, encoding="utf-8") as f:
            questions = [line[3:] for line in f.read().splitlines() if line.startswith("## ")]
    functional = (changelog_entries(project, c)[1] or []).count(FUNCTIONAL_WAITS)
    head = "%d open question%s · %d functional decision%s" % (
        len(questions), "" if len(questions) == 1 else "s", functional, " waits" if functional == 1 else "s wait")
    return [("Owner", head)] + [("", q) for q in questions]


def project_view(project, now):
    """(label, text) rows of one project, read from its records only."""
    c = load_contract(project)
    ts = {t["id"]: t for t in sorted(load_tickets(project, c).values(), key=sort_key)}
    state = read_state(project, c)
    counts = collections.Counter(status_of(state, tid) for tid in ts)
    running, waiting = list(running_lines(project, ts, state, now)), waiting_lines(project, ts, state)
    return ([(None, "%s · %s" % (os.path.basename(project), now.strftime("%H:%M:%S"))),
             ("Tickets", " · ".join("%s %d" % kv for kv in counts.most_common()))] + owner_lines(project, c)
            + [("Running", str(len(running)) if running else "none")] + [("", line) for line in running]
            + [("Waiting", str(len(waiting)) if waiting else "none")] + [("", line) for line in waiting]
            + [("Verdict", verdict_line(project)), ("Cost", cost_text(project, ts, state))])


def view_rows(projects, now):
    """The rows of every project; a project that cannot be read is one row with the reason. Also whether all were read."""
    rows, read = [], True
    for n, project in enumerate(projects):
        try:
            rows += [(None, "")] * bool(n) + project_view(project, now)
        except Refused as refused:
            rows += [(None, "")] * bool(n) + [(None, "%s · not readable: %s" % (os.path.basename(project), refused))]
            read = False
    return rows, read


def shown_row(label, text, width, bold):
    """One row as one line of at most `width` characters: a label None is a line of its own, "" an item under the label
    before it. The label is bold on a terminal."""
    line = {None: "", "": "  "}.get(label, (label or "").ljust(VIEW_LABEL)) + one_line(text)
    line = line if len(line) <= width else line[:width - 1] + "…"
    return "\x1b[1m%s\x1b[0m%s" % (line[:len(label)], line[len(label):]) if bold and label else line


def print_view(projects, terminal):
    rows, read = view_rows(projects, datetime.datetime.now())
    width = max(shutil.get_terminal_size().columns, VIEW_LABEL + 2)
    print("\n".join(shown_row(label, text, width, terminal) for label, text in rows), flush=True)
    return read


def cmd_view(a):
    """Read only: per project what runs, what waits and for whom, the last verdict, the cost and the owner's open questions.
    With --every it redraws the screen every that many seconds until Ctrl-C."""
    projects = [os.path.abspath(p) for p in a.projects]
    terminal = sys.stdout.isatty()
    if a.every is None:
        if not print_view(projects, terminal):
            sys.exit(4)
        return
    try:
        while True:
            print(VIEW_CLEAR, end="")
            print_view(projects, terminal)
            time.sleep(a.every)
    except KeyboardInterrupt:
        return


UNRECORDED = ("admit", "view", "models")


def end_at_a_stop():
    """SIGTERM and SIGHUP, the end of the terminal, end the script like an error does, so a merge step takes its auto-merge
    back and the sessions, each in a session of its own that the terminal no longer reaches, end with it; a second one is
    ignored while it does. A SIGHUP the script was started ignoring (nohup) stays ignored."""
    def stop(number, _):
        signal.signal(number, signal.SIG_IGN)
        sys.exit(128 + number)
    signal.signal(signal.SIGTERM, stop)
    if signal.getsignal(signal.SIGHUP) is not signal.SIG_IGN:
        signal.signal(signal.SIGHUP, stop)


@contextlib.contextmanager
def stops_ignored():
    """SIGINT, SIGTERM and SIGHUP do nothing in the block: the end of the script ends its sessions and records itself whole."""
    before = {number: signal.signal(number, signal.SIG_IGN) for number in STOPS}
    try:
        yield
    finally:
        for number, handler in before.items():
            signal.signal(number, handler)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    k = sub.add_parser("check")
    k.add_argument("project")
    k.set_defaults(fn=cmd_check)
    n = sub.add_parser("next")
    n.add_argument("project")
    scope = n.add_mutually_exclusive_group()
    scope.add_argument("--milestone")
    scope.add_argument("--spec", action="append", help="single released milestone at HEAD, e.g. M8")
    n.add_argument("--count", type=int, default=5)
    n.add_argument("--free", action="store_true", help="only tickets that can start now: free lane, no held lock")
    n.set_defaults(fn=cmd_next)
    s = sub.add_parser("start")
    s.add_argument("project")
    s.add_argument("ticket")
    s.add_argument("--model")
    s.add_argument("--no-merge", action="store_true")
    s.add_argument("--force", action="store_true", help="start even if the lane is full")
    s.set_defaults(fn=cmd_start)
    g = sub.add_parser("gate")
    g.add_argument("project")
    g.add_argument("ticket")
    g.set_defaults(fn=cmd_gate)
    pl = sub.add_parser("pipeline")
    pl.add_argument("project")
    pl.add_argument("ticket")
    pl.add_argument("--trace", metavar="JOB", help="also print the log of this job")
    pl.set_defaults(fn=cmd_pipeline)
    cl = sub.add_parser("cleanup")
    cl.add_argument("project")
    cl.set_defaults(fn=cmd_cleanup)
    cp = sub.add_parser("capacity")
    cp.add_argument("project")
    cp.set_defaults(fn=cmd_capacity)
    pf = sub.add_parser("proofs")
    pf.add_argument("project")
    pf.add_argument("--only", help="run only the rows of this ticket; the other rows stay")
    pf.add_argument("--long", action="store_true", help="also run the proofs listed under long_proofs in the contract")
    group = pf.add_mutually_exclusive_group()
    group.add_argument("--setup", action="store_true", help="run proof_setup even if the stamp says it is current")
    group.add_argument("--skip-setup", action="store_true", help="never run proof_setup in this round")
    pf.set_defaults(fn=cmd_proofs)
    li = sub.add_parser("lint")
    li.add_argument("project")
    li.add_argument("ticket", nargs="?")
    li.set_defaults(fn=cmd_lint)
    df = sub.add_parser("defer")
    df.add_argument("project")
    df.add_argument("ticket")
    df.add_argument("--proof", help="the command; default is the proof of the ticket")
    df.set_defaults(fn=cmd_defer)
    dn = sub.add_parser("down")
    dn.add_argument("project")
    dn.set_defaults(fn=cmd_down)
    rp = sub.add_parser("report")
    rp.add_argument("project")
    rp.add_argument("--milestone")
    rp.add_argument("--evidence", nargs="*", metavar="ID",
                    help="only the evidence rows of these tickets, or of every ticket of the scope that was checked or merged")
    rp.set_defaults(fn=cmd_report)
    r = sub.add_parser("record")
    r.add_argument("project")
    r.add_argument("ticket")
    r.add_argument("status", choices=STATUSES)
    r.add_argument("--note", default="")
    r.set_defaults(fn=cmd_record)
    wd = sub.add_parser("watchdog")
    wd.add_argument("project")
    group = wd.add_mutually_exclusive_group()
    group.add_argument("--session", help="set the standing task for this master session id")
    group.add_argument("--off", action="store_true", help="clear the standing task")
    wd.add_argument("--task", help="the task the owner gave, with --session")
    wd.add_argument("--milestone", help="restrict the watchdog to these milestones, with --session")
    wd.set_defaults(fn=cmd_watchdog)
    rv = sub.add_parser("revert")
    rv.add_argument("project")
    rv.add_argument("ticket")
    rv.add_argument("--reason", required=True, help="why the merge is taken back; goes to ## Changes of the ticket")
    rv.add_argument("--repo", help="only this merge-request repo of the ticket")
    rv.set_defaults(fn=cmd_revert)
    ad = sub.add_parser("admit")
    ad.add_argument("project")
    ad.add_argument("tickets", nargs="+")
    ad.set_defaults(fn=cmd_admit)
    w = sub.add_parser("result")
    w.add_argument("project")
    w.add_argument("tickets", nargs="*")
    w.set_defaults(fn=cmd_result)
    q = sub.add_parser("qa")
    q.add_argument("project")
    q.add_argument("scope", help="milestone (every story of docs/stories.md) or a comma list of story IDs")
    q.add_argument("--base-url", required=True, help="the running site to test")
    q.add_argument("--hosts", required=True, help="comma separated hosts (with an optional port) the browser may reach")
    q.add_argument("--model", help="the calibrated model, listed in the global defaults")
    q.add_argument("--env", choices=QA_ENVS, help="stack, test or prod; stack by default for a loopback base URL")
    q.add_argument("--effort", choices=MODEL_EFFORTS, help="the effort of the role plan")
    q.add_argument("--actions", type=int, help="ceiling of browser actions (150 for milestone, 60 for a list)")
    q.add_argument("--minutes", type=float, help="ceiling of minutes (90 for milestone, 20 for a list)")
    q.set_defaults(fn=cmd_qa)
    mo = sub.add_parser("models")
    mo.add_argument("action", nargs="?", choices=("on", "off", "use", "prove"))
    mo.add_argument("names", nargs="*", help="providers or models for on and off; role=model[:effort level] for use")
    mo.add_argument("--size", choices=EFFORTS, help="the combination of one size only")
    mo.add_argument("--reset", action="store_true", help="use: back to the defaults")
    mo.set_defaults(fn=cmd_models)
    v = sub.add_parser("view")
    v.add_argument("projects", nargs="+", metavar="project")
    v.add_argument("--every", type=float, metavar="SECONDS", help="redraw the screen every that many seconds until Ctrl-C")
    v.set_defaults(fn=cmd_view)
    a = p.parse_args()
    end_at_a_stop()
    code = 1
    try:
        a.fn(a)
        code = 0
    except SystemExit as e:
        code = 0 if e.code is None else e.code if isinstance(e.code, int) else 1
        raise
    finally:
        with stops_ignored():
            end_running_sessions()
            project = None if a.cmd in UNRECORDED else os.path.abspath(a.project)
            if project and not from_ticket_session() and os.path.isfile(os.path.join(project, CONTRACT)):
                ticket = getattr(a, "ticket", None)
                append_record(os.path.join(project, ".agentic-run", "_master", "commands.jsonl"), {
                    "time": stamp(), "subcommand": a.cmd, "exit": code,
                    "ticket": ticket if isinstance(ticket, str) and TICKET_ID.fullmatch(ticket) else None})


if __name__ == "__main__":
    main()
