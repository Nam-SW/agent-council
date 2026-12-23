"""Offline tests for CLI I/O, limits and process tree ownership."""

import errno
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from scripts import process


class ProcessTests(unittest.TestCase):
    def run_python(self, source, **kwargs):
        return process.run([sys.executable, "-c", source], Path.cwd(), **kwargs)

    def test_binary_input_output_and_environment(self):
        source = """import os, sys
data = sys.stdin.buffer.read()
sys.stdout.buffer.write(data)
sys.stderr.buffer.write(os.environ['AGENT_COUNCIL_DEPTH'].encode())
sys.exit(7)
"""
        data = '한글 "quotes"\nsecond\n마지막'.encode()
        lines = []
        with patch.object(os, "environ", dict(os.environ, AGENT_COUNCIL_DEPTH="before")):
            result = self.run_python(source, data=data, on_line=lines.append)
            self.assertEqual(os.environ["AGENT_COUNCIL_DEPTH"], "before")
        self.assertEqual(result.returncode, 7)
        self.assertEqual(result.stdout, data)
        self.assertEqual(result.stderr, b"1")
        self.assertEqual(lines, data.splitlines(keepends=True))

    def test_concurrent_streams_and_stdin(self):
        source = """import sys
sys.stdout.buffer.write(b'o' * 1048576)
sys.stderr.buffer.write(b'e' * 1048576)
sys.stderr.buffer.flush()
sys.stdout.buffer.write(sys.stdin.buffer.read())
"""
        result = self.run_python(source, data=b"i" * 1048576, timeout=5)
        self.assertEqual(result.stdout, b"o" * 1048576 + b"i" * 1048576)
        self.assertEqual(result.stderr, b"e" * 1048576)

    def test_stream_limit(self):
        with patch.object(process, "MAX_STREAM_BYTES", 1024):
            for stream in ("stdout", "stderr"):
                with self.subTest(stream=stream), self.assertRaises(OSError) as raised:
                    self.run_python(f"import sys; sys.{stream}.buffer.write(b'x' * 2048)")
                self.assertEqual(raised.exception.errno, errno.EFBIG)

    def test_callback_error_is_propagated(self):
        def reject(line):
            raise ValueError("invalid event")

        with self.assertRaisesRegex(ValueError, "invalid event"):
            self.run_python("print('event', flush=True)", on_line=reject)

    def test_timeout_without_output(self):
        with self.assertRaises(TimeoutError):
            self.run_python("import time; time.sleep(20)", timeout=0.3)

    def test_cancelled_before_launch(self):
        with self.assertRaises(InterruptedError):
            process.run(["missing-cli"], Path.cwd(), cancelled=lambda: True)

    def test_cancellation_owns_grandchildren(self):
        with tempfile.TemporaryDirectory() as directory:
            marker = Path(directory) / "owned-marker"
            unrelated_marker = Path(directory) / "unrelated-marker"
            grandchild = f"import time; from pathlib import Path; time.sleep(1.5); Path({str(marker)!r}).touch()"
            unrelated = f"import time; from pathlib import Path; time.sleep(1.5); Path({str(unrelated_marker)!r}).touch()"
            child = f"import subprocess, sys, time; subprocess.Popen([sys.executable, '-c', {grandchild!r}]); print('ready', flush=True); time.sleep(20)"
            outside = subprocess.Popen([sys.executable, "-c", unrelated])
            ready = threading.Event()
            try:
                with self.assertRaises(InterruptedError):
                    self.run_python(child, on_line=lambda line: ready.set(), cancelled=ready.is_set,
                                    timeout=5)
                self.assertTrue(ready.is_set())
                self.assertEqual(outside.wait(timeout=5), 0)
                time.sleep(0.5)
                self.assertTrue(unrelated_marker.exists())
                self.assertFalse(marker.exists())
            finally:
                if outside.poll() is None:
                    outside.kill()
                    outside.wait()

    def test_timeout_owns_grandchildren_after_leader_exit(self):
        with tempfile.TemporaryDirectory() as directory:
            marker = Path(directory) / "owned-marker"
            grandchild = f"import time; from pathlib import Path; time.sleep(1.5); Path({str(marker)!r}).touch()"
            child = f"import subprocess, sys; subprocess.Popen([sys.executable, '-c', {grandchild!r}]); print('ready', flush=True)"
            ready = threading.Event()
            with self.assertRaises(TimeoutError):
                self.run_python(child, on_line=lambda line: ready.set(), timeout=0.5)
            self.assertTrue(ready.is_set())
            time.sleep(1.6)
            self.assertFalse(marker.exists())


if __name__ == "__main__":
    unittest.main()
