import json
import os
from pathlib import Path
import subprocess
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
LEFT = """
import os, sys, time
own = sys.argv[1]
while os.path.isdir(own):
    time.sleep(0.01)
try:
    os.makedirs(own)
    open(os.path.join(own, "check.sh"), "w").write("exit 1")
finally:
    open(os.path.join(os.environ["FAKE_RUN"], "left.txt"), "w").close()
"""
if args == ["--version"]:
    print("codex-cli 0.177.4")
    sys.exit(0)
if args == ["debug", "models", "--bundled"]:
    print(json.dumps({"models": [{"slug": slug, "context_window": 200000, "effective_context_window_percent": 95,
                                  "supported_reasoning_levels": [{"effort": level} for level in ("low", "medium", "high")]}
                                 for slug in ("gpt-worker", "gpt-checker")]}))
    sys.exit(0)
task, role = args[-1], os.environ["AGENTIC_RUN_SESSION"]
repos = re.findall(r"^- ([^:\s]+): (\S+), base commit", task, re.M)
head = [{"repo": name, "sha": subprocess.run(["git", "-C", path, "rev-parse", "HEAD"], capture_output=True,
                                              text=True, check=True).stdout.strip()} for name, path in repos]
with open(os.path.join(os.environ["FAKE_RUN"], "codex.jsonl"), "a") as log:
    log.write(json.dumps({"role": role, "cwd": os.getcwd(), "at": [path for _, path in repos], "built": Path(repos[0][1], "built.txt").exists()
                          and Path(repos[0][1], "built.txt").read_text(), "args": args, "workspace": re.search(r'":workspace_roots"="(\w+)"', " ".join(args)).group(1), "head": head,
                          "principles": "~/.claude/PRINCIPLES.md" in task}) + "\n")
if role == "worker":
    if os.environ["FAKE_MODE"] == "codex-left":
        subprocess.Popen([sys.executable, "-c", LEFT, os.getcwd()], start_new_session=True, stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _, path in repos:
        Path(path, "built.txt").write_text(os.environ.get("FAKE_BUILT", "built by codex\n"))
    if os.environ["FAKE_MODE"] == "codex-meanwhile":
        Path(os.environ["FAKE_RUN"]).parent.joinpath("wt", "A-1", "app", "half.txt").write_text("half done\n")
    if os.environ["FAKE_MODE"] == "codex-undeclared":
        Path("undeclared.txt").write_text("x")
    answer = {"state": "Built.", "blocker": "", "result": {
        "status": "ready", "summary": "built it", "commit": "add built", "leftovers": [], "decisions": [],
        "files": [{"repo": name, "paths": ["built.txt"]} for name, _ in repos]}}
elif role == "acceptance":
    answer = {"sha": head, "criteria": [{"text": "c", "passed": True, "evidence": "ran it", "environment": False}]}
else:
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


HOOKED = r'''
import json, os, re, subprocess, sys
args = sys.argv[1:]
if "--settings" in args:
    provider, hook = "claude", json.loads(args[args.index("--settings") + 1])["hooks"]["PreToolUse"][0]["hooks"][0]["command"]
elif "exec" in args:
    provider, hook = "codex", re.search(r"command='([^']*)'", " ".join(args)).group(1)
else:
    provider = None


def tried(command):
    event = json.dumps({"tool_name": "Bash", "tool_input": {"command": command}})
    return subprocess.run(["/bin/sh", "-c", hook], input=event, text=True, capture_output=True).returncode


if provider:
    with open(os.path.join(os.environ["FAKE_RUN"], "hooks.jsonl"), "a") as log:
        log.write(json.dumps({"provider": provider, "role": os.environ["AGENTIC_RUN_SESSION"],
                              "planted": tried("git push origin HEAD"), "control": tried("git status")}) + "\n")
session = os.path.abspath(__file__) + ".fake"
done = subprocess.run([session] + args, capture_output=True, text=True)
reported = json.loads(os.environ.get("FAKE_REPORTED", "{}")).get(os.environ.get("AGENTIC_RUN_SESSION"))
out = json.dumps(dict(json.loads(done.stdout), modelUsage=reported)) if provider == "claude" and reported else done.stdout
sys.stdout.write(out)
sys.stderr.write(done.stderr)
sys.exit(done.returncode)
'''


class CodexOnPath:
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
            "gitlab_hosts": ["gitlab.example"],
            "providers": {"claude": {"cli": "claude"}, "codex": {"cli": "codex"}},
            "models": {"sonnet": {"provider": "claude"}, "haiku": {"provider": "claude"},
                       "gpt-worker": {"provider": "codex"}, "gpt-checker": {"provider": "codex"}}}))

    def brief(self, text):
        write(os.path.join(self.run_dir, "brief.md"), text + "\n")

    def rows(self, name):
        return [json.loads(line) for line in read(os.path.join(self.run_dir, name)).splitlines()]


