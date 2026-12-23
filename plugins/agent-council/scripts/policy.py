"""Strict local opt-in policy and atomic per-task autonomous call budgets."""

import os
from pathlib import Path
import subprocess
import tomllib

from scripts.errors import CouncilError
from scripts import session


MODES = {"consult", "review"}
FIELDS = {"root", "autonomous", "agents", "modes", "max_calls_per_task", "max_debate_rounds"}
MCP_APPS = {"siyuan", "github"}


def _directory(path: Path) -> Path:
    try:
        resolved = Path(path).resolve(strict=True)
        if not resolved.is_dir():
            raise ValueError("Not a directory")
        return resolved
    except (OSError, ValueError, RuntimeError) as exc:
        raise CouncilError("invalid_workspace", "Workspace must be an existing directory.") from exc


def _git_root(cwd: Path) -> Path | None:
    # An inherited Git override can select an unrelated repository. Discover
    # from the actual requested working directory instead.
    env = os.environ.copy()
    for name in ("GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_PREFIX", "GIT_CEILING_DIRECTORIES"):
        env.pop(name, None)
    executable = None
    for entry in os.get_exec_path(env):
        directory = Path(entry)
        if not directory.is_absolute():
            continue
        try:
            directory = directory.resolve(strict=True)
            if directory.is_relative_to(cwd):
                continue
            candidate = (directory / ("git.exe" if os.name == "nt" else "git")).resolve(strict=True)
            if candidate.is_file() and os.access(candidate, os.X_OK) and not candidate.is_relative_to(cwd):
                executable = candidate
                break
        except (OSError, RuntimeError, ValueError):
            continue
    if executable is None:
        return None
    try:
        result = subprocess.run([str(executable), "rev-parse", "--show-toplevel"], cwd=cwd, env=env,
                                capture_output=True, timeout=5, check=True)
        value = Path(result.stdout.decode("utf-8").rstrip("\r\n"))
        if not value.is_absolute():
            return None
        root = _directory(value)
        if cwd.is_relative_to(root):
            return root
    except (OSError, subprocess.SubprocessError, UnicodeError, CouncilError, ValueError):
        pass
    return None


def workspace(cwd: Path) -> Path:
    """Canonical project root if Git can establish one, otherwise the directory."""
    cwd = _directory(cwd)
    return _git_root(cwd) or cwd


def _invalid(reason):
    raise CouncilError("policy_denied", f"Invalid local policy: {reason}")


def _validate_projects(policy):
    if set(policy) != {"projects"} or not isinstance(policy["projects"], list):
        _invalid("expected a projects array")
    projects = []
    for entry in policy["projects"]:
        if isinstance(entry, dict) and set(entry) == {"root", "mcp"}:
            # MCP access does not imply permission to initiate model calls.
            entry = dict(entry, autonomous=False, agents=[], modes=[],
                         max_calls_per_task=0, max_debate_rounds=0)
        if not isinstance(entry, dict) or set(entry) - {"mcp"} != FIELDS:
            _invalid("unexpected or missing project fields")
        if "mcp" in entry:
            access = entry["mcp"]
            if (not isinstance(access, dict) or not set(access) <= MCP_APPS
                    or any(v not in ("isolated", "read-only", "read-write") for v in access.values())):
                _invalid("invalid MCP app or permission")
        if type(entry["autonomous"]) is not bool:
            _invalid("autonomous must be a boolean")
        path = entry["root"]
        if not isinstance(path, str) or not Path(path).is_absolute():
            _invalid("root must be an absolute path on this operating system")
        # Requiring a directory avoids accepting malformed paths and ensures
        # aliases and case variants are checked using the filesystem identity.
        try:
            path = _directory(Path(path))
            duplicate = any(path.samefile(project["root"]) for project in projects)
        except (CouncilError, OSError):
            _invalid("a registered root could not be resolved")
        if duplicate:
            _invalid("duplicate project roots")
        for key, allowed in (("agents", session.AGENTS), ("modes", MODES)):
            values = entry[key]
            if not isinstance(values, list) or any(type(value) is not str or value not in allowed for value in values):
                _invalid(f"unsupported {key}")
            if len(set(values)) != len(values):
                _invalid(f"duplicate {key}")
        for key in ("max_calls_per_task", "max_debate_rounds"):
            if type(entry[key]) is not int or not 0 <= entry[key] <= 2**63 - 1:
                _invalid(f"{key} must be a nonnegative integer")
        projects.append({**entry, "root": path})
    return projects


def _denied(reason, *, unregistered=False):
    return {"autonomous": False, "agents": [], "modes": [], "max_calls_per_task": 0,
            "max_debate_rounds": 0, "reason": reason, "mcp": None if unregistered else {}}


