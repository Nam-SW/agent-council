"""Exercise the public dispatcher with actual Git repositories and fake CLI responses."""
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import threading
import unittest
from contextlib import chdir, redirect_stdout
from unittest.mock import patch
from uuid import uuid4

from scripts import main, session


def echo(agent, cwd, prompt, **options):
    if options["on_event"]:
        options["on_event"]({"event": "initialized"})
    return dict(agent=agent, success=True, model=None, status="completed", error=None,
                session_id=options["session_id"] or str(uuid4()), response=prompt)


class RunnerTests(unittest.TestCase):
    def setUp(self):
        parent = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.root = parent / "repo 한글"
        self.root.mkdir()
        self.enterContext(chdir(self.root))
        self.home = parent / "home"
        self.home.mkdir()
        self.enterContext(patch.object(session, "home", return_value=self.home))
        self.enterContext(patch.object(os, "environ", dict(os.environ, AGENT_COUNCIL_DEPTH="0")))
        self.invoke = self.enterContext(patch.object(main.agents, "invoke", side_effect=echo))
        self.git("init", "-q")
        Path("sample.txt").write_bytes(b"original\n")
        self.git("add", "sample.txt")
        self.git("-c", "user.name=Council", "-c", "user.email=qa@example.invalid",
                 "-c", "commit.gpgsign=false", "commit", "-qm", "initial")

    def git(self, *args):
        return subprocess.run(["git", *args], capture_output=True, check=True).stdout

    def run_cli(self, args, text="test"):
        return main.execute(args.split(), text.encode())

    def test_explicit_request_required(self):
        for args in ["ask --agent claude", "ask --agent claude --trigger auto --task-id t",
                     "continue --agent claude --trigger explicit", "models --agent claude",
                     "delegate --agent claude --trigger auto --task-id t"]:
            self.assertFalse(self.run_cli(args)["success"])
        self.assertFalse(self.run_cli("policy show")["policy"]["autonomous"])
        self.invoke.assert_not_called()

    def test_recursion(self):
        with patch.object(os, "environ", dict(os.environ, AGENT_COUNCIL_DEPTH="1")):
            self.assertEqual(self.run_cli("independent --trigger explicit")["error"]["code"],
                             "recursion_blocked")
        self.invoke.assert_not_called()

    def test_concurrency_and_debate(self):
        barrier = threading.Barrier(2, timeout=5)

        def sync(*args, **kwargs):
            barrier.wait()
            return echo(*args, **kwargs)

        self.invoke.side_effect = sync
        first = self.run_cli("independent --trigger explicit --title payment", "원문")
        self.assertTrue(first["success"], first)
        council = first["council_id"]
        self.assertEqual(len(self.run_cli("sessions --query pay")["items"]), 2)
        answers = {"claude": "check A", "antigravity": "check B"}
        second = self.run_cli(f"debate --trigger explicit --council-id {council} --round-number 1",
                              json.dumps(answers))
        for agent, text in answers.items():
            self.assertEqual(first["results"][agent]["response"], "원문")
            self.assertEqual(second["results"][agent]["response"], text)
            self.assertEqual(first["results"][agent]["session_id"], second["results"][agent]["session_id"])
        history = self.run_cli(f"history --council-id {council}")["items"]
        self.assertEqual(len(history), 4)
        self.assertNotIn("check A", json.dumps(history))

    def test_native_and_local_recent_differ(self):
        asked = self.run_cli("ask --trigger explicit --agent claude")
        self.assertNotEqual(self.invoke.call_args.args[1], self.root)
        latest = self.run_cli("continue --trigger explicit --agent claude")
        self.assertEqual(asked["session_id"], latest["session_id"])
        self.assertFalse(self.invoke.call_args.kwargs["native"])
        self.run_cli("continue --native --trigger explicit --agent claude")
        self.assertTrue(self.invoke.call_args.kwargs["native"])
        self.assertEqual(self.invoke.call_args.args[1], self.root)

    def test_selected_inputs_only(self):
        Path("extra.txt").write_text("unrelated")
        result = self.run_cli("review --agent both --trigger explicit --file sample.txt")
        self.assertTrue(result["success"], result)
        for call in self.invoke.call_args_list:
            self.assertNotEqual(call.args[1], self.root)
            self.assertIn("original", call.args[2])
            self.assertNotIn("unrelated", call.args[2])

    def test_builtin_models_and_claude_effort(self):
        result = self.run_cli("independent --trigger explicit")
        self.assertTrue(result["success"], result)
        expected = {"claude": ("claude-opus-5-6", "medium"), "antigravity": ("gemini-4-carbon-medium", None)}
        self.assertEqual({call.args[0]: (call.kwargs["model"], call.kwargs["effort"])
                          for call in self.invoke.call_args_list}, expected)
        for agent, pair in expected.items():
            local = self.run_cli(f"models --agent {agent} --trigger explicit --local")
            self.assertEqual((local["default_model"], local["default_effort"]), pair)
            item = result["results"][agent]
            self.assertEqual((item["requested_model"], item["requested_effort"]), pair)
            self.assertIsNone(item["model"])
            self.assertEqual(item["model_source"], "builtin")
            self.assertEqual(self.run_cli(f"history --agent {agent}")["items"][0]["model_source"], "builtin")

    def test_effort_overrides_and_resume(self):
        (self.home / "config.toml").write_text('[effort]\nclaude="high"')
        for flags, claude, gemini in (("", "high", None), ("--effort low", "low", "low"),
                                     ("--claude-effort max", "max", None),
                                     ("--effort low --claude-effort medium", "medium", "low")):
            self.invoke.reset_mock()
            result = self.run_cli("independent --trigger explicit " + flags)
            self.assertTrue(result["success"], result)
            self.assertEqual({call.args[0]: call.kwargs["effort"] for call in self.invoke.call_args_list},
                             {"claude": claude, "antigravity": gemini})
        resumed = self.run_cli("continue --agent claude --trigger explicit")
        self.assertTrue(resumed["success"], resumed)
        self.assertIsNone(self.invoke.call_args.kwargs["model"])
        self.assertIsNone(self.invoke.call_args.kwargs["effort"])
        self.invoke.reset_mock()
        invalid = self.run_cli("ask --agent antigravity --trigger explicit --claude-effort low")
        self.assertEqual(invalid["error"]["code"], "invalid_arguments")
        self.invoke.assert_not_called()

    def test_model_selection_per_agent(self):
        result = self.run_cli("independent --trigger explicit --claude-model opus --antigravity-model test")
        self.assertTrue(result["success"])
        self.assertEqual({call.args[0]: call.kwargs["model"] for call in self.invoke.call_args_list},
                         {"claude": "opus", "antigravity": "test"})

    def test_local_model_preferences_are_not_execution_reports(self):
        args = "models --agent antigravity --trigger explicit --local"
        path = self.home / ".gemini" / "antigravity-cli" / "settings.json"
        path.parent.mkdir(parents=True)
        with patch.object(Path, "home", return_value=self.home), patch.object(main.agents, "models") as discover:
            for data in (None, {}, {"model": ""}, {"model": "Gemini Carbon (Low)", "other": "private"}):
                if data is not None:
                    path.write_text(json.dumps(data), encoding="utf-8-sig")
                result = self.run_cli(args)
                self.assertTrue(result["success"], result)
                self.assertEqual(result["warnings"], [])
                self.assertIsNone(result["configured_model"])
                self.assertEqual(result["cli_saved_model"], (data or {}).get("model") or None)
                self.assertNotIn("private", str(result))
            (self.home / "config.toml").write_text('[models]\nantigravity = "test-id"')
            for invalid in ('{"model":', '{"model": 3}', '[]', '{"model":"a\\nb"}'):
                path.write_text(invalid)
                result = self.run_cli(args)
                self.assertIsNone(result["cli_saved_model"])
                self.assertEqual(result["configured_model"], "test-id")
                self.assertTrue(result["warnings"])
            discover.assert_not_called()
        self.invoke.assert_not_called()

    def test_configured_and_reported_models_are_separate(self):
        (self.home / "config.toml").write_text('[models]\nclaude = "opus"\nantigravity = "gemini-test"',
                                               encoding="utf-8-sig")

        def respond(agent, *args, **kwargs):
            result = echo(agent, *args, **kwargs)
            if agent == "claude":
                result["model"] = "claude-opus-test"
            return result

        self.invoke.side_effect = respond
        result = self.run_cli("independent --trigger explicit --antigravity-model override")
        self.assertTrue(result["success"], result)
        self.assertEqual({call.args[0]: call.kwargs["model"] for call in self.invoke.call_args_list},
                         {"claude": "opus", "antigravity": "override"})
        for agent, expected in (("claude", ("opus", "config", "claude-opus-test")),
                                ("antigravity", ("override", "explicit", None))):
            for item in (result["results"][agent], self.run_cli("history --agent " + agent)["items"][0],
                         self.run_cli("sessions --agent " + agent)["items"][0]):
                self.assertEqual((item["requested_model"], item["model_source"], item["model"]), expected)
        ask = self.run_cli("ask --agent antigravity --trigger explicit")
        self.assertEqual(ask["requested_model"], "gemini-test")
        self.assertEqual(self.invoke.call_args.kwargs["model"], "gemini-test")
        self.assertIsNone(ask["model"])
        resumed = self.run_cli("continue --agent antigravity --trigger explicit")
        self.assertEqual(resumed["model_source"], "cli_default")
        self.assertIsNone(self.invoke.call_args.kwargs["model"])
        explicit = self.run_cli("continue --agent antigravity --trigger explicit --model other")
        self.assertEqual(explicit["requested_model"], "other")
        self.assertEqual(self.invoke.call_args.kwargs["model"], "other")

    def test_invalid_preferences_stop_before_dispatch(self):
        with patch.object(main.jobs, "submit") as submit:
            for bad in ('[bad]', 'models=42', '[models]\nagy="test"', '[models]\nclaude=[]',
                        '[models]\nantigravity="--help"', '[models]\nantigravity="private text"', '[',
                        'effort=1', '[effort]\nclaude="bad"', '[effort]\nclaude=[]', '[effort]\nagy="low"'):
                (self.home / "config.toml").write_text(bad)
                result = self.run_cli("independent --trigger explicit --background")
                self.assertEqual(result["error"]["code"], "invalid_config")
                self.assertNotIn("private", str(result))
            submit.assert_not_called()
        self.invoke.assert_not_called()

    def test_timeout_selection_per_agent(self):
        cases = [
            ("", {"claude": 180, "antigravity": 300}),
            ("--timeout 240", {"claude": 240, "antigravity": 240}),
            ("--claude-timeout 1", {"claude": 1, "antigravity": 300}),
            ("--gemini-timeout 3600", {"claude": 180, "antigravity": 3600}),
            ("--timeout 240 --claude-timeout 120 --antigravity-timeout 480",
             {"claude": 120, "antigravity": 480}),
            ("--claude-timeout 120 --gemini-timeout 480 --timeout 240",
             {"claude": 120, "antigravity": 480}),
        ]
        for flags, expected in cases:
            with self.subTest(flags=flags):
                self.invoke.reset_mock()
                result = self.run_cli("independent --trigger explicit " + flags)
                self.assertTrue(result["success"], result)
                self.assertEqual({call.args[0]: call.kwargs["timeout"] for call in self.invoke.call_args_list},
                                 expected)

    def test_timeout_selection_single_agent(self):
        cases = [
            ("claude", "", 180),
            ("antigravity", "", 300),
            ("claude", "--claude-timeout 90 --timeout 240", 90),
            ("antigravity", "--timeout 240 --antigravity-timeout 420", 420),
            ("antigravity", "--gemini-timeout 420", 420),
        ]
        for agent, flags, expected in cases:
            with self.subTest(agent=agent, flags=flags):
                self.invoke.reset_mock()
                result = self.run_cli(f"ask --agent {agent} --trigger explicit {flags}")
                self.assertTrue(result["success"], result)
                self.invoke.assert_called_once()
                self.assertEqual(self.invoke.call_args.kwargs["timeout"], expected)

    def test_invalid_timeouts_before_call_or_background_submission(self):
        cases = [("independent", f"{flag} {value}")
                 for flag in ("--timeout", "--claude-timeout", "--antigravity-timeout", "--gemini-timeout")
                 for value in ("0", "-1", "3601", "invalid")]
        cases.extend([("ask --agent claude", "--antigravity-timeout 90"),
                      ("ask --agent claude", "--gemini-timeout 90"),
                      ("ask --agent antigravity", "--claude-timeout 90")])
        with patch.object(main.jobs, "submit") as submit:
            for command, flags in cases:
                for output in ("", "--background"):
                    with self.subTest(command=command, flags=flags, output=output):
                        result = self.run_cli(f"{command} --trigger explicit {flags} {output}")
                        self.assertEqual(result["error"]["code"], "invalid_arguments")
            submit.assert_not_called()
        self.invoke.assert_not_called()

    def test_partial(self):
        def partial(agent, *args, **opts):
            if agent == "claude":
                raise TimeoutError
            return echo(agent, *args, **opts)
        self.invoke.side_effect = partial
        result = self.run_cli("independent --trigger explicit")
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["results"]["claude"]["status"], "timed_out")
        self.assertTrue(result["results"]["antigravity"]["success"])

    def test_automatic_budget_and_revoke(self):
        config = self.home / "policy.toml"
        config.write_text(f"""[[projects]]
root = '{self.root.as_posix()}'
agents = ["claude", "antigravity"]
autonomous = true
modes = ["consult"]
max_calls_per_task = 2
max_debate_rounds = 0
""", encoding="utf8")
        args = "independent --trigger auto --task-id t"
        first = self.run_cli(args)
        self.assertTrue(first["success"], first)
        self.assertEqual(self.run_cli(args)["error"]["code"], "budget_exhausted")
        config.unlink()
        self.assertFalse(self.run_cli(args + "2")["success"])
        self.assertEqual(self.invoke.call_count, 2)

    def test_automatic_rebuttal_cannot_reuse_another_task(self):
        (self.home / "policy.toml").write_text(f"""[[projects]]
root = '{self.root.as_posix()}'
agents = ["claude", "antigravity"]
autonomous = true
modes = ["consult"]
max_calls_per_task = 6
max_debate_rounds = 2
""", encoding="utf8")
        first = self.run_cli("independent --trigger auto --task-id original")
        cmd = f"debate --trigger auto --council-id {first['council_id']} --round-number 1 --task-id "
        questions = json.dumps(dict.fromkeys(main.MEMBERS, "recheck"))
        self.assertEqual(self.run_cli(cmd + "other", questions)["error"]["code"], "policy_denied")
        self.assertEqual(self.invoke.call_count, 2)
        self.assertTrue(self.run_cli(cmd + "original", questions)["success"])
        self.assertFalse(self.run_cli(cmd + "original", questions)["success"])
        self.assertEqual(self.invoke.call_count, 4)

    def test_progress_and_cancellation(self):
        with redirect_stdout(io.StringIO()) as stream:
            result = self.run_cli("ask --agent claude --trigger explicit --stream")
        self.assertTrue(result["success"])
        self.assertEqual(json.loads(stream.getvalue())["event"], "progress")
        cancelled = main.execute("ask --agent claude --trigger explicit".split(), b"test", lambda: True)
        self.assertEqual(cancelled["status"], "cancelled")
        self.assertEqual(self.invoke.call_count, 1)

    def test_forbidden_paths_before_call(self):
        for name in ("../anything", ".git/config", "a/../b", "C:/outside", "/outside"):
            result = self.run_cli("review --agent claude --trigger explicit --file " + name)
            self.assertFalse(result["success"])
        self.invoke.assert_not_called()

    def test_two_proposals_in_separate_worktrees(self):
        paths = {"claude": "sample.txt", "antigravity": "new/test.py"}
        def propose(agent, *args, **opts):
            result = echo(agent, *args, **opts)
            result["response"] = json.dumps({paths[agent]: "proposal"})
            return result
        self.invoke.side_effect = propose
        inputs = {a: {"prompt": "update", "files": [p]} for a, p in paths.items()}
        result = self.run_cli("delegate --agent both --trigger explicit", json.dumps(inputs))
        trees = []
        for agent, record in result["results"].items():
            if "proposal" in record:
                tree = Path(record["proposal"]["worktree"])
                self.addCleanup(self.git, "worktree", "remove", "--force", str(tree))
                trees.append(tree)
                self.assertEqual((tree / paths[agent]).read_text(), "proposal")
        self.assertTrue(result["success"], result)
        self.assertEqual(len(set(trees)), 2)
        self.assertEqual(Path("sample.txt").read_bytes(), b"original\n")
        self.assertFalse(Path("new").exists())

    def test_unsafe_proposal_and_dirty_target(self):
        args = "delegate --agent claude --file sample.txt --trigger explicit"
        result = self.run_cli(args)
        self.assertEqual(result["error"]["code"], "invalid_proposal")
        Path("sample.txt").write_text("changed")
        self.assertEqual(self.run_cli(args)["error"]["code"], "dirty_target")
        self.assertEqual(self.invoke.call_count, 1)

    def test_failed_proposal_preserves_explicit_resume_location(self):
        previous = self.run_cli("ask --agent claude --trigger explicit")
        result = self.run_cli("delegate --agent claude --file sample.txt --trigger explicit "
                              "--council-id rejected --title repair")
        self.assertEqual(result["error"]["code"], "invalid_proposal")
        sid = result["session_id"]
        cwd = self.invoke.call_args.args[1]
        self.assertNotEqual(cwd, self.root)
        history = self.run_cli(f"history --session-id {sid}")["items"]
        self.assertEqual(history[0]["status"], "failed")
        self.assertEqual(history[0]["error_code"], "invalid_proposal")
        known = self.run_cli("sessions --query repair")["items"]
        self.assertEqual(known[0]["session_id"], sid)
        recent = self.run_cli("continue --agent claude --trigger explicit")
        self.assertEqual(recent["session_id"], previous["session_id"])
        count = self.invoke.call_count
        scoped = self.run_cli("continue --agent claude --trigger explicit --council-id rejected")
        self.assertEqual(scoped["error"]["code"], "session_not_found")
        self.assertEqual(self.invoke.call_count, count)
        resumed = self.run_cli(f"resume --agent claude --trigger explicit {sid}")
        self.assertTrue(resumed["success"], resumed)
        self.assertEqual(resumed["session_id"], sid)
        self.assertEqual(resumed["council_id"], "rejected")
        self.assertEqual(self.invoke.call_args.args[1], cwd)
        self.assertEqual(self.invoke.call_args.kwargs["session_id"], sid)
        recent = self.run_cli("continue --agent claude --trigger explicit --council-id rejected")
        self.assertEqual(recent["session_id"], sid)

    def test_failed_proposals_do_not_enable_automatic_debate(self):
        (self.home / "policy.toml").write_text(f"""[[projects]]
root = '{self.root.as_posix()}'
agents = ["claude", "antigravity"]
autonomous = true
modes = ["consult"]
max_calls_per_task = 6
max_debate_rounds = 2
""", encoding="utf8")
        tasks = {"claude": {"prompt": "update", "files": ["sample.txt"]},
                 "antigravity": {"prompt": "update", "files": ["new.txt"]}}
        result = self.run_cli("delegate --agent both --trigger explicit --task-id t", json.dumps(tasks))
        self.assertFalse(result["success"])
        self.assertEqual(len(self.run_cli("sessions")["items"]), 2)
        debate = self.run_cli(f"debate --trigger auto --task-id t --round-number 1 "
                              f"--council-id {result['council_id']}",
                              json.dumps(dict.fromkeys(main.MEMBERS, "recheck")))
        self.assertEqual(debate["error"]["code"], "session_not_found")
        self.assertEqual(self.invoke.call_count, 2)

    def test_failed_proposal_does_not_reclassify_existing_session(self):
        first = self.run_cli("ask --agent claude --trigger explicit --title original")
        second = self.run_cli("ask --agent claude --trigger explicit")
        state = session.State(self.root)
        original = state.ensure_resumable("claude", first["session_id"])

        def duplicate(agent, *args, **opts):
            result = echo(agent, *args, **opts)
            result["session_id"] = first["session_id"]
            return result

        self.invoke.side_effect = duplicate
        failed = self.run_cli("delegate --agent claude --file sample.txt --trigger explicit --title repair")
        self.assertEqual(failed["error"]["code"], "invalid_proposal")
        self.assertEqual(state.ensure_resumable("claude", first["session_id"]), original)
        self.assertEqual(state.latest("claude"), second["session_id"])

    def test_overlapping_assignments(self):
        tasks = {a: {"prompt": "x", "files": ["same.py"]} for a in main.MEMBERS}
        result = self.run_cli("delegate --agent both --trigger explicit", json.dumps(tasks))
        self.assertFalse(result["success"])
        self.invoke.assert_not_called()
