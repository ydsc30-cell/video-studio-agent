"""正式计划的原声决定必须贯穿渲染与正式 QA。"""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

from check_output import evaluate_audio
from common import ffmpeg_path, ffprobe_path
from render import build_command, validate_timeline


PROBE_WITH_AUDIO = {"w": 320, "h": 180, "duration": 10, "has_audio": True}
CFG = {"output_width": 180, "output_height": 320, "output_fps": 30}
REVIEW = {"silence_mean_max_db": -60, "mean_volume_min_db": -35, "max_volume_cap_db": -1}


class AudioIntentRenderTests(unittest.TestCase):
    def command(self, directory, audio, *, bgm=False, sfx=False, preview=False):
        root = Path(directory)
        source = root / "source.mp4"
        source.write_bytes(b"source")
        timeline = {
            "segments": [{"source": str(source), "in": 0, "out": 2}],
            "audio": {"policy": "optional", "preserve_original": audio, "path": None},
        }
        if bgm:
            path = root / "bgm.wav"
            path.write_bytes(b"bgm")
            timeline["audio"]["path"] = str(path)
        if sfx:
            path = root / "sfx.wav"
            path.write_bytes(b"sfx")
            timeline["sfx"] = [{"path": str(path), "at": 0.5}]
        with patch("render.probe_video", return_value=PROBE_WITH_AUDIO), patch("render.find_font", return_value=None):
            return build_command(timeline, CFG, root / "out.mp4", None, preview)[0]

    def test_silent_plan_never_maps_source_audio_in_preview_or_formal(self):
        with tempfile.TemporaryDirectory() as directory:
            for preview in (True, False):
                command = self.command(directory, False, preview=preview)
                graph = command[command.index("-filter_complex") + 1]
                self.assertNotIn("[0:a]atrim", graph)
                self.assertIn("anullsrc=", graph)
                self.assertNotIn("[aout]", command)
                self.assertNotIn("-c:a", command)

    def test_preserved_original_is_mapped(self):
        with tempfile.TemporaryDirectory() as directory:
            command = self.command(directory, True)
            graph = command[command.index("-filter_complex") + 1]
            self.assertIn("[0:a]atrim", graph)
            self.assertIn("[aout]", command)
            self.assertIn("-c:a", command)

    def test_bgm_or_sfx_does_not_reenable_original_audio(self):
        with tempfile.TemporaryDirectory() as directory:
            for mode in ("bgm", "sfx"):
                command = self.command(directory, False, bgm=mode == "bgm", sfx=mode == "sfx")
                graph = command[command.index("-filter_complex") + 1]
                self.assertNotIn("[0:a]atrim", graph)
                self.assertIn("[aout]", command)
                self.assertIn("-c:a", command)

    def test_required_audio_rejects_disabled_original_without_bgm(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "source.mp4"
            source.write_bytes(b"source")
            timeline = {
                "segments": [{"source": str(source), "in": 0, "out": 2}],
                "audio": {"policy": "required", "preserve_original": False, "path": None},
            }
            with patch("render.probe_video", return_value=PROBE_WITH_AUDIO):
                errors = validate_timeline(timeline, audio_policy="required")
            self.assertTrue(any("required" in error for error in errors))

    def test_real_preview_and_formal_silent_outputs_have_no_audio_stream(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "source.mp4"
            subprocess.run([
                ffmpeg_path(), "-y", "-v", "error",
                "-f", "lavfi", "-i", "testsrc2=size=160x160:rate=15",
                "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000",
                "-t", "1", "-shortest", "-c:v", "libx264", "-threads", "1", "-c:a", "aac", str(source),
            ], check=True, capture_output=True)
            timeline = {
                "segments": [{"source": str(source), "in": 0, "out": 0.8}],
                "audio": {"policy": "optional", "preserve_original": False, "path": None},
            }
            cfg = {"output_width": 160, "output_height": 160, "output_fps": 15}
            for preview in (True, False):
                output = root / ("preview.mp4" if preview else "formal.mp4")
                command, _ = build_command(timeline, cfg, output, None, preview)
                command[-1:-1] = ["-threads", "1", "-filter_complex_threads", "1"]
                subprocess.run(command, check=True, capture_output=True)
                info = json.loads(subprocess.run([
                    ffprobe_path(), "-v", "error", "-show_streams", "-of", "json", str(output),
                ], check=True, capture_output=True, text=True).stdout)
                self.assertFalse(any(stream["codec_type"] == "audio" for stream in info["streams"]))


class AudioIntentQaTests(unittest.TestCase):
    def test_planned_silence_without_track_passes(self):
        issues, silent, _ = evaluate_audio(False, "optional", None, None, REVIEW, expected_audio=False)
        self.assertEqual(issues, [])
        self.assertFalse(silent)

    def test_planned_silence_with_minus_91_track_is_execution_conflict(self):
        issues, silent, _ = evaluate_audio(True, "optional", -91, -80, REVIEW, expected_audio=False)
        self.assertEqual(issues, ["计划要求静音，但成片仍包含音轨"])
        self.assertTrue(silent)

    def test_audible_plan_near_silence_has_specific_blocking_issue(self):
        issues, silent, _ = evaluate_audio(True, "optional", -91, -80, REVIEW, expected_audio=True)
        self.assertEqual(issues, ["计划要求有声，但成片实际接近静音（平均音量 -91dB）"])
        self.assertTrue(silent)

    def test_audible_plan_low_volume_still_blocks(self):
        issues, silent, _ = evaluate_audio(True, "optional", -50, -20, REVIEW, expected_audio=True)
        self.assertEqual(issues, ["平均音量过低 -50dB"])
        self.assertFalse(silent)


if __name__ == "__main__":
    unittest.main()
