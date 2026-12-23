"""Native adapter tests using only synthetic process output."""
import json
from pathlib import Path
from subprocess import CompletedProcess
import unittest
from unittest.mock import patch

from scripts import agents


FIXTURES = json.loads((Path(__file__).parent / "fixtures/phase0.json").read_text("utf-8"))
CWD = Path.cwd()
CLAUDE_ID = FIXTURES["claude_json"]["session_id"]
AGY_ID = FIXTURES["agy_json"]["conversation_id"]
PROMPT = "한글\nquote ' & | %PATH% $HOME " * 6000


def events(*items, code=0, stderr=b""):
    return CompletedProcess([], code, b"\n".join(json.dumps(e).encode() for e in items), stderr)


def discovery(agent):
    options = agents._required(agent, True, "model", "high")
    help_text = " ".join(sorted(options)).encode() + b"\n  models    List available models\n"
    return [CompletedProcess([], 0, b"2.1.356\n", b""),
            CompletedProcess([], 0, b"", help_text)]


def claude_output(**changes):
    return events(dict(FIXTURES["claude_init"], session_id=CLAUDE_ID, model="claude-test"),
                  dict(FIXTURES["claude_json"], **changes))


def agy_output(*steps, **changes):
    init = {"tools": ["read_file", "run_command"], "permission_mode": "strict"}
    return events({"event": "init", "init": init}, *steps,
                  {"event": "result", "result": dict(FIXTURES["agy_json"], **changes)})


