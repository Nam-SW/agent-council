"""Run supported, non-interactive native CLI calls and normalize their results.

The caller owns authorization, project isolation and session locking. Both
consult and review consume only the context selected by the caller. Native
develop mode is unavailable until file-write permission boundaries are tested.
"""
import json
import math
import re
import time
from uuid import UUID

from .phase0 import COMMON, PROGRAMS, REQUIRED, diagnostic, locate
from .process import run


DEFAULT_TIMEOUTS = {"claude": 180, "antigravity": 300}
ERRORS = {
    "invalid_argument": "Invalid native invocation arguments.",
    "not_found": "The native CLI was not found on the absolute PATH.",
    "unsupported": "The native CLI does not support the required operation or restrictions.",
    "discovery_failed": "Could not determine native CLI capabilities.",
    "launch_failed": "The native executable could not be started.",
    "timeout": "The native CLI exceeded the time limit.",
    "cancelled": "The native call was cancelled.",
    "authentication_required": "The native CLI requires authentication.",
    "rate_limited": "The native service reached a usage or request limit.",
    "permission_denied": "A native tool operation was denied.",
    "unexpected_permissions": "The native CLI reported unexpected permissions or tools.",
    "session_mismatch": "The native CLI returned a different session from the requested one.",
    "session_busy": "The native session is already active.",
    "session_not_found": "The native session could not be found.",
    "model_unavailable": "The requested model or reasoning setting is unavailable.",
    "parse_error": "The native CLI returned an invalid or incomplete event stream.",
    "native_error": "The native CLI reported an unsuccessful operation.",
    "tool_error": "A native tool operation failed.",
}
BLOCKED = {
    "invalid_argument", "not_found", "unsupported", "authentication_required",
    "rate_limited", "permission_denied", "unexpected_permissions", "session_busy",
    "session_not_found", "session_mismatch", "model_unavailable",
}
CLAUDE_EVENTS = {"system", "assistant", "user", "stream_event", "rate_limit_event",
                 "result", "tool_progress", "tool_use_summary"}
AGY_EVENTS = {"init", "step_update", "result"}
MODEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:/+@\[\]-]{0,255}\Z")
EFFORT = {"low", "medium", "high", "xhigh", "max"}
UPDATE_NOTICE = re.compile(
    r"(?:warning:\s*)?(?:(?:a )?new version is available|update available)"
    r"(?::?\s+v?\d+(?:\.\d+){1,3}(?:\s*(?:->|→)\s*v?\d+(?:\.\d+){1,3})?)?[.!]?",
    re.IGNORECASE,
)
AGY_DENIALS = ("read_file", "write_file", "command", "unsandboxed", "mcp",
               "read_url", "execute_url", "download_url")


class NativeError(Exception):
    """A fixed error category with a diagnostic safe to expose to the caller."""

    def __init__(self, code, message=None):
        self.code = code
        self.message = message or ERRORS[code]
        super().__init__(self.message)


def _result(agent):
    return dict(success=False, agent=agent, model=None, status="failed",
                exit_code=None, response=None, session_id=None, duration_ms=0,
                usage=None, warnings=[], error=None)


def _failure(result, error):
    result["error"] = {"code": error.code, "message": error.message}
    if error.code in BLOCKED:
        result["status"] = "blocked"
    elif error.code == "timeout":
        result["status"] = "timed_out"
    elif error.code == "cancelled":
        result["status"] = "cancelled"
    else:
        result["status"] = "failed"


def _uuid(value):
    if not isinstance(value, str):
        return None
    try:
        normalized = str(UUID(value))
    except ValueError:
        return None
    return normalized if value.lower() == normalized else None


def _reason(text):
    known = diagnostic(text)
    if known and known != "other":
        return "unsupported" if known == "ignored_option" else known
    patterns = {
        "authentication_required": r"not authenticated|auth(?:entication)? expired|unauthorized",
        "session_busy": r"(?:session|conversation).{0,80}(?:already (?:in use|active|running)|locked)",
        "session_not_found": r"(?:session|conversation).{0,80}(?:not found|does not exist)|no (?:matching )?(?:session|conversation) found",
        "model_unavailable": r"(?:model|effort).{0,100}(?:unavailable|not supported|not found|invalid)|unknown model",
        "timeout": r"timed out|time limit exceeded|deadline exceeded",
    }
    for code, pattern in patterns.items():
        if re.search(pattern, text, re.IGNORECASE):
            return code
    return None


