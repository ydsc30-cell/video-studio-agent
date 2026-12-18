"""Agent 就绪检查测试；不启动 Codex 进程。"""
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))

import agent_gateway as agent


def completed(returncode, stdout="", stderr=""):
    return subprocess.CompletedProcess([], returncode, stdout=stdout, stderr=stderr)


class AgentReadyTests(unittest.TestCase):
    def setUp(self):
        self.reset = patch.object(agent, "_login_ok_until", 0.0)
        self.reset.start()
        self.addCleanup(self.reset.stop)
        self.executable = patch.object(agent, "codex_executable", return_value="codex.exe")
        self.executable.start()
        self.addCleanup(self.executable.stop)

    def test_not_logged_in_raises_friendly_error(self):
        with patch.object(agent.subprocess, "run", return_value=completed(1, stderr="Not logged in")) as mocked:
            with self.assertRaisesRegex(ValueError, "codex login"):
                agent.ensure_ready(None)
        self.assertEqual(mocked.call_args.args[0][1:], ["login", "status"])

    def test_logged_in_passes_and_is_cached(self):
        with patch.object(agent.subprocess, "run", return_value=completed(0, stdout="Logged in")) as mocked:
            agent.ensure_ready(None)
            agent.ensure_ready(None)
        self.assertEqual(mocked.call_count, 1)

    def test_custom_model_skips_codex_login(self):
        with patch.object(agent.subprocess, "run") as mocked:
            agent.ensure_ready({"id": "custom:abc", "provider": "custom"})
        mocked.assert_not_called()

    def test_failed_login_check_is_not_cached(self):
        with patch.object(agent.subprocess, "run", return_value=completed(1, stderr="Not logged in")) as mocked:
            self.assertFalse(agent.codex_logged_in())
            self.assertFalse(agent.codex_logged_in())
        self.assertEqual(mocked.call_count, 2)


if __name__ == "__main__":
    unittest.main()