class NativeTests(unittest.TestCase):
    def invoke(self, agent, output, **options):
        with (patch.object(agents, "locate", return_value="/native/fake"),
              patch.object(agents, "run", side_effect=[*discovery(agent), output]) as run):
            result = agents.invoke(agent, CWD, PROMPT, **options)
            call = run.call_args
            return result, call.args, call.kwargs

    def test_native_time_limits(self):
        with patch.object(agents.time, "monotonic", return_value=100):
            _, _, options = self.invoke("claude", claude_output())
            self.assertEqual(options["timeout"], 180)
            for override, expected in (({}, 300), ({"timeout": 420}, 420)):
                result, (argv, _, _), options = self.invoke("antigravity", agy_output(), **override)
                self.assertTrue(result["success"], result)
                self.assertEqual(options["timeout"], expected)
                self.assertEqual(argv[argv.index("--print-timeout") + 1], f"{expected}s")

    def test_claude_stdin_and_tools_disabled(self):
        result, args, _ = self.invoke("claude", claude_output(), mode="review",
                                      session_id=CLAUDE_ID, effort="high", model="sonnet")
        argv, cwd, data = args
        self.assertEqual(cwd, CWD)
        self.assertEqual(data.decode(), PROMPT)
        self.assertNotIn(PROMPT, argv)
        self.assertEqual(argv[argv.index("--tools") + 1], "")
        for flag in ("--restricted", "--strict-mcp-config", "--safe-mode", "--verbose"):
            self.assertIn(flag, argv)
        self.assertEqual(argv[argv.index("--permission-mode") + 1], "dontAsk")
        self.assertEqual(argv[argv.index("--resume") + 1], CLAUDE_ID)
        self.assertEqual(argv[argv.index("--model") + 1], "sonnet")
        self.assertTrue(result["success"], result)
        self.assertEqual(result["model"], "claude-test")
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["usage"], {})

    def test_agy_ndjson_and_deny_rules(self):
        result, args, _ = self.invoke("antigravity", agy_output(), native=True)
        argv, _, data = args
        self.assertEqual(json.loads(data)["message"]["content"], PROMPT)
        self.assertNotIn(PROMPT, argv)
        self.assertNotIn("-p", argv)
        self.assertIn("--continue", argv)
        self.assertIn("--no-server", argv)
        settings = json.loads(argv[argv.index("--settings") + 1])
        self.assertEqual(settings["toolPermission"], "strict")
        self.assertEqual(set(settings["permissions"]["deny"]),
                         {f"{name}(*)" for name in agents.AGY_DENIALS})
        self.assertTrue(result["success"], result)
        self.assertEqual(result["session_id"], AGY_ID)
        self.assertEqual(result["model"], None)
        self.assertEqual(len(result["warnings"]), 2)

    def test_missing_cli_and_missing_permissions_avoid_prompt(self):
        for locate, responses, error, calls in (
                (None, [], "not_found", 0),
                ("fake", discovery("claude")[:1] + [CompletedProcess([], 0, b"fake help", b"")],
                 "unsupported", 2)):
            with (patch.object(agents, "locate", return_value=locate),
                  patch.object(agents, "run", side_effect=responses) as run):
                result = agents.invoke("claude", CWD, PROMPT)
                self.assertEqual(result["error"]["code"], error)
                self.assertEqual(run.call_count, calls)

    def test_unsupported_develop_and_invalid_resume_do_not_launch(self):
        for args in (dict(mode="develop"), dict(session_id="--help"),
                     dict(native=True, session_id=CLAUDE_ID), dict(model="--help"),
                     dict(effort="medium high")):
            with patch.object(agents, "run") as run:
                result = agents.invoke("claude", CWD, PROMPT, **args)
                self.assertEqual(result["status"], "blocked")
                self.assertFalse(result["success"])
                run.assert_not_called()

    def test_wrong_session_body_is_not_returned(self):
        result, _, _ = self.invoke("claude", claude_output(session_id=AGY_ID, result="private"),
                                   session_id=CLAUDE_ID)
        self.assertEqual(result["error"]["code"], "session_mismatch")
        self.assertIsNone(result["session_id"])
        self.assertIsNone(result["response"])

    def test_claude_permission_inventory_and_denials(self):
        output = events(dict(FIXTURES["claude_init"], tools=["Read"]), FIXTURES["claude_json"])
        result, _, _ = self.invoke("claude", output)
        self.assertEqual(result["error"]["code"], "unexpected_permissions")
        result, _, _ = self.invoke("claude", claude_output(permission_denials=[{"tool_name": "Read"}]))
        self.assertEqual(result["error"]["code"], "permission_denied")
        self.assertEqual(result["response"], "label")
        self.assertEqual(result["exit_code"], 0)

    def test_agy_denial_not_treated_as_success(self):
        result, _, _ = self.invoke("antigravity", events(*FIXTURES["agy_denied"]))
        self.assertEqual(result["error"]["code"], "permission_denied")
        self.assertEqual(result["exit_code"], 0)
        self.assertIn("BLOCKED", result["response"])

    def test_agy_executed_and_unfinished_tool_is_rejected(self):
        for step in (
            {"tool_name": "run_command", "tool_info": {"output": "secret"}},
            {"tool_name": "read_file", "state": "ACTIVE"},
        ):
            result, _, _ = self.invoke("antigravity", agy_output({"event": "step_update", "step_update": step}))
            self.assertEqual(result["error"]["code"], "unexpected_permissions")
            self.assertIsNone(result["response"])

    def test_agy_active_followed_by_denial_is_rejected(self):
        active = {"event": "step_update",
                  "step_update": {"step_type": "tool", "tool_name": "read_file", "state": "ACTIVE", "step_index": 2}}
        denied = {"event": "step_update",
                  "step_update": {"tool_name": "read_file", "state": "DONE", "step_index": 2,
                                  "tool_info": {"error": {"message": "permission check failed"}}}}
        result, _, _ = self.invoke("antigravity", agy_output(active, denied))
        self.assertEqual(result["error"]["code"], "permission_denied")

    def test_authentication_failure_even_with_success_subtype(self):
        for response in (events(FIXTURES["claude_expired"], code=1),
                         events(FIXTURES["claude_init"], FIXTURES["claude_expired"])):
            result, _, _ = self.invoke("claude", response)
            self.assertEqual(result["error"]["code"], "authentication_required")
            self.assertFalse(result["success"])

    def test_invalid_output_and_stderr(self):
        for response, error in (
                (CompletedProcess([], 0, b"not JSON", b""), "parse_error"),
                (events(FIXTURES["claude_init"]), "parse_error"),
                (events(FIXTURES["claude_init"], FIXTURES["claude_json"], FIXTURES["claude_json"]),
                 "parse_error"),
                (events(FIXTURES["claude_init"], FIXTURES["claude_json"], stderr=b"unexpected warning"),
                 "native_error"),
                (events(code=1, stderr=b"quota exceeded"), "rate_limited")):
            result, _, _ = self.invoke("claude", response)
            self.assertFalse(result["success"])
            self.assertEqual(result["error"]["code"], error)

    def test_update_notice_preserves_verified_response(self):
        for agent, output, response in (("claude", claude_output(), "label"),
                                        ("antigravity", agy_output(), "label\n")):
            with self.subTest(agent=agent):
                output.stderr = (b"Warning: a new version is available\nWARNING: New version is available.\n"
                                 b"Update available: 1.2.3 -> 1.2.4\n")
                result, _, _ = self.invoke(agent, output)
                self.assertTrue(result["success"], result)
                self.assertEqual(result["response"], response)
                self.assertEqual(result["warnings"].count("A new native CLI version is available."), 1)
                self.assertIsNone(result["error"])

    def test_update_notice_does_not_mask_other_stderr(self):
        notice = b"Warning: a new version is available\n"
        for diagnostic, code in (
                (b"Warning: --restricted has no effect", "unsupported"),
                (b"Warning: permission denied for private path", "permission_denied"),
                (b"Error: quota exceeded", "rate_limited"),
                (b"Error: private detail", "native_error"),
                (b"Warning: a new version is available; private detail", "native_error")):
            for stderr in (notice + diagnostic, diagnostic + b"\n" + notice):
                with self.subTest(stderr=stderr):
                    output = claude_output()
                    output.stderr = stderr
                    result, _, _ = self.invoke("claude", output)
                    self.assertFalse(result["success"])
                    self.assertEqual(result["error"]["code"], code)
                    self.assertIsNone(result["response"])
                    self.assertEqual(result["warnings"], [])
                    self.assertNotIn("private", json.dumps(result))

    def test_update_notice_does_not_bypass_stream_verification(self):
        for output, code in (
                (events(FIXTURES["claude_init"]), "parse_error"),
                (events(FIXTURES["claude_init"], FIXTURES["claude_json"], code=1), "native_error"),
                (events(dict(FIXTURES["claude_init"], tools=["Read"]), FIXTURES["claude_json"]),
                 "unexpected_permissions"),
                (claude_output(permission_denials=[{"tool_name": "Read"}]), "permission_denied")):
            output.stderr = b"Warning: a new version is available\n"
            result, _, _ = self.invoke("claude", output)
            self.assertFalse(result["success"])
            self.assertEqual(result["error"]["code"], code)
            self.assertEqual(result["warnings"], [])

    def test_cancel_timeout_and_launch_errors(self):
        for exc, status in ((TimeoutError(), "timed_out"), (InterruptedError(), "cancelled"),
                            (OSError("private path"), "failed")):
            result, _, _ = self.invoke("claude", exc)
            self.assertEqual(result["status"], status)
            self.assertNotIn("private path", json.dumps(result))
        with patch.object(agents, "run") as run:
            result = agents.invoke("claude", CWD, PROMPT, cancelled=lambda: True)
            self.assertEqual(result["status"], "cancelled")
            run.assert_not_called()

    def test_progress_events_contain_no_native_content(self):
        emitted = []
        _, _, kwargs = self.invoke("claude", claude_output(), on_event=emitted.append)
        report = kwargs["on_line"]
        report(b'{"type":"system","subtype":"init","session_id":"secret","cwd":"secret"}')
        report(b'{"type":"assistant","message":{"content":"secret"}}')
        report(b'{"type":"result","result":"secret"}')
        report(b'not-json')
        self.assertEqual([e["event"] for e in emitted], ["initialized", "progress", "result_received"])
        self.assertNotIn("secret", json.dumps(emitted))

    def test_only_matching_response_deltas_are_streamed(self):
        emitted = []
        report = agents._progress("antigravity", emitted.append, AGY_ID)
        report(json.dumps({"event": "init", "conversation_id": AGY_ID,
                           "init": {"permission_mode": "strict"}}).encode())
        for sid, kind in ((AGY_ID, "agent_response"), (CLAUDE_ID, "agent_response"),
                          (AGY_ID, "thinking"), (AGY_ID, "tool")):
            report(json.dumps({"event": "step_update", "step_update": {
                "conversation_id": sid, "step_type": kind, "text_delta": "answer"}}).encode())
        self.assertEqual([event["text"] for event in emitted if "text" in event], ["answer"])

    def test_claude_stream_excludes_thinking(self):
        emitted = []
        report = agents._progress("claude", emitted.append)
        report(json.dumps(dict(FIXTURES["claude_init"], session_id=CLAUDE_ID)).encode())
        for kind in ("thinking_delta", "text_delta", "input_json_delta"):
            report(json.dumps({"type": "stream_event", "session_id": CLAUDE_ID,
                               "event": {"delta": {"type": kind, "text": kind}}}).encode())
        self.assertEqual([event["text"] for event in emitted if "text" in event], ["text_delta"])


