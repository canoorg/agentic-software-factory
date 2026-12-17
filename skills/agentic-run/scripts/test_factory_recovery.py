"""Simulation of the first slice of M8 (MAN-88 and MAN-89) on two disposable projects: fake sessions on PATH, no model, no
GitLab, no live install. Project P misses a prerequisite of its ticket, project Q misses none. `admit` and `start` name the
missing input, a refused start makes no attempt, Q passes meanwhile, the hold stands after a restart of the script, and once
the input is there exactly one run continues. The evidence of `ar report --evidence` is bound to both verdicts on the reviewed
commit, and a swapped verdict or record is refused. Run: python3 test_factory_recovery.py"""
import argparse
import json
import os
import shutil
import sys
import unittest
from unittest import mock

import test_agentic_run
from test_agentic_run import CAP, FAKE_SESSION_VARIABLES, WRAPPER, ar, commit_all, init_repo, load, read, run, write

INPUT = "docs/fixtures/input.txt"


class Recovery(test_agentic_run.Start):
    def setUp(self):
        super().setUp()
        self.ticket("A-1", inputs="[%s]" % INPUT)
        commit_all(self.p, "A-1 needs an input")
        self.q = os.path.join(self.root, "q")
        write(os.path.join(self.q, ".claude", "agentic-run.json"), json.dumps({
            "tickets": "docs/epics", "decisions": "docs/workflow/decisions.md",
            "repos": {"app": {"path": ".", "checklist": "core", "pipeline": False}}}))
        write(os.path.join(self.q, "docs", "workflow", "decisions.md"), "# Owner inbox\n")
        write(os.path.join(self.q, "docs", "epics", "B-1.md"), "---\nid: B-1\ntitle: Title B-1\nmilestone: M1\neffort: S\n"
              "deps: []\nrepo: app\nother_repos: []\nmode: auto\n---\n# B-1\n\n**Why:** because.\n\n**Acceptance:**\n- one\n")
        write(os.path.join(self.q, ".gitignore"), ".agentic-run/\n")
        init_repo(self.q)
        commit_all(self.q)
        print("\nSIMULATION: two disposable projects, fake sessions, no model, no GitLab", file=sys.stderr)

    def at(self, project, tid):
        return os.path.join(project, ".agentic-run", tid)

    def run_ticket(self, module, project, tid):
        a = argparse.Namespace(project=project, ticket=tid, model=None, no_merge=False, force=False)
        env = {"PATH": self.path_env, "FAKE_RUN": self.at(project, tid), "FAKE_MODE": "ok", "FAKE_PUSH": WRAPPER,
               "FAKE_FIRST_REVIEW_CLEAN": "1", "AGENTIC_RUN_ROLE": "worker", "AGENTIC_RUN_ID": "X-9"}
        with mock.patch.dict(os.environ, env), mock.patch.object(module, "capacity", return_value=dict(CAP)), \
                mock.patch.object(module, "SESSION_ENV_PREFIXES", FAKE_SESSION_VARIABLES), \
                mock.patch.object(module, "DEFAULTS", self.defaults):
            return run(module.cmd_start, a)

    def admit(self, project, tid):
        return run(ar.cmd_admit, argparse.Namespace(project=project, tickets=[tid]))

    def starts(self, project):
        return [(row["ticket"], row["outcome"], row["cause"])
                for row in map(json.loads, read(os.path.join(project, ".agentic-run", "starts.jsonl")).splitlines())]

    def evidence(self, project, tid):
        return run(ar.cmd_report, argparse.Namespace(project=project, milestone=None, evidence=[tid]))

    def test_a_missing_prerequisite_holds_its_ticket_alone_across_a_restart_and_one_run_continues_after_the_repair(self):
        out, err, code = self.admit(self.p, "A-1")
        self.assertEqual(code, 4, out + err)
        self.assertIn("A-1 held: input %s is not there" % INPUT, out)
        self.assertIn("B-1 admitted", self.admit(self.q, "B-1")[0])

        out, err, code = self.run_ticket(ar, self.p, "A-1")
        self.assertEqual(code, 4, out + err)
        self.assertIn("ERROR: input %s is not there" % INPUT, err)
        self.assertFalse(os.path.exists(os.path.join(self.run_dir, "prompts.txt")), "no session ran")
        self.assertFalse(os.path.exists(os.path.join(self.p, ".agentic-run", "wt", "A-1")), "no worktree was made")
        self.assertEqual(ar.read_state(self.p, ar.load_contract(self.p)).get("A-1"), None)

        out, err, code = self.run_ticket(ar, self.q, "B-1")
        self.assertEqual((code, out.splitlines()[1]), (0, "TICKET B-1: DONE (done)"), out + err)

        restarted = load("agentic_run_restarted", "agentic-run.py")
        out, err, code = self.run_ticket(restarted, self.p, "A-1")
        self.assertEqual(code, 4, out + err)
        self.assertIn("ERROR: input %s is not there" % INPUT, err)

        write(os.path.join(self.p, INPUT), "the input\n")
        commit_all(self.p, "the input is there")
        out, err, code = self.run_ticket(restarted, self.p, "A-1")
        self.assertEqual((code, out.splitlines()[1]), (0, "TICKET A-1: DONE (done)"), out + err)
        self.assertEqual(self.starts(self.p), [("A-1", "refused", "input"), ("A-1", "refused", "input"),
                                               ("A-1", "started", "passed")])
        sessions = [json.loads(line) for line in read(os.path.join(self.run_dir, "sessions.jsonl")).splitlines()]
        self.assertEqual([(s["role"], s["round"]) for s in sessions], [("worker", 1), ("acceptance", 1), ("review", 1)])

        out, err, code = self.evidence(self.p, "A-1")
        self.assertEqual(code, None, out + err)
        verdicts = {name: json.loads(read(os.path.join(self.run_dir, name))) for name in ar.VERDICTS}
        reviewed = json.loads(read(os.path.join(self.run_dir, "status.json")))["judged"]["app"]
        self.assertEqual({v["sha"] for v in verdicts.values()}, {reviewed})
        self.assertIn("A-1 1 app: reviewed %s, landed " % reviewed[:12], out)
        hashes = [ar.read_verdict(os.path.join(self.run_dir, name))[0][:12] for name in ar.VERDICTS]
        self.assertIn("A-1: proven, acceptance %s and review %s judged the reviewed commits" % tuple(hashes), out)

        shutil.copy(os.path.join(self.at(self.q, "B-1"), "review.json"), os.path.join(self.run_dir, "review.json"))
        out, err, code = self.evidence(self.p, "A-1")
        self.assertEqual(code, 3, out + err)
        self.assertIn("A-1 refused: review.json is not the verdict recorded as clean", out)
        for name in ar.VERDICTS + ("status.json",):
            shutil.copy(os.path.join(self.at(self.q, "B-1"), name), os.path.join(self.run_dir, name))
        out, err, code = self.evidence(self.p, "A-1")
        self.assertEqual(code, 3, out + err)
        self.assertIn("A-1 refused: the record is of ticket B-1", out)


def load_tests(loader, _tests, _pattern):
    return unittest.TestSuite(Recovery(name) for name in vars(Recovery) if name.startswith("test_"))


if __name__ == "__main__":
    unittest.main()
