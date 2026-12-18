import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

TOOLS = Path(__file__).resolve().parents[1] / "tools"
sys.path.insert(0, str(TOOLS))

from contracts import audio_components, validate_audio_contract
from render import build_command, output_video_name, validate_timeline
from voiceover import list_voices, parse_srt


PROBE = {"w": 1920, "h": 1080, "duration": 10, "has_audio": False}
CFG = {"output_width": 320, "output_height": 568, "output_fps": 30}


def contract(voice_path, subtitle_path=None):
    fingerprint = {"algorithm": "sha256-full", "sha256": "0" * 64, "size": 5}
    return {
        "policy": "required",
        "original_audio": {
            "preserve": False, "gain": 0,
            "normalize": {"enabled": False, "integrated_lufs": -14, "true_peak_db": -1.5, "lra": 11},
            "fade_in": 0, "fade_out": 0, "dialogue_priority": False,
        },
        "bgm": {
            "enabled": False, "asset": None, "fingerprint": None, "style": None, "volume": 0,
            "fade_in": 0, "fade_out": 0,
            "ducking": {"enabled": False, "target": "original_audio", "amount_db": 0},
            "license": None, "attribution": None,
        },
        "voiceover": {
            "asset": str(voice_path), "fingerprint": fingerprint,
            "voice": "zh-CN-XiaoxiaoNeural", "voice_name": "晓晓", "text": "这是一段测试配音。",
            "script_source": "ai_director", "subtitles": subtitle_path is not None,
            "subtitle_asset": str(subtitle_path) if subtitle_path else None,
            "subtitle_fingerprint": fingerprint if subtitle_path else None,
            "volume": 1.0, "duration_sec": 2.0,
        },
        "sfx": [],
    }


class VoiceoverTests(unittest.TestCase):
    def test_voice_list_is_short_and_stable(self):
        voices = list_voices()
        self.assertEqual(len(voices), 6)
        self.assertEqual(voices[0]["id"], "zh-CN-XiaoxiaoNeural")
        self.assertTrue(all({"id", "name", "description"} == set(item) for item in voices))

    def test_contract_accepts_voiceover_and_counts_it_as_audio(self):
        value = contract("voiceover.mp3")
        self.assertEqual(validate_audio_contract(value, 5), value)
        self.assertEqual(audio_components(value), ["voiceover"])
        value["voiceover"]["duration_sec"] = 6
        with self.assertRaisesRegex(ValueError, "超过成片"):
            validate_audio_contract(value, 5)

    def test_srt_is_parsed_for_optional_voiceover_subtitles(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "voiceover.srt"
            path.write_text(
                "1\n00:00:00,100 --> 00:00:01,250\n第一句\n\n2\n00:00:01,300 --> 00:00:02,400\n第二句\n",
                encoding="utf-8",
            )
            cues = parse_srt(path)
        self.assertEqual([cue["text"] for cue in cues], ["第一句", "第二句"])
        self.assertEqual(cues[0]["start"], 0.1)
        self.assertEqual(cues[1]["position"], "bottom_safe")

    def test_render_mix_includes_confirmed_voiceover(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source, voice = root / "source.mp4", root / "voice.mp3"
            source.write_bytes(b"video")
            voice.write_bytes(b"voice")
            timeline = {
                "title": "配音测试",
                "contract_version": 1,
                "segments": [{"source": str(source), "in": 0, "out": 5, "speed": 1, "focus_x": 0.5,
                              "zoom": {"enabled": False, "type": None, "strength": 0}, "transition": None}],
                "audio_contract": contract(voice),
                "edge_fades": {"in": 0, "out": 0},
            }
            with patch("render.probe_video", return_value=PROBE), patch("render.probe_audio_duration", return_value=2.0):
                self.assertEqual(validate_timeline(timeline), [])
                command, _ = build_command(timeline, CFG, root / "out.mp4", None, True)
            graph = command[command.index("-filter_complex") + 1]
            self.assertIn("[1:a]atrim=duration=5.000", graph)
            self.assertIn("volume=1.0[avoice]", graph)
            self.assertIn("[aout]", command)
            self.assertEqual(output_video_name(timeline, False), "配音测试-无bgm-配音.mp4")


if __name__ == "__main__":
    unittest.main()
