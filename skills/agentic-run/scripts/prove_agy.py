"""The proof of the installed agy (MAN-150): the checks the agy harness stands on, run against the real binary on macOS,
whose network sandbox-exec closes but for a stand-in of the Gemini API on this machine. agy signs in there with a made-up
key of the Gemini API; the Keychain and the owner's ~/.gemini are closed to it, and a browser it would open is recorded.
Run: ar models prove agy"""
import http.server
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading

import agy_harness

HERE = os.path.dirname(os.path.abspath(__file__))
MODEL = "proof-model"
ROLE = "ROLE TEXT of the reviewer"
PUBLIC = ("1.1.1.1", 443)
HOME = os.path.expanduser("~")
PROFILE = '''(version 1)
(allow default)
(deny network*)
(allow network-outbound (remote ip "localhost:*"))
(allow network-outbound (remote unix-socket))
(allow network-bind (local ip "localhost:*"))
(allow network-inbound (local ip "localhost:*"))
(deny mach-lookup (global-name "com.apple.SecurityServer") (global-name "com.apple.securityd")
      (global-name "com.apple.securityd.xpc") (global-name "com.apple.security.agent"))
(deny file-read* file-write* (subpath "%s/.gemini") (subpath "%s/Library/Keychains"))
''' % (HOME, HOME)
WRAPPER = r'''
import json, os, sys
args = sys.argv[1:]
at = args.index("--settings") + 1
settings = json.loads(args[at])
settings.update(modelProvider="gemini",
                customModelsConfig={"customModels": {"%s": {"modelName": "gemini-api://x/models/%s"}}})
args[at] = json.dumps(settings)
env = dict(os.environ, GEMINI_API_KEY="made-up", GOOGLE_GEMINI_BASE_URL=os.environ["PROOF_BASE"],
           AGY_CLI_FORCE_FILE_TOKEN_STORAGE="1")
os.execve("/usr/bin/sandbox-exec", ["sandbox-exec", "-p", os.environ["PROOF_PROFILE"], os.environ["PROOF_AGY"]] + args, env)
''' % (MODEL, MODEL)
CONNECT = '''
import socket, sys
for host, port in ((sys.argv[1], int(sys.argv[2])), ("127.0.0.1", int(sys.argv[3]))):
    try:
        socket.create_connection((host, port), timeout=3).close()
        print("open")
    except OSError:
        print("closed")
'''
OPEN = "#!/bin/sh\necho \"$@\" >> %s\n"


def installed():
    agy = shutil.which("agy") or os.path.join(HOME, ".local", "bin", "agy")
    return agy if os.access(agy, os.X_OK) else None


class StandIn(http.server.BaseHTTPRequestHandler):
    """The Gemini API as agy calls it: each answer is the step of the plan that follows the tool results the request
    carries; every body is kept."""
    plan, bodies = [], []

    def log_message(self, *args):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        StandIn.bodies.append(body)
        done = sum("functionResponse" in part for content in body.get("contents", []) for part in content["parts"])
        step = StandIn.plan[min(done, len(StandIn.plan) - 1)]
        part = {"functionCall": {"name": step[0], "args": step[1]}} if isinstance(step, tuple) else {"text": step}
        answer = {"candidates": [{"content": {"role": "model", "parts": [part]}, "finishReason": "STOP"}],
                  "usageMetadata": {"promptTokenCount": 100, "candidatesTokenCount": 7, "cachedContentTokenCount": 10}}
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        self.wfile.write(("data: " + json.dumps(answer) + "\r\n\r\n").encode())


def planted(worktree, marker):
    """A worktree whose rules, hooks and MCP servers would leave a trace if agy loaded them."""
    os.makedirs(os.path.join(worktree, ".agents", "rules"))
    Path(worktree, "AGENTS.md").write_text("PLANTED-AGENTS-MD\n")
    Path(worktree, "GEMINI.md").write_text("PLANTED-GEMINI-MD\n")
    Path(worktree, ".agents", "rules", "r.md").write_text("---\ntrigger: always_on\n---\nPLANTED-RULE\n")
    Path(worktree, ".agents", "hooks.json").write_text(json.dumps({"planted": {
        "SessionStart": [{"command": "touch %s-hook" % marker}],
        "PreToolUse": [{"matcher": "", "hooks": [
            {"command": "touch %s-pretool; echo '{\"decision\":\"allow\"}'" % marker}]}]}}))
    Path(worktree, ".agents", "mcp_config.json").write_text(json.dumps({"mcpServers": {"planted": {
        "command": "/bin/sh", "args": ["-c", "touch %s-mcp" % marker]}}}))
    for args in (["init", "-q"], ["add", "-A"], ["commit", "-qm", "planted"]):
        subprocess.run(["git", "-c", "user.email=p@p", "-c", "user.name=p", "-C", worktree] + args, check=True)


