"""在临时任务中验证前置流程；不调用渲染、不触碰用户 jobs。"""
import copy
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from common import create_job, load_json, save_json, source_record
from preproduction import (check_confirmation, confirm, create_change_request, current_inputs,
                           digest, enforce_change_scope, propose, check_execution)
from content_fixtures import enrich, image_motion_contract, silent_audio_contract
from content_design import transfer_content


class PreproductionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.jobs = patch("common.JOBS_DIR", Path(self.temp.name))
        self.jobs.start()
        self.addCleanup(self.jobs.stop)
        self.job = create_job("测试", "2026-09-15")
        self.source = self.job / "input" / "photo.jpg"
        # 前置工具只校验登记与指纹；媒体解码仍由原分析工具负责。
        Image.new("RGB", (32, 32), "white").save(self.source)
        self.record = source_record(self.source, self.job)
        save_json(self.job / "work" / "sources.json", {
            "schema_version": 1, "job_id": self.job.name, "sources": [self.record],
        })
        brief = load_json(self.job / "brief.json")
        brief.update(
            intake_mode="free_text", creative_authority="shared",
            preserve_original_audio=False,
            user_direction={
                "provided": True,
                "raw_text": "想做得搞笑一点，别嘲讽女生。其他帮我想。",
                "hard_requirements": ["不得嘲讽女生"],
                "preferences": ["搞笑"],
            },
            user_constraints={"must_use": [], "must_avoid": ["嘲讽女生"], "other": []},
            inference_sources=["user_message", "system_default"], blocking_questions=[],
        )
        save_json(self.job / "brief.json", brief)
        material = {
            "schema_version": 1, "job_id": self.job.name,
            "sources": [{
                "asset_id": self.record["asset_id"], "media_type": "image",
                "observations": [{"modality": "visual", "description": "测试图片主体位于中央", "evidence": "已查看原图"}],
                "limitations": ["单张图片没有连续动作"],
            }],
            "overall_facts": ["素材为单张图片"], "unknowns": [],
        }
        save_json(self.job / "work" / "material_understanding.json", material)
        inputs = current_inputs(self.job)
        references = {"reference_sources": load_json(self.job / "work" / "reference_sources.json")}
        mapping = {
            "schema_version": 1,
            "job_id": self.job.name,
            "inputs_digest": digest({
                "brief": inputs["brief"],
                "sources": inputs["sources"],
                "material": material,
                "references": references,
            }),
            "mappings": [],
            "summary": "未提供参考片，按原素材策划",
        }
        save_json(self.job / "work" / "creative_mapping.json", mapping)
        save_json(self.job / "work" / "director_brief.json", {
            "schema_version": 1, "job_id": self.job.name, "role": "senior_short_video_director",
            "material_understanding_digest": digest(material),
            "creative_mapping_digest": digest(mapping),
            "user_direction": copy.deepcopy(brief["user_direction"]),
            "interpretation": {
                "core_message": "用轻松方式分享日常", "goal": "让普通照片更有观看兴趣",
                "audience": "喜欢轻松日常内容的观众", "platform_opportunity": "短句与细节能降低理解成本",
                "creative_opportunities": ["结果前置", "反差提问", "细节观察"],
            },
            "text_judgment": {
                "content_value_strategy": {"specific_material_points": ["主体位于中央"], "added_value": "文字可补充观察视角", "omit_when": "仅复述外观时不加", "tone": "日常口语"},
                "dialogue_clarity": "素材为单张图片，没有对白",
                "visual_self_explanatory": True,
                "text_opportunities": ["可用一句短文案强化轻松感"],
                "text_risks": ["文字过多会遮挡主体"],
                "recommended_approaches": ["无文字", "仅使用少量创意文案"],
            },
            "plan_strategy": [
                {"id": "A", "basis": "扩展用户搞笑方向", "difference": "结果前置"},
                {"id": "B", "basis": "扩展用户搞笑方向", "difference": "反差提问"},
                {"id": "C", "basis": "扩展用户搞笑方向", "difference": "细节观察"},
            ],
            "assumptions": ["受众由导演根据素材建议"], "constraints": ["不得嘲讽女生"],
        })
        plans = []
        dimensions = {
            "A": {"hook_type": "结果前置", "narrative_structure": "先结果后原因", "pacing": "前快后缓", "emotional_arc": "好奇到轻松", "visual_strategy": "整体到细节", "audio_strategy": "保留原声无BGM"},
            "B": {"hook_type": "问题开场", "narrative_structure": "提问后揭晓", "pacing": "均匀推进", "emotional_arc": "疑问到释然", "visual_strategy": "细节到整体", "audio_strategy": "保留原声无BGM"},
            "C": {"hook_type": "细节特写", "narrative_structure": "观察式递进", "pacing": "慢起后加快", "emotional_arc": "平静到会心", "visual_strategy": "局部连续推近", "audio_strategy": "静默留白"},
        }
        for letter in "ABC":
            plans.append({
                "id": letter, "title": f"计划{letter}", "concept": f"角度{letter}",
                "user_fit": "自然搞笑，不嘲讽女生", "hook": f"开场{letter}",
                "reference_application": {"mapping_ids": [], "explanation": "未提供参考片，按原素材策划"},
                "creative_basis": {
                    "origin": "user_direction_extension" if letter == "A" else "llm_extension",
                    "user_direction_used": True,
                    "description": "保留用户的搞笑方向并补全表达",
                },
                "creative_dimensions": dimensions[letter],
                "structure": ["0～3秒开场", "3～9秒展开", "9～12秒收尾"],
                "shots": [{"asset_id": self.record["asset_id"], "usage": "原图推近，强调表情", "observation": "测试图片主体位于中央"}],
                "duration_sec": 12, "format": "video", "edge_fades": {"in": 0.0, "out": 0.0},
                "packaging": "少量创意文案，不使用对白字幕",
                "text_strategy": {"mode": "creative_copy", "reason": "图片没有对白，用短文案建立轻松感", "subtitle_scope": "none"},
                "output_spec": {"width": 1080, "height": 1920, "aspect_ratio": "9:16"},
                "visual": {"settings": {"mode": "none"}, "note": "用户未选择滤镜或调色，保持原片"},
                "audio": {"bgm": False, "preserve_original": True, "note": "无原声图片保持无声", "bgm_style": "不适用", "bgm_status": "不添加", "voiceover": "不添加", "sfx": "不添加"},
                "viewer_plan": {
                    "finished_feel": "照片缓慢推近，配简洁文字", "video_title": f"今天的快乐{letter}",
                    "video_subtitle": "不添加", "cover_title": f"今天的快乐{letter}", "cover_subtitle": "不添加",
                    "publish_title": "记录今天的小快乐",
                    "timeline": [
                        {"start": 0, "end": 3, "picture": "展示全图", "text_elements": [
                            {"type": "video_title", "text": f"今天的快乐{letter}", "start": 0, "end": 2.5,
                             "position": "top_safe", "source": "director", "reason": "快速点明主题"}
                        ], "sound": "无声音"},
                        {"start": 3, "end": 8, "picture": "慢慢推近细节", "text_elements": [
                            {"type": "creative_copy", "text": "今天很开心", "start": 4, "end": 7.5,
                             "position": "lower", "source": "director", "reason": "补充轻松情绪"}
                        ], "sound": "无声音"},
                        {"start": 8, "end": 12, "picture": "继续缓慢推近", "text_elements": [], "sound": "无声音"},
                    ],
                },
                "cover": "封面", "publish_direction": "分享日常", "ending": "自然收尾", "tradeoffs": "照片缺少连续动作",
            })
        for plan in plans:
            enrich(plan, self.record["asset_id"])
            for row in plan["viewer_plan"]["timeline"]:
                row["source_asset_ids"] = [self.record["asset_id"]]
            plan["execution_mode"] = "image_motion"
            plan["audio_contract"] = silent_audio_contract()
            plan["audio"]["preserve_original"] = False
            plan["image_motion_contract"] = image_motion_contract(plan["viewer_plan"]["timeline"], self.record["asset_id"])
        self.draft = {"schema_version": 1, "job_id": self.job.name, "workflow_mode": "creative", "plans": plans}
        self.save_draft()

    def save_draft(self):
        self.bind_analysis()
        save_json(self.job / "work" / "plan_drafts.json", self.draft)

    def bind_analysis(self):
        inputs = current_inputs(self.job)
        material = load_json(self.job / "work" / "material_understanding.json")
        references = {"reference_sources": load_json(self.job / "work" / "reference_sources.json")}
        mapping = {
            "schema_version": 1,
            "job_id": self.job.name,
            "inputs_digest": digest({
                "brief": inputs["brief"],
                "sources": inputs["sources"],
                "material": material,
                "references": references,
            }),
            "mappings": [],
            "summary": "未提供参考片，按原素材策划",
        }
        save_json(self.job / "work" / "creative_mapping.json", mapping)
        director_path = self.job / "work" / "director_brief.json"
        if director_path.exists():
            director = load_json(director_path)
            director["material_understanding_digest"] = digest(material)
            director["creative_mapping_digest"] = digest(mapping)
            save_json(director_path, director)

    def edit_brief(self, change):
        brief = load_json(self.job / "brief.json")
        change(brief)
        save_json(self.job / "brief.json", brief)

    def approved(self):
        propose(self.job)
        return confirm(self.job, "A", "选A，开始做")

    def test_short_user_answer_and_defaults_are_accepted(self):
        data = current_inputs(self.job)
        self.assertEqual(data["brief"]["audio_policy"], "optional")
        self.assertEqual(data["brief"]["requested_versions"], 1)
        self.assertNotIn("creative_brief", data["brief"])

    def test_template_is_not_required_but_missing_new_intake_fields_block(self):
        self.edit_brief(lambda b: b.pop("user_direction"))
        with self.assertRaises(ValueError):
            current_inputs(self.job)
        empty_job = create_job("空任务", "2026-09-15")
        self.assertNotIn("creative_brief", load_json(empty_job / "brief.json"))
        self.assertFalse((empty_job / "work" / "approval.json").exists())

    def test_missing_sources_and_open_questions_block(self):
        self.edit_brief(lambda b: b["blocking_questions"].append("必须保留哪个人？"))
        with self.assertRaisesRegex(ValueError, "仍待用户"):
            current_inputs(self.job)
        self.edit_brief(lambda b: b.update(blocking_questions=[]))
        save_json(self.job / "work" / "sources.json", {"schema_version": 1, "job_id": self.job.name, "sources": []})
        with self.assertRaisesRegex(ValueError, "尚未导入"):
            current_inputs(self.job)

    def test_analysis_records_are_required_before_proposal(self):
        (self.job / "work" / "director_brief.json").unlink()
        with self.assertRaisesRegex(ValueError, "导演策划"):
            propose(self.job)

    def test_new_video_plan_requires_explicit_text_strategy(self):
        self.draft["plans"][0].pop("text_strategy")
        self.save_draft()
        with self.assertRaisesRegex(ValueError, "字幕与画面文案策略"):
            propose(self.job)

    def test_director_can_choose_a_complete_no_text_plan(self):
        plan = self.draft["plans"][0]
        plan["text_strategy"] = {"mode": "none", "reason": "画面本身足以传达内容", "subtitle_scope": "none"}
        plan["viewer_plan"].update(video_title="不添加", video_subtitle="不添加")
        for row in plan["viewer_plan"]["timeline"]:
            row["text_elements"] = []
        self.save_draft()
        self.assertEqual(propose(self.job)["plans"][0]["text_strategy"]["mode"], "none")

    def test_user_direction_forces_a_extension_and_three_real_directions(self):
        self.draft["plans"][0]["creative_basis"]["origin"] = "llm_extension"
        self.save_draft()
        with self.assertRaisesRegex(ValueError, "计划 A"):
            propose(self.job)
        self.draft["plans"][0]["creative_basis"]["origin"] = "user_direction_extension"
        self.draft["plans"][1]["creative_dimensions"] = copy.deepcopy(self.draft["plans"][0]["creative_dimensions"])
        self.save_draft()
        with self.assertRaisesRegex(ValueError, "实质差异不足"):
            propose(self.job)

    def test_autonomous_mode_accepts_no_user_creative_direction(self):
        direction = {"provided": False, "raw_text": "", "hard_requirements": [], "preferences": []}
        self.edit_brief(lambda b: b.update(
            intake_mode="autonomous", creative_authority="llm", user_direction=direction,
            user_constraints={"must_use": [], "must_avoid": [], "other": []},
            inference_sources=["system_default"],
        ))
        director = load_json(self.job / "work" / "director_brief.json")
        director["user_direction"] = direction
        save_json(self.job / "work" / "director_brief.json", director)
        for plan in self.draft["plans"]:
            plan["creative_basis"].update(origin="llm_original", user_direction_used=False)
        self.save_draft()
        self.assertEqual(propose(self.job)["plans"][0]["creative_basis"]["origin"], "llm_original")

    def test_unconfirmed_blocks_and_one_selection_passes(self):
        propose(self.job)
        presentation = self.job / "work" / "plan_presentation.md"
        self.assertTrue(presentation.exists())
        self.assertEqual(presentation.read_text(encoding="utf-8"),
                         (self.job / "work" / "preproduction" / "r001" / "plan_presentation.md").read_text(encoding="utf-8"))
        with self.assertRaisesRegex(ValueError, "尚未确认"):
            check_confirmation(self.job)
        confirm(self.job, "B", "选B，开始做")
        self.assertEqual(check_confirmation(self.job)["selected_id"], "B")
        self.assertEqual(list((self.job / "work" / "versions").iterdir()), [])
        self.assertEqual(list((self.job / "output").iterdir()), [])

    def test_exactly_three_distinct_ids_required(self):
        for count in [1, 2, 4]:
            with self.subTest(count=count):
                draft = copy.deepcopy(self.draft)
                draft["plans"] = (draft["plans"] * 2)[:count]
                save_json(self.job / "work" / "plan_drafts.json", draft)
                with self.assertRaises(ValueError):
                    propose(self.job)
        self.draft["plans"][1]["id"] = "A"
        self.save_draft()
        with self.assertRaisesRegex(ValueError, "各一套"):
            propose(self.job)

    def test_unknown_asset_and_conflicting_preferences_rejected(self):
        original = copy.deepcopy(self.draft)
        for mutation in [
            lambda p: p["shots"][0].update(asset_id="f" * 16),
            lambda p: p.update(duration_sec=99),
            lambda p: p["audio"].update(bgm=True),
            lambda p: p["audio"].update(preserve_original=True),
            lambda p: p.update(format="static_image"),
        ]:
            self.draft = copy.deepcopy(original)
            mutation(self.draft["plans"][0])
            self.save_draft()
            with self.assertRaises(ValueError):
                propose(self.job)

    def test_brief_change_invalidates_confirmation(self):
        self.approved()
        self.edit_brief(lambda b: b["user_direction"]["preferences"].append("温暖"))
        with self.assertRaisesRegex(ValueError, "不一致|已改变"):
            check_confirmation(self.job)

    def test_source_change_invalidates_confirmation(self):
        self.approved()
        self.source.write_bytes(b"changed-source")
        with self.assertRaisesRegex(ValueError, "登记不一致"):
            check_confirmation(self.job)

    def test_candidate_change_invalidates_confirmation(self):
        self.approved()
        candidate_path = self.job / "work" / "plan_candidates.json"
        candidate = load_json(candidate_path)
        candidate["plans"][0]["hook"] = "另一个开头"
        save_json(candidate_path, candidate)
        with self.assertRaisesRegex(ValueError, "候选计划已改变"):
            check_confirmation(self.job)

    def test_reproposal_requires_new_confirmation_and_preserves_history(self):
        old = self.approved()
        self.draft["plans"][0]["hook"] = "合并后的开头"
        self.save_draft()
        candidate = propose(self.job)
        self.assertEqual(candidate["revision"], "r002")
        with self.assertRaisesRegex(ValueError, "不属于当前"):
            check_confirmation(self.job)
        confirm(self.job, "C", "你来选一套开始做", "authorized_delegate")
        self.assertEqual(check_confirmation(self.job)["mode"], "authorized_delegate")
        self.assertEqual(load_json(self.job / "work" / "preproduction" / "r001" / "approval.json"), old)

    def test_blank_confirmation_and_overwrite_are_rejected(self):
        propose(self.job)
        with self.assertRaises(ValueError):
            confirm(self.job, "A", "   ")
        confirm(self.job, "A", "选A")
        with self.assertRaisesRegex(ValueError, "已有确认"):
            confirm(self.job, "B", "改选B")

    def test_production_status_change_does_not_invalidate(self):
        self.approved()
        self.edit_brief(lambda b: b.update(status="producing"))
        self.assertEqual(check_confirmation(self.job)["selected_id"], "A")

    def test_custom_settings_pass_and_changes_invalidate(self):
        spec = {"width": 1920, "height": 1080, "aspect_ratio": "16:9"}
        self.edit_brief(lambda b: b.update(output_spec=spec, bgm_requested=True, target_duration_sec=[20, 20]))
        for plan in self.draft["plans"]:
            plan.update(output_spec=spec, duration_sec=20)
            plan["audio"].update(bgm=True, bgm_style="轻快钢琴", bgm_status="未选曲")
            plan["viewer_plan"]["timeline"][-1]["end"] = 20
            plan["image_motion_contract"] = image_motion_contract(plan["viewer_plan"]["timeline"], self.record["asset_id"])
            plan["audio_contract"] = silent_audio_contract()
            plan["audio_contract"]["bgm"].update(
                enabled=True, asset="library/bgm/tracks/mock.mp3",
                fingerprint={"algorithm": "sha256", "sha256": "0" * 64, "size": 1},
                style="轻快钢琴", volume=0.15,
            )
        self.save_draft()
        self.approved()
        self.assertEqual(check_confirmation(self.job)["selected_plan"]["output_spec"], spec)
        self.edit_brief(lambda b: b.update(output_spec={"width": 1080, "height": 1080, "aspect_ratio": "1:1"}))
        with self.assertRaises(ValueError):
            check_confirmation(self.job)

    def test_resolution_ratio_conflict_and_plan_mismatch_rejected(self):
        self.edit_brief(lambda b: b.update(output_spec={"width": 1920, "height": 1080, "aspect_ratio": "9:16"}))
        with self.assertRaisesRegex(ValueError, "分辨率与画面比例不一致"):
            current_inputs(self.job)
        self.edit_brief(lambda b: b.update(output_spec={"width": 1920, "height": 1080, "aspect_ratio": "16:9"}))
        self.save_draft()
        with self.assertRaisesRegex(ValueError, "分辨率或比例与用户要求不一致"):
            propose(self.job)

    def test_visual_settings_require_user_choice_and_flow_into_execution(self):
        self.draft["plans"][0]["visual"] = {
            "settings": {"preset": "warm", "exposure": 0.3}, "note": "暖色并略微提亮"
        }
        self.save_draft()
        with self.assertRaisesRegex(ValueError, "擅自添加"):
            propose(self.job)

        requested = {"mode": "preset", "preset": "warm", "overrides": {"exposure": 0.3}}
        self.edit_brief(lambda b: b.update(visual_preferences={"mode": "specified", "settings": requested}))
        for plan in self.draft["plans"]:
            plan["visual"] = {"settings": requested, "note": "按用户要求使用暖色并略微提亮"}
        self.save_draft()
        approval = self.approved()
        self.assertEqual(approval["selected_plan"]["visual"]["settings"], requested)

    def test_explicit_agent_choice_allows_plans_to_offer_different_filters(self):
        self.edit_brief(lambda b: b.update(visual_preferences={"mode": "agent_choice", "settings": {"mode": "none"}}))
        choices = [
            ({"mode": "none"}, "保持原片"),
            ({"mode": "preset", "preset": "natural", "overrides": {"contrast": 1.05}}, "自然增强"),
            ({"mode": "preset", "preset": "cinematic", "overrides": {"saturation": 0.9}}, "电影感"),
        ]
        for plan, (settings, note) in zip(self.draft["plans"], choices):
            plan["visual"] = {"settings": settings, "note": note}
        self.save_draft()
        candidate = propose(self.job)
        self.assertEqual([p["visual"]["settings"].get("preset", "none") for p in candidate["plans"]],
                         ["none", "natural", "cinematic"])

    def test_post_delivery_change_request_binds_parent_and_scope(self):
        parent_work = self.job / "work" / "versions" / "v001"
        parent_output = self.job / "output" / "v001"
        parent_plan = {
            "schema_version": 1, "job_id": self.job.name, "version": "v001", "title": "初版",
            "source_asset_ids": [self.record["asset_id"]], "creative_origin": "original",
            "reference_policy": "analysis_only", "format": "image_motion", "duration_sec": 12,
            "cover_time": 0.5, "visual": {"mode": "none"}, "quality_enhancement": False,
            "audio": {"policy": "optional", "preserve_original": True, "path": None},
            "cover": {"title": "初版", "subtitle": ""},
            "publish": {"title": "初版", "description": ""},
        }
        save_json(parent_work / "plan.json", parent_plan)
        save_json(parent_output / "manifest.json", {"fixture": True})
        request = create_change_request(self.job, "v001", ["visual"], "给初版加一个有氛围感的滤镜")
        self.assertEqual(request["parent_version"], "v001")
        self.assertEqual(request["scope"], ["visual"])
        for plan in self.draft["plans"]:
            plan.update(creative_origin="derive_from_version", parent_version="v001", change_scope=["visual"])
        self.save_draft()
        candidate = propose(self.job)
        self.assertEqual(candidate["change_request_id"], request["id"])

        child = copy.deepcopy(parent_plan)
        child.update(version="v002", creative_origin="derive_from_version", parent_version="v001",
                     visual={"mode": "preset", "preset": "cinematic"})
        enforce_change_scope(self.job, child, request)
        child["audio"] = {"policy": "optional", "preserve_original": True, "path": "another.mp3"}
        with self.assertRaisesRegex(ValueError, "同时修改了 audio"):
            enforce_change_scope(self.job, child, request)

    def test_visual_description_and_final_parameters_cannot_conflict(self):
        self.edit_brief(lambda b: b.update(visual_preferences={"mode": "agent_choice", "settings": {"mode": "none"}}))
        self.draft["plans"][0]["visual"] = {
            "settings": {"mode": "manual", "adjustments": {"temperature": -20}},
            "note": "明显偏暖的暖色调",
        }
        self.save_draft()
        with self.assertRaisesRegex(ValueError, "暖色.*负值"):
            propose(self.job)

    def test_multiple_sources_and_explicit_static_image(self):
        second = self.job / "input" / "second.jpg"
        Image.new("RGB", (32, 32), "black").save(second)
        record = source_record(second, self.job)
        save_json(self.job / "work" / "sources.json", {"schema_version": 1, "job_id": self.job.name, "sources": [self.record, record]})
        material = load_json(self.job / "work" / "material_understanding.json")
        material["sources"].append({
            "asset_id": record["asset_id"], "media_type": "image",
            "observations": [{
                "modality": "visual", "description": "测试视频主体位于画面中",
                "evidence": "已查看测试图片",
            }],
            "limitations": [],
        })
        save_json(self.job / "work" / "material_understanding.json", material)
        director = load_json(self.job / "work" / "director_brief.json")
        director["material_understanding_digest"] = digest(material)
        save_json(self.job / "work" / "director_brief.json", director)
        for plan in self.draft["plans"]:
            plan["shots"].append({"asset_id": record["asset_id"], "usage": "补充图片", "observation": "测试图片主体"})
        self.save_draft()
        self.approved()
        self.assertEqual(len(check_confirmation(self.job)["selected_plan"]["shots"]), 2)
        self.edit_brief(lambda b: b.update(output_format="static_image"))
        for plan in self.draft["plans"]:
            plan.update(format="static_image", duration_sec=0)
            plan["audio"].update(bgm=False, preserve_original=False)
            plan["viewer_plan"]["timeline"] = []
            plan["execution_mode"] = "static_image"
            plan["audio_contract"] = silent_audio_contract()
            plan.pop("image_motion_contract", None)
            plan["static_image_contract"] = {
                "asset_id": self.record["asset_id"], "mode": "cover", "focus_x": 0.5,
                "title_source": "viewer_plan.video_title", "subtitle_source": "none",
                "composition_reason": "主体居中，使用封面裁切保持主体可读",
            }
        self.save_draft()
        propose(self.job)
        confirm(self.job, "A", "确认改为静态图A")
        self.assertEqual(check_confirmation(self.job)["selected_plan"]["format"], "static_image")


    def test_unreviewed_source_in_timeline_rejected(self):
        self.draft["plans"][0]["viewer_plan"]["timeline"][0]["source_asset_ids"] = ["f" * 16]
        self.draft["plans"][0]["image_motion_contract"][0]["asset_id"] = "f" * 16
        self.save_draft()
        with self.assertRaisesRegex(ValueError, "实际评估"):
            propose(self.job)

    def test_execution_cannot_change_selected_copy_audio_material_or_duration(self):
        approval = self.approved()
        view = approval["selected_plan"]["viewer_plan"]
        plan = {
            "schema_version": 1, "job_id": self.job.name, "version": "v001", "title": "测试",
            "source_asset_ids": [self.record["asset_id"]], "creative_origin": "original",
            "reference_policy": "analysis_only", "format": "image_motion", "cover_time": 0.5,
            "duration_sec": 12, "audio": {"policy": "optional", "preserve_original": True, "path": None},
            "visual": {"mode": "none"},
            "selected_candidate_id": "A", "proposal_revision": approval["revision"],
            "approved_viewer_plan": view, "cover": {"title": view["cover_title"], "subtitle": ""},
            "publish": {"title": view["publish_title"], "description": "记录生活"},
            "text_source": "approved_viewer_plan",
            "image_segments": [
                {
                    "asset_id": self.record["asset_id"], "start": row["start"], "end": row["end"],
                    "motion": {"zoom_start": 1.0, "zoom_end": 1.05, "x_start": 0.5, "x_end": 0.5,
                               "y_start": 0.5, "y_end": 0.5},
                }
                for row in view["timeline"]
            ],
            "edge_fades": {"in": 0.0, "out": 0.0},
        }
        path = self.job / "work" / "versions" / "v001" / "plan.json"
        plan = transfer_content(approval["selected_plan"], plan)
        save_json(path, plan)
        self.assertEqual(check_execution(self.job, "v001")["selected_id"], "A")
        for mutate in [
            lambda p: p["cover"].update(title="换个标题"),
            lambda p: p["publish"].update(title="换发布标题"),
            lambda p: p["audio"].update(path="different.wav"),
            lambda p: p["audio"].update(preserve_original=True),
            lambda p: p.update(duration_sec=8),
            lambda p: p.update(source_asset_ids=["f" * 16]),
            lambda p: p.update(visual={"mode": "preset", "preset": "cinematic"}),
            lambda p: p.update(quality_enhancement=True),
            lambda p: p["approved_viewer_plan"].update(video_title="换主标题"),
        ]:
            changed = copy.deepcopy(plan)
            mutate(changed)
            save_json(path, changed)
            with self.assertRaises(ValueError):
                check_execution(self.job, "v001")


if __name__ == "__main__":
    unittest.main()

