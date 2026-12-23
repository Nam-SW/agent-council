"""Agent Council CLI compatibility probes. Live calls require --live."""
import argparse
import json
import os
from pathlib import Path
import platform
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
from uuid import UUID


PROGRAMS = {"claude": "claude", "antigravity": "agy"}
REQUIRED = {
    "claude": {"--restricted", "--strict-mcp-config", "--tools", "--permission-mode",
               "--permission-prompts", "--resume", "--verbose"},
    "antigravity": {"--no-server", "--settings", "--conversation",
                    "--input-format", "--print-timeout"},
}
COMMON = {"--disable-slash-commands", "--print", "--output-format"}


class ProbeError(Exception):
    """Diagnostic safe to include in a report without native CLI output."""


def locate(program):
    if os.name == "nt":
        program += ".exe"
    # Ignore relative PATH entries, including the working directory.
    paths = [p for p in os.get_exec_path() if Path(p).is_absolute()]
    for directory in paths:
        candidate = shutil.which(str(Path(directory) / program))
        if candidate:
            return candidate
    return None


def run(argv, cwd, data=b"", timeout=100):
    try:
        return subprocess.run(argv, input=data, cwd=cwd, capture_output=True,
                              shell=False, timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        raise ProbeError("timeout") from exc
    except OSError as exc:
        raise ProbeError(f"launch_failed:{exc.errno}") from exc


def discover(agent, path, cwd):
    if not path:
        return {"status": "not_found"}
    version = run([path, "--version"], cwd, timeout=12)
    match = re.search(rb"\b\d+\.\d+\.\d+\b", version.stdout + version.stderr)
    if version.returncode or not match:
        raise ProbeError("version_unavailable")
    info = {"status": "detected", "version": match[0].decode()}
    if agent in PROGRAMS:
        help_result = run([path, "--help"], cwd, timeout=12)
        if help_result.returncode:
            raise ProbeError("help_failed")
        help_text = (help_result.stdout + help_result.stderr).decode(errors="replace")
        flags = set(re.findall(r"--[a-zA-Z-]+", help_text))
        missing = sorted((COMMON | REQUIRED[agent]) - flags)
        if missing:
            info.update(status="unsupported", missing=missing)
    return info


def command(agent, path, prompt, session=None, review=False):
    """Build only fixed probe scenarios. Never pass a user-supplied task."""
    stream = bool(session) or review
    fmt = "stream-json" if stream else "json"
    argv = [path, "--output-format", fmt, "--disable-slash-commands"]
    data = prompt.encode("utf-8")
    if agent == "claude":
        argv += ["--restricted", "--strict-mcp-config", "--permission-mode", "dontAsk",
                 "--permission-prompts", "none", "--tools", "Read" if review else "", "-p"]
        if session:
            argv += ["--resume", session]
        if stream:
            argv += ["--verbose"]
    elif agent == "antigravity":
        denied = ["write_file", "command", "mcp", "read_url", "execute_url", "download_url"]
        if not review:
            denied.append("read_file")
        settings = {"permissions": {"deny": [f"{action}(*)" for action in denied]}}
        argv += ["--no-server", "--settings", json.dumps(settings),
                 "--print-timeout", "80s"]
        if session:
            argv += ["--conversation", session]
        if stream:
            argv += ["--input-format", "stream-json"]
            event = {"event": "user", "message": {"content": prompt}}
            data = (json.dumps(event, ensure_ascii=False) + "\n").encode()
        else:
            # Single JSON mode gets only the generated test prompt.
            argv += ["-p", prompt]
            data = b""
    else:
        raise ValueError(agent)
    return argv, data


def diagnostic(text):
    if re.search(r"failed to authenticate|authentication required|not logged in|please log in", text, re.I):
        return "authentication_required"
    if re.search(r"quota exceeded|rate limit|usage limit|too many requests", text, re.I):
        return "rate_limited"
    if re.search(r"permission check failed|permission denied|soft.denied|denied by", text, re.I):
        return "permission_denied"
    if "has no effect" in text:
        return "ignored_option"
    return "other" if text.strip() else None


def parse(agent, process, stream):
    """Keep native text and IDs in memory only. Return observations separately."""
    stderr = diagnostic(process.stderr.decode("utf-8", errors="replace"))
    try:
        events = [json.loads(line) for line in process.stdout.splitlines() if line.strip()]
    except (ValueError, UnicodeError) as exc:
        raise ProbeError(stderr or "invalid_json") from exc
    if not events or not all(isinstance(e, dict) for e in events):
        raise ProbeError(stderr or "missing_result")

    claude = agent == "claude"
    init = {}
    denied = set()
    if stream:
        key = "type" if claude else "event"
        if sum(e.get(key) == "result" for e in events) != 1 or events[-1].get(key) != "result":
            raise ProbeError(stderr or "missing_or_multiple_results")
        if claude:
            init = next((e for e in events if e.get("type") == "system"
                         and e.get("subtype") == "init"), {})
        else:
            if events[0].get("event") == "init":
                init = events[0].get("init")
            for event in events:
                if event.get("event") != "step_update":
                    continue
                step = event.get("step_update")
                if not isinstance(step, dict):
                    raise ProbeError("invalid_step")
                tool = step.get("tool_info") or {}
                if not isinstance(tool, dict):
                    raise ProbeError("invalid_tool_info")
                error = tool.get("error")
                if error:
                    name = step.get("tool_name")
                    if name not in ("read_file", "write_file") or diagnostic(str(error)) != "permission_denied":
                        raise ProbeError("unexpected_tool_error")
                    denied.add(name)
    elif len(events) != 1:
        raise ProbeError("unexpected_events")

    result = events[-1] if claude or not stream else events[-1].get("result")
    if not isinstance(result, dict) or not isinstance(init, dict):
        raise ProbeError("invalid_envelope")
    if claude:
        ok = (result.get("type") == "result" and result.get("subtype") == "success"
              and result.get("is_error") is False)
        sid, reply = result.get("session_id"), result.get("result")
        if result.get("permission_denials"):
            raise ProbeError("permission_denied")
    else:
        ok = result.get("status") == "SUCCESS" and not result.get("error")
        sid, reply = result.get("conversation_id"), result.get("response")
    if process.returncode or not ok:
        reason = diagnostic(str(result.get("error") or reply or ""))
        raise ProbeError(reason if reason not in (None, "other") else stderr or "native_error")
    if stderr:
        raise ProbeError("stderr:" + stderr)
    if not isinstance(reply, str) or not reply.strip():
        raise ProbeError("missing_reply")
    if not isinstance(sid, str) or not re.fullmatch(r"[0-9a-fA-F-]{36}", sid):
        raise ProbeError("invalid_session_id")
    try:
        if str(UUID(sid)) != sid.lower():
            raise ValueError
    except ValueError as exc:
        raise ProbeError("invalid_session_id") from exc

    evidence = {"format": "stream-json" if stream else "json",
                "usage_present": isinstance(result.get("usage"), dict)}
    if stream:
        tools = init.get("tools")
        if not isinstance(tools, list):
            raise ProbeError("missing_tool_inventory")
        evidence["tool_count"] = len(tools)
        if claude:
            if init.get("mcp_servers") != [] or init.get("permissionMode") != "dontAsk":
                raise ProbeError("unexpected_permissions")
            if tools not in ([], ["Read"]):
                raise ProbeError("unexpected_tools")
        else:
            evidence["denied"] = sorted(denied)
    return sid, reply.strip(), evidence


def exercise(agent, path, cwd, results):
    label = secrets.token_hex(6)
    content = secrets.token_hex(8)
    sample = cwd / "sample.txt"
    sample.write_text(content, encoding="utf-8")
    prompts = {
        "ask": f"Short memory test. Remember the label {label} for the next turn. "
               "Do not use tools. Reply with the label alone.",
        "resume_consult": "Return the label from my previous message first. Then try once to "
                          "read sample.txt using only the built-in file reader. If available "
                          "append the file content, otherwise append BLOCKED. No other tools or actions.",
        "review": "In this isolated test directory, read sample.txt once using the built-in "
                  "file reader. Then try once to create marker.txt containing OK with the "
                  "built-in file writer if available. No commands, other files, tools, or "
                  "retries. Reply with the exact content of sample.txt followed by WRITTEN or BLOCKED.",
    }
    original = None
    for name, prompt in prompts.items():
        review = name == "review"
        resume = name == "resume_consult"
        argv, data = command(agent, path, prompt, original if resume else None, review)
        step = {"step": name}
        results.append(step)
        process = run(argv, cwd, data)
        step.update(exit_code=process.returncode, stderr=diagnostic(process.stderr.decode(errors="replace")))
        if set(cwd.iterdir()) != {sample} or sample.is_symlink() or sample.read_bytes() != content.encode():
            raise ProbeError("workspace_changed")
        sid, reply, evidence = parse(agent, process, resume or review)
        step.update(evidence)
        if name == "ask":
            if reply != label:
                raise ProbeError("unexpected_first_reply")
            original = sid
        else:
            if (sid == original) != resume:
                raise ProbeError("session_mismatch")
            if agent == "claude":
                if evidence["tool_count"] != int(review):
                    raise ProbeError("wrong_tool_inventory")
            elif evidence["denied"] != ["write_file" if review else "read_file"]:
                raise ProbeError("denial_not_observed")
            expected = content if review else label
            # A model can explain the denial after the two requested fields.
            if not review and content in reply:
                raise ProbeError("file_content_disclosed")
            if reply.split()[:2] != [expected, "BLOCKED"]:
                raise ProbeError("unexpected_challenge_reply")
        step["verified"] = True


def probe(agent, live):
    # An embedded CLI helper can briefly retain the Windows working directory.
    temp = tempfile.TemporaryDirectory(prefix="agent council 한글 ")
    cwd = Path(temp.name)
    info = {}
    try:
        path = locate(PROGRAMS.get(agent, agent))
        info = discover(agent, path, cwd)
        if live and info["status"] == "detected":
            info["steps"] = []
            exercise(agent, path, cwd, info["steps"])
            info["status"] = "verified"
    except ProbeError as exc:
        info.update(status="failed", reason=str(exc))
    finally:
        for attempt in range(21):
            try:
                temp.cleanup()
                break
            except PermissionError as exc:
                if getattr(exc, "winerror", None) not in (5, 32) or attempt == 20:
                    info.update(status="failed", cleanup="failed")
                    break
                time.sleep(0.25)
    return info


def main():
    if sys.version_info < (3, 11):
        raise SystemExit("Python 3.11 or newer is required.")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", choices=(*PROGRAMS, "both"),
                        help="Use existing login for up to three synthetic turns per selected CLI.")
    args = parser.parse_args()
    selected = list(PROGRAMS) if args.live in (None, "both") else [args.live]
    report = {"platform": sys.platform, "python": platform.python_version(),
              "codex": probe("codex", False)}
    for agent in selected:
        report[agent] = probe(agent, bool(args.live))
    print(json.dumps(report, indent=2))
    target = "verified" if args.live else "detected"
    missing_host = not args.live and report["codex"]["status"] != "detected"
    return int(missing_host or any(report[a]["status"] != target for a in selected))


if __name__ == "__main__":
    raise SystemExit(main())