def _check_stderr(stderr, result):
    if not stderr:
        return
    reason = _reason(stderr)
    if reason:
        raise NativeError(reason)
    # A successful, verified event stream can coexist with an update notice.
    # Accept only recognized diagnostic lines and expose fixed messages.
    if all(UPDATE_NOTICE.fullmatch(line.strip()) for line in stderr.splitlines() if line.strip()):
        result["warnings"].append("A new native CLI version is available.")
        return
    raise NativeError("native_error")


def _remaining(deadline, maximum=None):
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError
    return remaining if maximum is None else min(maximum, remaining)


def _discover(agent, cwd, deadline, required, cancelled=None):
    path = locate(PROGRAMS[agent])
    if not path:
        raise NativeError("not_found")
    version = run([path, "--version"], cwd, timeout=_remaining(deadline, 12),
                  cancelled=cancelled)
    if version.returncode or not re.search(rb"\b\d+\.\d+\.\d+\b", version.stdout + version.stderr):
        raise NativeError("discovery_failed")
    help_result = run([path, "--help"], cwd, timeout=_remaining(deadline, 12),
                      cancelled=cancelled)
    if help_result.returncode:
        raise NativeError("discovery_failed")
    help_text = (help_result.stdout + b"\n" + help_result.stderr).decode("utf-8", errors="replace")
    flags = set(re.findall(r"--[a-zA-Z-]+", help_text))
    missing = sorted(required - flags)
    if missing:
        raise NativeError("unsupported", "Missing native CLI options: " + ", ".join(missing))
    return path, help_text


def _validate(agent, prompt, mode, session_id, native, model, effort, timeout):
    if not isinstance(agent, str) or agent not in PROGRAMS or not isinstance(prompt, str) or not prompt.strip():
        raise NativeError("invalid_argument")
    if mode not in ("consult", "review", "develop"):
        raise NativeError("invalid_argument")
    if mode == "develop":
        raise NativeError("unsupported", "Native file-write delegation is unavailable.")
    if session_id is not None and (not _uuid(session_id) or native):
        raise NativeError("invalid_argument")
    if model is not None and (not isinstance(model, str) or not MODEL.fullmatch(model)):
        raise NativeError("invalid_argument", "Invalid model selector.")
    effort_levels = EFFORT | ({"none"} if agent == "antigravity" else set())
    if effort is not None and (not isinstance(effort, str) or effort not in effort_levels):
        raise NativeError("invalid_argument", "Unsupported reasoning effort value.")
    if type(timeout) not in (int, float) or timeout <= 0 or timeout > 86_400 or (
            isinstance(timeout, float) and not math.isfinite(timeout)):
        raise NativeError("invalid_argument", "The timeout must be positive and finite.")


def _required(agent, native, model, effort):
    required = COMMON | REQUIRED[agent]
    if agent == "claude":
        required = required | {"--safe-mode", "--no-chrome"}
    if native:
        required = required | {"--continue"}
    if model is not None:
        required = required | {"--model"}
    if effort is not None:
        required = required | {"--effort"}
    return required


def _command(agent, path, prompt, session_id, native, model, effort, timeout):
    argv = [path, "--output-format", "stream-json", "--disable-slash-commands"]
    if agent == "claude":
        argv += ["--restricted", "--strict-mcp-config", "--safe-mode", "--no-chrome",
                 "--permission-mode", "dontAsk", "--permission-prompts", "none",
                 "--tools", "", "--verbose", "-p"]
        data = prompt.encode("utf-8")
        if session_id:
            argv += ["--resume", session_id]
    else:
        settings = {
            "toolPermission": "strict",
            "agentMode": "",
            "permissions": {
                "deny": [f"{action}(*)" for action in AGY_DENIALS],
                "allow": [],
                "ask": [],
            },
        }
        argv += ["--no-server", "--settings", json.dumps(settings, separators=(",", ":")),
                 "--print-timeout", f"{max(1, math.ceil(timeout))}s",
                 "--input-format", "stream-json"]
        if session_id:
            argv += ["--conversation", session_id]
        data = (json.dumps({"event": "user", "message": {"content": prompt}},
                           ensure_ascii=False) + "\n").encode("utf-8")
    if native:
        argv.append("--continue")
    if model is not None:
        argv += ["--model", model]
    if effort is not None:
        argv += ["--effort", effort]
    return argv, data


