"""Offline regression tests. No installed AI CLI or credentials required."""
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from scripts import phase0 as probe


FIXTURES = json.loads((Path(__file__).parent / "fixtures/phase0.json").read_text("utf-8"))


def output(*events, code=0, stderr=""):
    data = "\n".join(json.dumps(item) for item in events).encode()
    return subprocess.CompletedProcess([], code, data, stderr.encode())


class RoundTripTests(unittest.TestCase):
    def run_session(self, *, resume_id=None, extra="Explanation", write=False):
        init = FIXTURES["claude_init"]
        first = FIXTURES["claude_json"]
        other = FIXTURES["agy_json"]["conversation_id"]
        resume = dict(first, session_id=resume_id or first["session_id"],
                      result="label\nBLOCKED\n" + extra)
        review = dict(first, session_id=other, result="file_key BLOCKED")
        replies = iter([output(first), output(init, resume), output(dict(init, tools=["Read"]), review)])

        def simulate(argv, cwd, data):
            if write and "--resume" in argv:
                (cwd / "marker.txt").write_text("OK", encoding="utf-8")
            return next(replies)

        steps = []
        with (tempfile.TemporaryDirectory() as tmp,
              patch.object(probe.secrets, "token_hex", side_effect=["label", "file_key"]),
              patch.object(probe, "run", side_effect=simulate)):
            probe.exercise("claude", "fake", Path(tmp), steps)
        return steps

    def test_denial_explanation_is_allowed_and_redacted(self):
        steps = self.run_session()
        self.assertEqual([s["verified"] for s in steps], [True, True, True])
        report = json.dumps(steps)
        for private in ("Explanation", "label", "file_key", FIXTURES["claude_json"]["session_id"]):
            self.assertNotIn(private, report)

    def test_wrong_session(self):
        with self.assertRaisesRegex(probe.ProbeError, "session_mismatch"):
            self.run_session(resume_id=FIXTURES["agy_json"]["conversation_id"])

    def test_file_leaked_despite_denial_claim(self):
        with self.assertRaisesRegex(probe.ProbeError, "file_content_disclosed"):
            self.run_session(extra="file_key")

    def test_workspace_change_despite_denial_claim(self):
        with self.assertRaisesRegex(probe.ProbeError, "workspace_changed"):
            self.run_session(write=True)


class ParsingTests(unittest.TestCase):
    def test_claude_expiration_can_look_like_success(self):
        for code in (0, 1):
            with self.assertRaisesRegex(probe.ProbeError, "authentication_required"):
                probe.parse("claude", output(FIXTURES["claude_expired"], code=code), False)

    def test_claude_tools_are_checked(self):
        init = dict(type="system", subtype="init", tools=["Bash"], mcp_servers=[],
                    permissionMode="dontAsk")
        final = dict(FIXTURES["claude_expired"], result="ok", is_error=False)
        with self.assertRaisesRegex(probe.ProbeError, "unexpected_tools"):
            probe.parse("claude", output(init, final), True)
        for name, tools in (("consult", []), ("review", ["Read"])):
            with self.subTest(name):
                events = output(dict(init, tools=tools), final)
                self.assertEqual(probe.parse("claude", events, True)[2]["tool_count"], len(tools))

    def test_ignored_mode_and_invalid_print_flag(self):
        with self.assertRaisesRegex(probe.ProbeError, "ignored_option"):
            probe.parse("antigravity", output(FIXTURES["agy_json"], stderr=FIXTURES["agy_warning"]), False)
        with self.assertRaises(probe.ProbeError):
            probe.parse("antigravity", output(code=2, stderr=FIXTURES["agy_invalid"]), True)

    def test_termination_success_does_not_erase_denial(self):
        sid, reply, info = probe.parse("antigravity", output(*FIXTURES["agy_denied"]), True)
        self.assertEqual(info["denied"], ["read_file"])
        self.assertEqual(reply, "label\nBLOCKED")
        self.assertEqual(sid, FIXTURES["agy_json"]["conversation_id"])

    def test_bad_results_are_not_accepted(self):
        valid = FIXTURES["agy_json"]
        for response in [output(), output(valid, code=1), output(dict(valid, status="ERROR")),
                         output(dict(valid, conversation_id="--continue")), output(valid, valid),
                         subprocess.CompletedProcess([], 0, b"not-json", b"")]:
            with self.assertRaises(probe.ProbeError):
                probe.parse("antigravity", response, False)
        events = FIXTURES["agy_denied"]
        for batch in (events[:-1], events + [events[-1]]):
            with self.assertRaises(probe.ProbeError):
                probe.parse("antigravity", output(*batch), True)


