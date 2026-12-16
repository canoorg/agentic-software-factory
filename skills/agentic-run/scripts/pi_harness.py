"""A session of Pi (earendil-works/pi, MIT) in a container: the second harness beside Claude Code (ADR-051).

The container reads the paths it is given, read-only, writes only a copy of the run folder and its own /tmp, and holds the
sign-in from the volume SIGNIN. Its one way out is a proxy container that passes the provider's origins and nothing else.
Pi loads nothing of a worktree: no context file, extension, skill, prompt, theme, MCP server, setting or approval."""
import atexit
import hashlib
import json
import os
import shutil
import subprocess

from origin_proxy import PORT

HERE = os.path.dirname(os.path.abspath(__file__))
FILES = os.path.join(os.path.dirname(HERE), "pi")
IMAGE = "agentic-pi-harness"
PROXY_IMAGE = "python:3.12-slim-bookworm@sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64"
SIGNIN = "agentic-pi-signin"
PROVIDER = "openai-codex"
ORIGINS = ("https://chatgpt.com", "https://auth.openai.com")
EFFORTS = ("minimal", "low", "medium", "high", "xhigh", "max")
SECONDS = 3600
DOCKER_SECONDS = 60
LOCKED = ("--read-only", "--cap-drop", "ALL", "--security-opt", "no-new-privileges")
LIMITS = ("--memory", "2g", "--cpus", "2", "--pids-limit", "256")
PROXY_LIMITS = ("--memory", "128m", "--pids-limit", "64")
SWITCHED_OFF = ("--no-session", "--no-approve", "--no-context-files", "--no-extensions", "--no-skills", "--no-prompt-templates",
                "--no-themes", "--no-mcp")
TOOLS = "read,bash,grep,find,ls,write"
NO_END = "the Pi session ended without its end event (agent_settled)"


def image():
    """The tag of the image built from the files of FILES, named by their content, so a changed file needs a new build."""
    digest = hashlib.sha256()
    for name in sorted(os.listdir(FILES)):
        with open(os.path.join(FILES, name), "rb") as f:
            digest.update(name.encode() + b"\0" + f.read() + b"\0")
    return "%s:%s" % (IMAGE, digest.hexdigest()[:12])


def docker(*args):
    return subprocess.run(["docker"] + list(args), capture_output=True, text=True, timeout=DOCKER_SECONDS,
                          stdin=subprocess.DEVNULL)


def docker_checked(*args):
    done = docker(*args)
    if done.returncode:
        raise RuntimeError("docker %s: %s" % (" ".join(args[:2]), done.stderr.strip()[-300:]))


def problem():
    """Why no Pi session can start on this machine, '' when nothing keeps it. Reads no sign-in."""
    tag = image()
    inspected = docker("image", "inspect", tag)
    if inspected.returncode:
        return "the image %s is not there (%s); build it: docker build -t %s %s" % (
            tag, inspected.stderr.strip()[-200:], tag, FILES)
    if docker("volume", "inspect", SIGNIN).returncode:
        return "no sign-in: the volume %s does not exist; README, section 'A second harness'" % SIGNIN
    if docker("run", "--rm", "--network", "none", "--entrypoint", "test", "--mount",
              "type=volume,src=%s,dst=/signin,readonly" % SIGNIN, tag, "-s", "/signin/auth.json").returncode:
        return "no sign-in: the volume %s holds no auth.json; README, section 'A second harness'" % SIGNIN
    return ""


def bind(path, target, *options):
    return ["--mount", ",".join(["type=bind", "src=" + path, "dst=" + target, *options])]


