"""A session of Pi (earendil-works/pi, MIT) in a container: the second harness beside Claude Code (ADR-051).

The agent container reads the paths it is given, read-only, writes only a copy of the run folder and its own /tmp, and holds
a placeholder sign-in whose one value is a key made for the session. Its one way out is the provider container beside it on
an internal network, which alone holds the sign-in from the volume SIGNIN, renews it with Pi's own code, listens only on
that network, answers only requests with the key, and passes the one request of the model, POST
/backend-api/codex/responses, to UPSTREAM with the real token over an egress network no other container shares. Pi loads nothing of a worktree: no context file,
extension, skill, prompt, theme, MCP server, setting or approval."""
import atexit
import base64
import hashlib
import json
import os
import re
import secrets
import shutil
import subprocess

HERE = os.path.dirname(os.path.abspath(__file__))
FILES = os.path.join(os.path.dirname(HERE), "pi")
IMAGE = "agentic-pi-harness"
SIGNIN = "agentic-pi-signin"
PROVIDER = "openai-codex"
UPSTREAM = "https://chatgpt.com"
PROVIDER_ALIAS = "pi-provider"
EFFORTS = ("minimal", "low", "medium", "high", "xhigh", "max")
SECONDS = 3600
DOCKER_SECONDS = 60
LOCKED = ("--read-only", "--cap-drop", "ALL", "--security-opt", "no-new-privileges")
LIMITS = ("--memory", "2g", "--cpus", "2", "--pids-limit", "256")
PROVIDER_LIMITS = ("--memory", "512m", "--pids-limit", "64")
IMAGE_USER = "1000:1000"
TOKEN = re.compile(r"eyJ[\w-]{8,}\.[\w-]{8,}\.|Bearer\s+\S{16,}|\"refresh\"\s*:")
SWITCHED_OFF = ("--no-session", "--no-approve", "--no-context-files", "--no-extensions", "--no-skills", "--no-prompt-templates",
                "--no-themes", "--no-mcp")
TOOLS = "read,bash,grep,find,ls,write"
NO_END = "the Pi session ended without its end event (agent_settled)"
REFUSED = "refused: the text holds token material"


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


def tmpfs(user):
    uid, gid = user.split(":")
    return ["--tmpfs", "/tmp:mode=0700,uid=%s,gid=%s" % (uid, gid)]


def placeholder(key):
    """The sign-in of the agent container: a token of the shape Pi reads whose last part is the key of the session."""
    part = lambda data: base64.urlsafe_b64encode(json.dumps(data).encode()).decode().rstrip("=")
    access = part({"alg": "none"}) + "." + part({"https://api.openai.com/auth": {"chatgpt_account_id": "placeholder"},
                                                  "exp": 4102444800}) + "." + key
    return json.dumps({PROVIDER: {"type": "oauth", "access": access, "refresh": "placeholder", "expires": 4102444800000,
                                  "accountId": "placeholder"}})


def write_readable(path, text):
    """A file the image user of a container reads through its bind mount; its folder keeps other users of the machine out."""
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    os.chmod(path, 0o644)


