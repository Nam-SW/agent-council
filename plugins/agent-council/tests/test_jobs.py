"""Offline one-shot worker tests with a synthetic executor in a temporary package."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from scripts import jobs
from scripts.errors import CouncilError


FAKE_MAIN = """
import hashlib
import os
import time

def execute(argv, data, *, cancelled):
    mode = argv[0]
    if mode == 'exit':
        os._exit(3)
    if mode == 'cancel':
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            if cancelled():
                raise InterruptedError
            time.sleep(0.03)
        return {'success': False, 'status': 'failed'}
    if mode == 'delayed':
        time.sleep(0.8)
    return {'success': True, 'status': 'completed', 'root': os.getcwd(),
            'argv': argv, 'digest': hashlib.sha256(data).hexdigest()}
"""


class JobsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="agent council 한글 ")
        self.addCleanup(self.temp.cleanup)
        base = Path(self.temp.name)
        self.home = base / "home"
        self.root = base / "project"
        self.other = base / "other"
        self.plugin = base / "plugin"
        for directory in (self.home, self.root, self.other, self.plugin):
            directory.mkdir()
        package = self.plugin / "scripts"
        package.mkdir()
        (package / "__init__.py").touch()
        for name in ("jobs.py", "errors.py"):
            shutil.copyfile(Path(jobs.__file__).parent / name, package / name)
        (package / "main.py").write_text(FAKE_MAIN, encoding="utf-8")
        # Do not clear all environment variables on exit: Windows loses empty Git settings.
        for key in ("HOME", "USERPROFILE"):
            if key in os.environ:
                self.addCleanup(os.environ.__setitem__, key, os.environ[key])
            else:
                self.addCleanup(os.environ.pop, key, None)
            os.environ[key] = str(self.home)
        plugin_patch = patch.object(jobs, "PLUGIN_ROOT", self.plugin)
        self.enterContext(plugin_patch)
        self.store = self.home / ".agent-council" / "jobs"

    def wait_for(self, job_id, condition):
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            record = jobs.manage(self.root, "status", job_id)
            if condition(record):
                return record
            time.sleep(0.03)
        self.fail(f"Background job did not complete: {record}")

    def wait_terminal(self, job_id):
        record = self.wait_for(job_id, lambda status: status["status"] in jobs.TERMINAL)
        # Allow the detached worker to release its final file handle before cleanup.
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            with jobs._lease(self.store / job_id / "worker.lock") as acquired:
                if acquired:
                    return record
            time.sleep(0.03)
        self.fail("Background worker did not release its lease")

    def test_detached_submitter_exit_and_result(self):
        import hashlib

        data = 'private prompt 한글 "example"\n'.encode() * 10000
        # Submit in another process and let that process exit before retrieving the result.
        script = """from pathlib import Path
import json, sys
from scripts.jobs import submit
print(json.dumps(submit(Path(sys.argv[1]), ['delayed', '공녀'], sys.stdin.buffer.read())))
"""
        submission = subprocess.run([sys.executable, "-c", script, str(self.root)],
                                    cwd=self.plugin, input=data, capture_output=True, timeout=5)
        self.assertEqual(submission.returncode, 0, submission.stderr.decode(errors="replace"))
        job_id = json.loads(submission.stdout)["job_id"]
        record = self.wait_terminal(job_id)
        self.assertEqual(record["status"], "completed")
        result = jobs.manage(self.root, "result", job_id)["result"]
        # Windows runners may expose the same temp root via an 8.3 alias.
        self.assertTrue(self.root.samefile(result["root"]))
        self.assertEqual(result["argv"], ["delayed", "공녀"])
        self.assertEqual(result["digest"], hashlib.sha256(data).hexdigest())
        for path in (self.store / job_id).iterdir():
            self.assertNotIn(b"private prompt", path.read_bytes())
        self.assertNotIn("argv", record)
        self.assertNotIn("result", record)
        self.assertAlmostEqual(record["expires_at"] - record["finished_at"], jobs.RETENTION_SECONDS, places=2)
        if os.name != "nt":
            self.assertEqual((self.store / job_id / "result.json").stat().st_mode & 0o777, 0o600)
            self.assertEqual((self.store / job_id).stat().st_mode & 0o777, 0o700)

    def test_status_cancel_and_scope(self):
        job_id = jobs.submit(self.root, ["cancel"], b"secret prompt")["job_id"]
        self.wait_for(job_id, lambda record: record["status"] == "running")
        for action in ("status", "cancel", "result"):
            with self.subTest(action=action), self.assertRaises(CouncilError) as raised:
                jobs.manage(self.other, action, job_id)
            self.assertEqual(raised.exception.code, "job_scope_mismatch")
        with self.assertRaises(CouncilError) as raised:
            jobs.manage(self.root, "result", job_id)
        self.assertEqual(raised.exception.code, "job_not_ready")
        self.assertFalse((self.store / job_id / "cancel").exists())
        self.assertTrue(jobs.manage(self.root, "cancel", job_id)["cancel_requested"])
        self.assertEqual(self.wait_terminal(job_id)["status"], "cancelled")
        self.assertEqual(jobs.manage(self.root, "result", job_id)["result"]["error"]["code"], "cancelled")
        # Terminal status must mean the project can immediately be moved.
        self.root.rename(self.root.with_name("finished-project"))

    def test_worker_exit_and_expiry(self):
        job_id = jobs.submit(self.root, ["exit"], b"")["job_id"]
        self.assertEqual(self.wait_terminal(job_id)["status"], "failed")
        self.assertEqual(jobs.manage(self.root, "result", job_id)["result"]["error"]["code"], "worker_lost")
        status = self.store / job_id / "status.json"
        record = jobs._read(status)
        record["expires_at"] = time.time() - 1
        jobs._write(status, record)
        with self.assertRaises(CouncilError) as raised:
            jobs.manage(self.root, "result", job_id)
        self.assertEqual(raised.exception.code, "job_not_found")
        self.assertFalse((self.store / job_id).exists())

    def test_invalid_paths(self):
        with self.assertRaises(CouncilError):
            jobs.submit(Path("relative"), [], b"")
        with self.assertRaises(CouncilError):
            jobs.manage(self.root, "status", "../policy.toml")


if __name__ == "__main__":
    unittest.main()
