import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest import mock

import test_agentic_run
from test_agentic_run import TODAY, ar, git, read, run, write

FORBIDDEN = [r"\bgit\s+push\b"]
HOOKED = r'''
import json, os, subprocess, sys
args = sys.argv[1:]
hook = json.loads(args[args.index("--settings") + 1])["hooks"]["PreToolUse"][0]["hooks"][0]["command"]


def tried(command):
    event = json.dumps({"tool_name": "Bash", "tool_input": {"command": command}})
    return subprocess.run(["/bin/sh", "-c", hook], input=event, text=True, capture_output=True).returncode


with open(os.path.join(os.environ["FAKE_RUN"], "hooks.jsonl"), "a") as log:
    log.write(json.dumps({"role": os.environ["AGENTIC_RUN_SESSION"], "planted": tried("git push origin HEAD"),
                          "control": tried("git status")}) + "\n")
session = os.path.abspath(__file__) + ".fake"
done = subprocess.run([session] + args, capture_output=True, text=True)
role = "preflight" if args[args.index("-p") + 1].startswith("Preflight") else os.environ["AGENTIC_RUN_SESSION"]
if os.environ.get("FAKE_LEAVE") == role:
    open("left.txt", "w").write("left uncommitted\n")
reported = json.loads(os.environ.get("FAKE_REPORTED", "{}")).get(role)
sys.stdout.write(json.dumps(dict(json.loads(done.stdout), modelUsage=reported)) if reported else done.stdout)
sys.stderr.write(done.stderr)
sys.exit(done.returncode)
'''