class Session(subprocess.Popen):
    """The attached agent container of one session. Its end takes the provider container, the network and the copy of the run
    folder with it, moves the verdict the session wrote into the run folder if it is a plain file without token material,
    and turns the events into the result Claude Code prints. A stop of the runner ends it as well; after a crash the time
    limit of each container does."""

    def __init__(self, name, run, verdict, reads, cwd, model, effort, role_text, prompt):
        self.name, self.run, self.verdict, self.model = name, run, verdict, model
        self.provider, self.network, self.egress = name + "-provider", name + "-net", name + "-out"
        self.copy, self.keys = os.path.join(run, name), os.path.join(run, name + "-keys")
        self.end()
        atexit.register(self.end)
        os.makedirs(self.copy)
        for entry in os.scandir(run):
            if entry.is_file(follow_symlinks=False):
                shutil.copy2(entry.path, self.copy)
        os.makedirs(self.keys, mode=0o700)
        key = secrets.token_urlsafe(32)
        write_readable(os.path.join(self.keys, "key"), key)
        write_readable(os.path.join(self.keys, "auth.json"), placeholder(key))
        docker_checked("network", "create", "--internal", self.network)
        docker_checked("network", "create", self.egress)
        docker_checked("create", "--rm", "--name", self.provider, "--network", self.egress, *LOCKED, *PROVIDER_LIMITS,
                       "--user", IMAGE_USER, *tmpfs(IMAGE_USER), "--mount", "type=volume,src=%s,dst=/signin" % SIGNIN,
                       *bind(os.path.join(self.keys, "key"), "/session-key", "readonly"), "--entrypoint", "node", image(),
                       "/opt/pi/provider_proxy.mjs", UPSTREAM, PROVIDER_ALIAS, str(SECONDS + DOCKER_SECONDS))
        docker_checked("network", "connect", "--alias", PROVIDER_ALIAS, self.network, self.provider)
        docker_checked("start", self.provider)
        user = "%d:%d" % (os.getuid(), os.getgid())
        argv = ["docker", "run", "--rm", "--name", name, "--network", self.network, *LOCKED, *LIMITS, "--user", user,
                *tmpfs(user), "-e", "AGENTIC_PI_SECONDS=%d" % SECONDS,
                *bind(os.path.join(self.keys, "auth.json"), "/opt/pi-agent/auth.json", "readonly")]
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
        if os.path.isfile(written) and not os.path.islink(written) and not TOKEN.search(read_text(written)):
            os.replace(written, os.path.join(self.run, self.verdict))
        self.end()
        return result(out, self.model), err

    def end(self):
        atexit.unregister(self.end)
        for folder in (self.copy, self.keys):
            shutil.rmtree(folder, ignore_errors=True)
        self.remove()

    def remove(self):
        """Removes the containers and the networks of the name; the calls fail where they are gone already."""
        docker("rm", "-f", self.name, self.provider)
        docker("network", "rm", self.network, self.egress)


def read_text(path):
    with open(path, encoding="utf-8", errors="replace") as f:
        return f.read()


def event(line):
    try:
        return json.loads(line)
    except ValueError:
        return {}


def result(out, model):
    """The result object Claude Code prints, from Pi's events: is_error, num_turns, session_id, usage and modelUsage. A model
    counts only where the provider named it in its answer; Pi's price is its own sum, which no provider reported, so
    total_cost_usd is null. A reply Pi asked of another model than `model` is an error. A session without its end event
    has no result: the text says so and parses as no JSON."""
    events = [event(line) for line in out.splitlines()]
    settled = [e for e in events if e.get("type") == "agent_settled"]
    if not settled:
        return NO_END
    replies = [e["message"] for e in events if e.get("type") == "message_end" and e["message"].get("role") == "assistant"]
    last = replies[-1] if replies else {}

    def total(key, messages=replies):
        return sum(m.get("usage", {}).get(key) or 0 for m in messages)

    answered = {}
    for m in replies:
        if m.get("responseModel"):
            answered.setdefault(m["responseModel"], []).append(m)
    asked = sorted({m.get("model") for m in replies} - {model})
    text = "".join(c.get("text", "") for c in last.get("content", []) if isinstance(c, dict))
    said = ("Pi asked %s, not %s" % (", ".join(map(str, asked)), model) if asked
            else last.get("errorMessage") or text or "stopped: %s" % last.get("stopReason"))
    return json.dumps({
        "is_error": bool(asked or settled[-1].get("aborted") or last.get("stopReason") in (None, "error", "aborted", "length")),
        "num_turns": len(replies), "session_id": next((e.get("id") for e in events if e.get("type") == "session"), None),
        "usage": {"input_tokens": total("input"), "cache_creation_input_tokens": total("cacheWrite"),
                  "cache_read_input_tokens": total("cacheRead"), "output_tokens": total("output")},
        "total_cost_usd": None,
        "modelUsage": {name: {"outputTokens": total("output", ms)} for name, ms in answered.items()},
        "result": REFUSED if TOKEN.search(said) else said})
