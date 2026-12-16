"""Codex CLI boundary tests based on https://developers.openai.com/codex/noninteractive (2026-12-13)."""

import argparse
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest import mock

from test_agentic_run import ar, init_repo, run


THREAD = "01979a21-43a1-7053-b5a3-4fdb46bc5680"
USAGE = {"input_tokens": 24763, "cached_input_tokens": 24448, "output_tokens": 122, "reasoning_output_tokens": 0}
RESULT = {"status": "ready", "summary": "Changed the app", "commit": "Fix app", "leftovers": [], "decisions": [],
          "files": [{"repo": "app", "paths": ["app.py"]}]}
WORKER = {"state": "Implemented the change.\n", "result": RESULT, "blocker": ""}
ACCEPTANCE = {"sha": {"app": "c45172d633172da84b474bf55826eeea93f133f4"},
              "criteria": [{"text": "Service responds", "passed": True, "evidence": "HTTP 200", "environment": False}]}
ACCEPTANCE_WIRE = dict(ACCEPTANCE, sha=[{"repo": "app", "sha": "c45172d633172da84b474bf55826eeea93f133f4"}])
MODELS = ("gpt-6.2-sol", "gpt-6-luna", "gpt-6.2-astra")


class CodexRun(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.project = self.root / "project"
        self.run_dir = self.project / ".agentic-run" / "A-1"
        self.run_dir.mkdir(parents=True)
        self.worktree = self.root / "app"
        self.other_worktree = self.root / "api"
        self.worktree.mkdir()
        self.other_worktree.mkdir()
        self.role_dir = self.root / ".claude" / "agents"
        self.role_dir.mkdir(parents=True)
        for role in ar.AGENTS:
            (self.role_dir / f"{role}.md").write_text(f"Instructions for {role}\n", encoding="utf-8")
        self.cli = self.root / "codex"
        self.invocation = self.root / "invocation.json"
        self.cli.write_text(f"#!{sys.executable}\n" + '''
import json
import os
from pathlib import Path
import sys

if sys.argv[1:] == ['--version']:
    print('codex-cli 0.177.4')
    sys.exit(0)
if sys.argv[1:] == ['debug', 'models', '--bundled']:
    print(json.dumps({'models': [
        {'slug': name, 'context_window': size, 'effective_context_window_percent': 95,
         'supported_reasoning_levels': [{'effort': level} for level in ['low', 'medium', 'high', 'xhigh', 'max'] + extra]}
        for name, size, extra in [('gpt-6.2-sol', 500000, ['ultra']), ('gpt-6.2-astra', 272000, ['ultra']),
                                  ('gpt-6-luna', 272000, []), ('broken', -1, [])]
    ]}))
    sys.exit(0)
Path(os.environ['LC_FACTORY_INVOCATION']).write_text(json.dumps({
    'args': sys.argv[1:], 'cwd': os.getcwd(), 'role': os.environ['AGENTIC_RUN_SESSION'],
    'credentials': [k for k in ('OPENAI_API_KEY', 'SSH_AUTH_SOCK', 'KUBECONFIG', 'CLAUDE_CONFIG_DIR') if k in os.environ],
}))
print(os.environ['LC_FACTORY_EVENTS'])
sys.exit(int(os.environ['LC_FACTORY_EXIT']))
''', encoding="utf-8")
        self.cli.chmod(0o755)
        self.config = {
            "forbidden": [r"\bgit\s+push\b"],
            "models": {name: {"provider": "codex"} for name in MODELS},
            "providers": {"codex": {"cli": str(self.cli)}},
            "model_defaults": {effort: [[MODELS[0], "medium"], [MODELS[1], "low"], [MODELS[2], "high"]]
                               for effort in ("S", "M", "L")},
        }
        for worktree in (self.worktree, self.other_worktree):
            init_repo(str(worktree))
        (self.root / "git").symlink_to(shutil.which("git"))
        self.enterContext(mock.patch.object(ar, "HOME", str(self.root)))
        self.enterContext(mock.patch.dict(os.environ, {"HOME": str(self.root), "PATH": str(self.root),
                                                       "OPENAI_API_KEY": "excluded", "SSH_AUTH_SOCK": "excluded",
                                                       "CLAUDE_CONFIG_DIR": "excluded", "KUBECONFIG": "excluded",
                                                       "LC_FACTORY_INVOCATION": str(self.invocation)}))

    def serve(self, value, outcome=None, exit_code=0):
        events = [{"type": "thread.started", "thread_id": THREAD}, {"type": "turn.started"},
                  {"type": "item.completed", "item": {"id": "item_1", "type": "agent_message", "text": json.dumps(value)}}]
        events.append(outcome or {"type": "turn.completed", "usage": USAGE})
        self.serve_events(events, exit_code)

    def serve_events(self, events, exit_code=0):
        self.enterContext(mock.patch.dict(os.environ, {"LC_FACTORY_EVENTS": "\n".join(map(json.dumps, events)),
                                                       "LC_FACTORY_EXIT": str(exit_code)}))

    def sessions(self):
        try:
            return ar.Sessions(str(self.worktree), str(self.project), str(self.run_dir), [{}], self.config,
                               worktrees=[str(self.worktree), str(self.other_worktree)])
        except TypeError as error:
            self.fail(f"The runner cannot scope the Codex session to the ticket worktrees: {error}")

    def execute(self, sessions, agent, role):
        try:
            proc = sessions.start("Task references", agent, MODELS[0], effort="high", session_role=role)
        except (FileNotFoundError, TypeError) as error:
            self.fail(f"The configured Codex CLI did not start: {error}")
        error = sessions.finish(proc, role, 1)
        invocation = json.loads(self.invocation.read_text(encoding="utf-8"))
        return proc, error, invocation

    def test_isolated_roles_compact_at_sixty_percent_of_the_selected_usable_context(self):
        self.serve(WORKER)
        for role, agent, model, limit in (("worker", 0, MODELS[0], 285000), ("acceptance", 1, MODELS[1], 155040),
                                          ("review", 2, MODELS[2], 155040), ("preflight", 1, MODELS[0], 285000)):
            with self.subTest(role=role):
                sessions = self.sessions()
                proc = sessions.start("Task", ar.AGENTS[agent], model, effort="high", session_role=role)
                sessions.wait([proc])
                self.addCleanup(Path(proc.tr_schema).unlink, missing_ok=True)
                args = json.loads(self.invocation.read_text())["args"]
                self.assertIn("--ignore-user-config", args)
                self.assertFalse(any(arg.startswith("model_post_turn_compact_threshold_percent=") for arg in args))
                self.assertEqual([arg for arg in args if arg.startswith("model_auto_compact_token_limit=")],
                                 [f"model_auto_compact_token_limit={limit}"])

    def test_missing_or_invalid_context_size_stops_before_a_model_call(self):
        self.serve(WORKER)
        for model in ("unknown", "broken"):
            with self.subTest(model=model):
                self.config["models"][model] = {"provider": "codex"}
                sessions = self.sessions()
                proc = sessions.start("Task", ar.AGENTS[0], model, effort="high")
                self.addCleanup(sessions.finish, proc, "worker", 1)
                self.assertIn("context", getattr(proc, "tr_launch_error", ""))
                self.assertFalse(self.invocation.exists())

    def test_an_effort_the_catalog_does_not_list_for_the_model_stops_before_a_model_call(self):
        self.serve(WORKER)
        sessions = self.sessions()
        proc = sessions.start("Task", ar.AGENTS[0], MODELS[1], effort="ultra")
        self.addCleanup(sessions.finish, proc, "worker", 1)
        self.assertEqual(getattr(proc, "tr_launch_error", ""),
                         "gpt-6-luna takes no reasoning effort 'ultra' by the model catalog of the Codex CLI")
        self.assertFalse(self.invocation.exists())

    def test_worker_session_launches_codex_with_scoped_writes_and_returns_a_result(self):
        self.serve(WORKER)
        sessions = self.sessions()
        _, error, invocation = self.execute(sessions, ar.AGENTS[0], "worker")
        args = invocation["args"]
        self.assertEqual(error, "")
        self.assertEqual(args[:5], ["--ask-for-approval", "never", "exec", "--json", "--ephemeral"])
        self.assertEqual(self.filesystem(args)[":workspace_roots"], "write")
        self.assertIn("permissions.factory.network.enabled=false", args)
        self.assertEqual(args[args.index("--add-dir") + 1], str(self.other_worktree))
        self.assertEqual(args.count("--add-dir"), 1)
        self.assertEqual(args[args.index("--model") + 1], MODELS[0])
        self.assertIn('model_reasoning_effort="high"', args)
        self.assertIn("--output-schema", args)
        self.assertIn("Instructions for agentic-worker", args[-1])
        self.assertIn("Task references", args[-1])
        self.assertEqual(Path(invocation["cwd"]), self.worktree.resolve())
        self.assertEqual(invocation["credentials"], [])
        self.assertEqual(json.loads((self.run_dir / "result.json").read_text(encoding="utf-8")), RESULT)
        self.assertEqual((self.run_dir / "state.md").read_text(encoding="utf-8"), WORKER["state"])

    def test_read_only_checker_verdict_is_delivered_from_the_final_message(self):
        self.serve(ACCEPTANCE_WIRE)
        proc, error, invocation = self.execute(self.sessions(), ar.AGENTS[1], "acceptance")
        args = invocation["args"]
        self.assertEqual(error, "")
        self.assertEqual(self.filesystem(args)[":workspace_roots"], "read")
        self.assertNotIn("--add-dir", args)
        self.assertEqual(ar.parsed(proc.tr_verdict), ACCEPTANCE)

    def filesystem(self, args):
        prefix = "permissions.factory.filesystem={"
        table, = [arg[len(prefix):-1] for arg in args if arg.startswith(prefix)]
        return dict(json.loads("[%s]" % pair.replace("=", ",", 1)) for pair in table.split(","))

    def test_of_the_home_only_the_project_the_rules_and_the_toolchains_the_defaults_name_are_readable(self):
        self.serve(ACCEPTANCE_WIRE)
        home = self.root.resolve()
        (home / "toolchain").mkdir()
        (home / ".claude" / "skills").mkdir()
        (home / ".claude" / "PRINCIPLES.md").write_text("rules", encoding="utf-8")
        self.config["providers"]["codex"]["reads"] = ["~/toolchain", "~/absent"]
        _, _, invocation = self.execute(self.sessions(), ar.AGENTS[1], "acceptance")
        rules = self.filesystem(invocation["args"])
        self.assertNotIn(":root", rules)
        own_tmp, = [path for path, rule in rules.items() if rule == "write"]
        self.assertTrue(own_tmp.startswith(str(self.run_dir.resolve() / "tmp-acceptance-")), own_tmp)
        self.assertEqual({path for path in rules if path.startswith(str(home)) or str(home).startswith(path)},
                         {str(home / path) for path in ("project", "toolchain", ".claude/skills", ".claude/PRINCIPLES.md")} | {own_tmp}
                         | {str(path.resolve() / ".git") for path in (self.worktree, self.other_worktree)})

    def test_a_session_that_ends_by_itself_without_a_result_leaves_how_it_ended(self):
        self.serve_events([], exit_code=3)
        self.execute(self.sessions(), ar.AGENTS[0], "worker")
        self.assertTrue((self.run_dir / "died-worker-r1.txt").read_text(encoding="utf-8").startswith("exit 3\n"))

    def test_codex_usage_does_not_invent_dollars_or_a_resolved_model(self):
        self.serve(WORKER)
        self.execute(self.sessions(), ar.AGENTS[0], "worker")
        row = ar.read_jsonl(self.run_dir / "sessions.jsonl")[0]
        self.assertEqual(row["provider"], "codex")
        self.assertEqual(row["session"], THREAD)
        self.assertEqual(row["turns"], 1)
        self.assertEqual(row["resolved"], [])
        self.assertIsNone(row["usd"])
        self.assertEqual(row["tokens"], {"input_tokens": 315, "cache_creation_input_tokens": 0,
                                         "cache_read_input_tokens": 24448, "output_tokens": 122})

    def test_failed_cli_cannot_replace_worker_files_with_a_final_message(self):
        self.serve(WORKER, {"type": "turn.failed", "error": {"message": "Service unavailable"}}, exit_code=1)
        _, error, _ = self.execute(self.sessions(), ar.AGENTS[0], "worker")
        self.assertIn("Service unavailable", error)
        self.assertFalse((self.run_dir / "result.json").exists())

    def test_a_partial_cli_stream_cannot_supply_a_worker_result(self):
        self.serve(WORKER, {"type": "item.started", "item": {"id": "item_2", "type": "reasoning", "text": "Partial"}})
        _, error, _ = self.execute(self.sessions(), ar.AGENTS[0], "worker")
        self.assertIn("completion", error)
        self.assertFalse((self.run_dir / "result.json").exists())

    def test_completion_cannot_be_used_if_it_precedes_the_thread(self):
        self.serve_events([{"type": "turn.completed", "usage": USAGE}, {"type": "thread.started", "thread_id": THREAD},
                           {"type": "turn.started"}, {"type": "item.completed", "item": {
                               "id": "item_1", "type": "agent_message", "text": json.dumps(WORKER)}}])
        _, error, _ = self.execute(self.sessions(), ar.AGENTS[0], "worker")
        self.assertIn("completion", error)
        self.assertFalse((self.run_dir / "result.json").exists())

    def test_provider_failure_does_not_persist_the_error_body(self):
        self.serve(WORKER, {"type": "turn.failed", "error": {"message": "Service unavailable: planted-private-data"}},
                   exit_code=1)
        _, error, _ = self.execute(self.sessions(), ar.AGENTS[0], "worker")
        self.assertNotIn("planted-private-data", error)
        self.assertNotIn("planted-private-data", (self.run_dir / "sessions-raw.jsonl").read_text(encoding="utf-8"))

    def test_a_usage_limit_keeps_its_reset_time_and_is_marked_for_the_wait(self):
        for said, kept in (("Visit https://chatgpt.com/settings/usage or try again at Dec 22nd, 2026 7:00 AM.", "Dec 22nd, 2026 7:00 AM"),
                           ("Try again at 3:05 PM. planted-private-data", "3:05 PM")):
            with self.subTest(said):
                self.serve(WORKER, {"type": "turn.failed", "error": {"message": "You\u2019ve hit your usage limit. " + said}}, exit_code=1)
                sessions = self.sessions()
                _, error, _ = self.execute(sessions, ar.AGENTS[0], "worker")
                self.assertEqual(error, "Codex: Usage limit, try again at " + kept)
                self.assertEqual(sessions.limited, ("worker", 1))

    def test_the_reset_time_of_codex_is_read_with_and_without_a_date(self):
        now = ar.datetime.datetime(2026, 12, 22, 5, 0)
        self.assertEqual(ar.limit_wait("Codex: Usage limit, try again at Dec 22nd, 2026 7:00 AM", now), 2 * 3600 + 120)
        self.assertEqual(ar.limit_wait("Codex: Usage limit, try again at 7:30 AM", now), int(2.5 * 3600) + 120)
        self.assertEqual(ar.limit_wait("Codex: Usage limit, try again at Dec 1st, 2026 7:00 AM", now), 120)

    def test_wrong_criterion_type_cannot_be_interpreted_as_a_pass(self):
        self.serve(dict(ACCEPTANCE_WIRE, criteria=[dict(ACCEPTANCE["criteria"][0], passed="false")]))
        proc, error, _ = self.execute(self.sessions(), ar.AGENTS[1], "acceptance")
        self.assertIn("acceptance", error)
        self.assertIsNone(getattr(proc, "tr_verdict", None))

    def test_codex_roles_read_the_rules_of_the_one_installation(self):
        self.serve(ACCEPTANCE_WIRE)
        (self.role_dir / f"{ar.AGENTS[1]}.md").write_text(
            "Read ~/.claude/PRINCIPLES.md and ~/.claude/skills/agentic-run/checklists/core.md. "
            "Use the project .claude/agentic-run.json.", encoding="utf-8")
        _, _, invocation = self.execute(self.sessions(), ar.AGENTS[1], "acceptance")
        prompt = invocation["args"][-1]
        self.assertTrue(prompt.startswith("Read ~/.claude/PRINCIPLES.md completely"), prompt[:80])
        self.assertIn("~/.claude/skills/agentic-run/checklists/core.md", prompt)
        self.assertNotIn("~/.codex/", prompt)
        self.assertIn(".claude/agentic-run.json", prompt)

    def test_role_defaults_supply_native_models_and_efforts(self):
        self.assertTrue(hasattr(ar, "session_choices"), "The runner has no native role model defaults")
        (self.run_dir / "brief.md").write_text("Review: gpt-6.2-sol high\n", encoding="utf-8")
        selected = ar.session_choices({"id": "A-1", "effort": "S"}, self.config, MODELS[2], str(self.project))
        self.assertEqual(selected, ((MODELS[2], "medium"), (MODELS[1], "low"), (MODELS[0], "high")))

    def test_native_report_marks_unreported_cost(self):
        (self.project / ".claude").mkdir()
        (self.project / ".claude" / "agentic-run.json").write_text(json.dumps({
            "tickets": "tickets", "decisions": "inbox.md", "repos": {}}), encoding="utf-8")
        (self.project / "tickets").mkdir()
        (self.project / "tickets" / "A-1.md").write_text("---\nid: A-1\ntitle: Sample\neffort: S\n---\n# Sample\n",
                                                          encoding="utf-8")
        (self.run_dir / "sessions.jsonl").write_text(json.dumps({"role": "worker", "model": MODELS[0], "provider": "codex",
                                                                 "usd": None}) + "\n", encoding="utf-8")
        with mock.patch.object(ar, "DEFAULTS", str(self.root / "missing.json")):
            stdout, stderr, code = run(ar.cmd_report, argparse.Namespace(project=str(self.project), milestone=None, evidence=None))
        self.assertIsNone(code, stderr)
        self.assertIn("Cost: not reported", stdout)

    def test_completed_ticket_preserves_missing_cost_without_machine_local_records(self):
        (self.project / ".claude").mkdir()
        (self.project / ".claude" / "agentic-run.json").write_text(json.dumps({
            "tickets": "tickets", "decisions": "inbox.md", "repos": {}}), encoding="utf-8")
        (self.project / "tickets").mkdir()
        ticket = self.project / "tickets" / "A-1.md"
        ticket.write_text("---\nid: A-1\ntitle: Sample\neffort: S\n---\n# Sample\n\n## Result\n\n"
                          "- 2026-12-13 · done · gpt-6.2-sol · 1 round(s) · commits `abc1234` · 4 min · not reported\n",
                          encoding="utf-8")
        with mock.patch.object(ar, "DEFAULTS", str(self.root / "missing.json")):
            stdout, stderr, code = run(ar.cmd_report, argparse.Namespace(project=str(self.project), milestone=None, evidence=None))
        self.assertIsNone(code, stderr)
        self.assertIn("Cost: not reported", stdout)
        self.assertIn("Minutes: 4 in runs", stdout)


if __name__ == "__main__":
    unittest.main()