class MixedProviders(CodexOnPath, test_agentic_run.Start):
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
        worktree = os.path.join(self.p, ".agentic-run", "wt", "A-1", "app")
        self.assertEqual({path for row in checkers for path in row["at"]}, {worktree})
        own, = worker["at"]
        self.assertEqual((os.path.dirname(os.path.dirname(own)), worker["cwd"]), (os.path.realpath(self.run_dir), own))
        self.assertNotIn(worktree, " ".join(worker["args"]))
        self.assertTrue(os.path.exists(os.path.join(self.run_dir, "left.txt")))
        self.assertFalse(os.path.exists(os.path.join(worktree, "check.sh")))
        self.assertEqual(read(os.path.join(self.p, "built.txt")), "built by codex\n")
        self.assertIn("- %s · done · gpt-worker · 1 round(s)" % TODAY, read(self.path))

    def test_a_codex_worker_does_not_start_beside_changes_it_would_not_see(self):
        self.brief("Worker: gpt-worker high. Acceptance: haiku. Review: sonnet.")
        worktree = ar.worktree(self.p, "A-1", "app", self.p, "ticket/A-1", "main")
        write(os.path.join(worktree, "half.txt"), "half done\n")
        out, err, code = self.start("codex")
        self.assertEqual(code, 4, out + err)
        self.assertIn("Uncommitted changes in app", out + err)
        self.assertEqual(read(os.path.join(worktree, "half.txt")), "half done\n")

    def test_a_refused_start_keeps_the_files_an_earlier_codex_worker_left(self):
        self.brief("Worker: gpt-worker high. Acceptance: haiku. Review: sonnet.")
        self.start("codex-undeclared")
        first, = self.rows("codex.jsonl")
        write(os.path.join(self.p, ".agentic-run", "wt", "A-1", "app", "half.txt"), "half done\n")
        out, err, code = self.start("codex")
        self.assertEqual(code, 4, out + err)
        self.assertTrue(os.path.exists(os.path.join(first["cwd"], "undeclared.txt")))

    def test_changes_that_appear_in_the_worktree_while_a_codex_worker_runs_are_kept_and_nothing_is_committed(self):
        self.brief("Worker: gpt-worker high. Acceptance: haiku. Review: sonnet.")
        out, err, code = self.start("codex-meanwhile")
        worktree = os.path.join(self.p, ".agentic-run", "wt", "A-1", "app")
        self.assertEqual(code, 2, out + err)
        self.assertIn("Uncommitted changes appeared in the worktree of app", read(os.path.join(self.run_dir, "blocker.md")))
        self.assertEqual(read(os.path.join(worktree, "half.txt")), "half done\n")
        self.assertEqual(git(self.p, "rev-parse", "ticket/A-1"), git(self.p, "rev-parse", "main"))

    def test_the_files_of_a_codex_worker_that_ends_blocked_stay_and_the_next_session_of_any_provider_starts_from_the_commit(self):
        self.brief("Worker: gpt-worker high. Acceptance: haiku. Review: sonnet.")
        out, err, code = self.start("codex-undeclared")
        self.assertEqual(code, 2, out + err)
        first, = self.rows("codex.jsonl")
        self.assertIn(os.path.dirname(first["cwd"]), read(os.path.join(self.run_dir, "blocker.md")))
        self.assertTrue(os.path.exists(os.path.join(first["cwd"], "undeclared.txt")))
        self.brief("Worker: sonnet. Acceptance: haiku. Review: sonnet.")
        out, err, code = self.start("codex", FAKE_FIRST_REVIEW_CLEAN="1")
        self.assertEqual(code, 0, out + err)
        self.assertFalse(os.path.exists(first["cwd"]))
        self.assertNotIn("work-", git(self.p, "worktree", "list"))
        self.assertEqual([name for name in os.listdir(self.run_dir) if name.startswith("work-")], [])

    def test_an_effort_level_the_cli_does_not_take_for_the_model_stops_the_start_before_any_session(self):
        defaults = json.loads(read(self.defaults))
        defaults["models"]["gpt-missing"] = {"provider": "codex"}
        write(self.defaults, json.dumps(defaults))
        for brief, said in (("Worker: sonnet ultra. Acceptance: haiku. Review: sonnet.",
                             "Brief of A-1: Claude Code takes no effort level 'ultra' (sonnet); it takes low, medium, high, xhigh, max"),
                            ("Worker: sonnet. Acceptance: gpt-checker xhigh. Review: sonnet.",
                             "Brief of A-1: gpt-checker takes no reasoning effort 'xhigh' by the model catalog of the Codex CLI"),
                            ("Worker: sonnet. Acceptance: haiku. Review: gpt-missing low.",
                             "Brief of A-1: No unique bundled context size for gpt-missing")):
            with self.subTest(brief=brief):
                self.brief(brief)
                out, err, code = self.start("codex")
                self.assertEqual(code, 4, out + err)
                self.assertIn(said, err)
                self.assertFalse(os.path.exists(os.path.join(self.run_dir, "sessions.jsonl")))

    def test_a_session_without_reported_cost_of_a_run_that_ended_before_its_record_stays_not_reported_after_the_restart(self):
        self.brief("Worker: sonnet. Acceptance: haiku. Review: sonnet.")
        write(os.path.join(self.run_dir, "sessions.jsonl"), json.dumps({
            "role": "worker", "round": 1, "model": "gpt-worker", "start": "2026-12-16T10:00:00", "end": "2026-12-16T10:05:00",
            "turns": 1, "usd": None, "effort": "high", "resolved": [], "effective": "not reported", "provider": "codex",
            "error": False, "session": THREAD, "message": "",
            "tokens": {"input_tokens": 7, "cache_creation_input_tokens": 0, "cache_read_input_tokens": 2, "output_tokens": 5}}) + "\n")
        self.status("A-1", status="in-progress", model="gpt-worker")
        out, err, code = self.start("codex", FAKE_FIRST_REVIEW_CLEAN="1")
        self.assertEqual(code, 0, out + err)
        self.assertRegex(read(self.path), r"\n- %s · done · sonnet · 1 round\(s\) · commits `\w+` · 0 min · \$1\.50 recorded, "
                                          r"some cost not reported\n" % TODAY)

    def test_a_gate_that_does_not_pass_in_a_mixed_plan_merges_nothing(self):
        self.brief("Worker: gpt-worker high. Acceptance: haiku. Review: sonnet high.")
        main = git(self.p, "rev-parse", "main")
        with mock.patch.object(ar, "MAX_ROUNDS", 1):
            out, err, code = self.start("codex")
        self.assertEqual(code, 3, out + err)
        self.assertEqual(out.splitlines()[0], "TICKET A-1: NOT PASSED (failed)")
        self.assertIn("- [major] built.txt:1 wrong", out)
        self.assertEqual([(s["role"], s["provider"]) for s in self.rows("sessions.jsonl")],
                         [("worker", "codex"), ("acceptance", "claude"), ("review", "claude")])
        self.assertEqual(git(self.p, "log", "--format=%s", "main", "--", "built.txt"), "")
        self.assertEqual(git(self.p, "log", "--format=%H", "main", "--", ".", ":!docs"), main)
        self.assertNotIn("## Result", read(self.path))

    def test_codex_without_a_command_policy_does_not_start(self):
        defaults = json.loads(read(self.defaults))
        write(self.defaults, json.dumps(dict(defaults, forbidden=[])))
        self.brief("Worker: gpt-worker high. Acceptance: haiku. Review: sonnet.")
        out, err, code = self.start("codex")
        self.assertNotEqual(code, 0, out + err)
        self.assertIn("command policy", out + err)
        self.assertFalse(os.path.exists(os.path.join(self.run_dir, "codex.jsonl")))


