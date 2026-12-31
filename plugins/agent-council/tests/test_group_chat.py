"""Exercise group-chat commands against isolated workspace state and fake model turns."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import chdir
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import patch
from uuid import uuid4

from scripts import main, session
from scripts.errors import CouncilError


class GroupChatTests(unittest.TestCase):
    def setUp(self):
        base = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.root = base / "그룹 대화"
        self.other = base / "other"
        self.root.mkdir()
        self.other.mkdir()
        self.enterContext(chdir(self.root))
        self.enterContext(patch.object(session, "home", return_value=base / "home"))
        self.enterContext(patch.object(os, "environ", dict(os.environ, AGENT_COUNCIL_DEPTH="0")))
        self.invoke = self.enterContext(patch.object(main.agents, "invoke", side_effect=self.respond))
        self.reply = '{"action":"pass"}'

    def respond(self, agent, cwd, prompt, **options):
        self.assertNotEqual(cwd, self.root)
        self.assertFalse(options.get("native"))
        return dict(agent=agent, success=True, status="completed", model=options.get("model"),
                    session_id=str(uuid4()), response=self.reply, duration_ms=1, warnings=[], error=None)

    def cli(self, args, body=""):
        if isinstance(body, dict):
            body = json.dumps(body)
        return main.execute(["group-chat", *args.split()], body.encode())

    def start(self, flags=""):
        room = self.cli(f"start --trigger explicit {flags}", "오늘의 topic-marker")
        self.assertTrue(room["success"], room)
        self.assertEqual(room["next"], "codex")
        return room

    def change(self, room, command, body="", flags=""):
        args = f"{command} {room['council_id']} --revision {room['revision']} --trigger explicit {flags}"
        return self.cli(args, body)

    def assert_error(self, result):
        self.assertFalse(result["success"], result)
        self.assertTrue(result["error"]["code"])

    @unittest.skipUnless(os.name == "posix", "POSIX file modes")
    def test_transcript_file_is_private_even_with_existing_config_directory(self):
        home = session.home()
        home.mkdir()
        home.chmod(0o755)
        db = home / "state.sqlite3"
        db.touch()
        db.chmod(0o644)
        self.start()
        self.assertEqual(db.stat().st_mode & 0o777, 0o600)
        home.chmod(0o777)
        self.assert_error(self.cli("start --trigger explicit", "do not store"))

    def test_shared_transcript_and_separate_metadata(self):
        room = self.start()
        room = self.change(room, "say", dict(action="speak", message="codex-marker"))
        self.assertEqual(room["next"], "claude")
        self.invoke.assert_not_called()
        self.reply = '{"action":"speak","message":"claude-marker"}'
        room = self.change(room, "next")
        self.assertEqual(room["next"], "gemini")
        self.reply = '{"action":"speak","message":"gemini-marker"}'
        room = self.change(room, "next")
        self.assertEqual(room["next"], "codex")
        first, second = self.invoke.call_args_list
        self.assertEqual((first.args[0], second.args[0]), ("claude", "antigravity"))
        self.assertIn("topic-marker", first.args[2])
        self.assertIn("codex-marker", first.args[2])
        self.assertIn("claude-marker", second.args[2])
        cid = room["council_id"]
        messages = self.cli(f"show {cid}")["messages"]
        self.assertEqual([m["speaker"] for m in messages], ["user", "codex", "claude", "gemini"])
        self.assertEqual(messages[-1]["message"], "gemini-marker")
        self.assertEqual(messages[-1]["model"], "gemini-4-carbon-medium")
        self.assertNotIn("claude-opus-5-6", second.args[2])
        self.assertIn(cid, [item["council_id"] for item in self.cli("list")["items"]])
        history = main.execute(["history", "--council-id", cid], b"")["items"]
        self.assertCountEqual([item["agent"] for item in history], ["claude", "antigravity"])
        self.assertNotIn("-marker", json.dumps(history))

    def test_nomination_and_three_distinct_passes(self):
        room = self.change(self.start(), "say", dict(action="pass", next="gemini"))
        self.assertEqual(room["next"], "gemini")
        self.reply = '{"action":"pass","next":"claude"}'
        room = self.change(room, "next")
        self.assertEqual(room["next"], "claude")
        self.reply = '{"action":"pass"}'
        room = self.change(room, "next")
        self.assertEqual(room["status"], "completed")
        self.assertEqual(room["reason"], "all_passed")
        self.assertIsNone(room["next"])
        self.assert_error(self.change(room, "next"))
        self.assertEqual(self.invoke.call_count, 2)

    def test_wait_for_user_and_direct_reply(self):
        room = self.change(self.start(), "say", dict(action="pass"))
        self.reply = '{"action":"ask_user","message":"Which one?"}'
        room = self.change(room, "next")
        self.assertEqual(room["status"], "waiting_user")
        self.assert_error(self.change(room, "next"))
        self.assert_error(self.change(room, "say", dict(action="pass")))
        self.invoke.assert_called_once()
        room = self.change(room, "post", "answer-marker", "--to gemini")
        self.assertEqual(room["next"], "gemini")
        self.reply = '{"action":"speak","message":"OK"}'
        room = self.change(room, "next")
        self.assertTrue(room["success"], room)
        self.assertIn("answer-marker", self.invoke.call_args.args[2])
        room = self.change(room, "close")
        self.assertEqual(room["status"], "completed")
        self.assert_error(self.change(room, "post", "cannot reopen"))

    def test_interjection_does_not_reset_turn_limit(self):
        room = self.change(self.start("--max-rounds 1"), "say", dict(action="speak", message="Opening"))
        room = self.change(room, "post", "new direction")
        self.assertEqual(room["next"], "codex")
        room = self.change(room, "say", dict(action="pass"))
        room = self.change(room, "next")
        self.assertEqual(room["turns"], 3)
        self.assertEqual(room["reason"], "round_limit")
        self.assertIsNone(room["next"])
        self.invoke.assert_called_once()

    def test_scope_and_stale_revision(self):
        room = self.start()
        pending = self.change(room, "say", dict(action="pass"))
        self.assert_error(self.change(room, "next"))
        self.assert_error(self.change(pending, "say", dict(action="pass")))
        with chdir(self.other):
            self.assert_error(self.cli("show " + room["council_id"]))
            self.assertEqual(self.cli("list")["items"], [])
            self.assert_error(self.change(pending, "next"))
        current = self.cli("show " + room["council_id"])
        self.assertEqual(current["revision"], pending["revision"])
        self.invoke.assert_not_called()

    def test_final_question_accepts_user_answer_without_extra_call(self):
        room = self.start("--max-rounds 1")
        room = self.change(room, "say", dict(action="pass"))
        room = self.change(room, "next")
        self.reply = '{"action":"ask_user","message":"Any final notes?"}'
        room = self.change(room, "next")
        self.assertEqual(room["status"], "waiting_user")
        final = self.change(room, "post", "All done.")
        self.assertEqual((final["turns"], final["status"], final["next"]), (3, "completed", None))
        self.assertEqual(final["messages"][-1]["message"], "All done.")
        self.assert_error(self.change(final, "next"))
        self.assertEqual(self.invoke.call_count, 2)

    def test_invalid_user_message_cannot_start_room(self):
        for msg in ("", "   ", "가" * 2731):
            result = self.cli("start --trigger explicit", msg)
            self.assertEqual(result["error"]["code"], "invalid_input")
        self.assertEqual(self.cli("list")["items"], [])

    def test_explicit_only_and_invalid_turns(self):
        for flags in ("", "--trigger auto", "--trigger explicit --max-rounds 0",
                      "--trigger explicit --max-rounds 6", "--trigger explicit --background"):
            self.assert_error(self.cli("start " + flags, "topic"))
        room = self.start()
        self.assert_error(self.change(room, "next"))
        for action in ("broken", dict(action="pass", next="codex"),
                       dict(action="speak", message="fake", speaker="claude")):
            self.assert_error(self.change(room, "say", action))
        pending = self.change(room, "say", dict(action="pass"))
        for flags in ("", "--trigger auto"):
            self.assert_error(self.cli(f"next {pending['council_id']} --revision {pending['revision']} {flags}"))
        self.invoke.assert_not_called()

    def test_model_errors_do_not_publish_unvalidated_text_or_retry(self):
        for failure in ("invalid_reply", "permission_denied"):
            with self.subTest(failure=failure):
                self.invoke.reset_mock()
                room = self.change(self.start(), "say", dict(action="pass"))
                self.reply = '{"action":"speak","speaker":"user","message":"unvalidated-marker"}'
                if failure == "permission_denied":
                    self.invoke.side_effect = None
                    self.invoke.return_value = dict(agent="claude", success=False, status="blocked",
                                                    error={"code": failure, "message": "Denied"},
                                                    response="unvalidated-marker", warnings=[])
                failed = self.change(room, "next")
                self.assert_error(failed)
                stored = self.cli("show " + room["council_id"])
                self.assertNotIn("unvalidated-marker", json.dumps([failed, stored]))
                self.assertEqual(stored["messages"], room["messages"])
                self.assert_error(self.change(stored, "next"))
                self.assertEqual(stored["status"], "paused")
                resumed = self.change(stored, "post", "Continue with Gemini", "--to gemini")
                self.assertEqual((resumed["status"], resumed["next"], resumed["turns"]), ("active", "gemini", 2))
                self.invoke.assert_called_once()

    def test_last_failed_call_consumes_remaining_budget(self):
        room = self.change(self.start("--max-rounds 1"), "say", dict(action="pass"))
        room = self.change(room, "next")
        self.reply = "not a turn"
        final = self.change(room, "next")
        self.assert_error(final)
        self.assertEqual((final["status"], final["turns"]), ("completed", 3))
        self.assert_error(self.change(final, "post", "Try again"))
        self.assertEqual(self.invoke.call_count, 2)

    def test_public_reply_survives_metadata_error(self):
        room = self.change(self.start(), "say", dict(action="pass"))
        with patch.object(session.State, "record", side_effect=CouncilError("state_error", "History failed.")):
            current = self.change(room, "next")
        self.assertTrue(current["success"], current)
        self.assertIn("History failed.", current["warnings"])
        self.assertEqual(self.cli("show " + room["council_id"])["messages"][-1]["speaker"], "claude")
        self.assert_error(self.change(room, "next"))
        self.invoke.assert_called_once()

    def test_interrupted_call_cannot_be_replayed(self):
        room = self.change(self.start(), "say", dict(action="pass"))
        self.invoke.side_effect = KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):
            self.change(room, "next")
        interrupted = self.cli("show " + room["council_id"])
        self.assertEqual(interrupted["status"], "running")
        self.assert_error(self.change(interrupted, "next"))
        self.assert_error(self.change(interrupted, "post", "new topic"))
        self.assertEqual(self.change(interrupted, "close")["status"], "completed")
        self.invoke.assert_called_once()

    def test_concurrent_next_has_one_external_call(self):
        room = self.change(self.start(), "say", dict(action="pass"))
        entered, release = Event(), Event()

        def delayed(*args, **kwargs):
            entered.set()
            self.assertTrue(release.wait(10))
            return self.respond(*args, **kwargs)

        self.invoke.side_effect = delayed
        with ThreadPoolExecutor(max_workers=2) as workers:
            first = workers.submit(self.change, room, "next")
            try:
                self.assertTrue(entered.wait(5))
                second = workers.submit(self.change, room, "next")
                self.assert_error(second.result(timeout=5))
            finally:
                release.set()
            self.assertTrue(first.result()["success"])
        self.invoke.assert_called_once()