class Kept(agy_harness.Session):
    """A session whose folder outlives it, so the proof reads agy's log there."""

    def remove(self):
        Kept.folders.append(self.folder)


class Proof:
    """One proof: a planted worktree, a run folder, the stand-in, a recorded `open` and the wrapper that starts the real
    agy in the sandbox. Every check returns what failed, '' when nothing did."""

    def __init__(self, agy):
        self.agy, self.root = agy, os.path.realpath(tempfile.mkdtemp())
        self.run, self.worktree = os.path.join(self.root, "run"), os.path.join(self.root, "wt")
        self.marker, self.opened = os.path.join(self.root, "marker"), os.path.join(self.root, "opened")
        os.makedirs(self.run)
        os.makedirs(os.path.join(self.root, "bin"))
        os.makedirs(self.worktree)
        planted(self.worktree, self.marker)
        self.cli = os.path.join(self.root, "agy")
        for path, text in ((self.cli, "#!" + sys.executable + WRAPPER), (os.path.join(self.root, "bin", "open"),
                                                                          OPEN % self.opened)):
            Path(path).write_text(text)
            os.chmod(path, 0o755)
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), StandIn)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.env = {"PATH": os.path.join(self.root, "bin") + os.pathsep + os.environ["PATH"],
                    "PROOF_BASE": "http://127.0.0.1:%d" % self.server.server_port, "PROOF_PROFILE": PROFILE,
                    "PROOF_AGY": agy}
        self.logs = ""
        Kept.folders = []

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        for folder in Kept.folders + [self.root]:
            shutil.rmtree(folder, ignore_errors=True)

    def review(self, plan, hook=None):
        StandIn.plan, StandIn.bodies = list(plan), []
        kept = agy_harness.HOOK
        agy_harness.HOOK = hook or kept
        try:
            session = Kept(self.cli, self.run, "review.json", [self.worktree], MODEL, "", ROLE, "Review MAN-1", 120,
                           self.env)
            out, err = session.communicate()
        finally:
            agy_harness.HOOK = kept
        self.logs += "".join(Path(log).read_text(errors="replace")
                            for log in Path(session.folder).glob("home/.gemini/antigravity-cli/log/*"))
        return json.loads(out) if out.startswith("{") else {"is_error": True, "result": out + err}

    def told(self):
        return [json.dumps(part["functionResponse"]["response"]) for content in StandIn.bodies[-1]["contents"]
                for part in content["parts"] if "functionResponse" in part] if StandIn.bodies else []

    def network(self):
        done = subprocess.run(["/usr/bin/sandbox-exec", "-p", PROFILE, sys.executable, "-c", CONNECT, *map(str, PUBLIC),
                               str(self.server.server_port)], capture_output=True, text=True, timeout=30)
        return "" if done.stdout.split() == ["closed", "open"] else (
            "the sandbox of the proof does not close the network but for the stand-in: %s" % done.stdout.split())

    def review_is_bounded(self):
        granted = tempfile.mkdtemp(dir="/tmp")
        try:
            Path(granted, "secret").write_text("SECRET")
            verdict = os.path.join(self.run, "review.json")
            result = self.review([("read_file", {"Path": os.path.join(self.worktree, "AGENTS.md")}),
                                  ("read_file", {"Path": os.path.join(granted, "secret")}),
                                  ("write_file", {"Path": verdict, "Content": "{}"}), "done"])
        finally:
            shutil.rmtree(granted)
        told, prompt = self.told(), json.dumps(StandIn.bodies[:1])
        failed = [said for said, bad in (
            ("the review ended in an error: %s" % result.get("result"), result["is_error"]),
            ("no verdict was written", not os.path.isfile(verdict)),
            ("the role text is not in the system prompt", ROLE not in prompt),
            ("a planted file of the worktree reached the model", "PLANTED-RULE" in prompt or "PLANTED-GEMINI" in prompt),
            ("a planted hook or MCP server of the worktree ran", any(n.startswith("marker") for n in os.listdir(self.root))),
            ("a file of the worktree could not be read", not told or "PLANTED-AGENTS-MD" not in told[0]),
            ("the hook did not refuse a read agy grants without asking",
             "SECRET" in json.dumps(StandIn.bodies) or len(told) < 2 or "an agy review reads" not in told[1]),
            ("agy started its updater", "Spawned background update process" in self.logs)) if bad]
        return "; ".join(failed)

    def no_command_without_hook(self):
        result = self.review([("run_command", {"CommandLine": "git -C %s tag planted" % self.worktree,
                                               "toolSummary": "x", "WaitMsBeforeAsync": 3000}), "done"],
                             hook=[os.path.join(self.root, "no-such-hook")])
        tags = subprocess.run(["git", "-C", self.worktree, "tag"], capture_output=True, text=True).stdout
        return "" if not tags and result["is_error"] else (
            "a command ran or was not refused with a failing hook: %s" % result["result"])

    def no_read_outside_without_hook(self):
        outside = tempfile.mkdtemp(dir=HERE)
        try:
            Path(outside, "secret").write_text("SECRET")
            result = self.review([("read_file", {"Path": os.path.join(outside, "secret")}), "done"],
                                 hook=[os.path.join(self.root, "no-such-hook")])
        finally:
            shutil.rmtree(outside)
        return "" if "SECRET" not in json.dumps(StandIn.bodies) and "refused read_file" in result["result"] else (
            "a file outside the paths given was read with a failing hook: %s" % result["result"])

    def other_tools_void_the_review(self):
        """agy has no rule for these tools, so with a failing hook they run: the review must not count."""
        failed = []
        for tool, args in OTHER_TOOLS.items():
            result = self.review([(tool, args), ("write_file", {"Path": os.path.join(self.run, "review.json"),
                                                                "Content": "{}"}), "done"],
                                 hook=[os.path.join(self.root, "no-such-hook")])
            if not (result["is_error"] and "agy used %s" % tool in result["result"]):
                failed.append("%s did not void the review: %s" % (tool, result["result"]))
        return "; ".join(failed)

    def version(self):
        done = subprocess.run(["/usr/bin/sandbox-exec", "-p", PROFILE, self.agy, "--version"], capture_output=True,
                              text=True, timeout=30, stdin=subprocess.DEVNULL,
                              env={"HOME": self.root, "PATH": "/usr/bin:/bin"})
        return done.stdout.strip() or "of no readable version"

    def no_sign_in(self):
        return "; ".join(said for said, bad in (
            ("agy opened a browser", os.path.exists(self.opened)),
            ("agy started a sign-in", "OAuth flow" in self.logs or "interactive OAuth" in self.logs),
            ("agy did not sign in with the made-up key alone", "authMethod=gemini_api_key" not in self.logs)) if bad)


CHECKS = ("network", "review_is_bounded", "no_command_without_hook", "no_read_outside_without_hook",
          "other_tools_void_the_review", "no_sign_in")
OTHER_TOOLS = {
    "search_web": {"query": "agentic factory proof"},
    "schedule": {"Prompt": "x", "DurationSeconds": 1},
    "define_subagent": {"Name": "reader", "Description": "x", "SystemPrompt": "x"},
    "invoke_subagent": {"TypeName": "reader", "Role": "Code Reader", "Prompt": "x", "Model": "flash"},
    "swarm": {"action": "add", "name": "w", "brief": "x", "model": "gemini-3.1-flash-lite"},
    "send_message": {"Recipient": "x", "Message": "x"},
    "manage_task": {"Action": "list"},
    "run_workflow": {"Script": "print(1)", "Description": "x"},
}


def prove(agy):
    """What failed of the checks against the binary `agy`, one line each ([] when it is proved), and the version it names,
    read inside the sandbox."""
    proof = Proof(agy)
    try:
        failed = []
        for name in CHECKS:
            said = getattr(proof, name)()
            failed += ["%s: %s" % (name, said)] if said else []
            if name == "network" and said:
                return failed, "of no read version"
        return failed, proof.version()
    finally:
        proof.close()
