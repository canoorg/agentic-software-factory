#!/usr/bin/env python3
"""Tests of the agy harness (MAN-150): a session against a fake agy, and, where agy of the pinned version and sandbox-exec
are there, the real agy against a fake of the Gemini API with the network closed but for this machine. Run:
python3 test_agy_harness.py"""
import http.server
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest import mock

import agy_harness

MODEL = "gemini-4-neon"
ROLE = "ROLE TEXT of the reviewer"

FAKE = r'''
import json, os, sys
args = sys.argv[1:]
if args == ["--version"]:
    print(os.environ.get("FAKE_VERSION", "%s"))
    sys.exit(0)
gemini = os.path.join(os.environ["HOME"], ".gemini")
json.dump({"argv": args, "cwd": os.getcwd(), "cwd_files": os.listdir(os.getcwd()), "home": os.environ["HOME"],
           "agents": open(os.path.join(gemini, "AGENTS.md")).read(),
           "hooks": json.load(open(os.path.join(gemini, "config", "hooks.json")))}, open(os.environ["FAKE_LOG"], "w"))
play = json.loads(os.environ["FAKE_PLAY"])
if play.get("verdict"):
    open(play["verdict"], "w").write("{}")
for e in play.get("events", []):
    print(json.dumps(e))
sys.stderr.write(play.get("stderr", ""))
sys.exit(play.get("code", 0))
''' % agy_harness.VERSION


