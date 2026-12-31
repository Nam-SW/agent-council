"""User-level model preferences. Never infer the active model from a saved label."""

import json
from pathlib import Path
import tomllib

from scripts import agents, session
from scripts.errors import CouncilError


DEFAULT_MODELS = {"claude": "claude-opus-5-6", "antigravity": "gemini-4-carbon-medium"}
DEFAULT_CLAUDE_EFFORT = "medium"


def preferences():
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
    if (set(config) - {"models", "effort"} or not isinstance(models, dict) or set(models) - session.AGENTS
            or any(not isinstance(v, str) or not agents.MODEL.fullmatch(v) for v in models.values())):
        raise CouncilError("invalid_config", "Expected model IDs under [models] for claude or antigravity.")
    effort = config.get("effort", {})
    if (not isinstance(effort, dict) or set(effort) - {"claude"}
            or any(not isinstance(v, str) or v not in agents.EFFORT for v in effort.values())):
        raise CouncilError("invalid_config", "Expected a Claude effort level under [effort].")
    return config


def select(agent, config, model=None, effort=None):
    # Resumed sessions have no defaults. Leave their selection to the native CLI.
    source = "explicit" if model else "cli_default"
    if config is not None:
        models = config.get("models", {})
        if not model:
            model = models.get(agent, DEFAULT_MODELS[agent])
            source = "config" if agent in models else "builtin"
        if agent == "claude" and not effort:
            effort = config.get("effort", {}).get("claude", DEFAULT_CLAUDE_EFFORT)
    return model, source, effort


def describe(agent, result):
    config = preferences()
    result["configured_model"] = config.get("models", {}).get(agent)
    result["default_model"], result["model_source"], result["default_effort"] = select(agent, config)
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
