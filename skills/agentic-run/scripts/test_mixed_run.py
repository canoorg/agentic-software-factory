import json
import os
from pathlib import Path
import sys
import unittest
from unittest import mock

import test_agentic_run
from test_agentic_run import TODAY, ar, commit_all, git, read, write

THREAD = "01979a21-43a1-7053-b5a3-4fdb46bc5680"
FORBIDDEN = [r"\bgit\s+push\b"]
FAKE_CODEX = r'''
import json, os, re, subprocess, sys
from pathlib import Path
args = sys.argv[1:]
if args == ["--version"]:
    print("codex-cli 0.177.4")
    sys.exit(0)
if args == ["debug", "models", "--bundled"]:
    print(json.dumps({"models": [{"slug": slug, "context_window": 200000, "effective_context_window_percent": 95}
                                 for slug in ("gpt-worker", "gpt-checker")]}))
    sys.exit(0)
task, role = args[-1], os.environ["AGENTIC_RUN_SESSION"]
repos = re.findall(r"^- ([^:\s]+): (\S+), base commit", task, re.M)
head = [{"repo": name, "sha": subprocess.run(["git", "-C", path, "rev-parse", "HEAD"], capture_output=True,
                                              text=True, check=True).stdout.strip()} for name, path in repos]
with open(os.path.join(os.environ["FAKE_RUN"], "codex.jsonl"), "a") as log:
    log.write(json.dumps({"role": role, "at": [path for _, path in repos], "built": Path(repos[0][1], "built.txt").exists()
                          and Path(repos[0][1], "built.txt").read_text(), "reads": args, "workspace": re.search(r'":workspace_roots"="(\w+)"', " ".join(args)).group(1), "head": head,
                          "principles": "~/.claude/PRINCIPLES.md" in task}) + "\n")
late = Path(os.environ["FAKE_RUN"], "..", "wt", "A-1", repos[0][0], "built.txt")
if role == "worker":
    Path("built.txt").write_text("built by codex\n")
    answer = {"state": "Built.", "blocker": "", "result": {
        "status": "ready", "summary": "built it", "commit": "add built", "leftovers": [], "decisions": [],
        "files": [{"repo": repos[0][0], "paths": ["built.txt"]}]}}
elif role == "acceptance":
    if os.environ["FAKE_MODE"] == "codex-left":
        late.write_text("changed by a process the worker left\n")
    answer = {"sha": head, "criteria": [{"text": "c", "passed": True, "evidence": "ran it", "environment": False}]}
else:
    if os.environ["FAKE_MODE"] == "codex-left":
        late.write_text("changed by a process the worker left\n")
    planted = os.environ["FAKE_MODE"] == "codex-finds" and not Path(os.environ["FAKE_RUN"], "review-r1.json").exists()
    answer = {"sha": head, "round": 1, "findings": [{
        "severity": "major", "file": "built.txt", "line": 1, "problem": "wrong", "scenario": "always",
        "suggestion": "fix"}] if planted else [], "fixed": 0, "withdrawn": 0, "read": ["built.txt"], "assumption": "built.txt is the change; read it",
        "unproven": []}
for event in ({"type": "thread.started", "thread_id": "%s"}, {"type": "turn.started"},
              {"type": "item.completed", "item": {"id": "i", "type": "agent_message", "text": json.dumps(answer)}},
              {"type": "turn.completed", "usage": {"input_tokens": 9, "cached_input_tokens": 2, "output_tokens": 5}}):
    print(json.dumps(event))
''' % THREAD


