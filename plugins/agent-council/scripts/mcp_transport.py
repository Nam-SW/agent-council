"""Call an approved MCP tool directly through an isolated Codex app server."""

import json
import queue
import subprocess
import tempfile
import threading
import time

from . import process
from .errors import CouncilError
from .phase0 import locate


MAX_RESULT_BYTES = 64 * 1024
MAX_LINE_BYTES = 1024 * 1024
MAX_STREAM_BYTES = 4 * MAX_LINE_BYTES


def _error(message="The Codex MCP call failed."):
    return CouncilError("mcp_error", message)


def _exchange(child, cwd, server, tool, arguments):
    received = 0

    with child.stdin as stdin, child.stdout as stdout:
        def send(message):
            data = (json.dumps(message, allow_nan=False) + "\n").encode("utf-8")
            if len(data) > MAX_LINE_BYTES:
                raise _error("The MCP request exceeded the size limit.")
            stdin.write(data)
            stdin.flush()

        def request(identifier, method, params):
            nonlocal received
            send({"id": identifier, "method": method, "params": params})
            while True:
                line = stdout.readline(MAX_LINE_BYTES + 1)
                received += len(line)
                if len(line) > MAX_LINE_BYTES or received > MAX_STREAM_BYTES:
                    raise _error("The MCP response exceeded the size limit.")
                if not line or not line.endswith(b"\n"):
                    raise _error("The Codex MCP response was incomplete.")
                message = json.loads(line)
                if not isinstance(message, dict) or "error" in message:
                    raise _error()
                if "method" in message:
                    if "id" in message or "result" in message:
                        raise _error("The Codex app server made an unexpected request.")
                    if not isinstance(message["method"], str):
                        raise _error()
                    continue  # Notifications require no reply.
                if (type(message.get("id")) is not int or message["id"] != identifier
                        or not isinstance(message.get("result"), dict)):
                    raise _error("The Codex MCP response was invalid.")
                return message["result"]

        request(1, "initialize", {
            "clientInfo": {"name": "agent-council", "title": "Agent Council", "version": "1"},
            "capabilities": {"experimentalApi": True},
        })
        send({"method": "initialized", "params": {}})
        started = request(2, "thread/start", {
            "cwd": cwd, "ephemeral": True, "approvalPolicy": "never", "sandbox": "read-only",
        })
        thread = started.get("thread")
        if not isinstance(thread, dict) or not isinstance(thread.get("id"), str) or not thread["id"]:
            raise _error("The Codex app server did not create an ephemeral thread.")
        result = request(3, "mcpServer/tool/call", {
            "threadId": thread["id"], "server": server, "tool": tool, "arguments": arguments,
        })

    content = result.get("content")
    if result.get("isError", False) is not False or not isinstance(content, list) or not content:
        raise _error()
    texts = []
    for item in content:
        if (not isinstance(item, dict) or item.get("type") != "text"
                or not isinstance(item.get("text"), str)):
            raise _error("The MCP tool returned unsupported content.")
        texts.append(item["text"])
    output = "\n".join(texts)
    if len(output.encode("utf-8")) > MAX_RESULT_BYTES:
        raise _error("The MCP tool result exceeded the size limit.")
    return output


def call(server, tool, arguments, *, timeout, cancelled=None):
    """Return UTF-8 text from an MCP tool without starting a model turn."""
    if not 0 < timeout < float("inf"):
        raise TimeoutError("MCP call timed out.")
    deadline = time.monotonic() + timeout

    def remaining():
        if cancelled is not None and cancelled():
            raise InterruptedError("MCP call cancelled.")
        left = deadline - time.monotonic()
        if left <= 0:
            raise TimeoutError("MCP call timed out.")
        return left

    remaining()
    try:
        executable = locate("codex")
        if not executable:
            raise _error("The Codex executable was not found.")
        with tempfile.TemporaryDirectory() as cwd:
            remaining()
            child, job = process._start([executable, "app-server"], cwd)
            outcomes = queue.SimpleQueue()

            def exchange():
                try:
                    outcomes.put(_exchange(child, cwd, server, tool, arguments))
                except CouncilError as exc:
                    outcomes.put(exc)
                except (OSError, ValueError, TypeError, RecursionError):
                    outcomes.put(_error("The Codex MCP response was invalid."))

            def drain():
                # The app server's diagnostics may contain private data.
                with child.stderr as pipe:
                    try:
                        while pipe.read(65536):
                            pass
                    except OSError:
                        outcomes.put(_error())

            workers = [
                (threading.Thread(target=exchange, daemon=True), (child.stdin, child.stdout)),
                (threading.Thread(target=drain, daemon=True), (child.stderr,)),
            ]
            started = []
            try:
                for worker, pipes in workers:
                    worker.start()
                    started.append(worker)
                while True:
                    try:
                        outcome = outcomes.get(timeout=min(remaining(), process.POLL_INTERVAL))
                    except queue.Empty:
                        continue
                    remaining()
                    if isinstance(outcome, CouncilError):
                        raise outcome
                    return outcome
            finally:
                try:
                    process._stop(child, job)
                finally:
                    for worker, pipes in workers:
                        if worker in started:
                            worker.join(timeout=1)
                        else:
                            for pipe in pipes:
                                pipe.close()
    except (TimeoutError, InterruptedError):
        raise
    except (OSError, subprocess.SubprocessError, RuntimeError):
        raise _error() from None
