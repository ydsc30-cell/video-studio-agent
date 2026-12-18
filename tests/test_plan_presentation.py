"""面向用户的展示必须完整、与登记数据一致。"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from plan_presentation import render_presentation, validate_viewer_plan
from content_fixtures import enrich


def sample():
    return enrich({
        "id": "A", "title": "细节分享", "format": "video", "duration_sec": 12, "edge_fades": {"in": 0.2, "out": 0.3},
        "output_spec": {"width": 1080, "height": 1920, "aspect_ratio": "9:16"},
        "cover": "主体近景", "user_fit": "把素材细节讲清楚", "tradeoffs": "无实拍动作",
        "creative_basis": {"origin": "llm_original", "user_direction_used": False, "description": "根据早餐细节主动策划"},
        "creative_dimensions": {
            "hook_type": "细节前置", "narrative_structure": "由局部到整体", "pacing": "均匀",
            "emotional_arc": "好奇到满足", "visual_strategy": "缓慢推近", "audio_strategy": "轻快音乐"
        },
        "visual": {"settings": {"preset": "warm", "exposure": 0.2, "saturation": 1.1}, "note": "让早餐看起来更温暖"},
        "text_strategy": {"mode": "creative_copy", "reason": "图片没有对白，用两句简短文案建立观看动机", "subtitle_scope": "none"},
        "audio": {"bgm": True, "preserve_original": False, "bgm_style": "轻快、中速、木吉他", "bgm_status": "未选曲",
                  "note": "图片无原声", "voiceover": "不添加", "sfx": "不添加"},
        "viewer_plan": {
            "finished_feel": "图片推近配两句短文字", "video_title": "先看这一口", "video_subtitle": "不添加",
            "cover_title": "早餐时间", "cover_subtitle": "今天吃什么", "publish_title": "今天的早餐记录",
            "timeline": [
                {"start": 0, "end": 3, "picture": "展示咬口", "text_elements": [
                    {"type": "video_title", "text": "先看这一口", "start": 0, "end": 2.5, "position": "top_safe", "source": "director", "reason": "用细节建立好奇"}
                ], "sound": "轻快吉他开始"},
                {"start": 3, "end": 8, "picture": "慢慢靠近", "text_elements": [
                    {"type": "creative_copy", "text": "你会选哪款？", "start": 4, "end": 8, "position": "lower", "source": "director", "reason": "邀请观众参与选择"}
                ], "sound": "吉他继续"},
                {"start": 8, "end": 12, "picture": "继续靠近后淡出", "text_elements": [], "sound": "音乐收尾"},
            ],
        },
    }, "0123456789abcdef")


class PresentationTests(unittest.TestCase):
    def test_three_plans_show_all_titles_audio_and_stages(self):
        plans = []
        for letter in "ABC":
            plan = sample()
            plan["id"] = letter
            plans.append(plan)
        result = render_presentation({"plans": plans})
        self.assertEqual(result.count("创意来源"), 3)
        self.assertEqual(result.count("这个方向的做法"), 3)
        for label in ["视频主标题", "视频副标题", "封面主标题", "封面副标题", "发布标题", "封面画面", "滤镜", "画面参数", "说明", "方案", "对白字幕范围", "导演判断", "背景音乐", "音乐风格", "选曲状态", "原声", "配音", "音效", "开头 ·", "中间 ·", "结尾 ·"]:
            marker = label if " ·" in label else f"- {label}"
            self.assertEqual(result.count(marker), 3, label)

    def test_gaps_overlap_incomplete_duration_and_missing_stage_rejected(self):
        for mutate in [
            lambda p: p["viewer_plan"]["timeline"][1].update(start=4),
            lambda p: p["viewer_plan"]["timeline"][1].update(start=2),
            lambda p: p["viewer_plan"]["timeline"][-1].update(end=11),
            lambda p: p["viewer_plan"].update(timeline=p["viewer_plan"]["timeline"][:2]),
        ]:
            plan = sample()
            mutate(plan)
            with self.assertRaises(ValueError):
                validate_viewer_plan(plan)

    def test_missing_title_placeholder_and_bgm_conflict_rejected(self):
        for mutate in [
            lambda p: p["viewer_plan"].update(video_subtitle="没有进入时间表的副标题"),
            lambda p: p["viewer_plan"]["timeline"][1]["text_elements"][0].update(text="同上"),
            lambda p: p["audio"].update(bgm=False),
            lambda p: p["audio"].update(bgm_style="不适用"),
        ]:
            plan = sample()
            mutate(plan)
            with self.assertRaises(ValueError):
                validate_viewer_plan(plan)

    def test_table_characters_are_escaped(self):
        plan = sample()
        plan["viewer_plan"]["timeline"][0]["picture"] = "画面A|B\n下一行"
        result = render_presentation({"plans": [plan]})
        self.assertIn("画面A&#124;B<br>下一行", result)

    def test_no_text_is_a_complete_valid_plan(self):
        plan = sample()
        plan["text_strategy"] = {"mode": "none", "reason": "画面自己能讲清楚", "subtitle_scope": "none"}
        plan["viewer_plan"].update(video_title="不添加", video_subtitle="不添加")
        for row in plan["viewer_plan"]["timeline"]:
            row["text_elements"] = []
        validate_viewer_plan(plan)
        result = render_presentation({"plans": [plan]})
        self.assertIn("无字幕、无画面文案", result)

    def test_text_strategy_conflicts_are_rejected(self):
        mutations = [
            lambda p: p["text_strategy"].update(mode="none"),
            lambda p: p["text_strategy"].update(mode="dialogue_subtitles", subtitle_scope="full"),
            lambda p: p["viewer_plan"]["timeline"][0]["text_elements"][0].update(source="transcript"),
            lambda p: p["viewer_plan"]["timeline"][0]["text_elements"][0].update(start=2.9, end=3.5),
        ]
        for mutate in mutations:
            plan = sample()
            mutate(plan)
            with self.assertRaises(ValueError):
                validate_viewer_plan(plan)

    def test_untyped_screen_text_cannot_bypass_title_planning(self):
        plan = sample()
        plan.pop("text_strategy")
        for row in plan["viewer_plan"]["timeline"]:
            row["screen_text"] = [item["text"] for item in row.pop("text_elements")] or ["无屏幕文字"]
        with self.assertRaisesRegex(ValueError, "对应类型"):
            validate_viewer_plan(plan)


if __name__ == "__main__":
    unittest.main()

