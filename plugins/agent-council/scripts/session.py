"""Project-scoped session metadata and process-safe native session locks."""

from contextlib import contextmanager, ExitStack
from hashlib import sha256
import os
from pathlib import Path
import sqlite3
import stat
import time

from scripts.errors import CouncilError


AGENTS = {"claude", "antigravity"}
PROPOSAL_FAILED = "proposal_failed"


def home() -> Path:
    return Path.home() / ".agent-council"


def _private_file(path):
    """A home created earlier for config.toml may allow other users to traverse it."""
    parent = path.parent.lstat()
    if (not stat.S_ISDIR(parent.st_mode) or parent.st_uid != os.geteuid() or parent.st_mode & 0o022):
        raise CouncilError("state_error", "Group chat requires a private, user-owned Agent Council directory.")
    fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_nlink != 1:
            raise CouncilError("state_error", "Group chat requires an unlinked, user-owned database.")
        if info.st_mode & 0o077:
            os.fchmod(fd, 0o600)
            if os.fstat(fd).st_mode & 0o077:
                raise CouncilError("state_error", "Cannot restrict access to the group chat database.")
    finally:
        os.close(fd)


@contextmanager
def database(*, private=False):
    """Open the local database and close the connection on every exit."""
    try:
        directory = home()
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        path = directory / "state.sqlite3"
        if private and os.name == "posix":
            _private_file(path)
        connection = sqlite3.connect(path, timeout=10)
    except (OSError, sqlite3.Error) as exc:
        raise CouncilError("state_error", "Could not open the local council database.") from exc
    try:
        connection.row_factory = sqlite3.Row
        with connection:
            yield connection
    except sqlite3.Error as exc:
        raise CouncilError("state_error", "Local council database operation failed.") from exc
    finally:
        connection.close()


def _identity(agent: str, session_id: str, native: bool = False) -> None:
    if agent not in AGENTS:
        raise CouncilError("invalid_input", "Unknown session agent.")
    if not isinstance(session_id, str) or not session_id.strip() or (session_id == "*" and not native):
        raise CouncilError("invalid_input", "Invalid session ID.")


@contextmanager
def _windows_lock(file, exclusive):
    import ctypes
    from ctypes import wintypes
    import msvcrt

    class Overlapped(ctypes.Structure):
        _fields_ = [
            ("Internal", ctypes.c_size_t), ("InternalHigh", ctypes.c_size_t),
            ("Offset", wintypes.DWORD), ("OffsetHigh", wintypes.DWORD),
            ("hEvent", wintypes.HANDLE),
        ]

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    lock = kernel.LockFileEx
    lock.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD,
                     wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(Overlapped)]
    lock.restype = wintypes.BOOL
    unlock = kernel.UnlockFileEx
    unlock.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD,
                       wintypes.DWORD, ctypes.POINTER(Overlapped)]
    unlock.restype = wintypes.BOOL
    handle = msvcrt.get_osfhandle(file.fileno())
    overlapped = Overlapped()
    flags = 1 | (2 if exclusive else 0)  # FAIL_IMMEDIATELY, EXCLUSIVE_LOCK
    if not lock(handle, flags, 0, 1, 0, ctypes.byref(overlapped)):
        error = ctypes.get_last_error()
        if error == 33:  # ERROR_LOCK_VIOLATION
            raise CouncilError("session_busy", "The native session is in use.")
        raise ctypes.WinError(error)
    try:
        yield
    finally:
        unlock(handle, 0, 1, 0, ctypes.byref(overlapped))


@contextmanager
def _unix_lock(file, exclusive):
    import fcntl

    flags = fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH
    try:
        fcntl.flock(file.fileno(), flags | fcntl.LOCK_NB)
    except BlockingIOError as exc:
        raise CouncilError("session_busy", "The native session is in use.") from exc
    try:
        yield
    finally:
        fcntl.flock(file.fileno(), fcntl.LOCK_UN)