class Session(subprocess.Popen):
    """The attached container of one session. Its end takes the proxy, the network and the copy of the run folder with it,
    moves the verdict the session wrote into the run folder, if it is a plain file, and turns the events into the result
    Claude Code prints. A stop of the runner ends it as well; after a crash its own time limit does."""

    def __init__(self, name, run, verdict, reads, cwd, model, effort, role_text, prompt):
        self.name, self.run, self.verdict = name, run, verdict
        self.proxy, self.network, self.copy = name + "-proxy", name + "-net", os.path.join(run, name)
        self.end()
        atexit.register(self.end)
        os.makedirs(self.copy)
        for entry in os.scandir(run):
            if entry.is_file(follow_symlinks=False):
                shutil.copy2(entry.path, self.copy)
        docker_checked("network", "create", "--internal", self.network)
        docker_checked("run", "-d", "--rm", "--name", self.proxy, *LOCKED, *PROXY_LIMITS, "--user", "65534:65534",
                       *bind(os.path.join(HERE, "origin_proxy.py"), "/origin_proxy.py", "readonly"), PROXY_IMAGE,
                       "python3", "-B", "-I", "/origin_proxy.py", str(SECONDS + DOCKER_SECONDS), *ORIGINS)
        docker_checked("network", "connect", self.network, self.proxy)
        proxy = "http://%s:%d" % (self.proxy, PORT)
        argv = ["docker", "run", "--rm", "--name", name, "--network", self.network, *LOCKED, *LIMITS,
                "--tmpfs", "/tmp:mode=1777", "--user", "%d:%d" % (os.getuid(), os.getgid()),
                "-e", "AGENTIC_PI_SECONDS=%d" % SECONDS, "-e", "HTTPS_PROXY=" + proxy, "-e", "HTTP_PROXY=" + proxy,
                "--mount", "type=volume,src=%s,dst=/signin" % SIGNIN]
        for path in reads:
            argv += bind(path, path, "readonly")
        argv += bind(self.copy, run) + ["-w", cwd, image(), "-p", "--mode", "json", *SWITCHED_OFF,
                                                         "--tools", TOOLS, "--provider", PROVIDER, "--model", model]
        argv += (["--thinking", effort] if effort else []) + ["--append-system-prompt", role_text, "--", prompt]
        super().__init__(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)

    def communicate(self, input=None, timeout=None):
        out, err = super().communicate(input, timeout)
        self.events = out
        written = os.path.join(self.copy, self.verdict)
        if os.path.isfile(written) and not os.path.islink(written):
            os.replace(written, os.path.join(self.run, self.verdict))
        self.end()
        return result(out), err

    def end(self):
        atexit.unregister(self.end)
        shutil.rmtree(self.copy, ignore_errors=True)
        self.remove()

    def remove(self):
        """Removes the containers and the network of the name; the calls fail where they are gone already."""
        docker("rm", "-f", self.name, self.proxy)
        docker("network", "rm", self.network)


def event(line):
    try:
        return json.loads(line)
    except ValueError:
        return {}


def result(out):
    """The result object Claude Code prints, from Pi's events: is_error, num_turns, session_id, usage, total_cost_usd and
    modelUsage, keyed by the model the provider answered with where Pi read one, else by the model Pi asked for. A session
    without its end event has no result: the text says so and parses as no JSON."""
    events = [event(line) for line in out.splitlines()]
    settled = [e for e in events if e.get("type") == "agent_settled"]
    if not settled:
        return NO_END
    replies = [e["message"] for e in events if e.get("type") == "message_end" and e["message"].get("role") == "assistant"]
    last = replies[-1] if replies else {}

    def total(key, messages=replies):
        return sum(m.get("usage", {}).get(key) or 0 for m in messages)

    def cost(messages=replies):
        return sum((m.get("usage", {}).get("cost") or {}).get("total") or 0 for m in messages)

    models = {}
    for m in replies:
        models.setdefault(m.get("responseModel") or m.get("model"), []).append(m)
    text = "".join(c.get("text", "") for c in last.get("content", []) if isinstance(c, dict))
    return json.dumps({
        "is_error": bool(settled[-1].get("aborted") or last.get("stopReason") in (None, "error", "aborted", "length")),
        "num_turns": len(replies), "session_id": next((e.get("id") for e in events if e.get("type") == "session"), None),
        "usage": {"input_tokens": total("input"), "cache_creation_input_tokens": total("cacheWrite"),
                  "cache_read_input_tokens": total("cacheRead"), "output_tokens": total("output")},
        "total_cost_usd": cost(),
        "modelUsage": {name: {"costUSD": cost(ms), "outputTokens": total("output", ms)} for name, ms in models.items() if name},
        "result": last.get("errorMessage") or text or "stopped: %s" % last.get("stopReason")})
