from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from scripts.errors import CouncilError
from scripts.session import State


class SessionTests(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        base = Path(self.temp.name)
        self.home = base / "state"
        self.root = base / "고유 작업 폴더"
        self.other = base / "other workspace"
        self.root.mkdir()
        self.other.mkdir()
        mocked_home = patch("scripts.session.home", return_value=self.home)
        mocked_home.start()
        self.addCleanup(mocked_home.stop)
        self.state = State(self.root)
        self.foreign = State(self.other)

    def test_search_and_workspace_scoped_continuation(self):
        self.state.save("claude", "first", council_id="c-1", title="결제 설계", model="model-a")
        self.state.save("antigravity", "other-agent", council_id="c-1", title="결제 설계")
        self.state.save("claude", "second", council_id="c-2", title="Authentication")
        self.foreign.save("claude", "elsewhere", council_id="c-1", title="결제 설계")
        self.assertEqual(self.state.latest("claude"), "second")
        self.assertEqual(self.state.latest("claude", "c-1"), "first")
        self.assertIsNone(self.state.latest("claude", "not-found"))
        self.assertEqual(self.foreign.latest("claude"), "elsewhere")
        self.assertCountEqual([record["session_id"] for record in self.state.sessions(query="결제")],
                              ["first", "other-agent"])
        self.assertEqual(self.state.sessions(query="authentication")[0]["session_id"], "second")
        self.assertEqual(self.state.sessions(agent="claude", council_id="c-1")[0]["model"], "model-a")

    def test_resume_check_rejects_global_foreign_session(self):
        self.state.save("claude", "known-local", mode="native")
        self.assertEqual(self.state.ensure_resumable("claude", "known-local")["mode"], "native")
        self.assertIsNone(self.state.ensure_resumable("claude", "unknown"))
        self.assertIsNone(self.state.ensure_resumable("antigravity", "known-local"))
        with self.assertRaises(CouncilError) as error:
            self.foreign.ensure_resumable("claude", "known-local")
        self.assertEqual(error.exception.code, "session_workspace_mismatch")
        with self.assertRaises(CouncilError) as error:
            self.foreign.save("claude", "known-local")
        self.assertEqual(error.exception.code, "session_workspace_mismatch")
        self.assertEqual(self.state.latest("claude"), "known-local")

    def test_resume_preserves_metadata_and_council_identity(self):
        self.state.save("claude", "first", model="model-1", title="Title", council_id="c-1")
        self.state.save("claude", "first", mode="review")
        row = self.state.ensure_resumable("claude", "first")
        self.assertEqual(row["model"], "model-1")
        self.assertEqual(row["title"], "Title")
        self.assertEqual(row["mode"], "review")
        self.assertEqual(row["council_id"], "c-1")
        with self.assertRaises(CouncilError) as error:
            self.state.save("claude", "first", council_id="c-2")
        self.assertEqual(error.exception.code, "session_council_mismatch")
        with self.assertRaises(CouncilError) as error:
            self.state.save("claude", "second", council_id="c-1")
        self.assertEqual(error.exception.code, "session_council_mismatch")

    def test_history_stores_metadata_without_conversation_bodies(self):
        self.state.record("claude", run_id="r-1", task_id="t-1", status="running")
        self.state.record("claude", run_id="r-1", task_id="t-1", session_id="s-1", status="completed",
                          duration_ms=100)
        self.state.record("antigravity", run_id="r-2", council_id="c-1", status="failed",
                          error_code="unsupported")
        self.foreign.record("claude", run_id="r-1", task_id="t-1", session_id="s-other")
        row = self.state.history(session_id="s-1")[0]
        self.assertEqual(row["status"], "completed")
        self.assertEqual(row["duration_ms"], 100)
        self.assertEqual(len(self.state.history()), 2)
        self.assertEqual(self.state.history(council_id="c-1")[0]["error_code"], "unsupported")
        self.assertNotIn("prompt", row)
        self.assertNotIn("response", row)
        self.assertEqual(len(self.foreign.history()), 1)

    def assert_busy(self, agent, session_id, other=None):
        with self.assertRaises(CouncilError) as error:
            with (other or self.state).lock(agent, session_id):
                self.fail("Should not have acquired session lock")
        self.assertEqual(error.exception.code, "session_busy")

    def test_locks_allow_distinct_ids_and_block_native_recent(self):
        with self.state.lock("claude", "s-1"):
            self.assert_busy("claude", "s-1", self.foreign)
            self.assert_busy("claude", "*")
            with self.state.lock("claude", "s-2"), self.state.lock("antigravity", "s-1"):
                self.assert_busy("claude", "s-2")
        with self.state.lock("claude", "*"):
            self.assert_busy("claude", "s-9")
            self.assert_busy("claude", "*")
            with self.state.lock("antigravity", "*"):
                pass
        with self.state.lock("claude", "s-1"):
            pass

    def test_body_error_is_preserved_and_lock_released(self):
        with self.assertRaises(TimeoutError):
            with self.state.lock("claude", "s-1"):
                raise TimeoutError("task failed")
        with self.state.lock("claude", "s-1"):
            pass

    def test_interprocess_lock_released_on_process_termination(self):
        code = """
from pathlib import Path
import sys
from unittest.mock import patch
from scripts.session import State
with patch('scripts.session.home', return_value=Path(sys.argv[1])):
    with State(Path(sys.argv[2])).lock('claude', 's-1'):
        print('locked', flush=True)
        sys.stdin.readline()
"""
        process = subprocess.Popen([sys.executable, "-c", code, str(self.home), str(self.root)],
                                   stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                   stderr=subprocess.PIPE, text=True)
        try:
            self.assertEqual(process.stdout.readline().strip(), "locked")
            self.assert_busy("claude", "s-1")
            self.assert_busy("claude", "*")
            process.kill()
            process.communicate(timeout=10)
            with self.state.lock("claude", "*"):
                pass
            with self.state.lock("claude", "s-1"):
                pass
        finally:
            if process.poll() is None:
                process.kill()
                process.communicate()


if __name__ == "__main__":
    unittest.main()
