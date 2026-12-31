"""User-level model preferences. Never infer the active model from a saved label."""

import json
from pathlib import Path
import tomllib

from scripts import agents, session
from scripts.errors import CouncilError


def defaults():
    path = session.home() / "config.toml"
    try:
        config = tomllib.loads(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        if not path.is_symlink():
            return {}
        raise CouncilError("invalid_config", "Broken Agent Council config.toml link.")
    except (OSError, ValueError, RecursionError) as exc:
        raise CouncilError("invalid_config", "Cannot read Agent Council config.toml as TOML.") from exc
    models = config.get("models", {})
    if (set(config) - {"models"} or not isinstance(models, dict) or set(models) - session.AGENTS
            or any(not isinstance(v, str) or not agents.MODEL.fullmatch(v) for v in models.values())):
        raise CouncilError("invalid_config", "Expected model IDs under [models] for claude or antigravity.")
    return models


def describe(agent, result):
    result["configured_model"] = defaults().get(agent)
    if agent != "antigravity":
        return result
    result["cli_saved_model"] = None
    path = Path.home() / ".gemini" / "antigravity-cli" / "settings.json"
    try:
        settings = json.loads(path.read_text(encoding="utf-8-sig"))
        if not isinstance(settings, dict):
            raise ValueError
        label = settings.get("model", "")
        if not isinstance(label, str) or len(label) > 256 or not label.isprintable():
            raise ValueError
        result["cli_saved_model"] = label.strip() or None
    except FileNotFoundError:
        pass
    except (OSError, ValueError, RecursionError):
        result["warnings"].append("Could not read the saved Antigravity model label.")
    return result