def _events(process, agent):
    try:
        events = [json.loads(line.decode("utf-8")) for line in process.stdout.splitlines()
                  if line.strip()]
    except (ValueError, UnicodeError) as exc:
        raise NativeError("parse_error") from exc
    claude = agent == "claude"
    key = "type" if claude else "event"
    allowed = CLAUDE_EVENTS if claude else AGY_EVENTS
    if not events or any(not isinstance(item, dict) or not isinstance(item.get(key), str)
                         or item[key] not in allowed for item in events):
        raise NativeError("parse_error")
    if events[-1][key] != "result" or sum(item[key] == "result" for item in events) != 1:
        raise NativeError("parse_error")
    return events


def _usage(value):
    # Keep only numeric usage statistics. Unknown fields may contain free text.
    if not isinstance(value, dict):
        return None
    return {k: v for k, v in value.items()
            if re.fullmatch(r"[A-Za-z0-9_]+", k)
            and type(v) in (int, float) and v >= 0
            and (not isinstance(v, float) or math.isfinite(v))}


def _model(init, final):
    for source in (final, init):
        name = source.get("model")
        if isinstance(name, str) and MODEL.fullmatch(name):
            return name
    return None


def _session(ids, requested):
    normalized = [_uuid(value) for value in ids]
    if not normalized or None in normalized:
        raise NativeError("parse_error")
    if any(value != normalized[0] for value in normalized) or (
            requested and normalized[0] != _uuid(requested)):
        raise NativeError("session_mismatch")
    return normalized[0]


def _claude_parts(events):
    inits = [e for e in events if e.get("type") == "system" and e.get("subtype") == "init"]
    final = events[-1]
    if len(inits) != 1:
        raise NativeError("parse_error")
    init = inits[0]
    if init.get("tools") != [] or init.get("mcp_servers") != [] or init.get("permissionMode") != "dontAsk":
        raise NativeError("unexpected_permissions")
    attempted = any(e.get("type") in ("tool_progress", "tool_use_summary") for e in events)
    for event in events[:-1]:
        if event.get("type") not in ("assistant", "user"):
            continue
        message = event.get("message", {})
        if not isinstance(message, dict):
            raise NativeError("parse_error")
        blocks = message.get("content", [])
        if isinstance(blocks, list):
            attempted |= any(isinstance(b, dict) and b.get("type") in ("tool_use", "tool_result")
                             for b in blocks)
    problem = "permission_denied" if final.get("permission_denials") else (
        "unexpected_permissions" if attempted else None)
    ids = [final.get("session_id")]
    ids.extend(e["session_id"] for e in events[:-1] if "session_id" in e)
    ok = final.get("subtype") == "success" and final.get("is_error") is False
    return init, final, ids, final.get("result"), ok, problem


def _agy_parts(events):
    inits = [e.get("init") for e in events if e["event"] == "init"]
    final = events[-1].get("result")
    if events[0]["event"] != "init" or len(inits) != 1 or not isinstance(inits[0], dict) or not isinstance(final, dict):
        raise NativeError("parse_error")
    init = inits[0]
    if not isinstance(init.get("tools"), list) or init.get("permission_mode") not in ("strict", "request-review"):
        raise NativeError("unexpected_permissions")
    ids = [final.get("conversation_id")]
    problem = None
    active_tools = set()
    for event in events[1:-1]:
        step = event.get("step_update")
        if not isinstance(step, dict):
            raise NativeError("parse_error")
        if "conversation_id" in step:
            ids.append(step["conversation_id"])
        tool = step.get("tool_info") or {}
        if not isinstance(tool, dict):
            raise NativeError("parse_error")
        if step.get("subagent_info"):
            raise NativeError("unexpected_permissions")
        error = tool.get("error")
        identifier = step.get("step_index")
        if not isinstance(identifier, int):
            identifier = step.get("tool_name")
        if not isinstance(identifier, (int, str)):
            identifier = None
        if error:
            active_tools.discard(identifier)
            reason = _reason(str(error))
            # A permission-denied tool is still an incomplete requested task.
            if problem not in ("unexpected_permissions", "tool_error"):
                problem = "permission_denied" if reason == "permission_denied" else "tool_error"
        elif step.get("tool_name") or tool or step.get("step_type") == "tool":
            if step.get("state") == "ACTIVE" and not tool.get("output"):
                active_tools.add(identifier)
            else:
                problem = "unexpected_permissions"
    if active_tools:
        problem = "unexpected_permissions"
    ok = final.get("status") == "SUCCESS" and not final.get("error")
    return init, final, ids, final.get("response"), ok, problem


