"""Keep workbench result handling independent of the submitted UI action."""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))
import server


class WorkbenchProjectionTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix="workbench-projection-", dir=ROOT / "jobs")
        self.addCleanup(directory.cleanup)
        self.job = Path(directory.name)
        (self.job / "work").mkdir()
        server.c.save_json(self.job / "work/ui_intake.json", {"idea": "直接出预览", "sources": []})
        server.save(self.job, busy=False, version=None)

    def test_initial_intake_accepts_verified_preview_without_a_button_selection(self):
        result = {"stage": "preview", "version": "v001", "message": "已生成预览"}
        pin = {"version": "v001"}
        with (patch.object(server.agent, "send", return_value=result) as send,
              patch.object(server.pp, "check_preview_artifacts", return_value=pin) as verify,
              patch.object(server, "archive_preview")):
            server.action(self.job, "generate", {})
        request = send.call_args.args[1]
        self.assertEqual(request["user_operation"]["input"]["idea"], "直接出预览")
        self.assertNotIn("selected", request["user_operation"])
        verify.assert_called_once_with(self.job, "v001")
        self.assertEqual(server.read(self.job)["agent_result"], result)

    def test_agent_can_reply_or_ask_instead_of_rendering(self):
        for stage in ("reply", "question", "blocked"):
            with self.subTest(stage=stage):
                result = {"stage": stage, "version": "", "message": "Agent 的实际回执"}
                with patch.object(server.agent, "send", return_value=result):
                    server.action(self.job, "choose", {"selected": "A", "revision": "r001"})
                self.assertEqual(server.read(self.job)["agent_result"], result)

    def test_validation_still_rejects_missing_or_invalid_project_preview(self):
        result = {"stage": "preview", "version": "v001", "message": "已生成预览"}
        with (patch.object(server.agent, "send", return_value=result),
              patch.object(server.pp, "check_preview_artifacts", side_effect=ValueError("执行校验失败"))):
            with self.assertRaisesRegex(ValueError, "执行校验失败"):
                server.action(self.job, "generate", {})
        self.assertNotIn("agent_result", server.read(self.job))

    def test_agent_can_deliver_a_text_file_without_a_video_version(self):
        path = self.job / "work/transcript.txt"
        path.write_text("转录正文", encoding="utf-8")
        result = {"stage": "done", "version": "", "message": "转录完成",
                  "artifacts": [{"path": "work/transcript.txt", "label": "转录正文"}]}
        with patch.object(server.agent, "send", return_value=result):
            server.action(self.job, "message", {"message": "交付转录文字"})
        self.assertEqual(server.read(self.job)["agent_result"], result)
