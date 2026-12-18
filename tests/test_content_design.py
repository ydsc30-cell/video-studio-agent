"""文案策划与镜头交接验收；只使用临时夹具，不创建项目 jobs。"""
import copy
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import test_preproduction as fixture
from content_fixtures import video_shots
from content_design import transfer_content, check_content_execution
from common import load_json, save_json, validate_document
from preproduction import propose, confirm, check_execution, handoff_content, build_execution_plan, digest
from plan_presentation import render_presentation
from make_publish import render_publish_text
from make_subtitles import approved_cues


class ContentDesignTests(unittest.TestCase):
    def setUp(self):
        self.f = fixture.PreproductionTests()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.job = self.f.job
        self.plan = self.f.draft["plans"][0]

    def propose(self):
        self.f.save_draft()
        return propose(self.job)

    def test_publish_missing_records_cannot_propose(self):
        original = copy.deepcopy(self.plan)
        for field in ("title_candidates", "description_candidates", "evidence", "selection", "shareworthy_point", "description_added_value", "creative_expression"):
            with self.subTest(field=field):
                self.f.draft["plans"][0] = copy.deepcopy(original)
                del self.f.draft["plans"][0]["publish_planning"][field]
                with self.assertRaises(ValueError):
                    self.propose()
        for field in ("evidence", "audience_benefit", "strength", "risk", "angle"):
            self.f.draft["plans"][0] = copy.deepcopy(original)
            del self.f.draft["plans"][0]["publish_planning"]["title_candidates"][0][field]
            with self.assertRaises(ValueError):
                self.propose()

    def test_candidate_count_selection_reason_and_binding(self):
        original = copy.deepcopy(self.plan)
        changes = [
            lambda p: p["publish_planning"]["title_candidates"].pop(),
            lambda p: p["publish_planning"]["description_candidates"].pop(),
            lambda p: p["publish_planning"]["selection"].pop("comparison"),
            lambda p: p["publish_planning"]["selection"].pop("title_reason"),
            lambda p: p["publish_planning"]["selection"].update(title_id="missing"),
            lambda p: p["publish_planning"]["evidence"][0].update(observation_index=999),
            lambda p: p["publish"].update(description="导出前临时换文案"),
            lambda p: p["viewer_plan"].update(publish_description="展示中偷偷换文案"),
            lambda p: p["publish_planning"]["hashtag_reasons"].clear(),
        ]
        for change in changes:
            self.f.draft["plans"][0] = copy.deepcopy(original)
            change(self.f.draft["plans"][0])
            with self.assertRaises(ValueError):
                self.propose()

    def test_obvious_duplicate_and_fake_angle_rejected(self):
        candidates = self.plan["publish_planning"]["title_candidates"]
        candidates[1]["text"] = candidates[0]["text"] + "！"
        with self.assertRaisesRegex(ValueError, "重复"):
            self.propose()
        candidates[1]["text"] = "另一条标题"
        candidates[1]["angle"] = candidates[0]["angle"]
        with self.assertRaisesRegex(ValueError, "重新创作"):
            self.propose()
        rules = (Path(__file__).resolve().parents[1] / "docs/文案与镜头创作契约.md").read_text(encoding="utf-8")
        self.assertIn("同义词", rules)
        self.assertIn("必须重新创作", rules)
        self.assertIn("不能证明文案优秀", rules)

    def test_presentation_only_shows_selected_publish_and_screen_copy(self):
        candidate = self.propose()
        shown = render_presentation(candidate)
        for p in candidate["plans"]:
            self.assertIn(p["publish"]["title"], shown)
            self.assertIn(p["publish"]["description"], shown)
            self.assertIn(p["publish_direction"], shown)
        self.assertNotIn(self.plan["publish_planning"]["title_candidates"][1]["text"], shown)
        self.assertNotIn(self.plan["publish_planning"]["selection"]["comparison"], shown)
        self.assertNotIn("audience_benefit", shown)

    def test_copy_requires_benefit_reason_source_and_comparison(self):
        original = copy.deepcopy(self.plan)
        for field in ("benefit", "removal_loss", "beyond_picture_and_speech", "context_relation", "basis", "evidence", "duplication_review", "candidates", "comparison", "selection_reason"):
            self.f.draft["plans"][0] = copy.deepcopy(original)
            item = self.f.draft["plans"][0]["viewer_plan"]["timeline"][1]["text_elements"][0]
            del item["copy_design"][field]
            with self.assertRaises(ValueError):
                self.propose()
        for field in ("reason", "source"):
            self.f.draft["plans"][0] = copy.deepcopy(original)
            del self.f.draft["plans"][0]["viewer_plan"]["timeline"][1]["text_elements"][0][field]
            with self.assertRaises(ValueError):
                self.propose()

    def test_vague_value_and_exact_title_repetition_rejected(self):
        item = self.plan["viewer_plan"]["timeline"][1]["text_elements"][0]
        item["copy_design"]["benefit"] = "增强氛围"
        with self.assertRaisesRegex(ValueError, "空泛"):
            self.propose()
        item["copy_design"]["benefit"] = "建立观察者与画面细节的关系"
        item["text"] = self.plan["viewer_plan"]["video_title"]
        item["copy_design"]["candidates"][0]["text"] = item["text"]
        with self.assertRaisesRegex(ValueError, "重复"):
            self.propose()

    def test_video_title_requires_complete_planning_and_selected_text(self):
        original = copy.deepcopy(self.plan)
        required = ("function", "benefit", "removal_loss", "basis", "evidence", "material_relation",
                    "candidates", "selected_id", "comparison", "selection_reason")
        for field in required:
            self.f.draft["plans"][0] = copy.deepcopy(original)
            item = self.f.draft["plans"][0]["viewer_plan"]["timeline"][0]["text_elements"][0]
            del item["title_design"][field]
            with self.subTest(field=field), self.assertRaises(ValueError):
                self.propose()

        self.f.draft["plans"][0] = copy.deepcopy(original)
        item = self.f.draft["plans"][0]["viewer_plan"]["timeline"][0]["text_elements"][0]
        item["title_design"]["candidates"].pop()
        with self.assertRaises(ValueError):
            self.propose()

        self.f.draft["plans"][0] = copy.deepcopy(original)
        item = self.f.draft["plans"][0]["viewer_plan"]["timeline"][0]["text_elements"][0]
        item["title_design"]["candidates"][1]["angle"] = item["title_design"]["candidates"][0]["angle"]
        with self.assertRaisesRegex(ValueError, "重新创作"):
            self.propose()

        self.f.draft["plans"][0] = copy.deepcopy(original)
        item = self.f.draft["plans"][0]["viewer_plan"]["timeline"][0]["text_elements"][0]
        item["text"] = "没有从候选中选出的标题"
        with self.assertRaisesRegex(ValueError, "逐字来自选中候选"):
            self.propose()

    def test_video_subtitle_uses_its_own_planning_record(self):
        text = "从整体看到中央细节"
        view = self.plan["viewer_plan"]
        view["video_subtitle"] = text
        item = {"type": "video_subtitle", "text": text, "start": 0.2, "end": 2.5,
                "position": "upper", "source": "director", "reason": "补充观看路径",
                "title_design": copy.deepcopy(view["timeline"][0]["text_elements"][0]["title_design"])}
        item["title_design"]["candidates"][0]["text"] = text
        item["title_design"]["function"] = "补充主标题没有交代的观看路径"
        item["title_design"]["selection_reason"] = "与主标题形成信息递进并指向素材细节"
        view["timeline"][0]["text_elements"].append(item)
        self.propose()
        del item["title_design"]
        with self.assertRaises(ValueError):
            self.propose()

    def test_title_type_cannot_bypass_planning(self):
        item = self.plan["viewer_plan"]["timeline"][0]["text_elements"][0]
        item["type"] = "creative_copy"
        item["copy_design"] = copy.deepcopy(
            self.plan["viewer_plan"]["timeline"][1]["text_elements"][0]["copy_design"])
        item["copy_design"]["candidates"][0]["text"] = item["text"]
        item.pop("title_design")
        self.plan["viewer_plan"]["video_title"] = "另一个需要对应标题元素的主标题"
        self.plan["viewer_plan"]["cover_title"] = "不添加"
        with self.assertRaisesRegex(ValueError, "对应类型"):
            self.propose()

    def test_video_title_may_match_publish_copy_when_deliberately_selected(self):
        for publish_field in ("title", "description"):
            self.f.draft["plans"][0] = copy.deepcopy(self.plan)
            plan = self.f.draft["plans"][0]
            text = plan["publish"][publish_field]
            plan["viewer_plan"]["video_title"] = text
            item = plan["viewer_plan"]["timeline"][0]["text_elements"][0]
            item["text"] = text
            item["title_design"]["candidates"][0]["text"] = text
            item["title_design"]["selection_reason"] = "与发布表达呼应，统一包装并强化观众记忆"
            with self.subTest(publish_field=publish_field):
                self.propose()

    def test_completely_textless_plan_remains_valid(self):
        self.plan["text_strategy"] = {"mode": "none", "reason": "画面可独立表达", "subtitle_scope": "none"}
        self.plan["viewer_plan"].update(video_title="不添加", video_subtitle="不添加")
        for row in self.plan["viewer_plan"]["timeline"]:
            row["text_elements"] = []
        self.propose()
        self.assertEqual(approved_cues({"approved_viewer_plan": self.plan["viewer_plan"]}), [])

    def test_video_and_cover_text_are_independently_optional(self):
        original = copy.deepcopy(self.plan)

        # 视频无文字，封面保留标题。
        self.plan["text_strategy"] = {"mode": "none", "reason": "画面可独立表达", "subtitle_scope": "none"}
        self.plan["viewer_plan"].update(video_title="不添加", video_subtitle="不添加")
        for row in self.plan["viewer_plan"]["timeline"]:
            row["text_elements"] = []
        self.propose()

        # 视频保留标题，封面无文字。
        self.f.draft["plans"][0] = copy.deepcopy(original)
        self.f.draft["plans"][0]["viewer_plan"].update(cover_title="不添加", cover_subtitle="不添加")
        self.propose()

        # 视频和封面都没有文字。
        self.f.draft["plans"][0] = copy.deepcopy(original)
        plan = self.f.draft["plans"][0]
        plan["text_strategy"] = {"mode": "none", "reason": "画面可独立表达", "subtitle_scope": "none"}
        plan["viewer_plan"].update(video_title="不添加", video_subtitle="不添加",
                                   cover_title="不添加", cover_subtitle="不添加")
        for row in plan["viewer_plan"]["timeline"]:
            row["text_elements"] = []
        self.propose()

    def test_not_added_title_cannot_remain_on_timeline(self):
        self.plan["viewer_plan"]["video_title"] = "不添加"
        with self.assertRaisesRegex(ValueError, "不能出现对应标题"):
            self.propose()

    def test_copy_source_and_fact_labels_cannot_impersonate_other_roles(self):
        item = self.plan["viewer_plan"]["timeline"][1]["text_elements"][0]
        item["source"] = "material_fact"
        with self.assertRaisesRegex(ValueError, "basis"):
            self.propose()
        item["source"] = "director"
        item["type"] = "time_label"
        item["evidence"] = [{"asset_id": self.f.record["asset_id"], "observation_index": 0}]
        with self.assertRaises(ValueError):
            self.propose()

    def test_candidate_video_requires_each_shot_reason_and_valid_row(self):
        self.video_fixture()
        original = copy.deepcopy(self.plan["shots"][0])
        for field in original["design"]:
            self.plan["shots"][0] = copy.deepcopy(original)
            del self.plan["shots"][0]["design"][field]
            with self.assertRaises(ValueError):
                self.propose()
        self.plan["shots"][0] = copy.deepcopy(original)
        self.plan["shots"][0]["design"]["timeline_index"] = 99
        with self.assertRaisesRegex(ValueError, "时间段"):
            self.propose()

    def test_execution_allows_multiple_shots_in_one_confirmed_row(self):
        selected, execution, _ = self.execution()
        first = copy.deepcopy(selected["shots"][0])
        first["source_end"] = 1
        second = copy.deepcopy(selected["shots"][0])
        second.update(shot_id="s0b", source_start=1)
        selected["shots"][:1] = [first, second]
        execution["segments"] = [{"shot_id": s["shot_id"], "asset_id": s["asset_id"], "in": s["source_start"], "out": s["source_end"]} for s in selected["shots"]]
        execution = transfer_content(selected, execution)
        check_content_execution(selected, execution)

    def video_fixture(self):
        # 本组只测试交接结构，媒体解码由既有真实 FFmpeg 集成测试覆盖。
        brief = load_json(self.job / "brief.json")
        brief["preserve_original_audio"] = True
        save_json(self.job / "brief.json", brief)
        probe = patch("reference_analysis.probe", return_value={})
        summary = patch("reference_analysis.summarize", return_value={"duration_sec": 12})
        probe.start()
        summary.start()
        self.addCleanup(probe.stop)
        self.addCleanup(summary.stop)
        material = load_json(self.job / "work/material_understanding.json")
        material["sources"][0]["media_type"] = "video"
        material["sources"][0]["observations"][0].update(source_start=0, source_end=12)
        save_json(self.job / "work/material_understanding.json", material)
        director = load_json(self.job / "work/director_brief.json")
        director["material_understanding_digest"] = digest(material)
        save_json(self.job / "work/director_brief.json", director)
        for p in self.f.draft["plans"]:
            video_shots(p, self.f.record["asset_id"], p["shots"][0]["observation"])
        self.f.save_draft()

    def execution(self):
        self.video_fixture()
        self.propose()
        approval = confirm(self.job, "A", "测试选择A")
        selected = approval["selected_plan"]
        execution = {
            "schema_version": 1, "job_id": self.job.name, "version": "v001", "title": "测试",
            "source_asset_ids": [self.f.record["asset_id"]], "creative_origin": "original", "reference_policy": "analysis_only",
            "format": "video_timeline", "cover_time": 0.5, "edge_fades": selected["edge_fades"],
            "audio": {"policy": "optional", "preserve_original": True, "path": None},
            "visual": {"mode": "none"}, "selected_candidate_id": "A", "proposal_revision": approval["revision"],
            "text_source": "approved_viewer_plan", "cover": {"title": selected["viewer_plan"]["cover_title"], "subtitle": ""},
            "segments": [{"shot_id": shot["shot_id"], "asset_id": shot["asset_id"], "in": shot["source_start"], "out": shot["source_end"],
                          "viewer_segment_index": shot["design"]["timeline_index"]} for shot in selected["shots"]],
        }
        path = self.job / "work/versions/v001/plan.json"
        save_json(path, execution)
        result = handoff_content(self.job, "v001")
        check_execution(self.job, "v001")
        return selected, result, path

    def test_handoff_preserves_all_design_fields_and_final_publish(self):
        selected, result, path = self.execution()
        for shot, seg in zip(selected["shots"], result["segments"]):
            self.assertEqual(shot["design"], seg["design"])
        self.assertEqual(result["publish"], selected["publish"])
        self.assertEqual(result["publish_planning"], selected["publish_planning"])
        self.assertEqual(result["approved_shots"], selected["shots"])
        self.assertEqual(load_json(path), result)
        # 深复制而非共享可变对象。
        copied = transfer_content(selected, result)
        copied["segments"][0]["design"]["narrative_function"] = "改变"
        self.assertNotEqual(copied["segments"][0]["design"], selected["shots"][0]["design"])

    def test_execution_rejects_missing_or_changed_every_shot_reason(self):
        selected, result, path = self.execution()
        for field in selected["shots"][0]["design"]:
            for delete in (True, False):
                changed = copy.deepcopy(result)
                if delete:
                    del changed["segments"][0]["design"][field]
                else:
                    changed["segments"][0]["design"][field] = 1 if field == "timeline_index" else "擅改理由"
                save_json(path, changed)
                with self.subTest(field=field, delete=delete), self.assertRaises(ValueError):
                    check_execution(self.job, "v001")

    def test_execution_rejects_cut_reorder_speed_and_publish_drift(self):
        selected, result, path = self.execution()
        for change in (
            lambda p: p["segments"][0].update(out=2),
            lambda p: p["segments"].reverse(),
            lambda p: p["segments"][0].update(speed=0.5),
            lambda p: p["publish"].update(description="换正文"),
            lambda p: p["publish"].update(hashtags=["无关热点"]),
            lambda p: p.pop("publish_planning"),
            lambda p: p.pop("approved_shots"),
        ):
            changed = copy.deepcopy(result)
            change(changed)
            save_json(path, changed)
            with self.assertRaises(ValueError):
                check_execution(self.job, "v001")

    def test_generated_execution_plan_is_idempotent_and_locks_viewing_parameters(self):
        self.video_fixture()
        for candidate in self.f.draft["plans"]:
            candidate["shots"][0]["source_end"] = 3.3
            candidate["shots"][0]["execution_intent"]["transition_out"] = {"type": "dissolve", "duration": 0.3}
            candidate["shots"][0]["execution_intent"]["transition_reason"] = "用0.3秒溶解衔接下一状态"
        self.f.save_draft()
        self.propose()
        confirm(self.job, "A", "确认包含变速、裁切、推拉和转场的A方案")
        first = build_execution_plan(self.job, "v001")
        second = build_execution_plan(self.job, "v001")
        self.assertEqual(first, second)
        path = self.job / "work/versions/v001/plan.json"
        mutations = (
            lambda p: p["segments"][0].update(speed=0.9),
            lambda p: p["segments"][0].update(focus_x=0.2),
            lambda p: p["segments"][0].update(zoom={"enabled": True, "type": "in", "strength": 0.1}),
            lambda p: p["segments"][0]["transition"].update(type="fade"),
            lambda p: p["segments"][0]["transition"].update(duration=0.4),
        )
        for mutate in mutations:
            changed = copy.deepcopy(first)
            mutate(changed)
            save_json(path, changed)
            with self.assertRaises(ValueError):
                check_execution(self.job, "v001")

    def test_subtitle_requires_verified_source_and_exports_selected_text(self):
        self.video_fixture()
        self.plan["text_strategy"].update(mode="mixed", subtitle_scope="selective")
        row = self.plan["viewer_plan"]["timeline"][1]
        item = {"type": "dialogue_subtitle", "text": "请看中央。", "source": "transcript", "start": 4, "end": 6,
                "position": "bottom_safe", "reason": "帮助理解这句原声"}
        row["text_elements"] = [item]
        with self.assertRaises(ValueError):
            self.propose()
        item["verified_speech"] = {"asset_id": self.f.record["asset_id"], "source_start": 4, "source_end": 6,
                                   "original_text": "请看中央。", "verified": True, "verification_note": "合成测试记录", "edit_reason": "保留原文"}
        self.propose()
        cues = approved_cues({"approved_viewer_plan": self.plan["viewer_plan"]})
        self.assertIn("请看中央。", [c["text"] for c in cues])
        for changes in ({"verified": False}, {"asset_id": "f" * 16}, {"source_end": 99}):
            original = copy.deepcopy(item["verified_speech"])
            item["verified_speech"].update(changes)
            with self.assertRaises(ValueError):
                self.propose()
            item["verified_speech"] = original

    def test_export_only_final_copy_no_candidates_and_no_mutation(self):
        selected, result, path = self.execution()
        original = copy.deepcopy(result)
        text, _ = render_publish_text(result)
        self.assertIn(result["publish"]["title"], text)
        self.assertIn(result["publish"]["description"], text)
        self.assertNotIn(selected["publish_planning"]["title_candidates"][1]["text"], text)
        self.assertEqual(original, result)
        import make_publish
        with patch.object(sys, "argv", ["make_publish", "--job", str(self.job), "--version", "v001"]):
            make_publish.main()
        self.assertEqual((self.job / "output/v001/publish.txt").read_text(encoding="utf-8"), text)
        changed = copy.deepcopy(result)
        changed["publish"]["description"] = "导出前临时修改"
        save_json(path, changed)
        with patch.object(sys, "argv", ["make_publish", "--job", str(self.job), "--version", "v001"]), self.assertRaises(ValueError):
            make_publish.main()

    def test_schema_rejects_formal_missing_content(self):
        _, result, _ = self.execution()
        for field in ("publish", "publish_planning", "approved_shots", "approved_viewer_plan"):
            changed = copy.deepcopy(result)
            del changed[field]
            with self.assertRaises(ValueError):
                validate_document(changed, "plan")
        changed = copy.deepcopy(result)
        del changed["audio"]["preserve_original"]
        with self.assertRaises(ValueError):
            validate_document(changed, "plan")


if __name__ == "__main__":
    unittest.main()
