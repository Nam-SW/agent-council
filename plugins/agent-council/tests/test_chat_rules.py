"""Exercise the turn protocol without invoking a model or writing state."""

import json
import unittest

from scripts.chat_rules import SPEAKERS, advance, parse
from scripts.errors import CouncilError


def room(rounds=5):
    return dict(next="codex", order=list(SPEAKERS), passes=[], nominations=0, turns=0,
                max_rounds=rounds, status="active", reason=None)


class ChatRulesTests(unittest.TestCase):
    def test_speech_and_fenced_actions(self):
        turn = {"action": "speak", "message": "계획\n다음 단계", "next": "gemini"}
        self.assertEqual(parse(json.dumps(turn), "codex"), turn)
        self.assertEqual(parse('```json\r\n{"action":"pass","next":"antigravity"}\r\n```', "claude"),
                         {"action": "pass", "next": "gemini"})
        question = {"action": "ask_user", "message": "Which file?"}
        self.assertEqual(parse(json.dumps(question), "gemini"), question)
        limit = {"action": "speak", "message": "가" * 2730 + "xy"}
        self.assertEqual(parse(json.dumps(limit), "codex"), limit)

    def test_untrusted_actions(self):
        inputs = [None, "null", "[]", "{}", '{"action":[]}', '{"action":"pass","action":"pass"}',
                  '{"action":"pass"}{}', '{"action":"pass","next":null}', '{"action":"pass","next":[]}',
                  '{"action":"pass","next":"antigravity"}', '{"action":"pass","next":"other"}',
                  '{"action":"pass","next":"gemini"}', '{"action":"pass","message":""}',
                  '{"action":"tool"}', '{"action":"ask_user","message":"?","next":"claude"}',
                  '{"action":"speak"}', '{"action":"pass","speaker":"codex"}', '[' * 4000 + ']' * 4000,
                  'intro\n```json\n{"action":"pass"}\n```', '```json\n{"action":"pass"}\n```\ntail']
        inputs.extend(json.dumps({"action": "speak", "message": msg}) for msg in
                      [None, 2, {}, "", " \t", "가" * 2731, "\ud800", "\x7f", "x\x1b[0m", "x\u202e"])
        for text in inputs:
            with self.subTest(text=str(text)[:60]), self.assertRaises(CouncilError) as error:
                parse(text, "gemini")
            self.assertEqual(error.exception.code, "invalid_turn")

    def test_rotation_cap_and_closed_room(self):
        state = room()
        for speaker in SPEAKERS * 5:
            self.assertEqual(state["next"], speaker)
            advance(state, speaker, {"action": "speak", "message": "hello"})
        self.assertEqual((state["status"], state["reason"], state["turns"], state["next"]),
                         ("completed", "round_limit", 15, None))
        with self.assertRaises(CouncilError):
            advance(state, "codex", {"action": "pass"})
        self.assertEqual(state["turns"], 15)

    def test_passes_require_distinct_speakers_and_nominations_are_bounded(self):
        state = room()
        for speaker, nominee in (("codex", "gemini"), ("gemini", "codex"), ("codex", "gemini")):
            advance(state, speaker, {"action": "pass", "next": nominee})
        self.assertEqual(state["passes"], ["codex", "gemini"])
        self.assertEqual((state["next"], state["nominations"]), ("claude", 0))
        advance(state, "claude", {"action": "pass"})
        self.assertEqual((state["status"], state["reason"], state["next"]),
                         ("completed", "all_passed", None))

    def test_speaking_resets_passes_and_returns_to_skipped_speaker(self):
        state = room()
        advance(state, "codex", {"action": "pass", "next": "gemini"})
        advance(state, "gemini", {"action": "speak", "message": "My view"})
        self.assertEqual((state["next"], state["passes"], state["nominations"]), ("claude", [], 0))

    def test_question_stops_for_user_even_on_last_turn(self):
        question = {"action": "ask_user", "message": "More?"}
        state = room()
        advance(state, "codex", question)
        self.assertEqual((state["status"], state["reason"], state["next"]), ("waiting_user", "question", None))
        state = room(1)
        advance(state, "codex", {"action": "pass"})
        advance(state, "claude", {"action": "pass"})
        advance(state, "gemini", question)
        self.assertEqual((state["status"], state["reason"]), ("waiting_user", "question"))
