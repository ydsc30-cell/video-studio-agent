import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

from common import create_job, load_json, save_json, source_record
from job import cmd_manifest
from content_fixtures import enrich
from content_design import transfer_content


class VersionHistoryTests(unittest.TestCase):
    def test_manifest_records_history_and_rejects_conflicting_same_version(self):
        with tempfile.TemporaryDirectory() as directory, patch("common.JOBS_DIR", Path(directory)):
            job = create_job("版本记录", "2026-09-16")
            source = job / "input" / "source.jpg"
            source.write_bytes(b"source")
            record = source_record(source, job)
            save_json(job / "work" / "sources.json", {
                "schema_version": 1, "job_id": job.name, "sources": [record],
            })
            work = job / "work" / "versions" / "v001"
            output = job / "output" / "v001"
            plan = {
                "schema_version": 1, "job_id": job.name, "version": "v001", "title": "初版",
                "source_asset_ids": [record["asset_id"]], "creative_origin": "original",
                "reference_policy": "analysis_only", "format": "image_motion", "duration_sec": 8,
                "cover_time": 0.5, "visual": {"mode": "none"},
                "audio": {"policy": "optional", "preserve_original": True, "path": None}, "change_note": "首次交付",
            }
            candidate = enrich({"shots": [], "viewer_plan": {"finished_feel": "测试", "video_title": "不添加", "video_subtitle": "不添加", "cover_title": "不添加", "cover_subtitle": "不添加", "publish_title": "初版发布", "timeline": []}}, record["asset_id"])
            plan = transfer_content(candidate, plan)
            save_json(work / "plan.json", plan)
            output.mkdir(parents=True)
            (output / "video.mp4").write_bytes(b"video")
            (output / "cover.png").write_bytes(b"cover")
            (output / "publish.txt").write_text("发布文案", encoding="utf-8")
            qa = work / "qa"
            qa.mkdir(parents=True)
            save_json(qa / "review_report.json", {"issues": []})
            (qa / "plan_alignment.md").write_text("计划一致", encoding="utf-8")
            args = SimpleNamespace(job=job.name, version="v001", plan=None, video=None, cover=None, qa=None)
            approval = {
                "revision": "r001",
                "selected_plan": {"reference_application": {"mapping_ids": [], "explanation": "未采用参考"}},
            }
            with patch("preproduction.check_execution", return_value=approval), \
                 patch("preproduction.active_proposal", return_value={"inputs_digest": "proposal-digest"}), \
                 patch("reference_analysis.check_benchmark", return_value={}):
                cmd_manifest(args)
                history = load_json(job / "work" / "history.json")
                self.assertEqual(history["versions"][0]["version"], "v001")
                self.assertEqual(history["versions"][0]["change_note"], "首次交付")

                plan["change_note"] = "静默改写"
                save_json(work / "plan.json", plan)
                with self.assertRaisesRegex(SystemExit, "禁止静默改写"):
                    cmd_manifest(args)


if __name__ == "__main__":
    unittest.main()