def _parse(agent, process, result, requested):
    stderr = process.stderr.decode("utf-8", errors="replace").strip()
    # Authenticate/rate-limit failures can terminate before emitting an init.
    try:
        events = _events(process, agent)
        parts = _claude_parts if agent == "claude" else _agy_parts
        init, final, ids, reply, ok, problem = parts(events)
    except NativeError as exc:
        reason = _reason(stderr)
        if reason and exc.code == "parse_error":
            raise NativeError(reason) from exc
        # Claude may emit an error result without an init event.
        if exc.code == "parse_error" and "events" in locals():
            terminal = events[-1]
            if agent == "claude" and terminal.get("is_error") is True:
                raise NativeError(_reason(str(terminal.get("result"))) or "native_error") from exc
            if agent == "antigravity" and isinstance(terminal.get("result"), dict):
                final = terminal["result"]
                if final.get("status") == "ERROR":
                    raise NativeError(_reason(str(final.get("error"))) or "native_error") from exc
        raise

    result["session_id"] = _session(ids, requested)
    result["model"] = _model(init, final)
    result["usage"] = _usage(final.get("usage"))
    if problem == "unexpected_permissions":
        raise NativeError(problem)
    if process.returncode or not ok:
        reason = _reason(str(final.get("error") or reply or "")) or _reason(stderr)
        raise NativeError(reason or problem or "native_error")
    if not isinstance(reply, str) or not reply.strip():
        raise NativeError("parse_error")
    # Preserve a partial response for an explicitly denied tool operation.
    if problem:
        result["response"] = reply
        raise NativeError(problem)
    _check_stderr(stderr, result)
    result["response"] = reply
    result.update(success=True, status="completed")


def _progress(agent, on_event, requested=None):
    active = None

    def report(line):
        nonlocal active
        try:
            event = json.loads(line.decode("utf-8"))
        except (ValueError, UnicodeError):
            return
        if not isinstance(event, dict):
            return
        claude = agent == "claude"
        kind = event.get("type" if claude else "event")
        text = None
        if kind == "result":
            stage = "result_received"
        elif kind == "init" or (kind == "system" and event.get("subtype") == "init"):
            stage = "initialized"
            if claude:
                safe = (event.get("tools") == [] and event.get("mcp_servers") == []
                        and event.get("permissionMode") == "dontAsk")
                active = _uuid(event.get("session_id")) if safe else None
            else:
                init = event.get("init")
                safe = isinstance(init, dict) and init.get("permission_mode") == "strict"
                active = _uuid(event.get("conversation_id")) if safe else None
            if requested and active != _uuid(requested):
                active = None
        else:
            stage = "progress"
            if active and claude and kind == "stream_event" and event.get("session_id") == active:
                body = event.get("event")
                delta = body.get("delta") if isinstance(body, dict) else None
                if isinstance(delta, dict) and delta.get("type") == "text_delta":
                    text = delta.get("text")
            if active and not claude and kind == "step_update":
                step = event.get("step_update")
                if (isinstance(step, dict) and step.get("conversation_id") == active
                        and step.get("step_type") == "agent_response"):
                    text = step.get("text_delta")
        # Forward answer text only. Never forward thinking, tool I/O or native metadata.
        payload = {"agent": agent, "event": stage, "status": "running"}
        if isinstance(text, str) and text:
            payload.update(event="text_delta", text=text)
        on_event(payload)
    return report