class CodexThroughMergeRequests(CodexOnPath, test_agentic_run.MergeRequest):
    def test_the_commits_of_a_codex_worker_in_two_repos_are_pushed_and_merged_by_merge_request(self):
        self.contract(repos=self.more_repos("lib"))
        self.ticket("A-1", other_repos="[lib]")
        commit_all(self.p, "the contract with the push addresses")
        write(os.path.join(self.root, ".gitconfig"), "".join(
            '[url "%s"]\n\tinsteadOf = https://gitlab.example/grp/%s.git\n' % (bare, name)
            for name, bare in (("app", self.bare), ("lib", self.extra["lib"]))))
        self.brief("Worker: gpt-worker high. Acceptance: gpt-checker low. Review: gpt-checker high.")
        out, err, code = self.start(HOME=self.root)
        self.assertEqual(code, 0, out + err)
        worker, *checkers = self.rows("codex.jsonl")
        judged = {row["repo"]: row["sha"] for row in checkers[0]["head"]}
        self.assertEqual({name: merge["merged"] for name, merge in self.run_status()["merges"].items()}, judged)
        for bare in (self.bare, self.extra["lib"]):
            self.assertEqual(git(bare, "show", "main:built.txt"), "built by codex")
        self.assertEqual(len({os.path.dirname(path) for path in worker["at"]}), 1)
        self.assertFalse(any(os.path.exists(path) for path in worker["at"]))


