"""任务尺寸隔离、字幕画布与预览/成片尺寸传递。"""
import sys
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from common import load_config, validate_output_spec, ffmpeg_path, ffprobe_path
from make_subtitles import build_ass
from render import build_command


class OutputSpecTests(unittest.TestCase):
    def test_real_render_respects_dimensions_duration_and_bgm(self):
        """小尺寸、单线程合成夹具，不生成真实创作任务或使用用户素材。"""
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source, bgm = root / "fixture.mp4", root / "tone.wav"
            subprocess.run([ffmpeg_path(), "-y", "-v", "error", "-f", "lavfi", "-i",
                            "testsrc2=size=320x180:rate=30", "-t", "2", "-c:v", "libx264", "-threads", "1",
                            str(source)], check=True, capture_output=True)
            subprocess.run([ffmpeg_path(), "-y", "-v", "error", "-f", "lavfi", "-i",
                            "sine=frequency=440:sample_rate=44100", "-t", "2", str(bgm)],
                           check=True, capture_output=True)
            for width, height, ratio, music in [(320, 180, "16:9", False), (180, 320, "9:16", True), (240, 240, "1:1", False)]:
                spec = {"width": width, "height": height, "aspect_ratio": ratio}
                with patch("common.load_brief", return_value={"output_spec": spec}):
                    cfg = load_config("fixture-job")
                timeline = {"segments": [{"source": str(source), "in": 0, "out": 1.2}],
                            "audio": {"path": str(bgm) if music else None, "policy": "optional",
                                      "preserve_original": False, "volume": 0.15}}
                if width == 180:
                    timeline["visual"] = {"preset": "warm", "exposure": 0.2, "contrast": 1.05, "sharpen": 0.2}
                    timeline["quality_enhancement"] = True
                out = root / f"{width}x{height}.mp4"
                command, _ = build_command(timeline, cfg, out, None, False)
                command[-1:-1] = ["-threads", "1", "-filter_complex_threads", "1"]
                subprocess.run(command, check=True, capture_output=True)
                result = subprocess.run([ffprobe_path(), "-v", "error", "-show_streams", "-show_format",
                                         "-of", "json", str(out)], check=True, capture_output=True, text=True)
                data = json.loads(result.stdout)
                video = next(s for s in data["streams"] if s["codec_type"] == "video")
                self.assertEqual((video["width"], video["height"]), (width, height))
                self.assertAlmostEqual(float(data["format"]["duration"]), 1.2, delta=0.05)
                self.assertEqual(any(s["codec_type"] == "audio" for s in data["streams"]), music)

    def test_job_configuration_is_isolated_and_legacy_falls_back(self):
        base = load_config()
        with patch("common.load_brief", return_value={"output_spec": {"width": 1920, "height": 1080, "aspect_ratio": "16:9"}}):
            custom = load_config("job")
        self.assertEqual((custom["output_width"], custom["output_height"]), (1920, 1080))
        self.assertEqual(load_config(), base)
        with patch("common.load_brief", return_value={}):
            self.assertEqual(load_config("old-job"), base)

    def test_bad_dimensions_and_ratio_fail(self):
        for width, height, ratio in [(0, 1920, "9:16"), (1079, 1920, "9:16"), (1080, 1920, "16:9"), (1080, 1920, "0:16")]:
            with self.subTest(width=width, ratio=ratio), self.assertRaises(ValueError):
                validate_output_spec({"width": width, "height": height, "aspect_ratio": ratio})

    def test_subtitle_and_render_sizes_follow_job_configuration(self):
        for width, height, preview_size in [(1080, 1920, "540:960"), (1920, 1080, "540:304"), (1080, 1080, "540:540")]:
            cfg = load_config()
            cfg.update(output_width=width, output_height=height)
            ass = build_ass([], cfg)
            self.assertIn(f"PlayResX: {width}", ass)
            self.assertIn(f"PlayResY: {height}", ass)
            with tempfile.TemporaryDirectory() as directory:
                source = Path(directory) / "source.mp4"
                timeline = {"segments": [{"source": str(source), "in": 0, "out": 1}]}
                for preview, size in [(False, f"{width}:{height}"), (True, preview_size)]:
                    with patch("render.probe_video", return_value={"w": 1920, "h": 1080, "duration": 1, "has_audio": False}), patch("render.find_font", return_value=None):
                        command, _ = build_command(timeline, cfg, Path(directory) / "out.mp4", None, preview)
                    self.assertIn(f"scale={size}", " ".join(command))


if __name__ == "__main__":
    unittest.main()
