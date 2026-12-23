import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from scripts.errors import CouncilError
from scripts import policy


def initialize(root):
    root.mkdir(parents=True)
    result = subprocess.run(["git", "init", "-q", str(root)], capture_output=True)
    if result.returncode:
        raise RuntimeError(result.stderr.decode("utf-8", errors="replace"))
    return root.resolve()


class PolicyTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        base = Path(self.temp.name)
        self.home = base / "agent state"
        self.home.mkdir()
        self.root = initialize(base / "저장소 A")
        self.other = initialize(base / "저장소 B")
        self.path = self.home / "policy.toml"
        mocked_home = patch("scripts.session.home", return_value=self.home)
        mocked_home.start()
        self.addCleanup(mocked_home.stop)

    def entry(self, root=None, calls=2, rounds=0, autonomous=True):
        return f"""[[projects]]
root = {json.dumps(str(root or self.root), ensure_ascii=False)}
autonomous = {str(autonomous).lower()}
agents = ["claude", "antigravity"]
modes = ["consult", "review"]
max_calls_per_task = {calls}
max_debate_rounds = {rounds}
"""

    def configure(self, **kwargs):
        self.path.write_text(self.entry(**kwargs), encoding="utf-8")

    def assert_code(self, code, callable, *args, **kwargs):
        with self.assertRaises(CouncilError) as error:
            callable(*args, **kwargs)
        self.assertEqual(error.exception.code, code)

    def test_missing_registration_and_non_git(self):
        self.assertFalse(policy.show(self.root)["autonomous"])
        self.assertFalse((self.home / "state.sqlite3").exists())
        self.configure()
        self.assertTrue(policy.show(self.root)["autonomous"])
        self.assertFalse(policy.show(self.other)["autonomous"])
        nongit = self.home.resolve()
        self.configure(root=nongit)
        self.assertEqual(policy.workspace(nongit), nongit)
        self.assertFalse(policy.show(nongit)["autonomous"])

    def test_root_discovery_and_nested_repository(self):
        self.configure()
        sub = self.root / "nested folder"
        sub.mkdir()
        self.assertEqual(policy.workspace(sub), self.root)
        nested = initialize(sub / "own repository")
        self.assertEqual(policy.workspace(nested), nested)
        self.assertFalse(policy.show(nested)["autonomous"])
        env = dict(os.environ) | {"GIT_DIR": str(self.other / ".git"), "GIT_WORK_TREE": str(self.other)}
        with patch("scripts.policy.os.environ", env):
            self.assertEqual(policy.workspace(sub), self.root)

    def test_disallowed_and_duplicate_entries_fail_closed(self):
        entry = self.entry()
        cases = ["invalid toml", entry + entry, entry.replace("max_calls_per_task = 2", "max_calls_per_task = true"),
                 entry.replace('"review"', '"develop"'), entry.replace("autonomous = true", 'autonomous = "true"'),
                 entry.replace("autonomous = true", "autonomous = false"), entry.replace("root = ", "unique = "),
                 entry.replace('"claude", "antigravity"', '"claude", "claude"'),
                 entry.replace("max_debate_rounds = 0", "max_debate_rounds = -1")]
        for invalid in cases:
            with self.subTest(policy=invalid):
                self.path.write_text(invalid, encoding="utf-8")
                self.assertFalse(policy.show(self.root)["autonomous"])
                self.assert_code("policy_denied", policy.reserve, self.root, "task", ["claude"], "consult")

    def test_samefile_aliases_are_not_separate_registrations(self):
        alias = self.root.parent / "alias"
        try:
            alias.symlink_to(self.root, target_is_directory=True)
        except OSError:
            alias = self.root.with_name(self.root.name.swapcase())
            if not alias.exists() or not alias.samefile(self.root):
                self.skipTest("Filesystem does not permit an alternate spelling or directory symlink")
        self.path.write_text(self.entry() + self.entry(root=alias), encoding="utf-8")
        self.assertFalse(policy.show(self.root)["autonomous"])
        self.assertIn("duplicate", policy.show(self.root)["reason"])

    def test_worktree_has_distinct_policy_root(self):
        self.configure()
        worktree = self.root.parent / "separate worktree"
        subprocess.run(["git", "-C", str(self.root), "-c", "user.name=Test", "-c",
                        "user.email=test@example.com", "commit", "--allow-empty", "-qm", "test"],
                       check=True, capture_output=True)
        subprocess.run(["git", "-C", str(self.root), "worktree", "add", "--detach", str(worktree)],
                       check=True, capture_output=True)
        self.assertEqual(policy.workspace(worktree), worktree.resolve())
        self.assertFalse(policy.show(worktree)["autonomous"])

    def test_budget_rechecked_and_scoped_by_task_and_project(self):
        self.path.write_text(self.entry() + self.entry(root=self.other), encoding="utf-8")
        policy.reserve(self.root, "one", ["claude", "antigravity"], "consult")
        self.assert_code("budget_exhausted", policy.reserve, self.root, "one", ["claude"], "review")
        policy.reserve(self.root, "two", ["claude"], "consult")
        policy.reserve(self.other, "one", ["claude"], "consult")
        self.assert_code("policy_denied", policy.reserve, self.root, "two", ["claude"], "develop")
        self.configure(calls=1)
        self.assert_code("budget_exhausted", policy.check, self.root, ["claude"], "consult", task_id="one")
        policy.check(self.root, ["claude"], "consult", task_id="two")
        self.configure(autonomous=False)
        self.assert_code("policy_denied", policy.check, self.root, ["claude"], "consult", task_id="two")

    def test_paired_debate_budget_is_atomic(self):
        self.configure(calls=4, rounds=1)
        policy.reserve(self.root, "debate", ["claude", "antigravity"], "consult")
        self.assert_code("invalid_input", policy.reserve, self.root, "debate", ["claude"], "review", 1)
        policy.reserve(self.root, "debate", ["claude", "antigravity"], "review", 1)
        policy.check(self.root, ["claude"], "review", 1, task_id="debate")
        self.assert_code("budget_exhausted", policy.reserve, self.root, "debate", ["claude", "antigravity"], "review", 2)
        self.configure(calls=1, rounds=1)
        self.assert_code("budget_exhausted", policy.reserve, self.root, "new", ["claude", "antigravity"], "review", 1)
        policy.reserve(self.root, "new", ["claude"], "review")

    def test_debate_round_numbers_cannot_repeat_or_skip(self):
        self.configure(calls=8, rounds=3)
        pair = ["claude", "antigravity"]
        self.assert_code("invalid_input", policy.reserve, self.root, "debate", pair, "review", 2)
        policy.reserve(self.root, "debate", pair, "review", 1)
        self.assert_code("invalid_input", policy.reserve, self.root, "debate", pair, "review", 1)
        self.assert_code("invalid_input", policy.reserve, self.root, "debate", pair, "review", 3)
        policy.reserve(self.root, "debate", pair, "review", 2)

    def test_git_detection_ignores_relative_and_current_directory_path(self):
        with patch("scripts.policy.os.get_exec_path", return_value=[".", str(self.root), "relative"]):
            self.assertEqual(policy.workspace(self.root), self.root)
            self.assertFalse(policy.show(self.root)["autonomous"])

    def test_simultaneous_reservations_across_processes(self):
        self.configure(calls=1)
        code = """
import sys
from pathlib import Path
from unittest.mock import patch
from scripts.errors import CouncilError
from scripts.policy import reserve
with patch('scripts.session.home', return_value=Path(sys.argv[1])):
    try:
        reserve(Path(sys.argv[2]), 'shared', ['claude'], 'consult')
        print('ok')
    except CouncilError as error:
        print(error.code)
"""
        processes = [subprocess.Popen([sys.executable, "-c", code, str(self.home), str(self.root)],
                                      stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                     for _ in range(2)]
        results = []
        try:
            for process in processes:
                output, error = process.communicate(timeout=30)
                self.assertEqual(process.returncode, 0, error)
                results.append(output.strip())
        finally:
            for process in processes:
                if process.poll() is None:
                    process.kill()
                    process.communicate()
        self.assertCountEqual(results, ["ok", "budget_exhausted"])


if __name__ == "__main__":
    unittest.main()