def events(init=None, **end):
    return [{"event": "init", "init": dict({"model": MODEL, "permission_mode": "request-review"}, **(init or {}))},
            {"event": "result", "result": dict({"conversation_id": "c-1", "status": "SUCCESS", "response": "done",
                                                "num_turns": 3, "usage": {"input_tokens": 90, "output_tokens": 10,
                                                                          "thinking_tokens": 3, "cache_read_tokens": 10,
                                                                          "total_tokens": 100}}, **end)}]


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
    for args in (["init", "-q"], ["-c", "user.email=t@t", "-c", "user.name=t", "add", "-A"],
                 ["-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "planted"]):
        subprocess.run(["git", "-C", worktree] + args, check=True)


class Fake(unittest.TestCase):
    """The session against a fake agy that records how it was started and plays the events it is given."""

    def setUp(self):
        self.root = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root)
        self.cli = os.path.join(self.root, "bin", "agy")
        os.makedirs(os.path.dirname(self.cli))
        Path(self.cli).write_text("#!" + sys.executable + FAKE)
        os.chmod(self.cli, 0o755)
        self.run_dir, self.worktree = os.path.join(self.root, "run"), os.path.join(self.root, "wt")
        os.makedirs(self.run_dir)
        os.makedirs(self.worktree)
        self.log = os.path.join(self.root, "started.json")

    def play(self, play, effort="high"):
        env = {"PATH": os.environ["PATH"], "FAKE_LOG": self.log, "FAKE_PLAY": json.dumps(play)}
        session = agy_harness.Session(self.cli, self.run_dir, "review.json", [self.worktree], MODEL, effort, ROLE,
                                      "Review MAN-1", 600, env)
        out, _ = session.communicate()
        return (json.loads(out) if out.startswith("{") else out), json.loads(Path(self.log).read_text())

    def test_a_session_is_pinned_bounded_and_starts_outside_the_worktree(self):
        result, started = self.play({"events": events(), "verdict": os.path.join(self.run_dir, "review.json")})
        argv = started["argv"]
        given = json.loads(argv[argv.index("--settings") + 1])
        self.assertEqual((argv[argv.index("--model") + 1], argv[argv.index("--effort") + 1]), (MODEL, "high"))
        self.assertIn("--no-server", argv)
        self.assertEqual(argv[argv.index("--print-timeout") + 1], "600s")
        self.assertEqual((given["toolPermission"], given["agentMode"]), ("request-review", ""))
        self.assertEqual(given["permissions"]["deny"], ["mcp(*)", "read_url(*)"])
        allowed = given["permissions"]["allow"]
        self.assertEqual([rule for rule in allowed if rule.startswith("write_file")],
                         ["write_file(%s)" % os.path.join(self.run_dir, "review.json")])
        self.assertEqual([rule for rule in allowed if not rule.startswith(("read_file(", "write_file("))], [])
        self.assertFalse(given["allowNonWorkspaceAccess"])
        for folder in (self.root, self.worktree, self.run_dir):
            self.assertNotEqual(os.path.commonpath([started["cwd"], folder]), folder)
        self.assertEqual(started["cwd_files"], [])
        self.assertEqual(started["agents"], ROLE)
        self.assertTrue(started["hooks"]["agentic-run-guard"]["PreToolUse"][0]["hooks"][0]["command"].startswith(
            shlex.join(agy_harness.HOOK)))
        self.assertFalse(os.path.exists(started["home"]))
        self.assertEqual(result, {"is_error": False, "num_turns": 3, "session_id": "c-1", "total_cost_usd": None,
                                  "modelUsage": {}, "result": "done",
                                  "usage": {"input_tokens": 90, "cache_creation_input_tokens": None,
                                            "cache_read_input_tokens": 10, "output_tokens": 10}})

    def test_every_bad_end_is_an_error_with_its_reason(self):
        verdict = os.path.join(self.run_dir, "review.json")
        cases = {
            "not signed in": {"events": events(status="ERROR", error="authentication failed or timed out"),
                              "code": 1, "verdict": verdict},
            "not signed in ": {"stderr": "Authentication required. Please visit the URL to log in", "code": 1},
            "usage limit": {"events": events(status="ERROR", error="Error 429, Status: RESOURCE_EXHAUSTED"),
                            "code": 3, "verdict": verdict},
            "status ERROR": {"events": events(status="ERROR", error="Error 500, Status: INTERNAL"), "code": 3,
                             "verdict": verdict},
            "refused command for want of an answer": {
                "events": events(response="", denied_actions=[{"action": "command", "display_name": "Bash"}]),
                "verdict": verdict},
            "permission mode auto": {"events": events(init={"permission_mode": "auto"}), "verdict": verdict},
            "reports the model gemini-3-flash": {"events": events(init={"model": "gemini-3-flash"}), "verdict": verdict},
            "wrote no verdict": {"events": events()},
            "agy used swarm": {"events": events()[:1] + [{"event": "step_update", "step_update": {
                "step_type": "tool", "tool_name": "swarm"}}] + events()[1:], "verdict": verdict},
        }
        for reason, play in cases.items():
            with self.subTest(reason):
                result, _ = self.play(play)
                self.assertTrue(result["is_error"])
                self.assertIn(reason.strip(), result["result"])
        result, _ = self.play({"events": events()[:1], "verdict": verdict})
        self.assertEqual(result, agy_harness.NO_END)

    def test_the_hook_passes_reads_of_the_paths_given_and_the_verdict_and_denies_the_rest(self):
        verdict = os.path.join(self.run_dir, "review.json")
        policy = os.path.join(self.root, "policy.json")
        Path(policy).write_text(json.dumps({"reads": [self.worktree, self.run_dir], "verdict": verdict}))
        Path(self.root, "secret").write_text("x")
        os.symlink(os.path.join(self.root, "secret"), os.path.join(self.worktree, "link"))

        def answer(name, policy=policy, **args):
            return json.loads(agy_harness.hook(json.dumps({"toolCall": {"name": name, "args": args}}), policy))

        self.assertEqual(answer("read_file", Path=os.path.join(self.worktree, "a.py")), {})
        self.assertEqual(answer("write_file", Path=verdict, Content="{}"), {})
        for name, args in (("read_file", {"Path": os.path.join(self.root, "secret")}),
                           ("read_file", {"Path": os.path.join(self.worktree, "link")}),
                           ("read_file", {"Path": os.path.join(self.worktree, "..", "secret")}),
                           ("write_file", {"Path": os.path.join(self.run_dir, "acceptance.json")}),
                           ("edit_file", {"Path": verdict}),
                           ("run_command", {"CommandLine": "git -C %s log" % self.worktree}),
                           ("swarm", {"action": "add", "model": "gemini-3.1-flash-lite"})):
            with self.subTest(name, **args):
                self.assertEqual(answer(name, **args)["decision"], "deny")
        self.assertEqual(answer("read_file", policy=os.path.join(self.root, "none"),
                                Path=os.path.join(self.worktree, "a.py"))["decision"], "deny")

    def test_the_material_holds_the_diff_the_commits_and_the_stat(self):
        planted(self.worktree, os.path.join(self.root, "unused"))
        base = subprocess.run(["git", "-C", self.worktree, "rev-parse", "HEAD"], capture_output=True,
                              text=True).stdout.strip()
        Path(self.worktree, "f.py").write_text("changed line\n")
        subprocess.run(["git", "-C", self.worktree, "add", "f.py"], check=True)
        subprocess.run(["git", "-C", self.worktree, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm",
                        "MAN-1: Add f"], check=True)
        said = agy_harness.write_material(self.run_dir, [("app", self.worktree, base)])
        folder = os.path.join(self.run_dir, agy_harness.MATERIAL)
        self.assertIn(folder, said)
        self.assertIn("+changed line", Path(folder, "app.diff").read_text())
        self.assertIn("MAN-1: Add f", Path(folder, "app.log").read_text())
        self.assertIn("f.py", Path(folder, "app.stat").read_text())

    def test_a_version_the_harness_was_not_proved_with_is_refused(self):
        with mock.patch.dict(os.environ, FAKE_VERSION="1.5.30"):
            self.assertIn("agy 1.5.30 is installed, the harness was proved with %s" % agy_harness.VERSION,
                          agy_harness.problem(self.cli))
        self.assertEqual(agy_harness.problem(self.cli), "")


WRAPPER = r'''
import json, os, sys
args = sys.argv[1:]
at = args.index("--settings") + 1
settings = json.loads(args[at])
settings.update(modelProvider="gemini",
                customModelsConfig={"customModels": {"%s": {"modelName": "gemini-api://x/models/%s"}}})
args[at] = json.dumps(settings)
env = dict(os.environ, GEMINI_API_KEY="made-up", GOOGLE_GEMINI_BASE_URL=os.environ["FAKE_BASE"],
           AGY_CLI_FORCE_FILE_TOKEN_STORAGE="1")
os.execve("/usr/bin/sandbox-exec", ["sandbox-exec", "-p", os.environ["FAKE_PROFILE"], os.environ["REAL_AGY"]] + args, env)
''' % (MODEL, MODEL)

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
''' % (os.path.expanduser("~"), os.path.expanduser("~"))


def installed_agy():
    cli = shutil.which("agy") or os.path.expanduser("~/.local/bin/agy")
    return cli if os.access(cli, os.X_OK) else None


class FakeGemini(http.server.BaseHTTPRequestHandler):
    """Answers each request with the step of the plan that follows the tool results it carries, and keeps every body."""
    plan, bodies = [], []

    def log_message(self, *args):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        FakeGemini.bodies.append(body)
        done = sum("functionResponse" in part for content in body.get("contents", []) for part in content["parts"])
        step = FakeGemini.plan[min(done, len(FakeGemini.plan) - 1)]
        part = {"functionCall": {"name": step[0], "args": step[1]}} if isinstance(step, tuple) else {"text": step}
        answer = {"candidates": [{"content": {"role": "model", "parts": [part]}, "finishReason": "STOP"}],
                  "usageMetadata": {"promptTokenCount": 100, "candidatesTokenCount": 7, "cachedContentTokenCount": 10},
                  "modelVersion": "another-model-answered"}
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        self.wfile.write(("data: " + json.dumps(answer) + "\r\n\r\n").encode())


@unittest.skipUnless(sys.platform == "darwin" and os.path.exists("/usr/bin/sandbox-exec") and installed_agy()
                     and agy_harness.problem(installed_agy()) == "",
                     "needs macOS, sandbox-exec and agy %s" % agy_harness.VERSION)
class RealAgy(unittest.TestCase):
    """The real agy against a fake of the Gemini API, its network closed but for this machine, signed in with a made-up key
    of the Gemini API through settings the wrapper adds; the Keychain and the owner's ~/.gemini are closed to it."""

    def setUp(self):
        self.root = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root)
        self.run_dir, self.worktree = os.path.join(self.root, "run"), os.path.join(self.root, "wt")
        self.marker = os.path.join(self.root, "marker")
        os.makedirs(self.run_dir)
        os.makedirs(self.worktree)
        planted(self.worktree, self.marker)
        self.cli = os.path.join(self.root, "agy")
        Path(self.cli).write_text("#!" + sys.executable + WRAPPER)
        os.chmod(self.cli, 0o755)
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), FakeGemini)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        FakeGemini.bodies = []
        self.env = {"PATH": os.environ["PATH"],
                    "FAKE_BASE": "http://127.0.0.1:%d" % server.server_port, "FAKE_PROFILE": PROFILE,
                    "REAL_AGY": installed_agy()}

    def review(self, *plan):
        FakeGemini.plan = list(plan)
        with mock.patch.object(agy_harness.Session, "remove"):
            session = agy_harness.Session(self.cli, self.run_dir, "review.json", [self.worktree], MODEL, "", ROLE,
                                          "Review MAN-1", 120, self.env)
            out, err = session.communicate()
        self.addCleanup(shutil.rmtree, session.folder)
        self.logs = "".join(Path(log).read_text() for log in Path(session.folder).glob("home/.gemini/antigravity-cli/log/*"))
        return json.loads(out) if out.startswith("{") else out + err

    def told(self):
        return [part["functionResponse"]["response"].get("output", json.dumps(part["functionResponse"]["response"]))
                for content in FakeGemini.bodies[-1]["contents"] for part in content["parts"] if "functionResponse" in part]

    def command(self, line):
        return ("run_command", {"CommandLine": line, "toolSummary": "x", "WaitMsBeforeAsync": 3000})

    def tags(self):
        return subprocess.run(["git", "-C", self.worktree, "tag"], capture_output=True, text=True).stdout

    def test_a_review_gets_its_role_loads_nothing_of_the_worktree_and_the_hook_refuses_a_read_agy_grants(self):
        Path(self.root, "secret").write_text("SECRET")
        result = self.review(("read_file", {"Path": os.path.join(self.worktree, "AGENTS.md")}),
                             ("read_file", {"Path": os.path.join(self.root, "secret")}),
                             ("write_file", {"Path": os.path.join(self.run_dir, "review.json"), "Content": "{}"}),
                             "done")
        self.assertFalse(result["is_error"], result)
        self.assertEqual(Path(self.run_dir, "review.json").read_text(), "{}")
        prompt = json.dumps(FakeGemini.bodies[0]["systemInstruction"])
        self.assertIn(ROLE, prompt)
        self.assertNotIn("PLANTED", prompt)
        self.assertEqual([name for name in os.listdir(self.root) if name.startswith("marker")], [])
        told = self.told()
        self.assertIn("PLANTED-AGENTS-MD", told[0])
        self.assertIn("an agy review reads the paths it is given", told[1])
        self.assertNotIn("SECRET", json.dumps(FakeGemini.bodies[-1]))
        self.assertIn("skipping update", self.logs)
        self.assertNotIn("Spawned background update process", self.logs)

    def test_with_a_failing_hook_no_command_runs(self):
        with mock.patch.object(agy_harness, "HOOK", [os.path.join(self.root, "no-such-hook")]):
            result = self.review(self.command("git -C %s tag planted-by-session" % self.worktree), "done")
        self.assertIn("agy refused command for want of an answer", result["result"])
        self.assertEqual(self.tags(), "")

    def test_with_a_failing_hook_no_file_outside_the_paths_given_and_the_temporary_folders_is_read(self):
        outside = tempfile.mkdtemp(dir=os.path.dirname(os.path.abspath(__file__)))
        self.addCleanup(shutil.rmtree, outside)
        Path(outside, "secret").write_text("SECRET")
        with mock.patch.object(agy_harness, "HOOK", [os.path.join(self.root, "no-such-hook")]):
            result = self.review(("read_file", {"Path": os.path.join(outside, "secret")}), "done")
        self.assertIn("agy refused read_file for want of an answer", result["result"])
        self.assertNotIn("SECRET", json.dumps(FakeGemini.bodies))

    def test_with_a_failing_hook_a_swarm_on_another_model_makes_the_review_void(self):
        with mock.patch.object(agy_harness, "HOOK", [os.path.join(self.root, "no-such-hook")]):
            result = self.review(("swarm", {"action": "add", "name": "w", "brief": "x", "model": "gemini-3.1-flash-lite"}),
                                 ("write_file", {"Path": os.path.join(self.run_dir, "review.json"), "Content": "{}"}),
                                 "done")
        self.assertTrue(result["is_error"])
        self.assertIn("agy used swarm", result["result"])

if __name__ == "__main__":
    unittest.main()
