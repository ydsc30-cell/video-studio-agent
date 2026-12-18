"""本轮整改的隔离回归测试；所有任务与媒体均写入临时目录。"""
import copy
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import bgm_fetch
import image_edit
import test_preproduction as fixture_module
from check_image_output import check_image
from check_output import classify_freezes
from plan_consistency import validate_candidate_semantics
from plan_alignment import init as init_alignment, render_md as render_alignment_md
from render import output_video_name
from common import create_job, ffmpeg_path, file_fingerprint, load_json, save_json, source_record, version_paths
from content_design import transfer_content
from content_fixtures import silent_audio_contract
from job import cmd_manifest
from preproduction import confirm, current_inputs, digest, propose
from shot_review import generate as generate_shot_review, record as record_shot_review, validate as validate_shot_review


def replace_value(value, old, new):
    if isinstance(value, dict):
        return {key: replace_value(item, old, new) for key, item in value.items()}
    if isinstance(value, list):
        return [replace_value(item, old, new) for item in value]
    return new if value == old else value


class StaticImageClosureTests(unittest.TestCase):
    def setUp(self):
        self.f = fixture_module.PreproductionTests()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.job = self.f.job
        old = self.f.record["asset_id"]
        canvas = Image.new("RGB", (320, 480), "#224466")
        draw = ImageDraw.Draw(canvas)
        draw.rectangle((30, 40, 290, 440), fill="#e89c32")
        draw.ellipse((100, 140, 220, 260), fill="#14324f")
        canvas.save(self.f.source)
        self.f.record = source_record(self.f.source, self.job)
        new = self.f.record["asset_id"]
        save_json(self.job / "work/sources.json", {
            "schema_version": 1, "job_id": self.job.name, "sources": [self.f.record],
        })
        material = replace_value(load_json(self.job / "work/material_understanding.json"), old, new)
        save_json(self.job / "work/material_understanding.json", material)
        director = replace_value(load_json(self.job / "work/director_brief.json"), old, new)
        director["material_understanding_digest"] = digest(material)
        save_json(self.job / "work/director_brief.json", director)
        self.f.draft = replace_value(self.f.draft, old, new)
        brief = load_json(self.job / "brief.json")
        brief["output_format"] = "static_image"
        save_json(self.job / "brief.json", brief)
        for plan in self.f.draft["plans"]:
            plan.update(format="static_image", duration_sec=0)
            plan["audio"].update(bgm=False, preserve_original=False, bgm_style="不适用", bgm_status="不添加",
                                 note="静态图不包含声音", voiceover="不添加", sfx="不添加")
            plan["viewer_plan"]["timeline"] = []
            plan["execution_mode"] = "static_image"
            plan["audio_contract"] = silent_audio_contract()
            plan["static_image_contract"] = {
                "asset_id": new, "mode": "cover", "focus_x": 0.5,
                "title_source": "viewer_plan.video_title", "subtitle_source": "none",
                "composition_reason": "主体位于中央，竖屏裁切保持主体完整",
            }
            plan.pop("image_motion_contract", None)
        self.f.save_draft()
        proposal = propose(self.job)
        self.approval = confirm(self.job, "A", "选择静态图A先看预览")
        selected = self.approval["selected_plan"]
        plan = {
            "schema_version": 1, "job_id": self.job.name, "version": "v001", "title": "静态图片测试",
            "source_asset_ids": [new], "creative_origin": "original", "reference_policy": "analysis_only",
            "format": "static_image", "duration_sec": 0, "cover_time": 0,
            "audio": {"policy": "optional", "preserve_original": False, "path": None},
            "visual": {"mode": "none"}, "selected_candidate_id": "A", "proposal_revision": proposal["revision"],
            "approved_viewer_plan": selected["viewer_plan"], "text_source": "approved_viewer_plan",
            "static_image": {"asset_id": new, "mode": "cover", "focus_x": 0.5},
            "cover": {"title": selected["viewer_plan"]["cover_title"], "subtitle": ""},
            "publish": selected["publish"],
        }
        self.plan = transfer_content(selected, plan)
        self.paths = version_paths(self.job, "v001")
        save_json(self.paths["work"] / "plan.json", self.plan)

    def test_preview_formal_qa_manifest_and_unrelated_png(self):
        self.paths["output"].mkdir(parents=True, exist_ok=True)
        unrelated = self.paths["output"] / "user-note.png"
        Image.new("RGB", (8, 8), "red").save(unrelated)
        preview = image_edit.task_render(self.job, "v001", preview=True)
        self.assertEqual(preview.name, "preview.png")
        self.assertTrue((self.paths["output"] / "preview_cover.png").is_file())
        self.assertTrue((self.paths["output"] / "publish.txt").is_file())
        formal = image_edit.task_render(self.job, "v001")
        self.assertEqual(formal.name, "image.png")
        self.assertTrue(unrelated.is_file())
        self.assertFalse(preview.exists())
        report = load_json(self.paths["qa"] / "review_report.json")
        self.assertEqual(report["status"], "passed")
        self.assertGreaterEqual(len(report["review_views"]), 5)
        (self.paths["qa"] / "plan_alignment.md").write_text("计划一致\n", encoding="utf-8")
        with self.assertRaisesRegex(SystemExit, "计划一致性复查未通过"):
            cmd_manifest(SimpleNamespace(job=str(self.job), version="v001", plan=None, video=None, cover=None, qa=None))
        alignment = init_alignment(self.job, "v001")
        alignment["review"].update(
            full_playback_completed=True, audio_reviewed=False,
            review_method="查看完整图和全部安全区复查视图",
        )
        for item in alignment["checks"]:
            item["actual"] = {"render_parameters_verified": True}
            for field in ("picture_result", "text_result", "composition_result"):
                item[field] = "passed"
            item["finding"] = "实际图片、文字与确认后的构图合同一致"
        save_json(self.paths["qa"] / "plan_alignment.json", alignment)
        render_alignment_md(self.job, "v001")
        save_json(self.paths["qa"] / "reference_alignment.json", {
            "schema_version": 1, "job_id": self.job.name, "plan_digest": digest(self.plan),
            "approval_digest": digest(self.approval), "output_fingerprint": file_fingerprint(formal),
            "review_method": "查看完整图和安全区复查视图", "checks": [], "limitations": [],
        })
        cmd_manifest(SimpleNamespace(job=str(self.job), version="v001", plan=None, video=None, cover=None, qa=None))
        manifest = load_json(self.paths["output"] / "manifest.json")
        self.assertIn("image", manifest["outputs"])
        self.assertNotIn("video", manifest["outputs"])
        with self.assertRaises(SystemExit):
            image_edit.task_render(self.job, "v001")

    def test_cli_cannot_override_and_qa_stales_after_change(self):
        with patch.object(sys, "argv", ["image_edit.py", "--job", str(self.job), "--version", "v001", "--title", "偷改"]):
            with self.assertRaises(SystemExit):
                image_edit.main()
        image_edit.task_render(self.job, "v001")
        old = load_json(self.paths["qa"] / "review_report.json")["output_fingerprint"]
        Image.new("RGB", (1080, 1920), "white").save(self.paths["output"] / "image.png")
        report = check_image(self.job, "v001")
        self.assertNotEqual(old, report["output_fingerprint"])
        self.assertTrue(report["issues"])