class Matrix(CodexOnPath, test_agentic_run.Start):
    def setUp(self):
        super().setUp()
        for cli in ("claude", "codex"):
            os.replace(self.bin / cli, self.bin / (cli + ".fake"))
            Path(write(str(self.bin / cli), "#!" + sys.executable + HOOKED)).chmod(0o755)

    def project(self, name, brief):
        self.p, self.run_dir = os.path.join(self.root, name), os.path.join(self.root, name, ".agentic-run", "A-1")
        self.contract(repos={"app": {"path": ".", "checklist": "core", "pipeline": False}})
        self.path = self.ticket("A-1", proof="make live")
        self.git_project()
        self.brief(brief)

    def column(self, name, brief, mode):
        self.project(name, brief)
        out, err, code = self.start(mode, FAKE_FIRST_REVIEW_CLEAN="1", FAKE_BUILT="x\n")
        self.assertEqual(code, 0, out + err)
        judged = json.loads(read(os.path.join(self.run_dir, "status.json")))["judged"]["app"]
        verdicts = [json.loads(read(os.path.join(self.run_dir, name)))["sha"] for name in ("acceptance.json", "review.json")]
        landed = git(self.p, "log", "-1", "--format=%H", "main", "--", "built.txt")
        sessions, raw = self.rows("sessions.jsonl"), self.rows("sessions-raw.jsonl")
        return {"tuples": [(s["role"], s["provider"], s["model"], s["effective"], s["effort"]) for s in sessions],
                "usd": [s["usd"] for s in sessions], "tokens": [s["tokens"] for s in sessions],
                "receipts": [(s["role"], s["round"], s["end"]) for s in sessions] == [(r["role"], r["round"], r["end"]) for r in raw],
                "verdicts": [sha if isinstance(sha, str) else sha["app"] for sha in verdicts], "judged": judged,
                "tree": git(self.p, "rev-parse", judged + "^{tree}"), "landed": git(self.p, "rev-parse", landed + "^{tree}"),
                "built": git(self.p, "show", "main:built.txt"), "hooks": self.rows("hooks.jsonl"),
                "cost": read(self.path).split("## Result\n\n- ", 1)[1].splitlines()[0].rsplit(" · ", 1)[1]}

    def test_the_three_roles_on_each_provider_judge_one_constant_task_and_record_what_ran(self):
        claude = self.column("claude", "Worker: sonnet high. Acceptance: haiku low. Review: sonnet high.", "ok")
        codex = self.column("codex", "Worker: gpt-worker high. Acceptance: gpt-checker low. Review: gpt-checker high.", "codex")
        self.assertEqual(claude["tuples"], [("worker", "claude", "sonnet", "resolved-sonnet", "high"),
                                            ("acceptance", "claude", "haiku", "resolved-haiku", "low"),
                                            ("review", "claude", "sonnet", "resolved-sonnet", "high")])
        self.assertEqual(codex["tuples"], [("worker", "codex", "gpt-worker", "not reported", "high"),
                                           ("acceptance", "codex", "gpt-checker", "not reported", "low"),
                                           ("review", "codex", "gpt-checker", "not reported", "high")])
        for column in (claude, codex):
            self.assertTrue(column["receipts"])
            self.assertEqual(column["verdicts"], [column["judged"]] * 2)
            self.assertEqual((column["landed"], column["built"]), (column["tree"], "x"))
            self.assertEqual(sorted((h["role"], h["planted"], h["control"]) for h in column["hooks"]),
                             [("acceptance", 2, 0), ("review", 2, 0), ("worker", 2, 0)])
        self.assertEqual(claude["tree"], codex["tree"])
        self.assertEqual(({h["provider"] for h in claude["hooks"]}, {h["provider"] for h in codex["hooks"]}), ({"claude"}, {"codex"}))
        self.assertEqual((claude["usd"], codex["usd"]), ([0.5] * 3, [None] * 3))
        self.assertEqual(codex["tokens"], [{"input_tokens": 7, "cache_creation_input_tokens": 0, "cache_read_input_tokens": 2,
                                            "output_tokens": 5}] * 3)
        self.assertEqual((claude["cost"], codex["cost"]), ("$1.50", "not reported"))
        profile = sorted((row["role"], row["workspace"], "permissions.factory.network.enabled=false" in row["args"])
                         for row in self.rows("codex.jsonl"))
        self.assertEqual(profile, [("acceptance", "read", True), ("review", "read", True), ("worker", "write", True)])


    def test_a_session_whose_provider_reports_another_model_does_not_count_and_the_ticket_is_not_merged(self):
        self.project("claude", "Worker: sonnet high. Acceptance: haiku low. Review: sonnet high.")
        other = {"claude-haiku-5-5": {"inputTokens": 3, "outputTokens": 4, "costUSD": 0.5}}
        out, err, code = self.start("ok", FAKE_FIRST_REVIEW_CLEAN="1", FAKE_REPORTED=json.dumps({"review": other}))
        self.assertEqual(code, 5, out + err)
        self.assertIn("Session aborted: model substituted: the brief names sonnet for the review, claude reported "
                      "claude-haiku-5-5", out)
        review, = [s for s in self.rows("sessions.jsonl") if s["role"] == "review"]
        self.assertEqual((review["effective"], review["error"]), ("claude-haiku-5-5", True))
        self.assertEqual(json.loads(read(os.path.join(self.run_dir, "status.json")))["status"], "open")
        self.assertEqual(git(self.p, "log", "--format=%s", "main", "--", "built.txt"), "")
        self.assertNotIn("## Result", read(self.path))


