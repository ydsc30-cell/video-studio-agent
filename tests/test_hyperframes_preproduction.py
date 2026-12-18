"""故事线到 HyperFrames 预览的授权、SPEC 与工程指纹门禁。"""
import unittest
from argparse import Namespace
from PIL import Image

import test_preproduction as fixture_module
from common import file_fingerprint, save_json
from content_fixtures import silent_audio_contract
from contracts import plan_contract_digest
from preproduction import (
    build_execution_plan, check_execution, check_preview_artifacts,
    check_published_version, confirm, digest, propose,
)
import plan_alignment
import job as job_tool


class HyperFramesPreproductionTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixture_module.PreproductionTests(methodName="test_short_user_answer_and_defaults_are_accepted")
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.job = self.fixture.job
        self.record = self.fixture.record
        self.fixture.edit_brief(lambda brief: brief.update(
            output_spec={"width": 360, "height": 640, "aspect_ratio": "9:16"},
            target_duration_sec=[2, 2], preserve_original_audio=False,
        ))
        self.fixture.draft = {
            "schema_version": 1, "job_id": self.job.name, "workflow_mode": "creative",
            "recommended_id": "C", "recommendation_reason": "最适合验证完整交接",
            "plans": [self.storyline(letter) for letter in "ABC"],
        }
        self.fixture.save_draft()

    def storyline(self, letter):
        worlds = {"A": "桌面微观世界", "B": "夜间城市屏幕", "C": "纸面图形空间"}
        devices = {"A": "连续推近", "B": "左右分屏", "C": "逐层揭开"}
        forms = {"A": "单镜头动效", "B": "对照剪辑", "C": "图形匹配切换"}
        return {
            "id": letter, "name": f"故事线{letter}", "one_thing": "本地渲染可以被完整追溯",
            "viewer": "需要验收本地视频流程的创作者", "world": worlds[letter],
            "device": devices[letter], "form": forms[letter],
            "viewer_experience": "观众看到图形和文字按节奏出现。观众能清楚理解正在验收本地渲染。",
            "first_two_seconds": "标题从首帧可见，圆形持续移动",
            "beats": ["0～1秒建立主题", "1～2秒完成运动"], "look": "深色背景配高对比文字",
            "sound": "完全静音", "source_asset_ids": [self.record["asset_id"]],
            "source_notes": "测试图片仅作为已登记素材，本片使用纯图形表达",
            "duration_range": [2, 2],
            "output_spec": {"width": 360, "height": 640, "aspect_ratio": "9:16"},
            "assumptions": "仅用于本地自动化验收", "tradeoffs": "短片只验证执行链，不评估叙事传播",
            "bold": letter == "B", "engine": "hyperframes",
            "reference_application": {"mapping_ids": [], "explanation": "未提供参考片"},
        }

    def approve(self, selected="C"):
        candidate = propose(self.job)
        return candidate, confirm(self.job, selected, f"选{selected}，开始做本地验收")

    def prepare_execution(self):
        candidate, approval = self.approve()
        work = self.job / "work" / "versions" / "v001-验收"
        composition = work / "composition"
        composition.mkdir(parents=True)
        (composition / "index.html").write_text("<html>paused timeline</html>", encoding="utf-8")
        (work / "SPEC.md").write_text(
            "GOAL: 验证本地交接\nOUTPUT: 360x640, 30fps\nTIME: 2秒\n"
            "LOOK: 深色背景\nOBJECTS: 圆形与标题\nMOTION: 匀速移动\n"
            "SHOTS: 0-2秒单场景\nBANNED: 网络资源与随机状态\nQA: 六帧和解码检查\n",
            encoding="utf-8",
        )
        save_json(work / "execution_draft.json", {
            "duration_sec": 2, "fps": 30, "audio_contract": silent_audio_contract(),
            "publish": {"title": "本地验收", "description": "HyperFrames 离线验收", "hashtags": []},
            "publish_planning": {}, "cover": {}, "cover_time": 1,
        })
        plan = build_execution_plan(self.job, "v001")
        return candidate, approval, work, plan

    def test_recommended_storyline_is_presented_first_and_confirm_binds_snapshot(self):
        candidate, approval = self.approve()
        text = (self.job / "work" / "STORYLINES.md").read_text(encoding="utf-8")
        self.assertLess(text.index("## C｜"), text.index("## A｜"))
        self.assertEqual(approval["selected_plan"], candidate["plans"][2])
        self.assertEqual(approval["selected_id"], "C")

    def test_build_binds_spec_composition_and_contract(self):
        _, _, _, plan = self.prepare_execution()
        self.assertEqual(plan["format"], "hyperframes")
        self.assertEqual(plan["contract_version"], 1)
        self.assertEqual(plan["selected_candidate_id"], "C")
        self.assertEqual(plan["duration_sec"], 2)
        self.assertTrue(check_execution(self.job, "v001"))

    def test_missing_spec_section_blocks_execution(self):
        _, _, work, _ = self.prepare_execution()
        (work / "SPEC.md").write_text("GOAL: 只有目标\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "缺少数字化段落"):
            check_execution(self.job, "v001")

    def test_composition_change_invalidates_execution(self):
        _, _, work, _ = self.prepare_execution()
        (work / "composition" / "index.html").write_text("<html>changed</html>", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "工程已变化"):
            check_execution(self.job, "v001")

    def test_studio_preview_does_not_require_preview_mp4(self):
        _, _, work, plan = self.prepare_execution()
        paths = {
            "qa": work / "qa", "output": self.job / "output" / "v001-验收",
        }
        paths["qa"].mkdir(parents=True)
        paths["output"].mkdir(parents=True)
        frames = []
        for index in range(6):
            path = paths["qa"] / f"frame-{index}.png"
            Image.new("RGB", (36, 64), (index * 20, 0, 0)).save(path)
            frames.append({"archived_path": str(path), "time": index * 0.4})
        binding = {
            "composition_fingerprint": plan["composition_fingerprint"],
            "spec_fingerprint": plan["spec_fingerprint"],
        }
        save_json(paths["qa"] / "hyperframes_check.json", {"ok": True, **binding})
        save_json(paths["qa"] / "hyperframes_snapshot.json", {"ok": True, "frames": frames, **binding})
        save_json(work / "studio.json", {
            "running": True, "url": "http://127.0.0.1:3002/#project/test", **binding,
        })
        Image.new("RGB", (360, 640), "white").save(paths["output"] / "preview_cover.png")
        (paths["output"] / "publish.txt").write_text("发布文案", encoding="utf-8")
        pin = check_preview_artifacts(self.job, "v001")
        self.assertEqual(pin["composition"], plan["composition_fingerprint"])
        self.assertNotIn("video", pin)

    def test_formal_alignment_manifest_and_work_delivery_bind_current_output(self):
        _, approval, work, plan = self.prepare_execution()
        output = self.job / "output" / "v001-验收"
        qa = work / "qa"
        output.mkdir(parents=True)
        qa.mkdir(parents=True)
        video = output / "story.mp4"
        video.write_bytes(b"unit-test-formal-video")
        Image.new("RGB", (360, 640), "white").save(output / "cover.png")
        (output / "publish.txt").write_text("【标题】\n本地验收\n", encoding="utf-8")
        (work / "render_command.txt").write_text("hyperframes render\n", encoding="utf-8")
        evidence = []
        for index in range(6):
            frame = qa / "frames" / f"f_{index}.jpg"
            frame.parent.mkdir(exist_ok=True)
            Image.new("RGB", (36, 64), "white").save(frame)
            evidence.append(frame.relative_to(self.job).as_posix())
        save_json(qa / "review_report.json", {
            "status": "passed", "issues": [], "review_frames": evidence,
            "output_fingerprint": file_fingerprint(video),
            "audio_contract_digest": plan_contract_digest(plan),
        })
        alignment = plan_alignment.init(self.job, "v001")
        self.assertEqual(alignment["format"], "hyperframes")
        self.assertEqual(alignment["checks"][0]["kind"], "hyperframes_composition")
        alignment["review"].update(
            full_playback_completed=True, audio_reviewed=False,
            audio_review_note="完全静音计划，声音复查不适用", review_method="单元测试中的合成复查记录",
        )
        item = alignment["checks"][0]
        item["actual"].update(render_parameters_verified=True, output_start=0.0, output_end=2.0)
        item.update(
            picture_result="passed", text_result="passed", audio_result="passed",
            transition_result="passed", finding="测试记录：执行参数与计划一致",
        )
        save_json(qa / "plan_alignment.json", alignment)
        plan_alignment.render_md(self.job, "v001")
        save_json(qa / "reference_alignment.json", {
            "schema_version": 1, "job_id": self.job.name,
            "plan_digest": digest(plan), "approval_digest": digest(approval),
            "output_fingerprint": file_fingerprint(video),
            "review_method": "无参考片，无采用规律", "checks": [], "limitations": [],
        })
        job_tool.cmd_manifest(Namespace(
            job=self.job.name, version="v001", plan=None, video=None, cover=None, qa=None,
        ))
        manifest = (output / "manifest.json").read_text(encoding="utf-8")
        self.assertIn('"execution_contract_version": 1', manifest)
        self.assertIn('"plan_alignment"', manifest)
        check_published_version(self.job, "v001", require_manifest=True)


if __name__ == "__main__":
    unittest.main()
