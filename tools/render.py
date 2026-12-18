"""按任务版本 plan/timeline 渲染 9:16 视频与封面。"""
from __future__ import annotations

import argparse
import json
import math
import subprocess
import sys
from pathlib import Path

from common import (
    ROOT, ffmpeg_path, ffprobe_path, load_brief, load_config, load_json,
    resolve_job, resolve_source, slugify, source_for_asset, validate_document, version_paths,
)

REQUIRED_FILTERS = ["trim", "crop", "scale", "zoompan", "concat", "xfade", "acrossfade", "adelay", "drawbox",
                    "drawtext", "ass", "afade", "loudnorm", "atempo", "amix", "sidechaincompress", "null", "anull", "eq",
                    "exposure", "colorbalance", "hue", "unsharp", "vignette", "deblock", "hqdn3d",
                    "deband", "cas"]
REQUIRED_ENCODERS = ["libx264", "aac"]
TRANSITION_TYPES = {"fade", "fadeblack", "fadewhite", "dissolve", "wipeleft", "wiperight", "wipeup", "wipedown",
                    "slideleft", "slideright", "slideup", "slidedown", "circleopen", "circleclose"}
COVER_TEMPLATES = {"top_banner", "center_pop", "lower_bar"}
VISUAL_PRESETS = {
    "none": {},
    "natural": {"contrast": 1.03, "saturation": 1.04},
    "warm": {"temperature": 30, "saturation": 1.08},
    "cool": {"temperature": -25, "saturation": 1.04},
    "vivid": {"contrast": 1.08, "saturation": 1.25},
    "cinematic": {"contrast": 1.12, "saturation": 0.82, "gamma": 0.96, "temperature": -10},
    "vintage": {"contrast": 0.94, "saturation": 0.72, "gamma": 1.06, "temperature": 28, "vignette": True},
    "black_and_white": {"contrast": 1.08, "monochrome": True},
}
VISUAL_RANGES = {
    "exposure": (-3.0, 3.0),
    "brightness": (-1.0, 1.0),
    "contrast": (0.0, 2.0),
    "saturation": (0.0, 3.0),
    "gamma": (0.1, 3.0),
    "temperature": (-100.0, 100.0),
    "tint": (-100.0, 100.0),
    "sharpen": (0.0, 2.0),
}
QUALITY_REPAIR_BEFORE_SCALE = [
    "deblock=filter=strong:block=8:alpha=.098:beta=.05:gamma=.05:delta=.05",
    "hqdn3d=2:1.5:3:2.25",
]
QUALITY_REPAIR_AFTER_SCALE = [
    "deband=1thr=.02:2thr=.02:3thr=.02:4thr=.02:range=16:blur=1:coupling=1",
]


def _fail(msg):
    print(f"[PREFLIGHT FAILED] {msg}")
    raise SystemExit(2)


def preflight():
    ff = ffmpeg_path()
    try:
        filters = subprocess.run([ff, "-hide_banner", "-filters"], capture_output=True, text=True).stdout
    except FileNotFoundError:
        _fail("未找到 ffmpeg；应位于 tools/bin/ffmpeg.exe，或通过 FFMPEG_BIN 指定。")
    missing = [name for name in REQUIRED_FILTERS if f" {name} " not in filters]
    if missing:
        _fail(f"ffmpeg 缺少必要滤镜: {missing}")
    encoders = subprocess.run([ff, "-hide_banner", "-encoders"], capture_output=True, text=True).stdout
    missing = [name for name in REQUIRED_ENCODERS if name not in encoders]
    if missing:
        _fail(f"ffmpeg 缺少必要编码器: {missing}")


