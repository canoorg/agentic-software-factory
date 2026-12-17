"""A session of Antigravity's CLI, agy, beside Claude Code and Pi (MAN-150), for the review role.

agy loads rules, skills, hooks, MCP servers and plugins from the folder it starts in up to its repository root and from
~/.gemini, signs in from a store of its own, lets a tool call pass when a hook fails, and ends a run with status SUCCESS when
a permission finds nobody to answer it. So a session starts in an empty folder of its own with a HOME of its own, whose
~/.gemini holds the role text and the guard hook alone, and its settings allow reading the paths it is given, the read-only
git commands in them and writing the verdict: every other tool call is refused for want of an answer, also when the hook
fails. The runner never touches the sign-in; agy reads it itself."""
import atexit
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
GUARD = os.path.join(HERE, "guard.py")
VERSION = "1.6.0"
EFFORTS = ("none", "low", "medium", "high", "xhigh", "max")
SECONDS = 3600
GIT_READS = ("diff", "log", "show", "grep", "ls-files", "rev-parse", "cat-file")
PERMISSION_MODE = "request-review"
HOOK = [sys.executable, os.path.abspath(__file__), "hook"]
HOOK_SECONDS = 30
GUARD_SECONDS = 20
NO_END = "the agy session ended without its result event"
LIMIT = re.compile(r"\b429\b|RESOURCE_EXHAUSTED|quota", re.I)


def problem(cli):
    """Why no agy session can start, '' when nothing keeps it. Runs only `agy --version`, which reads no sign-in and calls
    no network. agy updates itself, so a version the harness was not proved with is refused."""
    try:
        done = subprocess.run([cli, "--version"], capture_output=True, text=True, timeout=30, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired) as e:
        return "agy --version failed: %s" % e
    version = done.stdout.strip()
    if done.returncode or version != VERSION:
        return ("agy %s is installed, the harness was proved with %s; agy updates itself, so prove the new version with "
                "test_agy_harness.py and pin it in agy_harness.VERSION" % (version or "of no readable version", VERSION))
    return ""


def settings(reads, run, verdict):
    """The settings of one session: requests for review stay unanswered, so only what `allow` names runs; nothing of MCP
    or the web."""
    return {"toolPermission": PERMISSION_MODE, "agentMode": "", "allowNonWorkspaceAccess": True,
            "permissions": {"allow": ["read_file(%s)" % path for path in [run, *reads]]
                            + ["command(git -C %s %s)" % (path, verb) for path in reads for verb in GIT_READS]
                            + ["write_file(%s)" % os.path.join(run, verdict)],
                            "deny": ["mcp(*)", "read_url(*)"]}}


def hooks():
    return {"agentic-run-guard": {"PreToolUse": [{"matcher": "", "hooks": [
        {"type": "command", "command": shlex.join(HOOK), "timeout": HOOK_SECONDS}]}]}}


def deny(reason):
    return json.dumps({"decision": "deny", "reason": reason})


def hook(stdin, environ):
    """agy's PreToolUse answer: guard.py on the command of the call. A denial whenever the guard refuses or cannot say,
    as agy lets the call pass on a hook that fails; never an allow, which would grant what the settings do not."""
    try:
        call = json.loads(stdin)["toolCall"]
        event = {"tool_name": call["name"], "tool_input": {"command": call.get("args", {}).get("CommandLine", "")}}
        done = subprocess.run([sys.executable, GUARD], input=json.dumps(event), capture_output=True, text=True,
                              timeout=GUARD_SECONDS, env=environ)
    except Exception as e:
        return deny("agentic-run: the guard could not check this call (%s: %s)" % (type(e).__name__, e))
    if done.returncode:
        return deny(done.stderr.strip() or "agentic-run: the guard ended with code %d" % done.returncode)
    return "{}"


def write(path, text):
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def stamp(path):
    return os.stat(path).st_mtime_ns if os.path.isfile(path) else None


class Session(subprocess.Popen):
    """One agy session in a folder of its own outside every repository, with a HOME of its own there. Its end removes the
    folder and turns the events of stream-json into the result Claude Code prints."""

    def __init__(self, cli, run, verdict, reads, model, effort, role_text, prompt, seconds, env):
        self.verdict, self.model = os.path.join(run, verdict), model
        self.folder = tempfile.mkdtemp(prefix="agentic-agy-")
        atexit.register(self.remove)
        home, work = os.path.join(self.folder, "home"), os.path.join(self.folder, "work")
        os.makedirs(os.path.join(home, ".gemini", "config"))
        os.makedirs(work)
        write(os.path.join(home, ".gemini", "AGENTS.md"), role_text)
        write(os.path.join(home, ".gemini", "config", "hooks.json"), json.dumps(hooks()))
        self.before = stamp(self.verdict)
        argv = [cli, "-p", prompt, "--output-format", "stream-json", "--no-server", "--disable-slash-commands",
                "--model", model, "--print-timeout", "%ds" % seconds,
                "--settings", json.dumps(settings(reads, run, verdict))]
        super().__init__(argv + (["--effort", effort] if effort else []), cwd=work, env=dict(env, HOME=home),
                         stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                         start_new_session=True)

    def communicate(self, input=None, timeout=None):
        out, err = super().communicate(input, timeout)
        self.remove()
        return result(out, err, self.returncode, self.model, stamp(self.verdict) != self.before), err

    def remove(self):
        """Removes the folder of the session, with what agy kept of it there."""
        atexit.unregister(self.remove)
        shutil.rmtree(self.folder, ignore_errors=True)


def event(line):
    try:
        return json.loads(line)
    except ValueError:
        return {}


def result(out, err, code, model, wrote_verdict):
    """The result object Claude Code prints, from agy's events: is_error, num_turns, session_id, usage and modelUsage.
    agy names the model of the session only as asked and never the one that answered, so modelUsage is empty and the
    record says "not reported"; its cost is not reported either. Every bad end is an error with its reason: not signed in,
    a usage limit, another status, a permission nobody answered, another permission mode or model than set, an exit code,
    no verdict. A session without its result event has no result: the text says so and parses as no JSON."""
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
    problems = [text for text in (
        LIMIT.search(said) and "usage limit of the Google account: %s" % said,
        end.get("status") != "SUCCESS" and "agy ended with status %s: %s" % (end.get("status"), said),
        denied and "agy refused %s for want of an answer and ended the session there" % ", ".join(denied),
        init.get("permission_mode") != PERMISSION_MODE and "agy ran with the permission mode %s, not %s" % (
            init.get("permission_mode"), PERMISSION_MODE),
        init.get("model") != model and "agy reports the model %s, not %s" % (init.get("model"), model),
        code and "agy exited with code %d" % code,
        not wrote_verdict and "agy wrote no verdict") if text]
    use = end.get("usage") or {}
    return json.dumps({
        "is_error": bool(problems), "num_turns": end.get("num_turns"),
        "session_id": end.get("conversation_id"),
        "usage": {"input_tokens": use.get("input_tokens"), "cache_creation_input_tokens": None,
                  "cache_read_input_tokens": use.get("cache_read_tokens"), "output_tokens": use.get("output_tokens")},
        "total_cost_usd": None, "modelUsage": {},
        "result": "; ".join(problems) or end.get("response") or ""})


if __name__ == "__main__" and sys.argv[1:] == ["hook"]:
    print(hook(sys.stdin.read(), dict(os.environ)))