class MixedProviders(test_agentic_run.Start):
    def setUp(self):
        super().setUp()
        self.bin = Path(self.root, "bin")
        codex = Path(write(str(self.bin / "codex"), "#!" + sys.executable + FAKE_CODEX))
        codex.chmod(0o755)
        self.enterContext(mock.patch.object(ar, "HOME", self.root))
        for agent in ar.AGENTS:
            write(os.path.join(self.root, ".claude", "agents", agent + ".md"), "Instructions for %s\n" % agent)
        write(self.defaults, json.dumps({
            "forbidden": FORBIDDEN,
            "providers": {"claude": {"cli": "claude"}, "codex": {"cli": "codex"}},
            "models": {"sonnet": {"provider": "claude"}, "haiku": {"provider": "claude"},
                       "gpt-worker": {"provider": "codex"}, "gpt-checker": {"provider": "codex"}}}))

    def brief(self, text):
        write(os.path.join(self.run_dir, "brief.md"), text + "\n")

    def rows(self, name):
        return [json.loads(line) for line in read(os.path.join(self.run_dir, name)).splitlines()]

    def test_codex_worker_is_judged_by_claude_on_the_commit_the_runner_made(self):
        self.brief("Worker: gpt-worker high. Acceptance: haiku. Review: sonnet high.")
        out, err, code = self.start("codex", FAKE_FIRST_REVIEW_CLEAN="1")
        self.assertEqual(code, 0, out + err)
        self.assertEqual(out.splitlines()[0], "TICKET A-1: DONE (done)")
        self.assertEqual([(s["role"], s["model"], s.get("provider", "claude")) for s in self.rows("sessions.jsonl")],
                         [("worker", "gpt-worker", "codex"), ("acceptance", "haiku", "claude"), ("review", "sonnet", "claude")])
        self.assertEqual(read(os.path.join(self.p, "built.txt")), "built by codex\n")
        verdicts = [json.loads(read(os.path.join(self.run_dir, name)))["sha"] for name in ("acceptance.json", "review.json")]
        self.assertEqual(verdicts[0], verdicts[1])
        worker, = self.rows("codex.jsonl")
        self.assertEqual((worker["workspace"], worker["principles"]), ("write", True))

    def test_claude_worker_is_judged_by_codex_and_a_finding_starts_a_second_round(self):
        self.brief("Worker: sonnet. Acceptance: gpt-checker low. Review: gpt-checker high.")
        out, err, code = self.start("codex-finds")
        self.assertEqual(code, 0, out + err)
        self.assertEqual([(s["role"], s["round"], s.get("provider", "claude")) for s in self.rows("sessions.jsonl")][:4],
                         [("worker", 1, "claude"), ("acceptance", 1, "codex"), ("review", 1, "codex"), ("worker", 2, "claude")])
        judged = self.rows("codex.jsonl")
        self.assertEqual({row["workspace"] for row in judged}, {"read"})
        self.assertEqual(judged[0]["head"], judged[1]["head"])
        self.assertIn("some cost not reported", read(self.path))

    def test_a_run_of_codex_alone_needs_no_claude_cli_and_judges_the_commit_whatever_a_process_left_behind_writes(self):
        (self.bin / "claude").unlink()
        self.path_env = os.pathsep.join([str(self.bin), os.path.dirname(test_agentic_run.shutil.which("git")), "/usr/bin", "/bin"])
        self.brief("Worker: gpt-worker high. Acceptance: gpt-checker low. Review: gpt-checker high.")
        out, err, code = self.start("codex-left")
        self.assertEqual(code, 0, out + err)
        self.assertEqual({s["provider"] for s in self.rows("sessions.jsonl")}, {"codex"})
        worker, *checkers = [row for row in self.rows("codex.jsonl")]
        self.assertEqual([row["built"] for row in checkers], ["built by codex\n"] * 2)
        self.assertEqual({path for row in checkers for path in row["at"]}, {os.path.join(os.path.realpath(self.run_dir), "judged", "app")})
        self.assertFalse(os.path.exists(os.path.join(self.run_dir, "judged", "app")))
        self.assertEqual(read(os.path.join(self.p, "built.txt")), "built by codex\n")
        self.assertIn("- %s · done · gpt-worker · 1 round(s)" % TODAY, read(self.path))

    def test_codex_without_a_command_policy_does_not_start(self):
        defaults = json.loads(read(self.defaults))
        write(self.defaults, json.dumps(dict(defaults, forbidden=[])))
        self.brief("Worker: gpt-worker high. Acceptance: haiku. Review: sonnet.")
        out, err, code = self.start("codex")
        self.assertNotEqual(code, 0, out + err)
        self.assertIn("command policy", out + err)
        self.assertFalse(os.path.exists(os.path.join(self.run_dir, "codex.jsonl")))


def load_tests(loader, _tests, _pattern):
    return unittest.TestSuite(MixedProviders(name) for name in vars(MixedProviders) if name.startswith("test_"))


if __name__ == "__main__":
    unittest.main()
