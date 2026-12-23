"""One-shot background workers with private, expiring result storage."""

from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import threading
import time
import uuid

from scripts.errors import CouncilError


PLUGIN_ROOT = Path(__file__).resolve().parent.parent
RETENTION_SECONDS = 24 * 60 * 60
START_TIMEOUT = 60
ACTIVE = {"queued", "running"}
TERMINAL = {"completed", "partial", "blocked", "failed", "timed_out", "cancelled"}


def _root(root):
    root = Path(root)
    try:
        if root.is_absolute() and root.is_dir():
            return root.resolve(strict=True)
    except OSError:
        pass
    raise CouncilError("invalid_project", "Background jobs require an existing absolute project path.")


def _directory():
    parent = Path.home() / ".agent-council"
    jobs = parent / "jobs"
    for directory in (parent, jobs):
        if directory.is_symlink():
            raise CouncilError("job_storage_error", "Unexpected symbolic link in job storage.")
        directory.mkdir(mode=0o700, exist_ok=True)
    if os.name != "nt":
        jobs.chmod(0o700)
    return jobs


def _write(path, value):
    fd, temporary = tempfile.mkstemp(dir=path.parent, prefix=".tmp-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as file:
            json.dump(value, file, ensure_ascii=False)
        for attempt in range(21):
            try:
                os.replace(temporary, path)
                return
            except PermissionError as exc:
                if os.name != "nt" or getattr(exc, "winerror", None) not in (None, 5, 32) or attempt == 20:
                    raise
                time.sleep(0.01)
    finally:
        Path(temporary).unlink(missing_ok=True)


def _read(path):
    for attempt in range(21):
        try:
            with path.open(encoding="utf-8") as file:
                value = json.load(file)
            break
        except PermissionError as exc:
            if os.name != "nt" or getattr(exc, "winerror", None) not in (None, 5, 32) or attempt == 20:
                raise
            time.sleep(0.01)
    if not isinstance(value, dict):
        raise ValueError("Invalid job record")
    return value


@contextmanager
def _lease(path):
    """Try to hold the worker's advisory lock, which the OS releases on exit."""
    with path.open("a+b") as file:
        file.seek(0)
        if os.name == "nt":
            import msvcrt
            lock = lambda: msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
            unlock = lambda: msvcrt.locking(file.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            lock = lambda: fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
            unlock = lambda: fcntl.flock(file, fcntl.LOCK_UN)
        try:
            lock()
        except OSError:
            yield False
        else:
            try:
                yield True
            finally:
                file.seek(0)
                unlock()


def _error(code, message, status="failed"):
    return {"success": False, "status": status, "error": {"code": code, "message": message}}


def _finish(job, record, result):
    status = result.get("status")
    if status not in TERMINAL:
        status = "completed" if result.get("success") is True else "failed"
    _write(job / "result.json", result)
    record.update(status=status, finished_at=time.time(),
                  expires_at=time.time() + RETENTION_SECONDS)
    _write(job / "status.json", record)
    return record


def _load(job):
    if job.is_symlink():
        raise CouncilError("job_not_found", "Background job not found.")
    try:
        record = _read(job / "status.json")
    except FileNotFoundError as exc:
        raise CouncilError("job_not_found", "Background job not found or expired.") from exc
    except (ValueError, OSError) as exc:
        raise CouncilError("job_storage_error", "Background job metadata is unavailable.") from exc
    if record.get("job_id") != job.name or record.get("status") not in ACTIVE | TERMINAL:
        raise CouncilError("job_storage_error", "Invalid background job metadata.")
    return record


def _refresh(job, record):
    if record["status"] == "running" or (
            record["status"] == "queued" and time.time() - record["created_at"] > START_TIMEOUT):
        with _lease(job / "worker.lock") as acquired:
            if acquired:
                record = _load(job)
                if record["status"] in ACTIVE:
                    try:
                        result = _read(job / "result.json")
                    except (OSError, ValueError):
                        result = _error("worker_lost", "Background worker exited unexpectedly.")
                    return _finish(job, record, result)
    return record


def _cleanup(jobs):
    # Remove only our known files from terminal, expired jobs. No recursive deletion.
    for job in jobs.iterdir():
        if not re.fullmatch(r"[0-9a-f]{32}", job.name) or job.is_symlink() or not job.is_dir():
            continue
        try:
            record = _refresh(job, _load(job))
            if record["status"] not in TERMINAL or record["expires_at"] > time.time():
                continue
            with _lease(job / "worker.lock") as acquired:
                if not acquired:
                    continue
                for name in ("result.json", "status.json", "cancel"):
                    (job / name).unlink(missing_ok=True)
                for path in job.glob(".tmp-*"):
                    path.unlink(missing_ok=True)
            (job / "worker.lock").unlink(missing_ok=True)
            job.rmdir()
        except (CouncilError, OSError, KeyError, TypeError):
            continue


def submit(root, argv, data):
    """Start a detached worker and transfer its command and prompt over a pipe."""
    root = _root(root)
    if not isinstance(argv, list) or not all(isinstance(arg, str) for arg in argv) or not isinstance(data, bytes):
        raise CouncilError("invalid_job_input", "Invalid background command or prompt input.")
    header = json.dumps({"argv": argv, "size": len(data)}, ensure_ascii=False).encode("utf-8") + b"\n"
    jobs = _directory()
    _cleanup(jobs)
    job = jobs / uuid.uuid4().hex
    job.mkdir(mode=0o700)
    record = {"job_id": job.name, "root": str(root), "status": "queued",
              "created_at": time.time(), "expires_at": None}
    _write(job / "status.json", record)
    options = {"creationflags": subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP} \
        if os.name == "nt" else {"start_new_session": True}
    process = None
    try:
        process = subprocess.Popen([sys.executable, "-m", "scripts.jobs", "--worker", job.name],
                                   cwd=PLUGIN_ROOT, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                   stderr=subprocess.DEVNULL, close_fds=True, **options)
        with process.stdin as pipe:
            pipe.write(header)
            pipe.write(data)
            pipe.flush()
    except (OSError, ValueError, TypeError) as exc:
        # The worker checks the exact payload length before executing a command.
        if process is not None:
            threading.Thread(target=process.wait, daemon=True).start()
        _finish(job, record, _error("job_launch_failed", "Could not transfer input to the background worker."))
        raise CouncilError("job_launch_failed", "Could not start the background worker.") from exc
    threading.Thread(target=process.wait, daemon=True).start()
    return _load(job)


def manage(root, action, job_id):
    root = _root(root)
    if not isinstance(job_id, str) or not re.fullmatch(r"[0-9a-f]{32}", job_id):
        raise CouncilError("invalid_job_id", "Background job ID must be a 32-character lowercase hexadecimal string.")
    if action not in {"status", "cancel", "result"}:
        raise CouncilError("invalid_job_action", "Unsupported background job action.")
    jobs = _directory()
    _cleanup(jobs)
    job = jobs / job_id
    record = _load(job)
    try:
        same_root = root.samefile(record["root"])
    except (OSError, KeyError, TypeError):
        same_root = False
    if not same_root:
        raise CouncilError("job_scope_mismatch", "Background job belongs to a different project.")
    record = _refresh(job, record)
    if record["status"] in TERMINAL and record["expires_at"] <= time.time():
        raise CouncilError("job_not_found", "Background job not found or expired.")
    if action == "result":
        if record["status"] in ACTIVE:
            raise CouncilError("job_not_ready", "Background job has not finished.")
        try:
            return dict(record, result=_read(job / "result.json"))
        except (OSError, ValueError) as exc:
            raise CouncilError("job_storage_error", "Background result is unavailable.") from exc
    requested = job / "cancel"
    if action == "cancel" and record["status"] in ACTIVE:
        requested.touch(mode=0o600, exist_ok=True)
    return dict(record, cancel_requested=requested.exists())


def _worker(job_id, stream):
    if not re.fullmatch(r"[0-9a-f]{32}", job_id):
        return
    job = _directory() / job_id
    record = _load(job)
    with _lease(job / "worker.lock") as acquired:
        if not acquired or _load(job)["status"] != "queued":
            return
        try:
            root = _root(record["root"])
            header = json.loads(stream.readline())
            argv, size = header["argv"], header["size"]
            if not isinstance(argv, list) or not all(isinstance(arg, str) for arg in argv):
                raise ValueError("Invalid background arguments")
            if type(size) is not int or size < 0:
                raise ValueError("Invalid background input length")
            data = stream.read(size)
            if len(data) != size or stream.read(1):
                raise ValueError("Incomplete or oversized background input")
            record.update(status="running", started_at=time.time())
            _write(job / "status.json", record)
            cancelled = (job / "cancel").exists
            if cancelled():
                raise InterruptedError
            os.chdir(root)
            from scripts.main import execute
            result = execute(argv, data, cancelled=cancelled)
            if not isinstance(result, dict):
                raise ValueError("Invalid background result")
        except CouncilError as exc:
            result = _error(exc.code, exc.message)
        except InterruptedError:
            result = _error("cancelled", "Background job was cancelled.", "cancelled")
        except TimeoutError:
            result = _error("timeout", "Background job timed out.", "timed_out")
        except Exception:
            result = _error("worker_failed", "Background worker could not complete the job.")
        if os.name == "nt":
            # The one-shot worker must release its Windows cwd handle before
            # reporting completion, even if a cancelled task is still unwinding.
            os.chdir(sys.base_prefix)
        _finish(job, record, result)


if __name__ == "__main__" and len(sys.argv) == 3 and sys.argv[1] == "--worker":
    _worker(sys.argv[2], sys.stdin.buffer)