def probe_video(path):
    out = subprocess.run(
        [ffprobe_path(), "-v", "quiet", "-print_format", "json", "-show_format", "-show_streams", str(path)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    if out.returncode != 0:
        raise ValueError(f"ffprobe 无法读取素材: {path}")
    data = json.loads(out.stdout)
    streams = data.get("streams", [])
    video = next((s for s in streams if s.get("codec_type") == "video"), None)
    audio = next((s for s in streams if s.get("codec_type") == "audio"), None)
    if not video:
        raise ValueError(f"素材没有视频流: {path}")
    return {
        "w": int(video["width"]), "h": int(video["height"]),
        "duration": float(data.get("format", {}).get("duration", 0) or 0),
        "has_audio": audio is not None,
    }


def _segment_source(seg, job):
    if seg.get("asset_id"):
        if not job:
            raise ValueError("包含 asset_id 的方案必须提供 --job")
        return source_for_asset(job, seg["asset_id"])
    if not seg.get("source"):
        raise ValueError("每个片段必须提供 asset_id 或 source")
    return resolve_source(seg["source"], job)


def probe_audio_duration(path):
    result = subprocess.run(
        [ffprobe_path(), "-v", "error", "-show_entries", "format=duration", "-of", "json", str(path)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    if result.returncode:
        return 0.0
    return float(json.loads(result.stdout or "{}").get("format", {}).get("duration", 0) or 0)

def _audio_spec(timeline):
    from contracts import audio_contract_from_plan
    contract, legacy = audio_contract_from_plan(timeline)
    if legacy:
        print("[legacy fallback] 旧计划未记录audio_contract，兼容使用原有音频淡入淡出与响度标准化")
    return {"contract": contract, "legacy": legacy}

def validate_visual(visual, label="visual"):
    """校验用户明确选择的全片滤镜与画面调整。缺省即完全不调整。"""
    if visual is None:
        return []
    if not isinstance(visual, dict):
        return [f"{label} 必须是对象"]
    errors = []
    if "mode" in visual:
        mode = visual.get("mode")
        if mode not in {"none", "preset", "manual"}:
            return [f"{label}.mode 只能是 none、preset 或 manual"]
        allowed = {"mode"}
        values = {}
        if mode == "none":
            pass
        elif mode == "preset":
            allowed.update({"preset", "overrides"})
            preset = visual.get("preset")
            if not isinstance(preset, str) or preset == "none" or preset not in VISUAL_PRESETS:
                errors.append(f"{label}.preset 必须是有效的非 none 预设")
            values = visual.get("overrides", {})
            if not isinstance(values, dict):
                errors.append(f"{label}.overrides 必须是对象")
                values = {}
        else:
            allowed.add("adjustments")
            values = visual.get("adjustments")
            if not isinstance(values, dict) or not values:
                errors.append(f"{label}.adjustments 必须是非空对象")
                values = {}
        unknown = sorted(set(visual) - allowed)
        if unknown:
            errors.append(f"{label} 包含未知字段: {', '.join(unknown)}")
        value_unknown = sorted(set(values) - set(VISUAL_RANGES))
        if value_unknown:
            errors.append(f"{label} 参数包含未知字段: {', '.join(value_unknown)}")
    else:
        # 兼容既有任务；同名参数按覆盖预设解释，不再串联叠加。
        allowed = {"preset", *VISUAL_RANGES}
        unknown = sorted(set(visual) - allowed)
        if unknown:
            errors.append(f"{label} 包含未知字段: {', '.join(unknown)}")
        preset = visual.get("preset")
        if preset is not None and (not isinstance(preset, str) or preset not in VISUAL_PRESETS):
            errors.append(f"{label}.preset 不支持 '{preset}'，可选: {sorted(VISUAL_PRESETS)}")
        values = {key: value for key, value in visual.items() if key in VISUAL_RANGES}
    for name, (minimum, maximum) in VISUAL_RANGES.items():
        if name not in values:
            continue
        value = values[name]
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            errors.append(f"{label}.{name} 必须是数字")
        elif not minimum <= float(value) <= maximum:
            errors.append(f"{label}.{name} 必须位于 {minimum:g}~{maximum:g}")
    return errors


def resolve_visual_settings(visual):
    """解析为唯一最终值：覆盖预设，而不是把两套滤镜连续相乘。"""
    if not visual:
        return {}
    if "mode" in visual:
        if visual.get("mode") == "none":
            return {}
        if visual.get("mode") == "manual":
            return dict(visual.get("adjustments") or {})
        resolved = dict(VISUAL_PRESETS.get(visual.get("preset"), {}))
        resolved.update(visual.get("overrides") or {})
        return resolved
    resolved = dict(VISUAL_PRESETS.get(visual.get("preset", "none"), {}))
    resolved.update({key: value for key, value in visual.items() if key in VISUAL_RANGES})
    return resolved


def visual_filter_chain(visual, include_sharpen=True):
    """把合并后的最终值编译一次，避免预设与覆盖参数重复叠加。"""
    resolved = resolve_visual_settings(visual)
    filters = []
    if resolved.get("monochrome"):
        filters.append("hue=s=0")
    if "exposure" in resolved and float(resolved["exposure"]) != 0:
        filters.append(f"exposure=exposure={float(resolved['exposure']):g}:black=0")
    eq_values = {
        "brightness": float(resolved.get("brightness", 0)),
        "contrast": float(resolved.get("contrast", 1)),
        "saturation": float(resolved.get("saturation", 1)),
        "gamma": float(resolved.get("gamma", 1)),
    }
    if any(name in resolved for name in eq_values):
        filters.append("eq=" + ":".join(f"{name}={value:g}" for name, value in eq_values.items()))
    temperature = float(resolved.get("temperature", 0)) / 500
    tint = float(resolved.get("tint", 0)) / 500
    if temperature or tint:
        filters.append(
            "colorbalance="
            f"rs={temperature:g}:rm={temperature:g}:rh={temperature:g}:"
            f"gs={tint:g}:gm={tint:g}:gh={tint:g}:"
            f"bs={-temperature:g}:bm={-temperature:g}:bh={-temperature:g}"
        )
    if resolved.get("vignette"):
        filters.append("vignette=PI/7")
    sharpen = float(resolved.get("sharpen", 0))
    if include_sharpen and sharpen:
        filters.append(f"unsharp=5:5:{sharpen:g}:5:5:0")
    return filters


def quality_post_filters(visual, enabled):
    if not enabled:
        return []
    filters = list(QUALITY_REPAIR_AFTER_SCALE)
    if not float(resolve_visual_settings(visual).get("sharpen", 0)):
        filters.append("cas=strength=.45")
    return filters


def quality_enhancement_enabled(timeline):
    """画质修复必须显式写为 true；不存在时完全不启用。"""
    value = timeline.get("quality_enhancement", False)
    if type(value) is not bool:
        raise ValueError("quality_enhancement 必须是 true 或 false")
    return value


def quality_scale_filter(width, height, enabled):
    flags = ":flags=lanczos+accurate_rnd+full_chroma_int" if enabled else ""
    return f"scale={width}:{height}{flags}"


def ensure_version_output_writable(output_dir, replace_delivered=False):
    if (Path(output_dir) / "manifest.json").exists() and not replace_delivered:
        raise ValueError("目标版本已经交付；请创建新版本。确需覆盖时显式允许覆盖")


def validate_timeline(timeline, job=None, audio_policy="optional"):
    errors = []
    errors.extend(validate_visual(timeline.get("visual"), "visual"))
    try:
        quality_enhancement_enabled(timeline)
    except ValueError as exc:
        errors.append(str(exc))
    segments = timeline.get("segments")
    if not isinstance(segments, list) or not segments:
        errors.append("segments 必须是非空数组")
        return errors
    durations = []
    audio_spec = _audio_spec(timeline)
    contract = audio_spec["contract"]
    original = contract["original_audio"]
    bgm = contract["bgm"]
    voiceover = contract.get("voiceover")
    sfx_list = contract["sfx"]
    has_program_audio = False
    for index, seg in enumerate(segments, 1):
        try:
            src = _segment_source(seg, job)
            if not src.exists():
                raise ValueError(f"素材不存在: {src}")
            info = probe_video(src)
            start, end = float(seg["in"]), float(seg["out"])
            speed = float(seg.get("speed", 1.0))
            if seg.get("still_image"):
                from probe_media import IMAGE_EXT
                if src.suffix.lower() not in IMAGE_EXT or start != 0 or speed != 1:
                    raise ValueError("图片段须使用静态图片、从0开始并以停留时长控制出点")
            focus = float(seg.get("focus_x", 0.5))
            if not (0 <= start < end):
                raise ValueError("in/out 必须满足 0 <= in < out")
            if not seg.get("still_image") and info["duration"] and end > info["duration"] + 0.25:
                raise ValueError(f"out={end} 超出素材时长 {info['duration']:.3f}")
            if not (0.5 <= speed <= 2.0):
                raise ValueError("speed 必须位于 0.5~2.0")
            if not (0 <= focus <= 1):
                raise ValueError("focus_x 必须位于 0~1")
            zoom = seg.get("zoom")
            if zoom and zoom.get("enabled", True):
                enabled = zoom.get("enabled", True)
                if enabled:
                    if zoom.get("type", "in") not in {"in", "out"}:
                        raise ValueError("zoom.type 只能是 in/out")
                    if not (0 < float(zoom.get("strength", 0)) <= 0.5):
                        raise ValueError("启用zoom时strength必须位于0~0.5")
                elif zoom.get("type") is not None or float(zoom.get("strength", 0)) != 0:
                    raise ValueError("禁用zoom时type必须为null且strength必须为0")
            durations.append((end - start) / speed)
            has_program_audio = has_program_audio or (original["preserve"] and info["has_audio"])
        except (KeyError, TypeError, ValueError, OSError) as exc:
            errors.append(f"片段 {index}: {exc}")
            durations.append(None)

    total = 0.0
    for i, dur in enumerate(durations):
        if dur is None:
            continue
        trans = segments[i].get("transition")
        overlap = 0.0
        if trans:
            if i == len(segments) - 1:
                errors.append(f"片段 {i + 1}: 最后一个片段不需要 transition")
            else:
                if trans.get("type") not in TRANSITION_TYPES:
                    errors.append(f"片段 {i + 1}: 不支持的转场类型 '{trans.get('type')}'，可选: {sorted(TRANSITION_TYPES)}")
                try:
                    tdur = float(trans["duration"])
                except (KeyError, TypeError, ValueError):
                    tdur = -1.0
                nxt = durations[i + 1]
                if not (0.2 <= tdur <= 1.5):
                    errors.append(f"片段 {i + 1}: transition.duration 必须位于 0.2~1.5")
                elif nxt is not None and tdur >= min(dur, nxt):
                    errors.append(f"片段 {i + 1}: 转场时长必须小于相邻两段中较短者")
                else:
                    overlap = tdur
        total += dur - overlap

    cover = timeline.get("cover") or {}
    cover_time = float(cover.get("time", timeline.get("cover_time", 0.5)))
    if total and not (0 <= cover_time < total):
        errors.append(f"cover_time 必须位于 0~{total:.3f} 秒")
    if cover:
        template = cover.get("template")
        if template and template not in COVER_TEMPLATES:
            errors.append(f"cover.template 只能是 {sorted(COVER_TEMPLATES)}")
        if template and not cover.get("title"):
            errors.append("使用封面模板时必须提供 cover.title")

    if len(sfx_list) > 10:
        errors.append("sfx 音效最多 10 个")
    for i, hit in enumerate(sfx_list[:10], 1):
        try:
            path = resolve_source(hit["asset"], job)
            if not path.exists():
                raise ValueError(f"音效文件不存在: {path}")
            at = float(hit["at"])
            volume = float(hit["volume"])
            if not (0 < volume <= 1):
                raise ValueError("sfx.volume 必须位于0~1")
            if total and not (0 <= at < total):
                raise ValueError(f"sfx.at={at} 超出成片时长 {total:.3f}")
        except (KeyError, TypeError, ValueError) as exc:
            errors.append(f"sfx[{i}]: {exc}")
    bgm_exists = False
    if bgm["enabled"]:
        bgm_path = resolve_source(bgm["asset"], job)
        bgm_exists = bgm_path.exists()
        if not bgm_exists:
            errors.append(f"BGM 不存在: {bgm_path}")
        if not (0 < bgm["volume"] <= 1.0):
            errors.append("启用BGM时volume必须位于0~1")
    voiceover_exists = False
    if voiceover:
        voiceover_path = resolve_source(voiceover["asset"], job)
        voiceover_exists = voiceover_path.exists()
        if not voiceover_exists:
            errors.append(f"配音不存在: {voiceover_path}")
        else:
            actual_voiceover_duration = probe_audio_duration(voiceover_path)
            if actual_voiceover_duration <= 0:
                errors.append("无法读取配音时长")
            elif abs(actual_voiceover_duration - voiceover["duration_sec"]) > 0.1:
                errors.append("配音实际时长与声音合同不一致")
            elif total and actual_voiceover_duration > total + 1 / 30:
                errors.append(f"配音时长 {actual_voiceover_duration:.2f} 秒超过成片 {total:.2f} 秒")
    if audio_spec["legacy"] and not (0 <= original["gain"] <= 1.0):
        errors.append("audio.original_volume 必须位于0~1")
    elif not audio_spec["legacy"] and not (0 <= original["gain"] <= 2.0):
        errors.append("原声gain必须位于0~2")
    try:
        from contracts import validate_audio_contract
        if not audio_spec["legacy"]:
            validate_audio_contract(contract, total, job=job, verify_assets=bool(job))
    except ValueError as exc:
        errors.append(str(exc))
    if audio_spec["legacy"]:
        legacy_audio = timeline.get("audio") or {}
        effective_policy = legacy_audio.get("policy") or timeline.get("audio_policy") or audio_policy
    else:
        effective_policy = contract["policy"]
    if effective_policy == "required" and not (has_program_audio or bgm_exists or voiceover_exists or sfx_list):
        errors.append("audio_policy=required，但素材和方案均无有效音频")
    return errors

def esc_drawtext(text):
    return (str(text).replace("%", "％").replace("\\", "\\\\").replace(":", "\\:")
            .replace("'", "\\'").replace(",", "\\,").replace("[", "\\[")
            .replace("]", "\\]").replace(";", "\\;"))


def ass_filter_path(path):
    return str(path).replace("\\", "/").replace(":", "\\:")


def find_font():
    for directory in [ROOT / "library" / "fonts", Path("C:/Windows/Fonts")]:
        if not directory.exists():
            continue
        for name in ["SourceHanSansSC-Bold.otf", "msyhbd.ttc", "msyh.ttc", "simhei.ttf"]:
            path = directory / name
            if path.exists():
                return str(path).replace("\\", "/").replace(":", "\\:")
    return None


def wrap_cover_title(text, per_line, max_lines=2):
    text = " ".join(str(text).split())
    lines = [text[i:i + per_line] for i in range(0, len(text), per_line)] or [""]
    return "\n".join(lines[:max_lines])


def build_cover_vf(cover, font, scale, text_file):
    """封面标题模板：top_banner 顶部色带 / center_pop 居中黄字 / lower_bar 底部色带。"""
    template = cover.get("template", "top_banner")
    per_line = {"top_banner": 9, "center_pop": 8, "lower_bar": 9}[template]
    text_file = Path(text_file)
    text_file.write_text(wrap_cover_title(cover.get("title", ""), per_line), encoding="utf-8")
    tf = ass_filter_path(text_file)
    spacing = int(14 * scale)
    subtitle = str(cover.get("subtitle") or "").strip()
    parts = []
    if template == "top_banner":
        parts.append("drawbox=x=0:y=0:w=iw:h=ih*0.24:color=black@0.45:t=fill")
        size = int(76 * scale)
        title_y = "h*0.045" if subtitle else "(h*0.24-text_h)/2"
        parts.append(f"drawtext=fontfile='{font}':textfile='{tf}':fontsize={size}:fontcolor=white:"
                     f"borderw=3:bordercolor=black:line_spacing={spacing}:x=(w-text_w)/2:y={title_y}")
        if subtitle:
            parts.append(f"drawtext=fontfile='{font}':text='{esc_drawtext(subtitle)}':fontsize={int(42 * scale)}:"
                         f"fontcolor=white:x=(w-text_w)/2:y=h*0.165")
    elif template == "center_pop":
        size = int(92 * scale)
        parts.append(f"drawtext=fontfile='{font}':textfile='{tf}':fontsize={size}:fontcolor=yellow:"
                     f"borderw=5:bordercolor=black:box=1:boxcolor=black@0.5:boxborderw={int(28 * scale)}:"
                     f"line_spacing={spacing}:x=(w-text_w)/2:y=(h-text_h)/2")
        if subtitle:
            parts.append(f"drawtext=fontfile='{font}':text='{esc_drawtext(subtitle)}':fontsize={int(46 * scale)}:"
                         f"fontcolor=white:borderw=3:bordercolor=black:x=(w-text_w)/2:y=h*0.62")
    else:
        parts.append("drawbox=x=0:y=ih*0.76:w=iw:h=ih*0.24:color=black@0.45:t=fill")
        size = int(70 * scale)
        title_y = "h*0.79" if subtitle else "h*0.76+(h*0.24-text_h)/2"
        parts.append(f"drawtext=fontfile='{font}':textfile='{tf}':fontsize={size}:fontcolor=white:"
                     f"borderw=3:bordercolor=black:line_spacing={spacing}:x=(w-text_w)/2:y={title_y}")
        if subtitle:
            parts.append(f"drawtext=fontfile='{font}':text='{esc_drawtext(subtitle)}':fontsize={int(42 * scale)}:"
                         f"fontcolor=white:x=(w-text_w)/2:y=h*0.905")
    return ",".join(parts)


def build_command(timeline, cfg, out_path, subtitle_path, preview, job=None):
    width = min(540, cfg["output_width"]) if preview else cfg["output_width"]
    height = max(2, round(width * cfg["output_height"] / cfg["output_width"] / 2) * 2) if preview else cfg["output_height"]
    fps = cfg["output_fps"]
    font = find_font()
    sources = {}
    for seg in timeline["segments"]:
        src = str(_segment_source(seg, job))
        if src not in sources:
            sources[src] = probe_video(src)
    src_list = list(sources)
    inputs = []
    for source in src_list:
        inputs += ["-i", source]

    audio_spec = _audio_spec(timeline)
    audio_contract = audio_spec["contract"]
    original_audio = audio_contract["original_audio"]
    bgm_contract = audio_contract["bgm"]
    voiceover_contract = audio_contract.get("voiceover")
    bgm_idx, bgm_path = None, None
    if bgm_contract["enabled"]:
        bgm_path = resolve_source(bgm_contract["asset"], job)
        inputs += ["-stream_loop", "-1", "-i", str(bgm_path)]
        bgm_idx = len(src_list)

    voiceover_idx, voiceover_path = None, None
    if voiceover_contract:
        voiceover_path = resolve_source(voiceover_contract["asset"], job)
        inputs += ["-i", str(voiceover_path)]
        voiceover_idx = len(src_list) + (1 if bgm_idx is not None else 0)

    sfx_items = []
    sfx_base = len(src_list) + (1 if bgm_idx is not None else 0) + (1 if voiceover_idx is not None else 0)
    for hit in audio_contract["sfx"]:
        sfx_path = resolve_source(hit["asset"], job)
        inputs += ["-i", str(sfx_path)]
        sfx_items.append((sfx_base + len(sfx_items), hit, sfx_path))
    gif = timeline.get("gif_overlay")
    if gif:
        inputs += ["-stream_loop", "-1", "-ignore_loop", "1", "-i", str(resolve_source(gif["path"], job))]
    segments = timeline["segments"]
    durations = [(float(s["out"]) - float(s["in"])) / float(s.get("speed", 1.0)) for s in segments]
    offsets, acc = [], 0.0
    for i, dur in enumerate(durations):
        offsets.append(acc)
        overlap = 0.0
        if i < len(segments) - 1 and segments[i].get("transition"):
            overlap = float(segments[i]["transition"].get("duration", 0.5))
        acc += dur - overlap
    total = acc

    filters, video_labels, audio_labels, overlays = [], [], [], []
    has_program_audio = original_audio["preserve"] and any(info["has_audio"] for info in sources.values())
    for index, seg in enumerate(segments):
        src = str(_segment_source(seg, job))
        input_index = src_list.index(src)
        info = sources[src]
        speed = float(seg.get("speed", 1.0))
        start, end = float(seg["in"]), float(seg["out"])
        duration = durations[index]
        segment_offset = offsets[index]

        ratio = width / height
        sw, sh = info["w"], info["h"]
        if sw / sh > ratio:
            crop_w, crop_h = int(sh * ratio) // 2 * 2, sh
        else:
            crop_w, crop_h = sw, int(sw / ratio) // 2 * 2
        focus = float(seg.get("focus_x", 0.5))
        crop_x = int((sw - crop_w) * focus) // 2 * 2
        crop_y = (sh - crop_h) // 2
        quality_enhancement = quality_enhancement_enabled(timeline)
        video_parts = [
            f"[{input_index}:v]trim=start={start}:end={end}",
            f"setpts=(PTS-STARTPTS)/{speed}",
            f"crop={crop_w}:{crop_h}:{crop_x}:{crop_y}",
        ]
        if seg.get("still_image"):
            # Repeat the single source frame at the output frame rate, then limit its hold.
            # iw/ih are evaluated after FFmpeg has applied the image's EXIF orientation.
            video_parts = [
                f"[{input_index}:v]trim=end_frame=1",
                "setpts=PTS-STARTPTS",
                "format=yuv444p",
                f"crop=w='max(1,min(iw,ih*{ratio}))':h='max(1,min(ih,iw/{ratio}))'"
                f":x='(iw-ow)*{focus}':y='(ih-oh)/2'",
            ]
        if quality_enhancement:
            video_parts.extend(QUALITY_REPAIR_BEFORE_SCALE)
        video_parts.extend([quality_scale_filter(width, height, quality_enhancement), "setsar=1"])
        if seg.get("still_image"):
            video_parts.append("tpad=stop_mode=clone:stop=-1")
        video_parts.append(f"fps={fps}")
        if seg.get("still_image"):
            video_parts.append(f"trim=end_frame={max(1, round(duration * fps))}")
        if quality_enhancement:
            video_parts.extend(quality_post_filters(timeline.get("visual"), True))
        video_chain = ",".join(video_parts)
        visual_filters = visual_filter_chain(timeline.get("visual"))
        if visual_filters:
            video_chain += "," + ",".join(visual_filters)
        zoom = seg.get("zoom")
        if zoom and zoom.get("enabled", True):
            strength = float(zoom.get("strength", 0.15))
            frame_count = max(1, int(duration * fps))
            z = (f"1+{strength}*on/{frame_count}" if zoom.get("type", "in") == "in"
                 else f"{1 + strength}-{strength}*on/{frame_count}")
            video_chain += f",zoompan=z='{z}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d=1:s={width}x{height}:fps={fps}"
        filters.append(f"{video_chain},format=yuv420p[v{index}]")
        video_labels.append(f"v{index}")

        if original_audio["preserve"] and info["has_audio"]:
            audio_chain = (
                f"[{input_index}:a]atrim=start={start}:end={end},asetpts=PTS-STARTPTS,"
                f"atempo={speed},aresample=48000,aformat=channel_layouts=stereo"
            )
        else:
            audio_chain = f"anullsrc=r=48000:cl=stereo:d={duration:.3f}"
        filters.append(f"{audio_chain}[a{index}]")
        audio_labels.append(f"a{index}")

        overlay = seg.get("text_overlay")
        if overlay and font and timeline.get("text_source") != "approved_viewer_plan":
            overlays.append((segment_offset, segment_offset + float(overlay.get("duration", 2.5)), overlay))

    if len(segments) == 1:
        filters.append(f"[{video_labels[0]}]null[vc]")
        filters.append(f"[{audio_labels[0]}]anull[ac]")
    else:
        cur_v, cur_a, cur_total = video_labels[0], audio_labels[0], durations[0]
        for i in range(1, len(segments)):
            out_v = "vc" if i == len(segments) - 1 else f"xv{i}"
            out_a = "ac" if i == len(segments) - 1 else f"xa{i}"
            trans = segments[i - 1].get("transition")
            if trans:
                tdur = float(trans.get("duration", 0.5))
                offset = max(0.0, cur_total - tdur)
                filters.append(f"[{cur_v}][{video_labels[i]}]xfade=transition={trans['type']}:duration={tdur}:offset={offset:.3f}[{out_v}]")
                filters.append(f"[{cur_a}][{audio_labels[i]}]acrossfade=d={tdur}:c1=tri:c2=tri[{out_a}]")
                cur_total = cur_total + durations[i] - tdur
            else:
                filters.append(f"[{cur_v}][{video_labels[i]}]concat=n=2:v=1:a=0[{out_v}]")
                filters.append(f"[{cur_a}][{audio_labels[i]}]concat=n=2:v=0:a=1[{out_a}]")
                cur_total += durations[i]
            cur_v, cur_a = out_v, out_a
    video_post = []
    for start, end, overlay in overlays:
        position = overlay.get("position", "top")
        y = "h*0.18" if position == "top" else "h/2-text_h/2"
        size = 88 if position == "top" else 96
        video_post.append(
            f"drawtext=fontfile='{font}':text='{esc_drawtext(overlay['text'])}':fontsize={size}:"
            f"fontcolor=white:borderw=4:bordercolor=black:x=(w-text_w)/2:y={y}:"
            f"enable='between(t,{start:.3f},{end:.3f})'"
        )
    if subtitle_path and Path(subtitle_path).exists():
        video_post.append(f"ass='{ass_filter_path(subtitle_path)}'")
    if "edge_fades" not in timeline:
        print("[legacy fallback] 旧计划未记录 edge_fades，兼容使用淡入0.3秒、淡出0.4秒")
    fades = timeline.get("edge_fades", {"in": 0.3, "out": 0.4})
    for key in ("in", "out"):
        duration = float(fades[key])
        if not 0 <= duration <= total:
            raise ValueError("头尾淡入淡出时长超出成片")
        if duration:
            start = 0 if key == "in" else total - duration
            video_post.append(f"fade=t={key}:st={start:.3f}:d={duration:.3f}")
    video_post.append("format=yuv420p")
    picture = "vc"
    if gif:
        gif_idx = sfx_base + len(sfx_items)
        # bottom_margin_ratio 可显式抬高贴图避开字幕带；缺省 0.04 保持旧行为。
        gif_bottom = round(height * float(gif.get("bottom_margin_ratio", 0.04)))
        filters.append(f"[{gif_idx}:v]format=rgba,scale={max(2, round(width * .09) * 2)}:"
                       f"{max(2, round(height * .09) * 2)}:force_original_aspect_ratio=decrease"
                       ":force_divisible_by=2,setsar=1[gif]")
        filters.append(f"[vc][gif]overlay=x={round(width * .03)}:y=H-h-{gif_bottom}:"
                       "shortest=1:format=yuv420[decorated]")
        picture = "decorated"
    filters.append(f"[{picture}]{','.join(video_post)}[vout]")

    has_output_audio = has_program_audio or bgm_idx is not None or voiceover_idx is not None or bool(sfx_items)
    if has_program_audio:
        chain = [f"[ac]volume={original_audio['gain']}"]
        if original_audio["fade_in"]:
            chain.append(f"afade=t=in:st=0:d={original_audio['fade_in']}")
        if original_audio["fade_out"]:
            chain.append(f"afade=t=out:st={max(0, total - original_audio['fade_out']):.3f}:d={original_audio['fade_out']}")
        normalize = original_audio["normalize"]
        if normalize["enabled"]:
            chain.append(f"loudnorm=I={normalize['integrated_lufs']}:TP={normalize['true_peak_db']}:LRA={normalize['lra']}")
        filters.append(",".join(chain) + "[amain]")
    else:
        filters.append("[ac]anullsink")

    mix_inputs = []
    main_label = "[amain]" if has_program_audio else None
    if bgm_idx is not None:
        bgm_chain = [f"[{bgm_idx}:a]atrim=duration={total:.3f}", "asetpts=PTS-STARTPTS",
                     "aresample=48000", "aformat=channel_layouts=stereo", f"volume={bgm_contract['volume']}"]
        if bgm_contract["fade_in"]:
            bgm_chain.append(f"afade=t=in:st=0:d={bgm_contract['fade_in']}")
        if bgm_contract["fade_out"]:
            bgm_chain.append(f"afade=t=out:st={max(0, total - bgm_contract['fade_out']):.3f}:d={bgm_contract['fade_out']}")
        filters.append(",".join(bgm_chain) + "[abgm]")
        if bgm_contract["ducking"]["enabled"] and has_program_audio:
            filters.append("[amain]asplit=2[amainmix][mainsc]")
            ratio = max(2.0, abs(float(bgm_contract["ducking"]["amount_db"])) / 3.0)
            filters.append(f"[abgm][mainsc]sidechaincompress=threshold=0.02:ratio={ratio:.3f}:attack=20:release=250[abgmduck]")
            main_label = "[amainmix]"
            mix_inputs.append("[abgmduck]")
        else:
            mix_inputs.append("[abgm]")
    if main_label:
        mix_inputs.insert(0, main_label)
    if voiceover_idx is not None:
        filters.append(
            f"[{voiceover_idx}:a]atrim=duration={total:.3f},asetpts=PTS-STARTPTS,"
            f"aresample=48000,aformat=channel_layouts=stereo,volume={voiceover_contract['volume']}[avoice]"
        )
        mix_inputs.append("[avoice]")
    for k, (sfx_idx, hit, sfx_path) in enumerate(sfx_items):
        delay_ms = int(round(float(hit["at"]) * 1000))
        sfx_duration = probe_audio_duration(sfx_path)
        chain = [f"[{sfx_idx}:a]aresample=48000", "aformat=channel_layouts=stereo", f"volume={hit['volume']}"]
        if hit["fade_in"]:
            chain.append(f"afade=t=in:st=0:d={hit['fade_in']}")
        if hit["fade_out"] and sfx_duration > 0:
            chain.append(f"afade=t=out:st={max(0, sfx_duration - hit['fade_out']):.3f}:d={hit['fade_out']}")
        chain.append(f"adelay={delay_ms}|{delay_ms}")
        filters.append(",".join(chain) + f"[asfx{k}]")
        mix_inputs.append(f"[asfx{k}]")
    if has_output_audio:
        if len(mix_inputs) > 1:
            filters.append("".join(mix_inputs) + f"amix=inputs={len(mix_inputs)}:duration=longest:dropout_transition=0:normalize=0,atrim=duration={total:.3f}[aout]")
        else:
            filters.append(f"{mix_inputs[0]}atrim=duration={total:.3f}[aout]")
    cmd = [ffmpeg_path(), "-y", "-v", "warning", *inputs,
           "-filter_complex", ";".join(filters), "-map", "[vout]"]
    if has_output_audio:
        cmd += ["-map", "[aout]", "-c:a", "aac", "-b:a", "128k"]
    cmd += ["-c:v", "libx264", "-preset", "veryfast", "-crf", "28" if preview else "20",
            "-r", str(fps), "-movflags", "+faststart", str(out_path)]
    return cmd, total


def _plan_has_program_audio(timeline, job):
    contract = _audio_spec(timeline)["contract"]
    if not contract["original_audio"]["preserve"]:
        return False
    for seg in timeline.get("segments", []):
        try:
            src = _segment_source(seg, job)
            if src.exists() and probe_video(src)["has_audio"]:
                return True
        except (KeyError, TypeError, ValueError, OSError):
            continue
    return False


def output_video_name(timeline, has_program_audio):
    """成品命名只按有效声音合同标记，不把BGM或音效误称为原声。"""
    slug = slugify(timeline.get("title") or "成片", 20)
    contract = _audio_spec(timeline)["contract"]
    bgm = contract["bgm"]
    has_bgm = bgm["enabled"]
    has_voiceover = bool(contract.get("voiceover"))
    has_sfx = bool(contract["sfx"])
    if not (has_bgm or has_program_audio or has_voiceover or has_sfx):
        return f"{slug}.mp4"
    bgm_style = slugify(bgm["style"] or Path(str(bgm["asset"])).stem, 12) if has_bgm else "无bgm"
    voice = "原声+配音" if has_program_audio and has_voiceover else "配音" if has_voiceover else "原声" if has_program_audio else "无人声"
    return f"{slug}-{bgm_style}-{voice}.mp4"

def preview_artifact_paths(output_dir):
    """返回当前版本固定预览文件；拒绝解析到版本输出目录之外。"""
    root = Path(output_dir).resolve()
    paths = tuple((root / name).resolve() for name in ("preview.mp4", "preview_cover.png"))
    if any(path.parent != root for path in paths):
        raise ValueError("预览文件路径必须位于当前版本输出目录")
    return paths


def cleanup_preview_artifacts(output_dir, formal_video, formal_cover):
    """仅在正式视频和封面均存在后删除当前版本的固定预览文件。"""
    video = Path(formal_video).resolve()
    cover = Path(formal_cover).resolve()
    if not video.is_file() or not cover.is_file():
        return False
    for path in preview_artifact_paths(output_dir):
        if path.is_file():
            path.unlink()
    return True


def main():
    ap = argparse.ArgumentParser(description="按任务版本 plan/timeline 渲染成片")
    ap.add_argument("--timeline", help="plan/timeline.json；job 模式可省略")
    ap.add_argument("--job", help="任务 ID")
    ap.add_argument("--version", default="v001")
    ap.add_argument("--name", help="兼容模式输出名")
    ap.add_argument("--preview", action="store_true", help="宽不超过540px，按任务比例快速预览")
    ap.add_argument("--no-subtitle", action="store_true")
    ap.add_argument("--replace-delivered", action="store_true", help="显式允许覆盖已有 manifest 的已交付版本")
    args = ap.parse_args()

    preflight()
    job = resolve_job(args.job) if args.job else None
    paths = version_paths(job, args.version) if job else None
    if args.timeline:
        timeline_path = resolve_source(args.timeline, job)
    elif job:
        timeline_path = paths["work"] / "plan.json"
    else:
        raise SystemExit("必须提供 --timeline，或同时提供 --job/--version")
    timeline = load_json(timeline_path)
    if job:
        validate_document(timeline, "plan")
        from preproduction import check_execution
        if timeline_path.resolve() != (paths["work"] / "plan.json").resolve():
            raise SystemExit("任务只能渲染已确认的版本 plan.json")
        check_execution(job, args.version)
    audio_policy = _audio_spec(timeline).get("policy") or (load_brief(job).get("audio_policy") if job else "optional")
    errors = validate_timeline(timeline, job, audio_policy)
    if errors:
        raise SystemExit("方案预检失败:\n- " + "\n- ".join(errors))

    cfg = load_config(job)
    if job:
        paths["work"].mkdir(parents=True, exist_ok=True)
        paths["output"].mkdir(parents=True, exist_ok=True)
        if args.preview:
            out_path, cover_path = preview_artifact_paths(paths["output"])
        else:
            try:
                ensure_version_output_writable(paths["output"], args.replace_delivered)
            except ValueError as exc:
                raise SystemExit(f"{exc}（CLI 参数：--replace-delivered）") from exc
            out_name = output_video_name(timeline, _plan_has_program_audio(timeline, job))
            for stale in paths["output"].glob("*.mp4"):
                if stale.name not in {out_name, "preview.mp4"}:
                    stale.unlink()
            out_path = paths["output"] / out_name
            cover_path = paths["output"] / "cover.png"
        command_path = paths["work"] / "render_command.txt"
    else:
        out_dir = ROOT / "output"
        out_dir.mkdir(exist_ok=True)
        name = args.name or timeline.get("title", "final")
        safe = "".join(c for c in name if c not in r'\/:*?"<>|')[:60]
        suffix = "_preview" if args.preview else ""
        out_path = out_dir / f"{safe}{suffix}.mp4"
        cover_path = out_dir / f"{safe}{suffix}_cover.png"
        command_path = timeline_path.parent / "render_command.txt"

    subtitle_path = None if args.no_subtitle else timeline_path.parent / "subtitles.ass"
    if timeline.get("text_source") == "approved_viewer_plan":
        from make_subtitles import all_approved_cues, build_ass
        cues = all_approved_cues(timeline, job)
        if args.no_subtitle and cues:
            raise SystemExit("已确认计划包含文字，不能用 --no-subtitle 删除")
        subtitle_path = timeline_path.parent / "subtitles.ass" if cues else None
        if subtitle_path:
            subtitle_path.write_text(build_ass(cues, cfg), encoding="utf-8-sig")
    cmd, total = build_command(timeline, cfg, out_path, subtitle_path, args.preview, job)
    command_path.parent.mkdir(parents=True, exist_ok=True)
    command_path.write_text(" ".join(cmd), encoding="utf-8")
    print(f"[渲染] 预计时长 {total:.1f}s → {out_path}")
    result = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if result.returncode != 0:
        print(f"[失败] ffmpeg 退出码 {result.returncode}\n{result.stderr[-2000:]}")
        raise SystemExit(1)
    if not out_path.is_file():
        raise SystemExit("渲染命令结束但没有生成视频文件")
    cover_spec = timeline.get("cover") or {}
    cover_time = float(cover_spec.get("time", timeline.get("cover_time", 0.5)))
    cover_vf = None
    font = find_font()
    if cover_spec.get("template") and cover_spec.get("title"):
        if not font:
            print("[警告] 未找到可用字体，封面退回纯抽帧")
        else:
            scale = (min(540, cfg["output_width"]) if args.preview else cfg["output_width"]) / 1080
            text_file = (paths["work"] if job else timeline_path.parent) / "cover_text.txt"
            cover_vf = build_cover_vf(cover_spec, font, scale, text_file)
    cover_cmd = [ffmpeg_path(), "-y", "-v", "error", "-ss", str(cover_time), "-i", str(out_path)]
    if cover_vf:
        cover_cmd += ["-vf", cover_vf]
    cover_cmd += ["-frames:v", "1", str(cover_path)]
    cover = subprocess.run(cover_cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if cover.returncode != 0 or not cover_path.exists():
        raise SystemExit(f"成片已生成，但封面提取失败: {cover.stderr[-500:]}")
    if job and args.preview:
        from make_publish import export_publish
        export_publish(job, args.version)
    if job and not args.preview:
        cleanup_preview_artifacts(paths["output"], out_path, cover_path)
    print(f"[完成] 成片: {out_path}")
    print(f"[完成] 封面: {cover_path}")


if __name__ == "__main__":
    main()