class MetadataTests(unittest.TestCase):
    def test_models_are_metadata_only(self):
        rows = CompletedProcess([], 0, b"gemini-test\tGemini Test\n", b"Fetching available models...\n")
        with (patch.object(agents, "locate", return_value="fake"),
              patch.object(agents, "run", side_effect=[*discovery("antigravity"), rows]) as run):
            result = agents.models("antigravity", CWD)
            self.assertTrue(result["success"], result)
            self.assertEqual(result["items"], [{"id": "gemini-test", "name": "Gemini Test"}])
            self.assertEqual(run.call_args.args[0], ["fake", "--no-server", "models"])

    def test_malformed_models_do_not_succeed(self):
        bad = CompletedProcess([], 0, b"unstructured output\n", b"")
        with (patch.object(agents, "locate", return_value="fake"),
              patch.object(agents, "run", side_effect=[*discovery("antigravity"), bad])):
            result = agents.models("antigravity", CWD)
            self.assertEqual(result["error"]["code"], "parse_error")

    def test_native_metadata_without_scope_is_unavailable(self):
        with patch.object(agents, "run") as run:
            for result in (agents.native_sessions("claude", CWD),
                           agents.native_sessions("antigravity", CWD),
                           agents.models("claude", CWD)):
                self.assertFalse(result["success"])
                self.assertEqual(result["items"], [])
                self.assertEqual(result["error"]["code"], "unsupported")
            run.assert_not_called()