class RoutingAndFreezeTests(unittest.TestCase):
    def setUp(self):
        self.f = fixture_module.PreproductionTests()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)

    def test_direct_edit_one_plan_and_open_ended_fallback_gate(self):
        brief = load_json(self.f.job / "brief.json")
        brief.update(workflow_mode="direct_edit", routing_reason="用户给出唯一明确的删除区间",
                     direct_edit_operations=[{"operation": "remove_range", "parameters": {"start": 1, "end": 2}}])
        brief["user_direction"].update(provided=True, raw_text="删除1到2秒")
        save_json(self.f.job / "brief.json", brief)
        director = load_json(self.f.job / "work/director_brief.json")
        director["user_direction"] = copy.deepcopy(brief["user_direction"])
        director["plan_strategy"] = [{"id": "DIRECT", "basis": "用户明确操作", "difference": "无创意分支"}]
        save_json(self.f.job / "work/director_brief.json", director)
        plan = copy.deepcopy(self.f.draft["plans"][0])
        plan["id"] = "DIRECT"
        self.f.draft = {"schema_version": 1, "job_id": self.f.job.name,
                        "workflow_mode": "direct_edit", "plans": [plan]}
        self.f.save_draft()
        proposal = propose(self.f.job)
        self.assertEqual([item["id"] for item in proposal["plans"]], ["DIRECT"])
        self.assertIn("直接执行清单", (self.f.job / "work/plan_presentation.md").read_text(encoding="utf-8"))
        self.assertEqual(confirm(self.f.job, "DIRECT", "按清单执行")["selected_id"], "DIRECT")
        brief = load_json(self.f.job / "brief.json")
        brief["user_direction"]["raw_text"] = "帮我剪得更有趣"
        save_json(self.f.job / "brief.json", brief)
        with self.assertRaisesRegex(ValueError, "回退 creative"):
            current_inputs(self.f.job)

    def test_audio_fades_and_image_motion_naming(self):
        plan = copy.deepcopy(self.f.draft["plans"][0])
        plan.pop("edge_fades")
        with self.assertRaisesRegex(ValueError, "edge_fades"):
            validate_candidate_semantics(plan)
        plan["edge_fades"] = {"in": 0, "out": 0}
        validate_candidate_semantics(plan)
        plan["viewer_plan"]["timeline"][0]["sound"] = "使用背景音乐"
        with self.assertRaisesRegex(ValueError, "BGM"):
            validate_candidate_semantics(plan)
        base = {"title": "图片动效", "audio": {"path": "music.mp3", "bgm_style": "轻快"}, "sfx": []}
        self.assertTrue(output_video_name(base, False).endswith("-无人声.mp4"))
        only_sfx = {"title": "图片动效", "audio": {"path": None}, "sfx": [{"path": "ding.wav", "at": 1}]}
        self.assertTrue(output_video_name(only_sfx, False).endswith("-无人声.mp4"))

    def test_freeze_classification(self):
        still = {"zoom_start": 1, "zoom_end": 1, "x_start": .5, "x_end": .5, "y_start": .5, "y_end": .5}
        move = {**still, "zoom_end": 1.1}
        plan = {"format": "image_motion", "image_segments": [
            {"start": 0, "end": 2, "motion": still}, {"start": 2, "end": 4, "motion": move}
        ]}
        ranges, expected, unexpected = classify_freezes(plan, [{"start": .1, "end": 1.9}, {"start": 2.1, "end": 3.9}])
        self.assertEqual(len(ranges), 1)
        self.assertEqual(len(expected), 1)
        self.assertEqual(len(unexpected), 1)
        _, expected, unexpected = classify_freezes({"format": "video_timeline"}, [{"start": 0, "end": 2}])
        self.assertFalse(expected)
        self.assertEqual(len(unexpected), 1)


class ShotReviewTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.jobs_patch = patch("common.JOBS_DIR", Path(self.temp.name))
        self.jobs_patch.start()
        self.addCleanup(self.jobs_patch.stop)
        self.job = create_job("选段复核", "2026-09-21")
        self.video = self.job / "input/source.mp4"
        subprocess.run([ffmpeg_path(), "-y", "-v", "error", "-f", "lavfi", "-i",
                        "testsrc2=size=160x90:rate=10", "-t", "3", "-c:v", "libx264",
                        "-threads", "1", str(self.video)], check=True, capture_output=True)
        self.record = source_record(self.video, self.job)
        save_json(self.job / "work/sources.json", {
            "schema_version": 1, "job_id": self.job.name, "sources": [self.record],
        })
        self.document = {"plans": [{"id": "A", "shots": [{
            "shot_id": "s1", "asset_id": self.record["asset_id"],
            "source_start": 0.2, "source_end": 2.8,
        }]}]}

    def test_missing_reviewed_stale_and_fingerprint_change(self):
        with self.assertRaisesRegex(ValueError, "缺少选段复核证据"):
            validate_shot_review(self.job, self.document)
        index = generate_shot_review(self.job, self.document)
        with self.assertRaisesRegex(ValueError, "尚未记录"):
            validate_shot_review(self.job, self.document)
        record_shot_review(self.job, index["entries"][0]["key"], "三张图均显示测试图案，时间范围正确")
        validate_shot_review(self.job, self.document)
        changed = copy.deepcopy(self.document)
        changed["plans"][0]["shots"][0]["source_end"] = 2.5
        with self.assertRaisesRegex(ValueError, "过期"):
            validate_shot_review(self.job, changed)
        self.video.write_bytes(self.video.read_bytes() + b"change")
        with self.assertRaisesRegex(ValueError, "过期"):
            validate_shot_review(self.job, self.document)


class BgmWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.job = self.root / "2026-09-21-bgm"
        (self.job / "work").mkdir(parents=True)
        save_json(self.job / "brief.json", {"bgm_search_allowed": True})
        self.track = self.root / "library/bgm/tracks"
        self.index = self.root / "library/bgm/index.json"
        self.patches = [
            patch.object(bgm_fetch, "TRACK_DIR", self.track),
            patch.object(bgm_fetch, "INDEX_FILE", self.index),
            patch.object(bgm_fetch, "LIBRARY_DIR", self.root / "library"),
            patch.object(bgm_fetch, "load_brief", return_value={"bgm_search_allowed": True}),
            patch.object(bgm_fetch, "load_catalog", return_value=[
                {"uuid": "id1", "title": "Bright Day", "filename": "bright.mp3", "description": "upbeat",
                 "genre": "Pop", "feel": "Bright", "bpm": 100, "instruments": "guitar"}
            ]),
            patch.object(bgm_fetch, "probe_duration", return_value=12.0),
            patch.object(bgm_fetch, "download_mp3", side_effect=lambda url, path: (path.parent.mkdir(parents=True, exist_ok=True), path.write_bytes(b"mp3"))),
        ]
        for item in self.patches:
            item.start()
            self.addCleanup(item.stop)

    def test_search_limits_authorization_and_safe_adopt(self):
        results = bgm_fetch.download_candidates("upbeat", 5, self.job)
        self.assertEqual(len(results), 1)
        with self.assertRaisesRegex(ValueError, "最多执行一次"):
            bgm_fetch.download_candidates("upbeat", 1, self.job)
        other = self.root / "2026-09-21-other"
        (other / "work").mkdir(parents=True)
        save_json(other / "brief.json", {})
        with patch.object(bgm_fetch, "load_brief", return_value={"bgm_search_allowed": False}):
            with self.assertRaisesRegex(ValueError, "尚未授权"):
                bgm_fetch.download_candidates("upbeat", 1, other)
        with self.assertRaisesRegex(ValueError, "1到5"):
            bgm_fetch.download_candidates("upbeat", 6, other)
        adopted = bgm_fetch.adopt_candidate(results[0]["name"], self.job)
        self.assertIn("CC BY 4.0", adopted["manifest_attribution"])
        self.assertTrue(self.index.is_file())
        with self.assertRaisesRegex(ValueError, "未知"):
            bgm_fetch.adopt_candidate("missing", self.job)
        candidate = self.job / results[0]["file"]
        candidate.write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "指纹"):
            bgm_fetch.adopt_candidate(results[0]["name"], self.job)


if __name__ == "__main__":
    unittest.main()