@contextmanager
def _file_lock(name, *, exclusive):
    # Never unlink these empty files: another process could still have them open.
    # Kernel-held locks disappear even if a process is terminated unexpectedly.
    with ExitStack() as stack:
        try:
            directory = home() / "locks"
            directory.mkdir(mode=0o700, parents=True, exist_ok=True)
            file = stack.enter_context((directory / name).open("a+b"))
            native_lock = _windows_lock if os.name == "nt" else _unix_lock
            stack.enter_context(native_lock(file, exclusive))
        except OSError as exc:
            raise CouncilError("state_error", "Could not access the local session lock.") from exc
        yield


class State:
    def __init__(self, root: Path):
        self.workspace = str(root.resolve(strict=True))
        with database() as connection:
            # Serialize the schema check and migration across concurrent callers.
            connection.executescript("""
                BEGIN IMMEDIATE;
                CREATE TABLE IF NOT EXISTS sessions (
                    agent TEXT NOT NULL,
                    session_id TEXT NOT NULL,
                    workspace TEXT NOT NULL,
                    model TEXT,
                    requested_model TEXT,
                    model_source TEXT,
                    title TEXT,
                    council_id TEXT,
                    mode TEXT NOT NULL,
                    created_at INTEGER NOT NULL,
                    updated_at INTEGER NOT NULL,
                    PRIMARY KEY (agent, session_id)
                );
                CREATE INDEX IF NOT EXISTS sessions_workspace
                    ON sessions (workspace, agent, council_id, updated_at);
                CREATE TABLE IF NOT EXISTS runs (
                    id INTEGER PRIMARY KEY,
                    workspace TEXT NOT NULL,
                    agent TEXT NOT NULL,
                    session_id TEXT,
                    model TEXT,
                    requested_model TEXT,
                    model_source TEXT,
                    title TEXT,
                    council_id TEXT,
                    task_id TEXT,
                    run_id TEXT,
                    mode TEXT NOT NULL,
                    status TEXT NOT NULL,
                    error_code TEXT,
                    duration_ms INTEGER,
                    created_at INTEGER NOT NULL,
                    UNIQUE (workspace, run_id)
                );
                CREATE INDEX IF NOT EXISTS runs_workspace
                    ON runs (workspace, agent, session_id, council_id, created_at);
            """)
            for table in ("sessions", "runs"):
                columns = {row["name"] for row in connection.execute(f"PRAGMA table_info({table})")}
                for column in ("requested_model", "model_source"):
                    if column not in columns:
                        connection.execute(f"ALTER TABLE {table} ADD COLUMN {column} TEXT")

    def _find(self, connection, agent, session_id):
        row = connection.execute(
            "SELECT * FROM sessions WHERE agent = ? AND session_id = ?", (agent, session_id)
        ).fetchone()
        if row is not None and row["workspace"] != self.workspace:
            raise CouncilError("session_workspace_mismatch",
                               "The native session belongs to another workspace.")
        return dict(row) if row is not None else None

    def ensure_resumable(self, agent, session_id):
        """Return a known local session, or None for an explicit unregistered ID."""
        _identity(agent, session_id)
        with database() as connection:
            return self._find(connection, agent, session_id)

    def save(self, agent, session_id, *, model=None, requested_model=None, model_source=None,
             title=None, council_id=None, mode="consult"):
        _identity(agent, session_id)
        with database() as connection:
            connection.execute("BEGIN IMMEDIATE")
            existing = self._find(connection, agent, session_id)
            if (existing and existing["council_id"] is not None
                    and council_id is not None and existing["council_id"] != council_id):
                raise CouncilError("session_council_mismatch", "The session belongs to another council.")
            if council_id is not None:
                linked = connection.execute("""
                    SELECT session_id FROM sessions WHERE workspace = ? AND agent = ?
                        AND council_id = ? AND session_id != ?
                    """, (self.workspace, agent, council_id, session_id)).fetchone()
                if linked is not None:
                    raise CouncilError("session_council_mismatch", "The council already has a session for this agent.")
            if existing and mode == PROPOSAL_FAILED:
                return
            # Metadata-only edits preserve the last invocation. A new invocation
            # supplies a source even when the CLI omits its model.
            if existing and model is None and requested_model is None and model_source is None:
                model = existing["model"]
                requested_model = existing["requested_model"]
                model_source = existing["model_source"]
            now = time.time_ns()
            connection.execute("""
                INSERT INTO sessions (agent, session_id, workspace, model, requested_model, model_source,
                                      title, council_id, mode, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (agent, session_id) DO UPDATE SET
                    model = excluded.model,
                    requested_model = excluded.requested_model,
                    model_source = excluded.model_source,
                    title = COALESCE(excluded.title, sessions.title),
                    council_id = COALESCE(excluded.council_id, sessions.council_id),
                    mode = excluded.mode,
                    updated_at = excluded.updated_at
                """, (agent, session_id, self.workspace, model, requested_model, model_source,
                      title, council_id, mode, now, now))

    def sessions(self, agent=None, query=None, council_id=None):
        with database() as connection:
            rows = connection.execute("""
                SELECT * FROM sessions WHERE workspace = ?
                    AND (? IS NULL OR agent = ?)
                    AND (? IS NULL OR council_id = ?)
                ORDER BY updated_at DESC, rowid DESC
                """, (self.workspace, agent, agent, council_id, council_id)).fetchall()
        results = [dict(row) for row in rows]
        if query:
            query = query.casefold()
            fields = ("title", "council_id", "session_id", "model", "requested_model")
            results = [row for row in results
                       if any(query in (row[field] or "").casefold() for field in fields)]
        return results

    def latest(self, agent, council_id=None):
        return next((row["session_id"] for row in self.sessions(agent, council_id=council_id)
                     if row["mode"] != PROPOSAL_FAILED), None)

    def record(self, agent, *, session_id=None, model=None, requested_model=None, model_source=None,
               title=None, council_id=None, task_id=None, run_id=None, mode="consult",
               status="completed", error_code=None, duration_ms=None):
        """Save per-call status only. Prompt and response bodies stay with the native CLI."""
        with database() as connection:
            connection.execute("""
                INSERT INTO runs (workspace, agent, session_id, model, requested_model, model_source,
                                  title, council_id, task_id, run_id, mode, status, error_code,
                                  duration_ms, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (workspace, run_id) DO UPDATE SET
                    session_id = COALESCE(excluded.session_id, runs.session_id),
                    model = COALESCE(excluded.model, runs.model),
                    requested_model = COALESCE(excluded.requested_model, runs.requested_model),
                    model_source = COALESCE(excluded.model_source, runs.model_source),
                    status = excluded.status,
                    error_code = excluded.error_code,
                    duration_ms = excluded.duration_ms
                """, (self.workspace, agent, session_id, model, requested_model, model_source,
                      title, council_id, task_id, run_id, mode, status, error_code, duration_ms,
                      time.time_ns()))

    def history(self, agent=None, session_id=None, council_id=None):
        with database() as connection:
            rows = connection.execute("""
                SELECT * FROM runs WHERE workspace = ?
                    AND (? IS NULL OR agent = ?)
                    AND (? IS NULL OR session_id = ?)
                    AND (? IS NULL OR council_id = ?)
                ORDER BY created_at DESC, id DESC
                """, (self.workspace, agent, agent, session_id, session_id, council_id, council_id))
            return [dict(row) for row in rows]

    @contextmanager
    def lock(self, agent, session_id):
        _identity(agent, session_id, native=True)
        # A native recent-session call cannot identify its target up front. It
        # exclusively holds the agent gate; known IDs each hold a shared gate
        # plus their own exclusive lock. Neither scope depends on the project.
        with _file_lock(f"{agent}.gate", exclusive=session_id == "*"):
            if session_id == "*":
                yield
            else:
                digest = sha256(session_id.encode("utf-8")).hexdigest()
                with _file_lock(f"{agent}-{digest}.lock", exclusive=True):
                    # The ID may have been linked to another workspace after
                    # a caller initially resolved its intended target.
                    self.ensure_resumable(agent, session_id)
                    yield
