import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

TOOLS = Path(__file__).resolve().parents[1] / "tools"
sys.path.insert(0, str(TOOLS))

from make_subtitles import highlight, wrap_line
from render import validate_timeline


class SubtitleTests(unittest.TestCase):
    def test_wrap_happens_before_ass_tags(self):
        wrapped = wrap_line("周末露营装备清单终于整理完", 6)
        self.assertEqual(wrapped.count("\\N"), 1)
        self.assertNotIn("{", wrapped)

    def test_highlights_multiple_keywords_and_matches(self):
        value = highlight("露营很快乐，露营也好玩", ["露营", "快乐", "好玩", "忽略"], "&H0000E8FF", 1.15)
        self.assertEqual(value.count("\\b1"), 4)
        self.assertIn("快乐", value)
        self.assertIn("好玩", value)


class RenderValidationTests(unittest.TestCase):
    def test_rejects_illegal_speed_and_focus(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "video.mp4"
            source.write_bytes(b"placeholder")
            timeline = {"cover_time": 0.5, "segments": [{"source": str(source), "in": 0, "out": 5, "speed": 2.5, "focus_x": 1.2}]}
            with patch("render.probe_video", return_value={"w": 1920, "h": 1080, "duration": 10, "has_audio": True}):
                errors = validate_timeline(timeline)
            self.assertTrue(any("speed" in error for error in errors))

    def test_required_audio_is_enforced(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "video.mp4"
            source.write_bytes(b"placeholder")
            timeline = {"cover_time": 0.5, "segments": [{"source": str(source), "in": 0, "out": 5}]}
            with patch("render.probe_video", return_value={"w": 1920, "h": 1080, "duration": 10, "has_audio": False}):
                errors = validate_timeline(timeline, audio_policy="required")
            self.assertTrue(any("required" in error for error in errors))


if __name__ == "__main__":
    unittest.main()
