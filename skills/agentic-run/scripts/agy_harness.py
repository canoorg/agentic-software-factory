"""A session of Antigravity's CLI, agy, beside Claude Code and Pi (MAN-150), for the review role.

agy loads rules, skills, hooks, MCP servers and plugins from the folder it starts in up to its repository root and from
~/.gemini, signs in from a store of its own, lets a tool call pass when a hook fails, and ends a run with status SUCCESS when
a permission finds nobody to answer it. So a session starts in an empty folder of its own with a HOME of its own, whose
~/.gemini holds the role text and the hook alone. It runs no command: the runner writes the diff, the commits and the stat
of each repo into the run folder first (`write_material`). Its settings let it read the paths it is given and write the
verdict, and every other tool call is refused for want of an answer, also when the hook fails; the hook refuses besides
what agy grants without asking (files under /tmp, subagents, a swarm, timers). The runner never touches
the sign-in; agy reads it itself."""
import atexit
import fcntl
import glob
import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile

PROVABLE = sys.platform == "darwin"
EFFORTS = ("none", "low", "medium", "high", "xhigh", "max")
SECONDS = 3600
GIT_SECONDS = 120
PERMISSION_MODE = "request-review"
TOOLS = ("read_file", "write_file")
MATERIAL = "agy-review"
PREFIX = "agentic-agy-"
MAKING = "agentic-making-agy-"
HOOK = [sys.executable, os.path.abspath(__file__), "hook"]
HOOK_SECONDS = 30
NO_END = "the agy session ended without its result event"
LIMIT = re.compile(r"\b429\b|RESOURCE_EXHAUSTED|quota", re.I)


