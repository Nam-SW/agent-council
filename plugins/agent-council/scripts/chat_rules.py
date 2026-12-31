"""Validate public group-chat actions and decide who speaks next."""

import json
import re

from .errors import CouncilError


SPEAKERS = ("codex", "claude", "gemini")
MAX_MESSAGE = 8192
_CONTROLS = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069]")


def _invalid():
    raise CouncilError("invalid_turn", "Expected a valid speak, pass or ask_user action.")


def _unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        _invalid()
    return obj


def parse(text, speaker):
    """Accept one JSON object, optionally enclosed in a single JSON code fence."""
    if speaker not in SPEAKERS or not isinstance(text, str) or len(text) > 65536:
        _invalid()
    text = text.strip(" \t\r\n")
    fence = re.fullmatch(r"```json[ \t]*\r?\n(.*)\r?\n```", text, re.DOTALL)
    try:
        turn = json.loads(fence[1] if fence else text, object_pairs_hook=_unique)
    except (ValueError, RecursionError):
        _invalid()
    if not isinstance(turn, dict) or set(turn) - {"action", "message", "next"}:
        _invalid()
    action = turn.get("action")
    if action not in ("speak", "pass", "ask_user"):
        _invalid()
    if action == "pass":
        if "message" in turn:
            _invalid()
    else:
        message = turn.get("message")
        if not isinstance(message, str) or not message.strip():
            _invalid()
        message = message.replace("\r\n", "\n")
        if (_CONTROLS.search(message) or re.search(r"[\ud800-\udfff]", message)
                or len(message.encode("utf-8")) > MAX_MESSAGE):
            _invalid()
        turn["message"] = message
    if "next" in turn:
        if turn["next"] == "antigravity":
            turn["next"] = "gemini"
        if action == "ask_user" or turn["next"] not in SPEAKERS or turn["next"] == speaker:
            _invalid()
    return turn


def advance(room, speaker, action):
    """Apply one validated turn. Keep the least recently heard speaker first."""
    if room["status"] != "active" or room["next"] != speaker:
        _invalid()
    order = room["order"]
    order.remove(speaker)
    order.append(speaker)
    room["turns"] += 1
    if action["action"] == "pass":
        if speaker not in room["passes"]:
            room["passes"].append(speaker)
    else:
        room["passes"].clear()

    nominee = action.get("next") if room["nominations"] < 2 else None
    room["nominations"] = room["nominations"] + 1 if nominee else 0
    if len(room["passes"]) == len(SPEAKERS):
        room.update(status="completed", reason="all_passed", next=None)
    elif action["action"] == "ask_user":
        room.update(status="waiting_user", reason="question", next=None)
    elif room["turns"] >= room["max_rounds"] * len(SPEAKERS):
        room.update(status="completed", reason="round_limit", next=None)
    else:
        room["next"] = nominee or order[0]
