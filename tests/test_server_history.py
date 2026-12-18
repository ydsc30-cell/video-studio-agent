from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))
sys.path.insert(0, str(ROOT / "tools"))

import common as c  # noqa: E402
import server  # noqa: E402


class ServerHistoryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.jobs_dir = Path(self.tmp.name) / "jobs"
        self.jobs_dir.mkdir(parents=True)
        self.job = self.jobs_dir / "2026-12-17-studio-history"
        self.paths = c.version_paths(self.job, "v001")
        for key in ("work", "output"):
            self.paths[key].mkdir(parents=True, exist_ok=True)
        c.save_json(
            self.paths["work"] / "plan.json",
            {"format": "hyperframes", "version": "v001", "title": "历史测试"},
        )
        (self.paths["output"] / "preview_cover.png").write_bytes(b"PNGDATA")
        (self.paths["output"] / "publish.txt").write_text("【标题】测试\n", encoding="utf-8")
        c.save_json(
            self.paths["work"] / "studio.json",
            {"url": "http://127.0.0.1:4321/", "running": True, "state": "running"},
        )
        c.save_json(
            self.job / "brief.json",
            {
                "job_id": self.job.name,
                "created_at": "2026-12-17T10:00:00+08:00",
                "user_direction": {"raw_text": "测试历史预览"},
            },
        )
        c.save_json(
            self.job / "work/ui_state.json",
            {"stage": "preview", "version": "v001", "busy": False},
        )

    def test_archive_preview_and_stopped_studio_status(self):
        server.archive_preview(self.job, "v001")
        archive = self.job / "work/ui_history_media/v001"
        self.assertTrue((archive / "preview_cover.png").is_file())
        self.assertTrue((archive / "publish.txt").is_file())
        self.assertTrue((archive / "studio.json").is_file())

        media, cover = server.history_output(self.job, "v001", "preview", prefer_live=False)
        self.assertEqual(media, archive / "preview_cover.png")
        self.assertEqual(cover, archive / "preview_cover.png")

        studio = server.archived_studio(self.job, "v001", prefer_live=False)
        self.assertIsNotNone(studio)
        self.assertFalse(studio["running"])
        self.assertEqual(studio["state"], "stopped")
        self.assertEqual(studio["url"], "http://127.0.0.1:4321/")

    def test_public_state_uses_live_studio_status_and_reopen_action_is_registered(self):
        self.assertIn("reopen", server.CHAT_ACTIONS)
        event = server.user_event(self.job, "reopen", {"version": "v001"})
        self.assertIn("HyperFrames Studio", event["text"])

        with patch.object(c, "JOBS_DIR", self.jobs_dir), patch(
            "hyperframes_pipeline.preview_status",
            return_value={"url": "http://127.0.0.1:4321/", "running": False, "state": "stopped"},
        ):
            state = server.public_state(self.job)

        self.assertEqual(state["studio_preview"], {"url": "http://127.0.0.1:4321/", "running": False})
        self.assertEqual(state["cover"], "preview_cover.png")
        self.assertFalse(state["is_image"])
        self.assertIn("【标题】测试", state["publish"])


if __name__ == "__main__":
    unittest.main()
