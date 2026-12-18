import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

TOOLS = Path(__file__).resolve().parents[1] / "tools"
sys.path.insert(0, str(TOOLS))

from common import resolve_version_name, slugify
from make_publish import render_publish_text
from render import (build_command, ensure_version_output_writable, output_video_name, resolve_visual_settings, validate_timeline,
                    visual_filter_chain, wrap_cover_title, preview_artifact_paths, cleanup_preview_artifacts)

PROBE = {"w": 1920, "h": 1080, "duration": 30, "has_audio": True}


def make_timeline(directory, segments, **extra):
    src = Path(directory) / "video.mp4"
    src.write_bytes(b"placeholder")
    for seg in segments:
        seg.setdefault("source", str(src))
    return {"cover_time": 0.5, "segments": segments, **extra}


class TransitionValidationTests(unittest.TestCase):
    def test_still_hold_is_independent_of_image_demuxer_duration(self):
        with tempfile.TemporaryDirectory() as directory:
            image = Path(directory) / "photo.jpg"
            image.touch()
            timeline = make_timeline(directory, [
                {"in": 0, "out": 2},
                {"source": str(image), "still_image": True, "in": 0, "out": 3},
            ])
            with patch("render.probe_video", side_effect=[PROBE, {**PROBE, "duration": 0.04, "has_audio": False}]):
                self.assertEqual(validate_timeline(timeline), [])

    def test_valid_transition_reduces_total(self):
        with tempfile.TemporaryDirectory() as directory:
            timeline = make_timeline(directory, [
                {"in": 0, "out": 5, "transition": {"type": "fade", "duration": 0.5}},
                {"in": 0, "out": 5},
            ])
            with patch("render.probe_video", return_value=PROBE):
                self.assertEqual(validate_timeline(timeline), [])

    def test_rejects_transition_on_last_segment(self):
        with tempfile.TemporaryDirectory() as directory:
            timeline = make_timeline(directory, [{"in": 0, "out": 5, "transition": {"type": "fade"}}])
            with patch("render.probe_video", return_value=PROBE):
                errors = validate_timeline(timeline)
            self.assertTrue(any("最后一个片段" in error for error in errors))

    def test_rejects_unknown_type_and_long_duration(self):
        with tempfile.TemporaryDirectory() as directory:
            timeline = make_timeline(directory, [
                {"in": 0, "out": 5, "transition": {"type": "spin", "duration": 2.0}},
                {"in": 0, "out": 5},
            ])
            with patch("render.probe_video", return_value=PROBE):
                errors = validate_timeline(timeline)
            self.assertTrue(any("不支持的转场" in error for error in errors))
            self.assertTrue(any("0.2~1.5" in error for error in errors))

    def test_rejects_transition_longer_than_segment(self):
        with tempfile.TemporaryDirectory() as directory:
            timeline = make_timeline(directory, [
                {"in": 0, "out": 1, "transition": {"type": "fade", "duration": 1.2}},
                {"in": 0, "out": 5},
            ])
            with patch("render.probe_video", return_value=PROBE):
                errors = validate_timeline(timeline)
            self.assertTrue(any("较短者" in error for error in errors))


class SfxValidationTests(unittest.TestCase):
    def test_rejects_missing_sfx_file(self):
        with tempfile.TemporaryDirectory() as directory:
            timeline = make_timeline(directory, [{"in": 0, "out": 5}],
                                     sfx=[{"path": "library/sfx/none.wav", "at": 1.0}])
            with patch("render.probe_video", return_value=PROBE):
                errors = validate_timeline(timeline)
            self.assertTrue(any("音效文件不存在" in error for error in errors))

    def test_rejects_sfx_beyond_total(self):
        with tempfile.TemporaryDirectory() as directory:
            sfx = Path(directory) / "ding.wav"
            sfx.write_bytes(b"RIFF")
            timeline = make_timeline(directory, [{"in": 0, "out": 5}],
                                     sfx=[{"path": str(sfx), "at": 6.0}])
            with patch("render.probe_video", return_value=PROBE):
                errors = validate_timeline(timeline)
            self.assertTrue(any("超出成片时长" in error for error in errors))

    def test_accepts_valid_sfx(self):
        with tempfile.TemporaryDirectory() as directory:
            sfx = Path(directory) / "ding.wav"
            sfx.write_bytes(b"RIFF")
            timeline = make_timeline(directory, [{"in": 0, "out": 5}],
                                     sfx=[{"path": str(sfx), "at": 2.0, "volume": 0.8}])
            with patch("render.probe_video", return_value=PROBE):
                self.assertEqual(validate_timeline(timeline), [])


