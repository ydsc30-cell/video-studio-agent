"""逐版本成片质检：规格、解码、黑屏、冻结、音量、封面与六张抽帧。"""
from __future__ import annotations

import argparse
import json
import math
import re
import subprocess
from pathlib import Path

from common import (
    ffmpeg_path, ffprobe_path, file_fingerprint, find_output_video, load_brief, load_config, load_json, resolve_job,
    resolve_source, save_json, validate_document, version_paths,
)


def ffprobe_info(path: Path):
    result = subprocess.run(
        [ffprobe_path(), "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    if result.returncode != 0:
        raise RuntimeError(result.stderr.strip() or f"FFprobe 无法读取 {path}")
    return json.loads(result.stdout or "{}")


def run_detect(path: Path, vf: str):
    result = subprocess.run(
        [ffmpeg_path(), "-v", "warning", "-i", str(path), "-vf", vf, "-an", "-f", "null", "-"],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    return result.stderr


def parse_db(value: str | None):
    if value is None:
        return None
    return float("-inf") if value.lower() == "-inf" else float(value)


def volume_stats(path: Path):
    result = subprocess.run(
        [ffmpeg_path(), "-v", "info", "-i", str(path), "-af", "volumedetect", "-vn", "-f", "null", "-"],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    mean = re.search(r"mean_volume:\s*(-inf|[-\d.]+)\s*dB", result.stderr, re.I)
    peak = re.search(r"max_volume:\s*(-inf|[-\d.]+)\s*dB", result.stderr, re.I)
    return parse_db(mean.group(1) if mean else None), parse_db(peak.group(1) if peak else None)


def evaluate_audio(audio_present, audio_policy, mean, peak, review_cfg, expected_audio=None):
    """按正式计划判断音轨存在性和响度；expected_audio=None 保留直接文件模式。"""
    issues = []
    silence_limit = float(review_cfg.get("silence_mean_max_db", -60))
    effectively_silent = bool(
        audio_present and mean is not None and (math.isinf(mean) or mean <= silence_limit)
    )
    if expected_audio is False:
        if audio_present:
            issues.append("计划要求静音，但成片仍包含音轨")
        return issues, effectively_silent, silence_limit
    if expected_audio is True:
        if not audio_present:
            issues.append("计划要求有声，但成片无音轨")
            return issues, effectively_silent, silence_limit
    elif audio_policy == "required" and not audio_present:
        issues.append("音频策略为 required，但成片无音轨")
        return issues, effectively_silent, silence_limit

    if audio_present:
        if effectively_silent:
            if expected_audio is True:
                issues.append(f"计划要求有声，但成片实际接近静音（平均音量 {mean}dB）")
            elif audio_policy == "required":
                issues.append("音轨为全静音或接近静音，不能满足 required")
        elif mean is not None and mean < review_cfg["mean_volume_min_db"]:
            issues.append(f"平均音量过低 {mean}dB")
        if peak is not None and not math.isinf(peak) and peak > review_cfg["max_volume_cap_db"]:
            issues.append(f"峰值音量过高 {peak}dB，可能爆音")
    return issues, effectively_silent, silence_limit


def parse_rate(value: str | None):
    if not value or value == "0/0":
        return 0.0
    left, _, right = value.partition("/")
    return float(left) / float(right or 1)


def decode_check(path: Path):
    result = subprocess.run(
        [ffmpeg_path(), "-v", "error", "-i", str(path), "-f", "null", "-"],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    return result.returncode, [line for line in result.stderr.splitlines() if line.strip()][:20]


def extract_review_frames(video: Path, frames_dir: Path, duration: float, count: int = 6):
    frames_dir.mkdir(parents=True, exist_ok=True)
    for stale in frames_dir.glob("f_*.jpg"):
        stale.unlink()
    written = []
    for index in range(count):
        t = max(0.0, min(max(0.0, duration - 0.1), 0.3 + index * max(0.0, duration - 0.6) / max(1, count - 1)))
        target = frames_dir / f"f_{index:02d}_{t:.1f}s.jpg"
        result = subprocess.run(
            [ffmpeg_path(), "-y", "-v", "error", "-ss", f"{t:.3f}", "-i", str(video),
             "-frames:v", "1", "-vf", "scale=540:-2", str(target)],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
        )
        if result.returncode != 0 or not target.exists():
            raise RuntimeError(result.stderr.strip() or f"抽帧失败: {target}")
        written.append(target)
    return written




def _motion_is_still(motion):
    return all(math.isclose(float(motion[a]), float(motion[b]), abs_tol=1e-9)
               for a, b in (("zoom_start", "zoom_end"), ("x_start", "x_end"), ("y_start", "y_end")))


def parse_freeze_events(log, duration):
    starts = [(m.start(), float(m.group(1))) for m in re.finditer(r"freeze_start:\s*([\d.]+)", log)]
    ends = [(m.start(), float(m.group(1))) for m in re.finditer(r"freeze_end:\s*([\d.]+)", log)]
    events = []
    for pos, start in starts:
        end = next((value for epos, value in ends if epos > pos), duration)
        events.append({"start": start, "end": max(start, min(end, duration))})
    return events


def classify_freezes(plan, events):
    expected_ranges = []
    if plan and plan.get("format") == "image_motion":
        for segment in plan.get("image_segments", []):
            if _motion_is_still(segment["motion"]):
                expected_ranges.append({"start": segment["start"], "end": segment["end"]})
    expected, unexpected = [], []
    for event in events:
        allowed = next((span for span in expected_ranges
                        if event["start"] >= span["start"] - 0.1 and event["end"] <= span["end"] + 0.1), None)
        (expected if allowed else unexpected).append(event)
    return expected_ranges, expected, unexpected

def main():
    parser = argparse.ArgumentParser(description="成片自动质检（每版独立报告与抽帧）")
    parser.add_argument("video", nargs="?", help="兼容模式：直接传成片路径")
    parser.add_argument("--job", help="任务 ID 或 jobs 下的任务路径")
    parser.add_argument("--version", help="任务模式下必填，如 v001")
    parser.add_argument("--out-dir", help="质检输出目录；任务模式默认 work/versions/vNNN/qa")
    parser.add_argument("--cover", help="封面路径；任务模式默认 output/vNNN/cover.png")
    parser.add_argument("--audio-policy", choices=["required", "optional", "silent_allowed"])
    args = parser.parse_args()

    job = resolve_job(args.job) if args.job else None
    plan = None
    expected_audio = None
    expected_silent = None
    planned_components = []
    if job:
        if not args.version:
            parser.error("使用 --job 时必须同时指定 --version")
        paths = version_paths(job, args.version)
        brief = load_brief(job)
        raw_plan = load_json(paths["work"] / "plan.json")
        plan = validate_document(raw_plan, "hyperframes_plan" if raw_plan.get("format") == "hyperframes" else "plan")
        if args.video:
            video = resolve_source(args.video, job)
        else:
            video = find_output_video(paths["output"])
            if video is None:
                raise SystemExit(f"成片不存在: {paths['output']} 下没有 mp4")
        out_dir = resolve_source(args.out_dir, job) if args.out_dir else paths["qa"]
        cover = resolve_source(args.cover, job) if args.cover else paths["output"] / "cover.png"
        from contracts import audio_components, audio_contract_from_plan, plan_contract_digest, validate_audio_contract
        contract, legacy_audio = audio_contract_from_plan(plan)
        audio_policy = contract["policy"]
        if args.audio_policy and args.audio_policy != audio_policy:
            raise SystemExit("--audio-policy 与当前 plan.json 不一致；任务模式以正式计划为准")
        original = contract["original_audio"]
        bgm = contract["bgm"]
        voiceover = contract.get("voiceover")
        effects = contract["sfx"]
        planned_components = audio_components(contract)
        from render import _plan_has_program_audio
        effective_components = []
        if original["preserve"] and _plan_has_program_audio(plan, job):
            effective_components.append("original")
        if bgm["enabled"]:
            effective_components.append("bgm")
        if voiceover:
            effective_components.append("voiceover")
        if effects:
            effective_components.append("sfx")
        expected_audio = bool(effective_components)
        expected_silent = not expected_audio
        contract_validation_error = None
        if not legacy_audio:
            try:
                validate_audio_contract(contract, plan.get("duration_sec", 0), job=job, verify_assets=True)
            except ValueError as exc:
                contract_validation_error = str(exc)
        report_video = video.relative_to(job).as_posix() if video.is_relative_to(job) else str(video)
        report_cover = cover.relative_to(job).as_posix() if cover.is_relative_to(job) else str(cover)
    else:
        if not args.video:
            parser.error("请传入 video，或使用 --job 与 --version")
        video = resolve_source(args.video)
        out_dir = Path(args.out_dir).resolve() if args.out_dir else video.parent / "qa"
        cover = Path(args.cover).resolve() if args.cover else video.with_name(f"{video.stem}_cover.png")
        audio_policy = args.audio_policy or "required"
        report_video, report_cover = str(video), str(cover)

    if not video.is_file():
        raise SystemExit(f"成片不存在: {video}")

    cfg = load_config(job)
    if plan and plan.get("format") == "hyperframes":
        cfg["output_width"] = plan["output_spec"]["width"]
        cfg["output_height"] = plan["output_spec"]["height"]
        cfg["output_fps"] = plan["fps"]
    review_cfg = dict(cfg["review"])
    if job:
        brief_range = brief.get("target_duration_sec")
        if isinstance(brief_range, list) and len(brief_range) == 2:
            review_cfg["target_min_duration"], review_cfg["target_max_duration"] = brief_range
    info = ffprobe_info(video)
    streams = info.get("streams", [])
    video_stream = next((stream for stream in streams if stream.get("codec_type") == "video"), {})
    audio_stream = next((stream for stream in streams if stream.get("codec_type") == "audio"), None)
    duration = float(info.get("format", {}).get("duration") or video_stream.get("duration") or 0)
    fps = parse_rate(video_stream.get("avg_frame_rate") or video_stream.get("r_frame_rate"))
    issues = []
    report = {
        "schema_version": 1, "file": report_video, "cover": report_cover,
        "duration_sec": round(duration, 3), "width": video_stream.get("width"),
        "height": video_stream.get("height"), "fps": round(fps, 3),
        "video_codec": video_stream.get("codec_name"), "pixel_format": video_stream.get("pix_fmt"),
        "has_audio": audio_stream is not None, "audio_policy": audio_policy, "issues": issues,
        "output_fingerprint": file_fingerprint(video),
    }
    if job:
        report.update({
            "audio_expectation": "silent" if expected_silent else "audible",
            "planned_audio_components": planned_components,
            "effective_audio_components": effective_components,
            "audio_contract_digest": plan_contract_digest(plan),
            "audio_contract_legacy": legacy_audio,
            "original_audio_plan": original,
            "bgm_plan": bgm,
            "voiceover_plan": voiceover,
            "sfx_plan": effects,
        })
        if contract_validation_error:
            issues.append("声音合同无效：" + contract_validation_error)

    if not video_stream:
        issues.append("无视频轨")
    if video_stream.get("width") != cfg["output_width"] or video_stream.get("height") != cfg["output_height"]:
        issues.append(f"分辨率 {video_stream.get('width')}x{video_stream.get('height')}，目标 {cfg['output_width']}x{cfg['output_height']}")
    if fps and abs(fps - float(cfg["output_fps"])) > 0.05:
        issues.append(f"帧率 {fps:.3f}，目标 {cfg['output_fps']}")
    if video_stream.get("codec_name") != "h264":
        issues.append(f"视频编码为 {video_stream.get('codec_name')}，推荐 h264")
    if video_stream.get("pix_fmt") not in {"yuv420p", "yuvj420p"}:
        issues.append(f"像素格式为 {video_stream.get('pix_fmt')}，推荐 yuv420p")
    if plan and plan.get("format") == "hyperframes":
        if abs(duration - plan["duration_sec"]) > max(0.1, 1.5 / plan["fps"]):
            issues.append(f"时长 {duration:.3f}s 与 HyperFrames 计划 {plan['duration_sec']}s 不一致")
    elif not (review_cfg["target_min_duration"] <= duration <= review_cfg["target_max_duration"]):
        issues.append(f"时长 {duration:.1f}s 超出目标区间 [{review_cfg['target_min_duration']}, {review_cfg['target_max_duration']}]")
    if not cover.is_file():
        issues.append("缺少封面")
    if job:
        publish = paths["output"] / "publish.txt"
        if publish.is_file():
            report["publish"] = publish.relative_to(job).as_posix()
        else:
            issues.append("缺少发布文案 publish.txt（在 plan.json 填写 publish 后用 make_publish.py 生成）")

    decode_code, decode_errors = decode_check(video)
    report["decode_ok"] = decode_code == 0
    report["decode_errors"] = decode_errors
    if decode_code != 0:
        issues.append("完整解码失败")

    black_log = run_detect(video, "blackdetect=d=0.4:pix_th=0.10")
    black_events = [{"start": float(start), "end": float(end)} for start, end in re.findall(r"black_start:([\d.]+)\s+black_end:([\d.]+)", black_log)]
    report["black_events"] = black_events
    for event in black_events:
        issues.append(f"黑屏 {event['start']:.1f}s~{event['end']:.1f}s")

    freeze_log = run_detect(video, "freezedetect=n=0.001:d=1.5")
    freeze_events = parse_freeze_events(freeze_log, duration)
    allowed_still, expected_still, unexpected_freeze = classify_freezes(plan, freeze_events)
    report["expected_still_ranges"] = allowed_still
    report["expected_still"] = expected_still
    report["unexpected_freeze"] = unexpected_freeze
    report["freeze_events"] = freeze_events
    if not plan or plan.get("format") != "hyperframes":
        for event in unexpected_freeze:
            issues.append(f"非预期画面冻结 {event['start']:.1f}s~{event['end']:.1f}s")

    mean, peak = (volume_stats(video) if audio_stream is not None else (None, None))
    audio_issues, effectively_silent, silence_limit = evaluate_audio(
        audio_stream is not None, audio_policy, mean, peak, review_cfg,
        expected_audio=expected_audio if job else None,
    )
    issues.extend(audio_issues)
    if audio_stream is not None:
        report["mean_volume_db"] = None if mean is not None and math.isinf(mean) else mean
        report["max_volume_db"] = None if peak is not None and math.isinf(peak) else peak
        report["audio_is_silent"] = effectively_silent
        report["silence_mean_max_db"] = silence_limit

    out_dir.mkdir(parents=True, exist_ok=True)
    frame_paths = extract_review_frames(video, out_dir / "frames", duration)
    report["review_frames"] = [(path.relative_to(job).as_posix() if job and path.is_relative_to(job) else str(path)) for path in frame_paths]
    report["status"] = "passed" if not issues else "failed"
    output = out_dir / "review_report.json"
    save_json(output, report)

    print(f"[质检] {'通过' if not issues else f'发现 {len(issues)} 个问题'} → {output}")
    for issue in issues:
        print(f"  - {issue}")
    print(f"  抽帧目检目录: {out_dir / 'frames'}")
    raise SystemExit(0 if not issues else 2)


if __name__ == "__main__":
    main()


