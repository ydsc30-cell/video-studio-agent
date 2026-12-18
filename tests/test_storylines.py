"""HyperFrames 故事线领域模块测试；只使用临时任务，不触碰真实 jobs。"""
import copy
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from common import create_job, save_json
from storylines import render_storylines, validate_storylines, write_storylines


ASSET_ONE = "0123456789abcdef"
ASSET_TWO = "fedcba9876543210"
OUTPUT_SPEC = {"width": 1920, "height": 1080, "aspect_ratio": "16:9"}


def storyline(storyline_id, name, world, device, form, source_ids, bold=False):
    return {
        "id": storyline_id,
        "name": name,
        "one_thing": "一个真实输入可以变成可分享的成片",
        "viewer": "需要在发布前快速做出说明视频的产品运营",
        "world": world,
        "device": device,
        "form": form,
        "viewer_experience": "观众先看到一个具体任务，再看到同一输入得到结果。观众感到过程清楚，并记住这个变化。",
        "first_two_seconds": "第0帧出现真实输入和待发布提示，第1秒输入边缘开始转化为第一张画面。",
        "beats": ["真实任务与输入建立需求", "同一输入经过三个可见变化", "结果正常速度播放并留下名称"],
        "look": "明亮桌面、无衬线大字，只使用来自输入截图的蓝色作为强调色",
        "sound": "服从 brief：不自动添加配音或 BGM，仅保留已选择的动作音效",
        "source_asset_ids": source_ids,
        "source_notes": "输入截图来自本任务已登记素材；没有素材支持的画面不伪造。",
        "duration_range": [20, 35],
        "output_spec": copy.deepcopy(OUTPUT_SPEC),
        "assumptions": "按16:9制作；不购买素材、字体、配音或音乐。",
        "tradeoffs": "信息清晰优先于视觉奇观，复杂界面只保留当前操作所需区域。",
        "bold": bold,
        "engine": "hyperframes",
    }


def creative_candidate(job_id):
    return {
        "schema_version": 1,
        "job_id": job_id,
        "workflow_mode": "creative",
        "recommended_id": "B",
        "recommendation_reason": "真实发布场景最容易让陌生观众跟随并记住",
        "plans": [
            storyline("A", "对象接力", "真实桌面与产品界面", "一个对象穿过应用", "物体到物体的匹配剪辑", [ASSET_ONE]),
            storyline("B", "发布日前夕", "产品运营的发布日工作台", "发布前一刻产生的需要", "连续一镜到底穿过任务", [ASSET_TWO]),
            storyline("C", "文字自己论证", "纯白字体与色块空间", "大号文字承担论证", "按动作节拍硬切", [], bold=True),
        ],
    }


class StorylineTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        jobs = patch("common.JOBS_DIR", Path(self.temp.name))
        jobs.start()
        self.addCleanup(jobs.stop)
        self.job = create_job("故事线", "2026-12-15")
        save_json(self.job / "work" / "sources.json", {
            "schema_version": 1,
            "job_id": self.job.name,
            "sources": [
                {"asset_id": ASSET_ONE, "path": "input/one.png", "name": "one.png", "size": 1,
                 "fingerprint": {"algorithm": "sha256-full", "sha256": "0" * 64, "size": 1}},
                {"asset_id": ASSET_TWO, "path": "input/two.png", "name": "two.png", "size": 1,
                 "fingerprint": {"algorithm": "sha256-full", "sha256": "1" * 64, "size": 1}},
            ],
        })
        self.candidate = creative_candidate(self.job.name)

    def test_three_real_storylines_pass_and_empty_sources_allow_pure_motion(self):
        self.assertIs(validate_storylines(self.job, self.candidate), self.candidate)
        self.assertEqual(self.candidate["plans"][2]["source_asset_ids"], [])
        # 推荐可以独立于 A，且 A 不需要承担“用户方向延伸”的旧角色。
        self.assertEqual(self.candidate["recommended_id"], "B")

    def test_title_only_and_single_dimension_changes_are_rejected(self):
        changed = copy.deepcopy(self.candidate)
        replacement = copy.deepcopy(changed["plans"][0])
        replacement.update(id="B", name="只换了一个标题", bold=False)
        changed["plans"][1] = replacement
        with self.assertRaisesRegex(ValueError, "缺少实质差异"):
            validate_storylines(self.job, changed)

        changed = copy.deepcopy(self.candidate)
        changed["plans"][1]["world"] = changed["plans"][0]["world"]
        changed["plans"][1]["device"] = changed["plans"][0]["device"]
        with self.assertRaisesRegex(ValueError, "至少两项"):
            validate_storylines(self.job, changed)

    def test_exactly_one_bold_storyline_is_required(self):
        for mutate in [
            lambda candidate: candidate["plans"][2].update(bold=False),
            lambda candidate: candidate["plans"][0].update(bold=True),
        ]:
            changed = copy.deepcopy(self.candidate)
            mutate(changed)
            with self.subTest(bold=[plan["bold"] for plan in changed["plans"]]):
                with self.assertRaisesRegex(ValueError, "恰好一案"):
                    validate_storylines(self.job, changed)

    def test_recommendation_is_first_without_relabeling_and_all_fields_render(self):
        self.candidate["recommended_id"] = "C"
        markdown = render_storylines(self.candidate)
        self.assertLess(markdown.index("## C｜"), markdown.index("## A｜"))
        self.assertLess(markdown.index("## A｜"), markdown.index("## B｜"))
        self.assertIn(self.candidate["recommendation_reason"], markdown)
        for plan in self.candidate["plans"]:
            for field in (
                "world", "device", "form", "first_two_seconds", "look", "sound",
                "source_notes", "assumptions", "tradeoffs",
            ):
                self.assertIn(plan[field], markdown, f"{plan['id']}.{field}")
            for beat in plan["beats"]:
                self.assertIn(beat, markdown)
        self.assertIn("20～35 秒；1920×1080；16:9", markdown)
        self.assertIn("不引用原素材，采用纯动效", markdown)
        self.assertNotIn("是否需要配音", markdown)

    def test_unknown_source_is_rejected(self):
        self.candidate["plans"][0]["source_asset_ids"] = ["a" * 16]
        with self.assertRaisesRegex(ValueError, "sources 之外"):
            validate_storylines(self.job, self.candidate)

    def test_direct_edit_has_only_direct_and_writes_storylines_markdown(self):
        direct = storyline(
            "DIRECT", "按指定时间码裁剪", "原片时间轴", "保留0至5秒并删除其余部分",
            "单段硬切，不增加创意转场", [ASSET_ONE],
        )
        # 保持 DIRECT 同样显式记录全部故事字段，但不生成任何 A/B/C。
        direct["engine"] = "ffmpeg"
        candidate = {
            "schema_version": 1,
            "job_id": self.job.name,
            "workflow_mode": "direct_edit",
            "plans": [direct],
        }
        self.assertIs(validate_storylines(self.job, candidate), candidate)
        markdown = render_storylines(candidate)
        self.assertIn("# 直接执行清单", markdown)
        self.assertEqual(markdown.count("## DIRECT｜"), 1)
        self.assertNotIn("## A｜", markdown)
        path = write_storylines(self.job, candidate)
        self.assertEqual(path, self.job / "work" / "STORYLINES.md")
        self.assertEqual(path.read_text(encoding="utf-8"), markdown)

        invalid = copy.deepcopy(candidate)
        invalid["plans"] = copy.deepcopy(self.candidate["plans"])
        with self.assertRaises(ValueError):
            validate_storylines(self.job, invalid)

    def test_required_fields_extra_fields_and_two_sentence_experience_are_enforced(self):
        changed = copy.deepcopy(self.candidate)
        changed["plans"][0].pop("world")
        with self.assertRaisesRegex(ValueError, "world"):
            validate_storylines(self.job, changed)

        changed = copy.deepcopy(self.candidate)
        changed["plans"][0]["legacy_audio_contract"] = {}
        with self.assertRaisesRegex(ValueError, "Additional properties"):
            validate_storylines(self.job, changed)

        changed = copy.deepcopy(self.candidate)
        changed["plans"][0]["viewer_experience"] = "观众看到结果。"
        with self.assertRaisesRegex(ValueError, "恰好两句"):
            validate_storylines(self.job, changed)


if __name__ == "__main__":
    unittest.main()