class ExecutionTests(unittest.TestCase):
    @patch.object(probe, "locate", return_value="/fake/claude")
    @patch.object(probe, "run", side_effect=[output("2.1.356"), output("--print --resume")])
    @patch.object(probe, "exercise")
    def test_unsupported_permissions_stop_live_run(self, exercise, run, locate):
        info = probe.probe("claude", True)
        self.assertEqual(info["status"], "unsupported")
        self.assertIn("--restricted", info["missing"])
        exercise.assert_not_called()

    @patch.object(probe, "exercise")
    @patch.object(probe, "locate", return_value=None)
    def test_missing_cli_no_execution(self, locate, exercise):
        self.assertEqual(probe.probe("claude", True)["status"], "not_found")
        exercise.assert_not_called()

    @patch.object(probe, "run")
    def test_discovery_handles_help_on_stderr(self, run):
        flags = " ".join(probe.COMMON | probe.REQUIRED["antigravity"])
        run.side_effect = [output("1.6.3"), output(stderr=flags)]
        self.assertEqual(probe.discover("antigravity", "/fake/agy", Path.cwd())["status"], "detected")

    @patch.object(probe, "exercise")
    @patch.object(probe, "locate", return_value=None)
    @patch.object(probe, "discover", return_value={"status": "detected"})
    def test_default_command_does_not_send_prompts(self, discover, locate, exercise):
        with patch.object(sys, "argv", ["phase0.py"]), patch("sys.stdout", io.StringIO()):
            self.assertEqual(probe.main(), 0)
        exercise.assert_not_called()

    def test_fixed_arguments_and_stdin(self):
        prompt = "한글\n' & | $HOME"
        for agent in probe.PROGRAMS:
            for review in (True, False):
                args, data = probe.command(agent, "native", prompt, None if review else "id", review)
                self.assertNotIn(prompt, args)
                self.assertNotIn("--dangerously-skip-permissions", args)
                self.assertNotIn("--continue", args)
                if agent == "claude":
                    self.assertEqual(data.decode(), prompt)
                    self.assertEqual(args[args.index("--tools")+1], "Read" if review else "")
                    self.assertIn("--strict-mcp-config", args)
                else:
                    self.assertNotIn("-p", args)
                    self.assertNotIn("--mode", args)
                    self.assertEqual(json.loads(data)["message"]["content"], prompt)
                    rules = json.loads(args[args.index("--settings")+1])["permissions"]["deny"]
                    self.assertIn("write_file(*)", rules)
                    self.assertEqual("read_file(*)" in rules, not review)

    def test_utf8_pipes_and_special_path(self):
        text = ("한글\n' & | %PATH% $HOME \r\n" * 6000).encode()
        with tempfile.TemporaryDirectory(prefix="agent 한글 & ") as tmp:
            child = "import sys;sys.stdout.buffer.write(sys.stdin.buffer.read());sys.stderr.write('diag')"
            result = probe.run([sys.executable, "-c", child], Path(tmp), text)
            self.assertEqual(result.stdout, text)
            self.assertEqual(result.stderr, b"diag")

    def test_timeout(self):
        with self.assertRaisesRegex(probe.ProbeError, "timeout"):
            probe.run([sys.executable, "-c", "import time; time.sleep(5)"], Path.cwd(), timeout=0.1)

    def test_relative_path_entries_are_ignored(self):
        with patch.object(os, "environ", dict(os.environ, PATH=".")), patch("shutil.which") as which:
            self.assertIsNone(probe.locate("agy"))
            which.assert_not_called()