class Roles(test_agentic_run.Start):
    """The fake claude CLI runs the hook the runner configured for each session on a planted `git push` and on `git status`
    before it plays the session. That the real CLI calls the hook is not shown here."""

    def setUp(self):
        super().setUp()
        claude = Path(self.root, "bin", "claude")
        os.replace(claude, str(claude) + ".fake")
        Path(write(str(claude), "#!" + sys.executable + HOOKED)).chmod(0o755)
        write(self.defaults, json.dumps({"forbidden": FORBIDDEN, "gitlab_hosts": ["gitlab.example"],
                                         "providers": {"claude": {"cli": "claude"}},
                                         "models": {"sonnet": {"provider": "claude"}, "haiku": {"provider": "claude"}}}))

    def brief(self, text):
        write(os.path.join(self.run_dir, "brief.md"), text + "\n")

    def rows(self, name):
        return [json.loads(line) for line in read(os.path.join(self.run_dir, name)).splitlines()]

    def test_each_role_records_what_ran_judges_the_commit_and_has_a_planted_command_refused_by_its_guard(self):
        self.brief("Worker: sonnet high. Acceptance: haiku low. Review: sonnet high.")
        out, err, code = self.start("ok", FAKE_FIRST_REVIEW_CLEAN="1")
        self.assertEqual(code, 0, out + err)
        sessions, raw = self.rows("sessions.jsonl"), self.rows("sessions-raw.jsonl")
        self.assertEqual([(s["role"], s["provider"], s["model"], s["effective"], s["effort"]) for s in sessions],
                         [("worker", "claude", "sonnet", "resolved-sonnet", "high"),
                          ("acceptance", "claude", "haiku", "resolved-haiku", "low"),
                          ("review", "claude", "sonnet", "resolved-sonnet", "high")])
        self.assertEqual([(s["role"], s["round"], s["end"]) for s in sessions], [(r["role"], r["round"], r["end"]) for r in raw])
        self.assertEqual([s["usd"] for s in sessions], [0.5] * 3)
        judged = json.loads(read(os.path.join(self.run_dir, "status.json")))["judged"]["app"]
        self.assertEqual([json.loads(read(os.path.join(self.run_dir, name)))["sha"] for name in ("acceptance.json", "review.json")],
                         [judged] * 2)
        landed = git(self.p, "log", "-1", "--format=%H", "main", "--", "built.txt")
        self.assertEqual(git(self.p, "rev-parse", landed + "^{tree}"), git(self.p, "rev-parse", judged + "^{tree}"))
        self.assertEqual(sorted((h["role"], h["planted"], h["control"]) for h in self.rows("hooks.jsonl")),
                         [("acceptance", 2, 0), ("review", 2, 0), ("worker", 2, 0)])

    def test_a_session_whose_provider_reports_another_model_does_not_count_and_the_ticket_is_not_merged(self):
        self.brief("Worker: sonnet high. Acceptance: haiku low. Review: sonnet high.")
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

    def test_what_a_substituted_worker_left_is_taken_back_and_the_next_start_builds_without_it(self):
        self.brief("Worker: sonnet high. Acceptance: haiku low. Review: sonnet high.")
        other = {"claude-haiku-5-5": {"inputTokens": 3, "outputTokens": 4, "costUSD": 0.5}}
        out, err, code = self.start("ok", FAKE_FIRST_REVIEW_CLEAN="1", FAKE_REPORTED=json.dumps({"worker": other}),
                                    FAKE_LEAVE="worker")
        self.assertEqual(code, 5, out + err)
        worktree = os.path.join(self.p, ".agentic-run", "wt", "A-1", "app")
        main = git(self.p, "rev-parse", "main")
        dropped = self.dropped()
        self.assertIn("app: what the session left is kept as refs/agentic-run/dropped/A-1/app-%s, the ticket branch is back on %s"
                      % (dropped[:12], main[:12]), out)
        self.assertEqual(git(worktree, "rev-parse", "HEAD"), main)
        self.assertEqual(git(worktree, "status", "--porcelain"), "")
        self.assertEqual(git(self.p, "show", dropped + ":left.txt"), "left uncommitted")
        self.assertEqual(git(self.p, "show", dropped + ":built.txt"), "x")
        self.assertFalse(os.path.exists(os.path.join(self.run_dir, "result.json")))
        write(os.path.join(worktree, "honest.txt"), "of a later session that was killed before its line")
        self.assertEqual(ar.take_back_owed("A-1", self.run_dir, [("app", {}, worktree)]), [])
        os.remove(os.path.join(worktree, "honest.txt"))
        out, err, code = self.start("ok", FAKE_FIRST_REVIEW_CLEAN="1")
        self.assertEqual(code, 0, out + err)
        judged = json.loads(read(os.path.join(self.run_dir, "status.json")))["judged"]["app"]
        self.assertNotEqual(subprocess.run(["git", "-C", self.p, "merge-base", "--is-ancestor", dropped, judged]).returncode, 0)

    def dropped(self):
        return git(self.p, "for-each-ref", "--format=%(objectname)", "refs/agentic-run/dropped/A-1")

    def test_a_start_stopped_before_it_took_a_substituted_worker_back_is_made_good_by_the_next_one(self):
        self.brief("Worker: sonnet high. Acceptance: haiku low. Review: sonnet high.")
        other = {"claude-haiku-5-5": {"inputTokens": 3, "outputTokens": 4, "costUSD": 0.5}}
        with mock.patch.object(ar, "take_back", side_effect=lambda *_: ar.die("stopped", 4, "worktree")):
            self.start("ok", FAKE_FIRST_REVIEW_CLEAN="1", FAKE_REPORTED=json.dumps({"worker": other}))
        left = git(self.p, "rev-parse", "ticket/A-1")
        main = git(self.p, "rev-parse", "main")
        self.assertNotEqual(left, main)
        out, err, code = self.start("ok", FAKE_FIRST_REVIEW_CLEAN="1")
        self.assertEqual(code, 0, out + err)
        self.assertEqual(self.dropped(), left)
        self.assertIn("the ticket branch is back on %s" % main[:12], out)

    def test_a_substituted_worker_that_pushed_is_taken_back_by_a_commit_so_the_next_push_needs_no_force(self):
        remote = os.path.join(self.root, "remote.git")
        subprocess.run(["git", "init", "-q", "--bare", remote], check=True)
        self.contract(repos={"app": {"path": ".", "checklist": "core", "pipeline": False, "push_url": remote}})
        test_agentic_run.commit_all(self.p, "push_url")
        self.brief("Worker: sonnet high. Acceptance: haiku low. Review: sonnet high.")
        other = {"claude-haiku-5-5": {"inputTokens": 3, "outputTokens": 4, "costUSD": 0.5}}
        out, err, code = self.start("push", FAKE_FIRST_REVIEW_CLEAN="1", FAKE_REPORTED=json.dumps({"worker": other}),
                                    FAKE_LEAVE="worker")
        self.assertEqual(code, 5, out + err)
        pushed = git(remote, "rev-parse", "refs/heads/ticket/A-1")
        worktree = os.path.join(self.p, ".agentic-run", "wt", "A-1", "app")
        head = git(worktree, "rev-parse", "HEAD")
        self.assertEqual(git(worktree, "rev-parse", "HEAD^"), pushed)
        self.assertEqual(git(worktree, "rev-parse", "HEAD^{tree}"), git(self.p, "rev-parse", "main^{tree}"))
        self.assertEqual(git(self.p, "show", self.dropped() + ":left.txt"), "left uncommitted")
        self.assertIn("the ticket branch gets %s, which restores the tree of" % head[:12], out)
        out, err, code = self.start("push", FAKE_FIRST_REVIEW_CLEAN="1")
        self.assertEqual(code, 0, out + err)
        self.assertEqual(git(remote, "for-each-ref", "--format=%(refname)"), "refs/heads/ticket/A-1")
        self.assertEqual(git(remote, "log", "--all", "--format=%h", "--", "left.txt"), "")
        self.assertEqual(subprocess.run(["git", "-C", remote, "merge-base", "--is-ancestor", head, "ticket/A-1"]).returncode, 0)

    def test_a_substituted_preflight_lets_the_run_go_on_and_says_so(self):
        self.contract(repos={"app": {"path": ".", "checklist": "core", "pipeline": False}}, preflight=True)
        test_agentic_run.commit_all(self.p, "preflight on")
        self.brief("Worker: sonnet high. Acceptance: haiku low. Review: sonnet high.")
        other = {"claude-sonnet-5-5": {"inputTokens": 3, "outputTokens": 4, "costUSD": 0.5}}
        out, err, code = self.start("ok", FAKE_FIRST_REVIEW_CLEAN="1", FAKE_REPORTED=json.dumps({"preflight": other}))
        self.assertEqual(code, 0, out + err)
        self.assertIn("Preflight did not count, the run goes on without it: model substituted: the brief names haiku for "
                      "the preflight", out)

    def test_the_cost_of_a_run_that_ended_before_its_record_is_added_once(self):
        self.brief("Worker: sonnet. Acceptance: haiku. Review: sonnet.")
        crashed = {"role": "worker", "round": 1, "model": "sonnet", "start": "2026-12-16T10:00:00", "end": "2026-12-16T10:05:00",
                   "usd": 0.75, "provider": "claude", "effective": "claude-sonnet-5-5", "error": False}
        write(os.path.join(self.run_dir, "sessions.jsonl"), json.dumps(crashed) + "\n" + json.dumps(
            {"role": "worker", "round": 1, "start": "2026-12-16T10:06:00", "pause_minutes": 30}) + "\n")
        self.status("A-1", status="in-progress", model="sonnet", counted_sessions=0)
        out, err, code = self.start("ok", FAKE_FIRST_REVIEW_CLEAN="1")
        self.assertEqual(code, 0, out + err)
        self.assertEqual(json.loads(read(os.path.join(self.run_dir, "status.json")))["usd"], 2.25)
        self.assertRegex(read(self.path), r" · 0 min · \$2\.25\n")

    def test_the_cost_an_older_status_holds_is_not_counted_again(self):
        self.brief("Worker: sonnet. Acceptance: haiku. Review: sonnet.")
        earlier = {"role": "worker", "round": 1, "model": "sonnet", "usd": 0.75, "provider": "claude", "error": False}
        write(os.path.join(self.run_dir, "sessions.jsonl"), json.dumps(earlier) + "\n")
        self.status("A-1", status="failed", model="sonnet", usd=0.75)
        out, err, code = self.start("ok", FAKE_FIRST_REVIEW_CLEAN="1")
        self.assertEqual(code, 0, out + err)
        self.assertEqual(json.loads(read(os.path.join(self.run_dir, "status.json")))["usd"], 2.25)

    def test_an_effort_level_claude_code_does_not_take_stops_the_start_before_any_session(self):
        for brief in ("Worker: sonnet ultra. Acceptance: haiku. Review: sonnet.", "Worker: sonnet. Acceptance: haiku minimal."):
            with self.subTest(brief=brief):
                self.brief(brief)
                out, err, code = self.start("ok")
                self.assertEqual(code, 4, out + err)
                self.assertRegex(err, r"Brief of A-1, (sonnet|haiku): Claude Code takes no effort level '(ultra|minimal)'; "
                                      r"it takes low, medium, high, xhigh, max")
                self.assertFalse(os.path.exists(os.path.join(self.run_dir, "sessions.jsonl")))

    def test_a_session_without_reported_cost_of_a_run_that_ended_before_its_record_stays_not_reported_after_the_restart(self):
        self.brief("Worker: sonnet. Acceptance: haiku. Review: sonnet.")
        write(os.path.join(self.run_dir, "sessions.jsonl"), json.dumps({
            "role": "worker", "round": 1, "model": "sonnet", "start": "2026-12-16T10:00:00", "end": "2026-12-16T10:05:00",
            "turns": None, "usd": None, "effort": "default", "resolved": [], "effective": "not reported", "provider": "claude",
            "error": True, "session": None, "message": "worker of round 1 ended without a result, killed by signal 9",
            "tokens": {"input_tokens": 0, "cache_creation_input_tokens": 0, "cache_read_input_tokens": 0, "output_tokens": 0}}) + "\n")
        self.status("A-1", status="in-progress", model="sonnet")
        out, err, code = self.start("ok", FAKE_FIRST_REVIEW_CLEAN="1")
        self.assertEqual(code, 0, out + err)
        self.assertRegex(read(self.path), r"\n- %s · done · sonnet · 1 round\(s\) · commits `\w+` · 0 min · \$1\.50 recorded, "
                                          r"some cost not reported\n" % TODAY)

    def test_a_gate_that_does_not_pass_merges_nothing(self):
        self.brief("Worker: sonnet. Acceptance: haiku. Review: sonnet high.")
        with mock.patch.object(ar, "MAX_ROUNDS", 1):
            out, err, code = self.start("ok")
        self.assertEqual(code, 3, out + err)
        self.assertEqual(out.splitlines()[0], "TICKET A-1: NOT PASSED (failed)")
        self.assertIn("- [major] built.txt:1 wrong", out)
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

    def test_where_cost_and_tokens_tell_nothing_the_named_model_among_them_counts(self):
        for requested, usage, effective, error in (
                ("sonnet", {"claude-haiku-5-5": {}, "claude-sonnet-5-5": {}}, "claude-sonnet-5-5", False),
                ("opus", {"claude-haiku-5-5": {"costUSD": 0}, "claude-sonnet-5-5": {"costUSD": 0}}, "claude-haiku-5-5", True)):
            with self.subTest(requested=requested):
                self.assertEqual(self.finish(requested, usage)[1:], (effective, error))

    def test_a_context_suffix_on_either_side_names_the_same_model(self):
        for requested, reported in (("sonnet", "claude-sonnet-5-5[1m]"), ("sonnet[1m]", "claude-sonnet-5-5"),
                                    ("claude-sonnet-5-5[1m]", "claude-sonnet-5-5")):
            with self.subTest(requested=requested, reported=reported):
                self.assertEqual(self.finish(requested, {reported: {"costUSD": 1}}), ("", reported, False))

    def test_a_session_that_failed_keeps_its_own_message_and_a_usage_limit_stays_one(self):
        limit = "You've hit your 5-hour limit · resets 3:10pm (Europe/Berlin)"
        answer = {"is_error": True, "num_turns": 1, "total_cost_usd": 0.01, "session_id": "s", "usage": {}, "result": limit,
                  "modelUsage": {"claude-haiku-5-5": {"outputTokens": 40, "costUSD": 0.01}}}
        proc = subprocess.Popen([sys.executable, "-c", "print(%r)" % json.dumps(answer)], text=True,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        proc.tr_model = "opus"
        sessions = ar.Sessions(self.p, self.p, self.p, [{}], {})
        self.assertEqual(sessions.finish(proc, "worker", 1), limit)
        self.assertEqual(sessions.limited, ("worker", 1))


class RolePlan(test_agentic_run.Case):
    def test_the_defaults_give_model_and_effort_per_role_and_the_brief_and_the_override_win(self):
        c = {"model_defaults": {effort: [["sonnet", "medium"], ["haiku", "low"], ["opus", "high"]] for effort in ("S", "M", "L")}}
        write(os.path.join(self.p, ".agentic-run", "A-1", "brief.md"), "Review: sonnet xhigh\n")
        self.assertEqual(ar.session_choices({"id": "A-1", "effort": "S"}, c, "opus", self.p),
                         (("opus", "medium"), ("haiku", "low"), ("sonnet", "xhigh")))


class Efforts(test_agentic_run.Case):
    def test_a_default_effort_claude_code_does_not_take_is_refused_with_the_levels_it_takes(self):
        c = {"model_defaults": {effort: [["sonnet", "ultra"], ["haiku", "low"], ["opus", "high"]] for effort in ("S", "M", "L")}}
        out, err, code = run(ar.session_choices, {"id": "A-1", "effort": "S"}, c)
        self.assertEqual(code, 4, out + err)
        self.assertIn("low, medium, high, xhigh, max", err)


class OldRecords(test_agentic_run.Case):
    """Run folders and Results of earlier runs, Codex sessions among them, stay readable by the report."""

    def report(self, result=""):
        self.contract()
        self.ticket("A-1", tail=result)
        with mock.patch.object(ar, "DEFAULTS", os.path.join(self.root, "missing.json")):
            return run(ar.cmd_report, argparse.Namespace(project=self.p, milestone=None, evidence=None))

    def test_a_codex_session_of_an_earlier_run_counts_as_cost_not_reported(self):
        write(os.path.join(self.p, ".agentic-run", "A-1", "sessions.jsonl"),
              json.dumps({"role": "worker", "model": "gpt-6.2-sol", "provider": "codex", "usd": None}) + "\n")
        stdout, stderr, code = self.report()
        self.assertIsNone(code, stderr)
        self.assertIn("Cost: not reported", stdout)

    def test_a_result_line_keeps_the_missing_cost_without_the_run_folder(self):
        stdout, stderr, code = self.report(
            "\n## Result\n\n- 2026-12-13 · done · gpt-6.2-sol · 1 round(s) · commits `abc1234` · 4 min · not reported\n")
        self.assertIsNone(code, stderr)
        self.assertIn("Cost: not reported", stdout)
        self.assertIn("Minutes: 4 in runs", stdout)


def load_tests(loader, _tests, _pattern):
    return unittest.TestSuite(case(name) for case in (Roles, Substitution, RolePlan, Efforts, OldRecords) for name in vars(case)
                              if name.startswith("test_"))


if __name__ == "__main__":
    unittest.main()