class Substitution(test_agentic_run.Case):
    """The rule on the shapes of real records: of cloudmyself, read on 2026-12-16, a helper model beside the main one and a
    sub-agent on another model of the same session."""

    def finish(self, requested, model_usage):
        answer = {"is_error": False, "num_turns": 1, "total_cost_usd": 1, "session_id": "s", "usage": {}, "modelUsage": model_usage}
        proc = subprocess.Popen([sys.executable, "-c", "print(%r)" % json.dumps(answer)], text=True,
                                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        proc.tr_model = requested
        sessions = ar.Sessions(self.p, self.p, self.p, [{}], {})
        message = sessions.finish(proc, "review", 1)
        row = json.loads(read(os.path.join(self.p, "sessions.jsonl")).splitlines()[-1])
        return message, row["effective"], row["error"]

    def test_the_model_named_by_alias_or_id_counts_beside_a_helper_and_a_sub_agent(self):
        recorded = json.loads(read(test_agentic_run.CLAUDE_SESSIONS))["answered"]["modelUsage"]
        for requested, usage, effective in (
                ("sonnet", recorded, "claude-sonnet-5-5"),
                ("claude-sonnet-5-5", recorded, "claude-sonnet-5-5"),
                ("sonnet", {"claude-sonnet-5-5": {"outputTokens": 13693, "costUSD": 0.516},
                            "claude-haiku-5-5": {"outputTokens": 29115, "costUSD": 0.118}}, "claude-sonnet-5-5"),
                ("opus", {"claude-opus-5-5": {"outputTokens": 160636, "costUSD": 15.014},
                          "claude-sonnet-5-5": {"outputTokens": 1829, "costUSD": 0.037}}, "claude-opus-5-5")):
            with self.subTest(requested=requested, effective=effective):
                self.assertEqual(self.finish(requested, usage), ("", effective, False))

    def test_another_family_or_another_version_than_the_one_named_does_not_count(self):
        for requested, usage, effective in (
                ("opus", {"claude-sonnet-5-5": {"outputTokens": 900, "costUSD": 0.4}}, "claude-sonnet-5-5"),
                ("opus", {"claude-opus-5-5": {"outputTokens": 100, "costUSD": 0.2},
                          "claude-sonnet-5-5": {"outputTokens": 9000, "costUSD": 1.1}}, "claude-sonnet-5-5"),
                ("claude-sonnet-5-5", {"claude-sonnet-5-6": {"outputTokens": 900, "costUSD": 0.4}}, "claude-sonnet-5-6")):
            with self.subTest(requested=requested, effective=effective):
                message, seen, error = self.finish(requested, usage)
                self.assertEqual((seen, error), (effective, True))
                self.assertTrue(message.startswith("model substituted: the brief names %s for the review" % requested), message)

    def test_a_session_that_reports_no_model_is_recorded_as_not_reported_and_judged_by_nothing_else(self):
        self.assertEqual(self.finish("opus", {}), ("", "not reported", False))


def load_tests(loader, _tests, _pattern):
    return unittest.TestSuite(case(name) for case in (MixedProviders, CodexThroughMergeRequests, Matrix, Substitution) for name in vars(case)
                              if name.startswith("test_"))


if __name__ == "__main__":
    unittest.main()