class AudioMixTests(unittest.TestCase):
    def test_new_audio_contract_deterministically_controls_the_mix(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source, bgm, sfx = root / "video.mp4", root / "bgm.wav", root / "hit.wav"
            for path, data in ((source, b"video"), (bgm, b"bgm"), (sfx, b"sfx")):
                path.write_bytes(data)
            fingerprint = {"algorithm": "sha256-full", "sha256": "0" * 64, "size": 3}
            contract = {
                "policy": "required",
                "original_audio": {
                    "preserve": True, "gain": 0.8,
                    "normalize": {"enabled": True, "integrated_lufs": -16, "true_peak_db": -2, "lra": 9},
                    "fade_in": 0.2, "fade_out": 0.4, "dialogue_priority": True,
                },
                "bgm": {
                    "enabled": True, "asset": str(bgm), "fingerprint": fingerprint, "style": "测试音乐",
                    "volume": 0.25, "fade_in": 0.5, "fade_out": 0.6,
                    "ducking": {"enabled": True, "target": "original_audio", "amount_db": -9},
                    "license": "CC BY 4.0", "attribution": "Fixture",
                },
                "sfx": [{
                    "asset": str(sfx), "fingerprint": fingerprint, "at": 1.0, "volume": 0.6,
                    "fade_in": 0.01, "fade_out": 0.02, "narrative_function": "强调动作完成点",
                }],
            }
            timeline = {
                "contract_version": 1,
                "segments": [{"source": str(source), "in": 0, "out": 5, "speed": 1, "focus_x": 0.5,
                              "zoom": {"enabled": False, "type": None, "strength": 0}, "transition": None}],
                "audio_contract": contract, "edge_fades": {"in": 0, "out": 0},
            }
            cfg = {"output_width": 320, "output_height": 180, "output_fps": 30}
            with patch("render.probe_video", return_value=PROBE), patch("render.probe_audio_duration", return_value=0.2):
                self.assertEqual(validate_timeline(timeline), [])
                preview, _ = build_command(timeline, cfg, root / "preview.mp4", None, True)
                formal, _ = build_command(timeline, cfg, root / "formal.mp4", None, False)
            preview_graph = preview[preview.index("-filter_complex") + 1]
            formal_graph = formal[formal.index("-filter_complex") + 1]
            self.assertEqual(preview_graph, formal_graph)
            for expected in (
                "[ac]volume=0.8", "afade=t=in:st=0:d=0.2", "afade=t=out:st=4.600:d=0.4",
                "loudnorm=I=-16:TP=-2:LRA=9", "volume=0.25", "afade=t=in:st=0:d=0.5",
                "sidechaincompress=", "volume=0.6", "adelay=1000|1000",
            ):
                self.assertIn(expected, preview_graph)

    def test_new_audio_contract_zero_fades_and_disabled_normalize_add_no_hidden_filters(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "video.mp4"
            source.write_bytes(b"video")
            timeline = {
                "contract_version": 1,
                "segments": [{"source": str(source), "in": 0, "out": 5, "speed": 1, "focus_x": 0.5,
                              "zoom": {"enabled": False, "type": None, "strength": 0}, "transition": None}],
                "audio_contract": {
                    "policy": "optional",
                    "original_audio": {"preserve": True, "gain": 1, "normalize": {"enabled": False, "integrated_lufs": -14, "true_peak_db": -1.5, "lra": 11}, "fade_in": 0, "fade_out": 0, "dialogue_priority": False},
                    "bgm": {"enabled": False, "asset": None, "fingerprint": None, "style": None, "volume": 0, "fade_in": 0, "fade_out": 0, "ducking": {"enabled": False, "target": "original_audio", "amount_db": 0}, "license": None, "attribution": None},
                    "sfx": [],
                },
                "edge_fades": {"in": 0, "out": 0},
            }
            cfg = {"output_width": 320, "output_height": 180, "output_fps": 30}
            with patch("render.probe_video", return_value=PROBE):
                command, _ = build_command(timeline, cfg, Path(directory) / "out.mp4", None, False)
            graph = command[command.index("-filter_complex") + 1]
            self.assertNotIn("afade=", graph)
            self.assertNotIn("loudnorm=", graph)

    def test_preview_keeps_full_timeline_text_audio_transition_and_visual_design(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source, bgm, sfx, subtitle = root / "video.mp4", root / "bgm.wav", root / "ding.wav", root / "text.ass"
            source.write_bytes(b"video")
            bgm.write_bytes(b"bgm")
            sfx.write_bytes(b"sfx")
            subtitle.write_text("subtitle", encoding="utf-8")
            timeline = {
                "segments": [
                    {"source": str(source), "in": 1, "out": 4, "speed": 1.2,
                     "transition": {"type": "fade", "duration": 0.5}},
                    {"source": str(source), "in": 5, "out": 9},
                ],
                "audio": {"path": str(bgm), "original_volume": 0.7, "bgm_volume": 0.2},
                "sfx": [{"path": str(sfx), "at": 1.5, "volume": 0.4}],
                "visual": {"mode": "manual", "adjustments": {"contrast": 1.1}},
            }
            cfg = {"output_width": 1080, "output_height": 1920, "output_fps": 30}
            with patch("render.probe_video", return_value=PROBE), patch("render.find_font", return_value="font.ttf"):
                preview, preview_total = build_command(timeline, cfg, root / "preview.mp4", subtitle, True)
                formal, formal_total = build_command(timeline, cfg, root / "formal.mp4", subtitle, False)
            self.assertEqual(preview_total, formal_total)
            preview_graph = preview[preview.index("-filter_complex") + 1]
            formal_graph = formal[formal.index("-filter_complex") + 1]
            for feature in ("trim=start=1.0:end=4.0", "xfade=", "acrossfade=", "ass='",
                            "amix=", "loudnorm=", "eq=brightness=0:contrast=1.1"):
                self.assertIn(feature, preview_graph)
                self.assertIn(feature, formal_graph)
            self.assertEqual(preview[preview.index("-b:a") + 1], formal[formal.index("-b:a") + 1])
            self.assertEqual(preview[preview.index("-crf") + 1], "28")
            self.assertEqual(formal[formal.index("-crf") + 1], "20")

    def test_original_audio_and_bgm_have_independent_volume_controls(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "video.mp4"
            bgm = Path(directory) / "bgm.wav"
            source.write_bytes(b"placeholder")
            bgm.write_bytes(b"RIFF")
            timeline = {
                "segments": [{"source": str(source), "in": 0, "out": 5}],
                "audio": {"path": str(bgm), "original_volume": 0.2, "bgm_volume": 0.8},
            }
            cfg = {"output_width": 1080, "output_height": 1920, "output_fps": 30}
            with patch("render.probe_video", return_value=PROBE), patch("render.find_font", return_value=None):
                self.assertEqual(validate_timeline(timeline), [])
                command, _ = build_command(timeline, cfg, Path(directory) / "out.mp4", None, False)
            filter_graph = command[command.index("-filter_complex") + 1]
            self.assertIn("[ac]volume=0.2", filter_graph)
            self.assertIn("volume=0.8", filter_graph)

    def test_rejects_original_audio_volume_out_of_range(self):
        with tempfile.TemporaryDirectory() as directory:
            timeline = make_timeline(directory, [{"in": 0, "out": 5}],
                                     audio={"original_volume": 1.2})
            with patch("render.probe_video", return_value=PROBE):
                errors = validate_timeline(timeline)
            self.assertTrue(any("original_volume" in error for error in errors))


class CoverValidationTests(unittest.TestCase):
    def test_rejects_bad_template_and_missing_title(self):
        with tempfile.TemporaryDirectory() as directory:
            timeline = make_timeline(directory, [{"in": 0, "out": 5}],
                                     cover={"template": "fancy"})
            with patch("render.probe_video", return_value=PROBE):
                errors = validate_timeline(timeline)
            self.assertTrue(any("cover.template" in error for error in errors))

            timeline["cover"] = {"template": "top_banner"}
            with patch("render.probe_video", return_value=PROBE):
                errors = validate_timeline(timeline)
            self.assertTrue(any("cover.title" in error for error in errors))

    def test_wrap_cover_title_limits_lines(self):
        wrapped = wrap_cover_title("周末露营装备清单整理完毕", 9)
        self.assertEqual(wrapped, "周末露营装备清单整\n理完毕")
        self.assertEqual(wrap_cover_title("短标题", 9), "短标题")


class VisualAdjustmentTests(unittest.TestCase):
    def test_preset_overrides_are_merged_before_one_eq_filter_is_emitted(self):
        visual = {"mode": "preset", "preset": "cinematic",
                  "overrides": {"contrast": 1.08, "saturation": 1.02}}
        resolved = resolve_visual_settings(visual)
        self.assertEqual(resolved["contrast"], 1.08)
        self.assertEqual(resolved["saturation"], 1.02)
        filters = visual_filter_chain(visual)
        self.assertEqual(sum(item.startswith("eq=") for item in filters), 1)
        self.assertIn("eq=brightness=0:contrast=1.08:saturation=1.02:gamma=0.96", filters)

    def test_supported_settings_validate_and_build_filters(self):
        with tempfile.TemporaryDirectory() as directory:
            timeline = make_timeline(directory, [{"in": 0, "out": 5}], visual={
                "preset": "cinematic", "exposure": 0.3, "brightness": 0.05,
                "contrast": 1.08, "saturation": 0.9, "gamma": 0.95,
                "temperature": 20, "tint": -8, "sharpen": 0.4,
            })
            with patch("render.probe_video", return_value=PROBE):
                self.assertEqual(validate_timeline(timeline), [])
            filters = ",".join(visual_filter_chain(timeline["visual"]))
            self.assertIn("exposure=exposure=0.3", filters)
            self.assertIn("eq=brightness=0.05:contrast=1.08:saturation=0.9:gamma=0.95", filters)
            self.assertIn("colorbalance=", filters)
            self.assertIn("unsharp=5:5:0.4", filters)

    def test_missing_visual_adds_no_color_filter(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "video.mp4"
            timeline = {"segments": [{"source": str(source), "in": 0, "out": 2}]}
            cfg = {"output_width": 1080, "output_height": 1920, "output_fps": 30}
            with patch("render.probe_video", return_value=PROBE), patch("render.find_font", return_value=None):
                command, _ = build_command(timeline, cfg, Path(directory) / "out.mp4", None, False)
            filter_graph = command[command.index("-filter_complex") + 1]
            for name in ["exposure=", "colorbalance=", "hue=", "unsharp=", "vignette="]:
                self.assertNotIn(name, filter_graph)

    def test_quality_enhancement_is_explicit_and_builds_full_repair_chain(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "video.mp4"
            cfg = {"output_width": 1080, "output_height": 1920, "output_fps": 30}
            timeline = {"quality_enhancement": True,
                        "segments": [{"source": str(source), "in": 0, "out": 2}]}
            with patch("render.probe_video", return_value=PROBE), patch("render.find_font", return_value=None):
                command, _ = build_command(timeline, cfg, Path(directory) / "out.mp4", None, False)
            filter_graph = command[command.index("-filter_complex") + 1]
            for value in ["deblock=", "hqdn3d=", "flags=lanczos+accurate_rnd+full_chroma_int", "deband=", "cas=strength=.45"]:
                self.assertIn(value, filter_graph)

            timeline["quality_enhancement"] = "yes"
            with patch("render.probe_video", return_value=PROBE):
                self.assertTrue(any("true 或 false" in error for error in validate_timeline(timeline)))

    def test_quality_enhancement_does_not_duplicate_explicit_sharpening(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "video.mp4"
            timeline = {
                "quality_enhancement": True,
                "visual": {"mode": "manual", "adjustments": {"sharpen": 0.6}},
                "segments": [{"source": str(source), "in": 0, "out": 2}],
            }
            cfg = {"output_width": 1080, "output_height": 1920, "output_fps": 30}
            with patch("render.probe_video", return_value=PROBE), patch("render.find_font", return_value=None):
                command, _ = build_command(timeline, cfg, Path(directory) / "out.mp4", None, False)
            filter_graph = command[command.index("-filter_complex") + 1]
            self.assertIn("unsharp=5:5:0.6", filter_graph)
            self.assertNotIn("cas=strength", filter_graph)

    def test_rejects_unknown_and_out_of_range_settings(self):
        with tempfile.TemporaryDirectory() as directory:
            timeline = make_timeline(directory, [{"in": 0, "out": 5}], visual={
                "preset": "neon", "exposure": 4, "temperature": 101, "secret_filter": 1,
            })
            with patch("render.probe_video", return_value=PROBE):
                errors = validate_timeline(timeline)
            self.assertTrue(any("preset" in error for error in errors))
            self.assertTrue(any("exposure" in error for error in errors))
            self.assertTrue(any("temperature" in error for error in errors))
            self.assertTrue(any("未知字段" in error for error in errors))


class PublishTextTests(unittest.TestCase):
    def test_renders_sections_with_attribution(self):
        plan = {
            "publish": {"title": "周末露营装备清单", "description": "描述正文",
                        "hashtags": ["#露营", "装备"]},
            "audio": {"attribution": "Music by Kevin MacLeod (CC BY 4.0)"},
        }
        text, warnings = render_publish_text(plan)
        self.assertIn("【标题】\n周末露营装备清单", text)
        self.assertIn("#露营 #装备", text)
        self.assertIn("【音乐署名】", text)
        self.assertEqual(warnings, [])

    def test_empty_title_rejected_and_long_title_warns(self):
        with self.assertRaises(ValueError):
            render_publish_text({"publish": {"title": " ", "description": ""}})
        _, warnings = render_publish_text({"publish": {"title": "长" * 60, "description": ""}})
        self.assertTrue(any("55" in warning for warning in warnings))


class NamingTests(unittest.TestCase):
    def test_slugify_cleans_windows_chars_and_spaces(self):
        self.assertEqual(slugify("周末 露营: 清单"), "周末-露营-清单")
        self.assertEqual(slugify(""), "未命名")
        self.assertEqual(len(slugify("很长的标题" * 10)), 20)

    def test_output_video_name_rules(self):
        base = {"title": "露营装备清单", "audio": {"policy": "optional", "path": None}}
        self.assertEqual(output_video_name({**base}, has_program_audio=False), "露营装备清单.mp4")
        self.assertEqual(output_video_name({**base}, has_program_audio=True), "露营装备清单-无bgm-原声.mp4")
        with_bgm = {**base, "audio": {"policy": "optional", "path": "library/bgm/tracks/x.mp3", "bgm_style": "轻快爵士"}}
        self.assertEqual(output_video_name(with_bgm, has_program_audio=True), "露营装备清单-轻快爵士-原声.mp4")
        self.assertEqual(output_video_name(with_bgm, has_program_audio=False), "露营装备清单-轻快爵士-无人声.mp4")
        only_sfx = {**base, "sfx": [{"path": "a.wav", "at": 1.0}]}
        self.assertEqual(output_video_name(only_sfx, has_program_audio=False), "露营装备清单-无bgm-无人声.mp4")

    def test_resolve_version_name(self):
        with tempfile.TemporaryDirectory() as directory:
            job = Path(directory)
            (job / "work" / "versions").mkdir(parents=True)
            (job / "output").mkdir()
            self.assertEqual(resolve_version_name(job, "v001"), "v001")
            (job / "work" / "versions" / "v001-露营装备清单").mkdir()
            self.assertEqual(resolve_version_name(job, "v001"), "v001-露营装备清单")
            self.assertEqual(resolve_version_name(job, "v002", slug="新版本"), "v002-新版本")
            (job / "output" / "v001-另一个名字").mkdir()
            with self.assertRaises(ValueError):
                resolve_version_name(job, "v001")

    def test_delivered_version_requires_explicit_overwrite(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)
            (output / "manifest.json").write_text("{}", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "已经交付"):
                ensure_version_output_writable(output)
            ensure_version_output_writable(output, replace_delivered=True)


class PreviewArtifactTests(unittest.TestCase):
    def test_preview_paths_are_fixed_inside_current_version_output(self):
        with tempfile.TemporaryDirectory() as directory:
            video, cover = preview_artifact_paths(directory)
            self.assertEqual(video, Path(directory).resolve() / "preview.mp4")
            self.assertEqual(cover, Path(directory).resolve() / "preview_cover.png")

    def test_cleanup_requires_both_formal_files_and_deletes_only_preview(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            preview, preview_cover = preview_artifact_paths(root)
            formal_video, formal_cover = root / "正式成片.mp4", root / "cover.png"
            keep = root / "plan.json"
            for path in (preview, preview_cover, formal_video, keep):
                path.write_bytes(b"x")
            self.assertFalse(cleanup_preview_artifacts(root, formal_video, formal_cover))
            self.assertTrue(preview.exists())
            self.assertTrue(preview_cover.exists())

            formal_cover.write_bytes(b"x")
            self.assertTrue(cleanup_preview_artifacts(root, formal_video, formal_cover))
            self.assertFalse(preview.exists())
            self.assertFalse(preview_cover.exists())
            self.assertTrue(formal_video.exists())
            self.assertTrue(formal_cover.exists())
            self.assertTrue(keep.exists())


if __name__ == "__main__":
    unittest.main()
