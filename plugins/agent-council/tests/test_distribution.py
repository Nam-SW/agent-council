"""Exercise the unpacked runner without installation, network or native model calls."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from zipfile import ZipFile

from tools.package import build


class DistributionTests(unittest.TestCase):
    def setUp(self):
        temp = self.enterContext(tempfile.TemporaryDirectory())
        base = Path(temp).resolve()
        self.env = dict(os.environ, HOME=str(base), USERPROFILE=str(base), PATH=str(base),
                        PYTHONDONTWRITEBYTECODE="1", AGENT_COUNCIL_DEPTH="0")
        with ZipFile(build(base)) as archive:
            self.assertFalse(any("__pycache__" in path for path in archive.namelist()))
            archive.extractall(base)
        store = json.loads((base / ".agents/plugins/marketplace.json").read_text("utf-8"))
        self.plugin = base / store["plugins"][0]["source"]["path"]
        self.cwd = base / "project"
        self.cwd.mkdir()

    def invoke(self, *args, data=b"test"):
        result = subprocess.run(
            [sys.executable, str(self.plugin / "scripts/main.py"), *args], input=data,
            cwd=self.cwd, env=self.env, capture_output=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return json.loads(result.stdout)

    def test_portable_layout_and_policy(self):
        self.assertEqual(json.loads((self.plugin / "plugin.json").read_text("utf-8"))["name"], "agent-council")
        self.assertEqual({p.parent.name for p in self.plugin.glob("skills/*/SKILL.md")},
                         {"council", "antigravity", "claude-code"})
        self.assertFalse(self.invoke("policy", "show")["policy"]["autonomous"])

    def test_group_chat_survives_process_exit(self):
        explicit = ["--trigger", "explicit"]
        room = self.invoke("group-chat", "start", *explicit, data="첫 주제".encode())
        key = room["council_id"]
        room = self.invoke("group-chat", "say", key, *explicit, "--revision", str(room["revision"]),
                           data=b'{"action":"pass","next":"gemini"}')
        saved = self.invoke("group-chat", "show", key)
        self.assertEqual(saved["next"], "gemini")
        self.assertEqual(saved["messages"][0]["message"], "첫 주제")
        self.assertEqual(saved["messages"][1]["action"], "pass")
        self.invoke("group-chat", "forget", key, *explicit, "--revision", str(saved["revision"]))
        self.assertEqual(self.invoke("group-chat", "list")["items"], [])

    def test_license_in_marketplace_and_installed_plugin(self):
        source = Path(__file__).resolve().parents[1]
        license_text = (source / "LICENSE").read_bytes()
        marketplace = source.parents[1]
        if (marketplace / ".agents/plugins/marketplace.json").is_file():
            self.assertEqual((marketplace / "LICENSE").read_bytes(), license_text)
        self.assertEqual((self.plugin.parents[1] / "LICENSE").read_bytes(), license_text)
        self.assertEqual((self.plugin / "LICENSE").read_bytes(), license_text)
        manifest = json.loads((self.plugin / "plugin.json").read_text("utf-8"))
        self.assertEqual(manifest["license"], "LicenseRef-MITNC-1.0")
        self.assertIn(b"SPDX-License-Identifier: LicenseRef-MITNC-1.0", license_text)

    def test_real_worker_with_missing_native_cli(self):
        home = Path(self.env["HOME"]) / ".agent-council"
        home.mkdir()
        (home / "config.toml").write_text('[models]\nclaude="opus"')
        local = self.invoke("models", "--agent", "claude", "--trigger", "explicit", "--local")
        self.assertEqual(local["configured_model"], "opus")
        queued = self.invoke("ask", "--agent", "claude", "--trigger", "explicit", "--background")
        for _ in range(30):
            status = self.invoke("status", queued["job_id"])
            if status["status"] not in ("queued", "running"):
                break
            time.sleep(0.05)
        self.assertEqual(status["status"], "blocked")
        result = self.invoke("result", queued["job_id"])["result"]
        self.assertEqual(result["error"]["code"], "not_found")
        self.assertEqual(result["requested_model"], "opus")
        self.assertEqual(result["model_source"], "config")
        self.assertIsNone(result["model"])
