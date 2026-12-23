"""Exercise app server RPC over real pipes using a local fake server."""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sys
import time
import unittest
from unittest.mock import patch

from scripts import mcp_transport, process
from scripts.errors import CouncilError


HANDSHAKE = """
import json, os, sys, time

def receive(method, identifier=None):
    message = json.loads(sys.stdin.buffer.readline())
    assert message['method'] == method and message.get('id') == identifier
    return message['params']

def emit(message):
    sys.stdout.buffer.write((json.dumps(message) + '\\n').encode())
    sys.stdout.buffer.flush()

def reply(identifier, result):
    emit({'id': identifier, 'result': result})

init = receive('initialize', 1)
assert init['capabilities']['experimentalApi']
reply(1, {})
assert receive('initialized') == {}
emit({'method': 'thread/status/changed', 'params': {}})
start = receive('thread/start', 2)
assert os.path.samefile(start['cwd'], os.getcwd())
assert os.listdir() == []
assert start == {'cwd': start['cwd'], 'ephemeral': True, 'approvalPolicy': 'never', 'sandbox': 'read-only'}
reply(2, {'thread': {'id': 'thread-id'}})
call = receive('mcpServer/tool/call', 3)
assert call == {'threadId': 'thread-id', 'server': 'some-server', 'tool': 'some-tool', 'arguments': {'query': '한글'}}
"""


class McpTransportTests(unittest.TestCase):
    def fake(self, server_code):
        original_start = process._start
        children = []

        def start(argv, cwd):
            self.assertEqual(argv, [sys.executable, "app-server"])
            child, job = original_start([sys.executable, "-c", server_code], cwd)
            children.append((child, Path(cwd)))
            return child, job

        self.enterContext(patch.object(mcp_transport, "locate", return_value=sys.executable))
        self.enterContext(patch.object(process, "_start", side_effect=start))
        self.addCleanup(self.check_cleanup, children)

    def check_cleanup(self, children):
        for child, cwd in children:
            self.assertIsNotNone(child.returncode)
            self.assertTrue(child.stdin.closed)
            self.assertTrue(child.stdout.closed)
            self.assertTrue(child.stderr.closed)
            self.assertFalse(cwd.exists())

    def call(self, **options):
        return mcp_transport.call("some-server", "some-tool", {"query": "한글"},
                                  **({"timeout": 5} | options))

    def test_direct_call_text_and_isolation(self):
        self.fake(HANDSHAKE + """
sys.stderr.buffer.write(b'sensitive diagnostic' * 20000)
sys.stderr.buffer.flush()
reply(3, {'isError': False, 'content': [
    {'type': 'text', 'text': '결과'}, {'type': 'text', 'text': 'second'}]})
time.sleep(20)
""")
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(list(pool.map(lambda _: self.call(), range(2))), ["결과\nsecond"] * 2)

    def test_server_request_fails_closed(self):
        self.fake(HANDSHAKE + """
emit({'id': 5, 'method': 'item/commandExecution/requestApproval', 'params': {'command': 'sensitive'}})
time.sleep(20)
""")
        with self.assertRaises(CouncilError) as caught:
            self.call()
        self.assertEqual(caught.exception.code, "mcp_error")
        self.assertNotIn("sensitive", str(caught.exception))

    def test_rpc_error_sanitized(self):
        self.fake(HANDSHAKE + "emit({'id': 3, 'error': {'message': 'sensitive'}})")
        with self.assertRaises(CouncilError) as caught:
            self.call()
        self.assertNotIn("sensitive", str(caught.exception))

    def test_mcp_tool_error_sanitized(self):
        self.fake(HANDSHAKE + "reply(3, {'isError': True, 'content': [{'type': 'text', 'text': 'sensitive'}]})")
        with self.assertRaises(CouncilError) as caught:
            self.call()
        self.assertNotIn("sensitive", str(caught.exception))

    def test_result_size_limited(self):
        self.fake(HANDSHAKE + "reply(3, {'content': [{'type': 'text', 'text': '한' * 30000}]})")
        with self.assertRaises(CouncilError) as caught:
            self.call()
        self.assertIn("size limit", str(caught.exception))

    def test_timeout(self):
        self.fake("import time; time.sleep(20)")
        with self.assertRaises(TimeoutError):
            self.call(timeout=0.2)

    def test_cancellation(self):
        self.fake("import time; time.sleep(20)")
        start = time.monotonic()
        with self.assertRaises(InterruptedError):
            self.call(cancelled=lambda: time.monotonic() - start > 0.2)

    def test_cancelled_before_launch(self):
        with patch.object(mcp_transport, "locate") as locate:
            with self.assertRaises(InterruptedError):
                self.call(cancelled=lambda: True)
            locate.assert_not_called()


if __name__ == "__main__":
    unittest.main()