def invoke(agent, cwd, prompt, *, mode="consult", session_id=None, native=False,
           model=None, effort=None, timeout=None, on_event=None, cancelled=None):
    """Send exactly one turn to a selected CLI and return a normalized result."""
    started = time.monotonic()
    result = _result(agent)
    try:
        if timeout is None and isinstance(agent, str):
            timeout = DEFAULT_TIMEOUTS.get(agent)
        _validate(agent, prompt, mode, session_id, native, model, effort, timeout)
        if cancelled is not None and cancelled():
            raise InterruptedError
        deadline = started + timeout
        path, help_text = _discover(agent, cwd, deadline, _required(agent, native, model, effort), cancelled)
        remaining = _remaining(deadline)
        argv, data = _command(agent, path, prompt, session_id, native, model, effort, remaining)
        if agent == "claude" and on_event and "--include-partial-messages" in help_text:
            argv.append("--include-partial-messages")
        if agent == "antigravity":
            result["warnings"].append(
                "Antigravity permission rules deny file, command, MCP and URL operations. "
                "Its tool inventory and full isolation have not been verified.")
            if native:
                result["warnings"].append(
                    "Antigravity chooses its own most recent native conversation without a verified project filter.")
        progress = _progress(agent, on_event, session_id) if on_event is not None else None
        process = run(argv, cwd, data, timeout=_remaining(deadline),
                      on_line=progress, cancelled=cancelled)
        result["exit_code"] = process.returncode
        _parse(agent, process, result, session_id)
    except NativeError as exc:
        _failure(result, exc)
    except TimeoutError:
        _failure(result, NativeError("timeout"))
    except InterruptedError:
        _failure(result, NativeError("cancelled"))
    except (OSError, UnicodeError):
        _failure(result, NativeError("launch_failed"))
    finally:
        result["duration_ms"] = round((time.monotonic() - started) * 1000)
    return result


def models(agent, cwd):
    """Return supported live model metadata without asking the model a question."""
    started = time.monotonic()
    result = _result(agent)
    result["items"] = []
    try:
        if agent not in PROGRAMS:
            raise NativeError("invalid_argument")
        if agent == "claude":
            raise NativeError("unsupported", "Claude Code has no verified complete model-list command. "
                              "Use an explicit model name or alias.")
        deadline = started + 30
        path, help_text = _discover(agent, cwd, deadline, {"--no-server"})
        if not re.search(r"(?m)^\s*models\s", help_text):
            raise NativeError("unsupported", "The Antigravity models command was not found.")
        process = run([path, "--no-server", "models"], cwd, timeout=_remaining(deadline))
        result["exit_code"] = process.returncode
        stderr = process.stderr.decode("utf-8").strip()
        if process.returncode or stderr not in ("", "Fetching available models..."):
            raise NativeError(_reason(stderr) or "native_error")
        items = []
        seen = set()
        for row in process.stdout.decode("utf-8").splitlines():
            if not row.strip():
                continue
            identifier, separator, name = row.partition("\t")
            if not separator or not MODEL.fullmatch(identifier) or not name.strip() or identifier in seen:
                raise NativeError("parse_error")
            seen.add(identifier)
            items.append({"id": identifier, "name": name.strip()})
        if not items:
            raise NativeError("parse_error")
        result.update(success=True, status="completed", items=items)
    except NativeError as exc:
        _failure(result, exc)
    except TimeoutError:
        _failure(result, NativeError("timeout"))
    except InterruptedError:
        _failure(result, NativeError("cancelled"))
    except OSError:
        _failure(result, NativeError("launch_failed"))
    except UnicodeError:
        _failure(result, NativeError("parse_error"))
    finally:
        result["duration_ms"] = round((time.monotonic() - started) * 1000)
    return result


def native_sessions(agent, cwd):
    """Only expose native records when the CLI can prove current project scope."""
    result = _result(agent)
    result["items"] = []
    if agent == "claude":
        error = NativeError("unsupported", "Claude's session list covers only background agents, "
                            "and general project-scoped native sessions are unavailable.")
    elif agent == "antigravity":
        error = NativeError("unsupported", "Antigravity's saved conversation list lacks project "
                            "scope. Use Agent Council's project-scoped sessions or an explicit native ID.")
    else:
        error = NativeError("invalid_argument")
    _failure(result, error)
    return result