def digest(cli):
    """The SHA-256 of the binary of agy, read without running it."""
    hashed = hashlib.sha256()
    with open(os.path.realpath(cli), "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            hashed.update(block)
    return hashed.hexdigest()


def problem(cli, proved):
    """Why no agy session can start, '' when nothing keeps it: the binary must be the one `ar models prove agy` proved on
    this machine, `proved` ({"version", "sha256"}), as agy updates itself; it is compared by its hash and not run to tell.
    The proof runs on macOS only."""
    if not PROVABLE:
        return "agy is not proved on %s yet: its proof needs macOS and sandbox-exec" % sys.platform
    try:
        found = digest(cli)
    except OSError as e:
        return "agy cannot be read: %s" % e
    if not isinstance(proved, dict) or proved.get("sha256") != found:
        named = "%s (sha256 %s)" % (proved.get("version"), str(proved.get("sha256"))[:12]) if isinstance(
            proved, dict) else "none"
        return "agy (sha256 %s) is installed, %s is proved; prove it: ar models prove agy" % (found[:12], named)
    return ""


def write_material(run, repos):
    """Writes what a reviewer reads instead of running git, per repo given as (name, path, base): the diff of base...HEAD
    with its context, the commits with their messages and the stat, into the folder MATERIAL of the run. Git runs no
    external diff or text conversion the repo names. Returns the sentence that tells the session where they are."""
    folder = os.path.join(run, MATERIAL)
    os.makedirs(folder, exist_ok=True)
    for name, path, base in repos:
        for suffix, args in ((".diff", ["diff", "--no-ext-diff", "--no-textconv", "-U10", base + "...HEAD"]),
                             (".log", ["log", "--format=%H %an %ad%n%B", base + "..HEAD"]),
                             (".stat", ["diff", "--no-ext-diff", "--stat", base + "...HEAD"])):
            done = subprocess.run(["git", "-C", path] + args, capture_output=True, timeout=GIT_SECONDS,
                                  stdin=subprocess.DEVNULL, check=True)
            with open(os.path.join(folder, name + suffix), "wb") as f:
                f.write(done.stdout)
    return ("No command runs in this session. For each repo the diff of base...HEAD, its commits and its stat are in "
            "%s as <repo>.diff, <repo>.log and <repo>.stat; read the files of the worktrees with read_file." % folder)


def settings(reads, run, verdict):
    """The settings of one session: requests for review stay unanswered, so only what `allow` names runs; nothing of MCP
    or the web, no command and nothing outside the sandbox. agy has no rule for its other tools (a web search, a timer,
    subagents, a swarm, messages, tasks): the hook denies them and the result voids a review that used one."""
    return {"toolPermission": PERMISSION_MODE, "agentMode": "", "allowNonWorkspaceAccess": False,
            "permissions": {"allow": ["read_file(%s)" % path for path in [run, *reads]]
                            + ["write_file(%s)" % os.path.join(run, verdict)],
                            "deny": ["mcp(*)", "read_url(*)", "execute_url(*)", "unsandboxed(*)"]}}


def hooks(policy):
    return {"agentic-run-guard": {"PreToolUse": [{"matcher": "", "hooks": [
        {"type": "command", "command": shlex.join(HOOK + [policy]), "timeout": HOOK_SECONDS}]}]}}


def deny(reason):
    return json.dumps({"decision": "deny", "reason": reason})


def inside(root, path):
    return os.path.commonpath([root, path]) == root


def hook(stdin, policy):
    """agy's PreToolUse answer: a read of a path under `reads` and the write of the verdict pass, every other call is
    denied, also one that cannot be checked, as agy lets the call pass on a hook that fails. Paths are compared with their
    links resolved. Never an allow, which would grant what the settings do not."""
    try:
        call = json.loads(stdin)["toolCall"]
        with open(policy, encoding="utf-8") as f:
            given = json.load(f)
        path = os.path.realpath(call.get("args", {}).get("Path", ""))
        passes = (call["name"] == "read_file" and any(inside(root, path) for root in given["reads"])
                  or call["name"] == "write_file" and path == given["verdict"])
    except Exception as e:
        return deny("agentic-run: the call could not be checked (%s: %s)" % (type(e).__name__, e))
    return "{}" if passes else deny("agentic-run: an agy review reads the paths it is given and writes its verdict, "
                                    "nothing else; %s is refused" % call["name"])


def write(path, text):
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def remove_left():
    """Removes the folders of sessions of this user that ended without their end, such as by a kill of the runner: a
    folder whose lock nobody holds. A folder without its lock yet is being made and is left."""
    for folder in glob.glob(os.path.join(tempfile.gettempdir(), PREFIX + "*")):
        try:
            if os.stat(folder).st_uid != os.getuid():
                continue
            with open(os.path.join(folder, "lock"), encoding="utf-8") as lock:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                shutil.rmtree(folder, ignore_errors=True)
        except OSError:
            continue


class Session(subprocess.Popen):
    """One agy session in a folder of its own outside every repository, with a HOME of its own there. The folder is made
    and locked under a name remove_left does not look for and renamed only then, so no other start takes it for left;
    a kill before the rename leaves an empty folder with an empty lock file under that name. A check for updates
    stamped at its start keeps agy from starting its updater, which would outlive the session and replace the pinned
    version. Its end removes the folder and turns the events of stream-json into the result Claude Code prints."""

    def __init__(self, cli, run, verdict, reads, model, effort, role_text, prompt, seconds, env):
        self.verdict, self.model = os.path.join(run, verdict), model
        remove_left()
        making = tempfile.mkdtemp(prefix=MAKING)
        self.lock = open(os.path.join(making, "lock"), "w", encoding="utf-8")
        fcntl.flock(self.lock, fcntl.LOCK_EX)
        self.folder = os.path.join(os.path.dirname(making), PREFIX + os.path.basename(making)[len(MAKING):])
        os.rename(making, self.folder)
        atexit.register(self.remove)
        home, work = os.path.join(self.folder, "home"), os.path.join(self.folder, "work")
        os.makedirs(os.path.join(home, ".gemini", "config"))
        os.makedirs(os.path.join(home, ".gemini", "antigravity-cli"))
        os.makedirs(work)
        write(os.path.join(home, ".gemini", "antigravity-cli", "last_check.timestamp"), "")
        write(os.path.join(home, ".gemini", "AGENTS.md"), role_text)
        policy = os.path.join(self.folder, "policy.json")
        write(policy, json.dumps({"reads": [os.path.realpath(path) for path in [run, *reads]],
                                  "verdict": os.path.realpath(self.verdict)}))
        write(os.path.join(home, ".gemini", "config", "hooks.json"), json.dumps(hooks(policy)))
        argv = [cli, "-p", prompt, "--output-format", "stream-json", "--no-server", "--disable-slash-commands",
                "--model", model, "--print-timeout", "%ds" % seconds,
                "--settings", json.dumps(settings(reads, run, verdict))]
        super().__init__(argv + (["--effort", effort] if effort else []), cwd=work, env=dict(env, HOME=home),
                         stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                         start_new_session=True)

    def communicate(self, input=None, timeout=None):
        out, err = super().communicate(input, timeout)
        self.remove()
        return result(out, err, self.returncode, self.model, self.verdict), err

    def remove(self):
        """Removes the folder of the session, with what agy kept of it there."""
        atexit.unregister(self.remove)
        shutil.rmtree(self.folder, ignore_errors=True)
        self.lock.close()


def event(line):
    try:
        return json.loads(line)
    except ValueError:
        return {}


def result(out, err, code, model, verdict):
    """The result object Claude Code prints, from agy's events: is_error, num_turns, session_id, usage and modelUsage.
    agy names the model of the session only as asked and never the one that answered, so modelUsage is empty and the
    record says "not reported"; its cost is not reported either. Every bad end is an error with its reason: not signed in,
    a usage limit, another status, a permission nobody answered, another permission mode or model than set, a tool other
    than TOOLS (a subagent or a swarm runs a model of its own, which agy does not report), an exit code, no verdict: a
    verdict counts only where agy's own steps wrote it, never a file another session put there. A session without its
    result event has no result: the text says so and parses as no JSON."""
    events = [event(line) for line in out.splitlines()]
    ends = [e["result"] for e in events if e.get("event") == "result" and isinstance(e.get("result"), dict)]
    said = " ".join(str(ends[-1].get("error") or "").split()) if ends else ""
    if "authentication" in (said + err).lower():
        return json.dumps({"is_error": True, "result": "agy is not signed in: %s" % (said or err.strip()[-200:]),
                           "total_cost_usd": None, "modelUsage": {}})
    if not ends:
        return NO_END
    end = ends[-1]
    init = next((e["init"] for e in events if e.get("event") == "init" and isinstance(e.get("init"), dict)), {})
    denied = [str(a.get("action")) for a in end.get("denied_actions") or [] if isinstance(a, dict)]
    steps = [e["step_update"] for e in events if e.get("event") == "step_update" and isinstance(e.get("step_update"), dict)]
    others = sorted({str(s.get("tool_name")) for s in steps if s.get("tool_name")} - set(TOOLS))
    wrote = os.path.isfile(verdict) and any(
        s.get("tool_name") == "write_file" and s.get("state") == "DONE" and isinstance(s.get("tool_info"), dict)
        and os.path.realpath(str((s["tool_info"].get("parameters") or {}).get("Path"))) == os.path.realpath(verdict)
        for s in steps)
    problems = [text for text in (
        LIMIT.search(said) and "usage limit of the Google account: %s" % said,
        end.get("status") != "SUCCESS" and "agy ended with status %s: %s" % (end.get("status"), said),
        denied and "agy refused %s for want of an answer and ended the session there" % ", ".join(denied),
        init.get("permission_mode") != PERMISSION_MODE and "agy ran with the permission mode %s, not %s" % (
            init.get("permission_mode"), PERMISSION_MODE),
        init.get("model") != model and "agy reports the model %s, not %s" % (init.get("model"), model),
        others and "agy used %s, which an agy review may not" % ", ".join(others),
        code and "agy exited with code %d" % code,
        not wrote and "agy wrote no verdict") if text]
    use = end.get("usage") or {}
    return json.dumps({
        "is_error": bool(problems), "num_turns": end.get("num_turns"),
        "session_id": end.get("conversation_id"),
        "usage": {"input_tokens": use.get("input_tokens"), "cache_creation_input_tokens": None,
                  "cache_read_input_tokens": use.get("cache_read_tokens"), "output_tokens": use.get("output_tokens")},
        "total_cost_usd": None, "modelUsage": {},
        "result": "; ".join(problems) or end.get("response") or ""})


if __name__ == "__main__":
    print(hook(sys.stdin.read(), sys.argv[-1]))