def show(root: Path) -> dict:
    """Inspect current policy without accessing an external agent or state DB."""
    root = _directory(root)
    path = session.home() / "policy.toml"
    try:
        with path.open("rb") as file:
            policy = tomllib.load(file)
    except FileNotFoundError:
        if path.is_symlink():
            return _denied("The local policy link is broken.")
        return _denied("No local policy file.", unregistered=True)
    except (OSError, ValueError, UnicodeError):
        return _denied("Local policy could not be read or parsed.")
    try:
        # An empty file and an explicit empty project array both mean opt-out.
        if not policy:
            return _denied("Workspace is not registered.", unregistered=True)
        projects = _validate_projects(policy)
        git_root = _git_root(root)
        if git_root is None or not root.samefile(git_root):
            return _denied("No confirmed Git workspace root.")
        for project in projects:
            if root.samefile(project["root"]):
                return {key: project[key] for key in FIELDS if key != "root"} | {
                    "mcp": project.get("mcp"),
                    "reason": None if project["autonomous"] else "Autonomy disabled for workspace."
                }
    except OSError:
        return _denied("Could not establish the Git workspace identity.")
    except CouncilError as exc:
        return _denied(exc.message)
    return _denied("Workspace is not registered.", unregistered=True)


def check_mcp(root, app, *, once, write):
    """A one-off read cannot override a configured restriction or a broken policy."""
    access = show(root)["mcp"]
    if access is None and once and not write and app in MCP_APPS:
        return
    level = (access or {}).get(app, "isolated")
    if level == "read-write" or (level == "read-only" and not write):
        return
    raise CouncilError("policy_denied", "MCP access is not authorized for this project and action.")


def _check(root, agents, mode, round_number):
    if (not isinstance(agents, list) or not agents
            or any(not isinstance(agent, str) or agent not in session.AGENTS for agent in agents)):
        raise CouncilError("invalid_input", "Expected at least one supported agent.")
    if type(round_number) is not int or round_number < 0:
        raise CouncilError("invalid_input", "Round number must be a nonnegative integer.")
    policy = show(root)
    if not policy["autonomous"]:
        raise CouncilError("policy_denied", policy["reason"])
    if mode not in policy["modes"] or any(agent not in policy["agents"] for agent in agents):
        raise CouncilError("policy_denied", "The requested mode or agent is not authorized for autonomy.")
    if round_number > policy["max_debate_rounds"]:
        raise CouncilError("budget_exhausted", "Autonomous debate round limit reached.")
    return policy


def check(root: Path, agents: list[str], mode: str, round_number=0, *, task_id=None) -> None:
    """Recheck current authorization immediately before an already-reserved call."""
    root = _directory(root)
    policy = _check(root, agents, mode, round_number)
    if task_id is not None:
        with session.database() as connection:
            row = connection.execute("SELECT calls_used, debate_rounds_used FROM budgets "
                                     "WHERE workspace = ? AND task_id = ?", (str(root), task_id)).fetchone()
        if row is None:
            raise CouncilError("policy_denied", "No autonomous budget reserved for this task.")
        if (row["calls_used"] > policy["max_calls_per_task"]
                or row["debate_rounds_used"] > policy["max_debate_rounds"]):
            raise CouncilError("budget_exhausted", "Reserved calls exceed the current autonomous budget.")


def reserve(root: Path, task_id: str, agents: list[str], mode: str, round_number=0) -> None:
    """Reserve an autonomous call or batch, atomically across all processes."""
    root = _directory(root)
    if not isinstance(task_id, str) or not task_id.strip():
        raise CouncilError("invalid_input", "Autonomous calls require a task ID.")
    with session.database() as connection:
        connection.execute("""
            CREATE TABLE IF NOT EXISTS budgets (
                workspace TEXT NOT NULL,
                task_id TEXT NOT NULL,
                calls_used INTEGER NOT NULL,
                debate_rounds_used INTEGER NOT NULL,
                PRIMARY KEY (workspace, task_id)
            )
        """)
        connection.execute("BEGIN IMMEDIATE")
        policy = _check(root, agents, mode, round_number)
        if round_number and (len(agents) != 2 or set(agents) != session.AGENTS):
            raise CouncilError("invalid_input", "Reserve both debate participants in one batch.")
        row = connection.execute("SELECT calls_used, debate_rounds_used FROM budgets "
                                 "WHERE workspace = ? AND task_id = ?", (str(root), task_id)).fetchone()
        calls_used, rounds_used = tuple(row) if row is not None else (0, 0)
        if round_number and round_number != rounds_used + 1:
            raise CouncilError("invalid_input", "Autonomous debate rounds must be reserved in sequence.")
        calls_used += len(agents)
        rounds_used += int(round_number > 0)
        if calls_used > policy["max_calls_per_task"]:
            raise CouncilError("budget_exhausted", "Autonomous call limit reached.")
        if rounds_used > policy["max_debate_rounds"]:
            raise CouncilError("budget_exhausted", "Autonomous debate round limit reached.")
        connection.execute("""
            INSERT INTO budgets (workspace, task_id, calls_used, debate_rounds_used) VALUES (?, ?, ?, ?)
            ON CONFLICT (workspace, task_id) DO UPDATE SET
                calls_used = excluded.calls_used,
                debate_rounds_used = excluded.debate_rounds_used
            """, (str(root), task_id, calls_used, rounds_used))
