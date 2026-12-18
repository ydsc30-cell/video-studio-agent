"""PySceneDetect 镜头切分 + 每镜头关键帧 → cache/media/<asset_id>/scenes.json + keyframes/
用法:
  python detect_scenes.py input/xxx.mp4 [--threshold 27] [--force]
缓存: scenes.json 已存在且源文件未变时自动跳过。
"""
import argparse
import json
import subprocess
import sys
from pathlib import Path

from common import (
    ROOT, analysis_dir, cache_descriptor, ffmpeg_path, ffprobe_path, fmt_time,
    job_input_files, load_config, media_signature, resolve_job, resolve_source,
    save_json, signature_matches,
)

VIDEO_EXT = {".mp4", ".mov", ".mkv", ".avi", ".flv", ".webm", ".m4v"}


def extract_keyframe(video, t, out_path, width):
    cmd = [
        ffmpeg_path(), "-y", "-v", "error",
        "-ss", f"{t:.3f}", "-i", str(video),
        "-frames:v", "1", "-vf", f"scale={width}:-2",
        "-q:v", "4", str(out_path),
    ]
    r = subprocess.run(cmd, capture_output=True)
    return r.returncode == 0 and out_path.exists()


def probe_duration(path):
    r = subprocess.run(
        [ffprobe_path(), "-v", "quiet", "-print_format", "json", "-show_format", str(path)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    return float(json.loads(r.stdout or "{}").get("format", {}).get("duration", 0) or 0)


def detect(path, threshold, cfg, force=False):
    adir = analysis_dir(path)
    out_json = adir / "scenes.json"
    kf_dir = adir / "keyframes"
    step_cfg = {"threshold": threshold, "keyframe_width": int(cfg.get("keyframe_width", 540))}
    if not force and signature_matches(out_json, path, "detect_scenes", step_cfg, "2"):
        print(f"[缓存] {path} 已有镜头索引，跳过")
        return

    from scenedetect import ContentDetector, detect as sd_detect
    print(f"[镜头检测] {path} (threshold={threshold}) ...")
    scenes = sd_detect(str(path), ContentDetector(threshold=threshold), show_progress=False)

    width = int(cfg.get("keyframe_width", 540))
    kf_dir.mkdir(parents=True, exist_ok=True)
    for old in kf_dir.glob("scene_*.jpg"):
        old.unlink()
    items = []
    for i, (start, end) in enumerate(scenes, 1):
        s, e = start.seconds, end.seconds
        mid = (s + e) / 2
        kf_name = f"scene_{i:03d}.jpg"
        ok = extract_keyframe(path, mid, kf_dir / kf_name, width)
        items.append({
            "scene_id": i,
            "start": round(s, 3),
            "end": round(e, 3),
            "duration": round(e - s, 3),
            "start_hms": fmt_time(s),
            "end_hms": fmt_time(e),
            "keyframe": f"keyframes/{kf_name}" if ok else None,
        })
    if not items:  # 无镜头切换：整片作为一个镜头
        end = probe_duration(path)
        kf_name = "scene_001.jpg"
        ok = extract_keyframe(path, max(0.0, end / 2), kf_dir / kf_name, width)
        items.append({"scene_id": 1, "start": 0.0, "end": end, "duration": end,
                      "start_hms": "00:00.000", "end_hms": fmt_time(end),
                      "keyframe": f"keyframes/{kf_name}" if ok else None})

    data = {
        "source": media_signature(path),
        "threshold": threshold,
        "scene_count": len(items),
        "scenes": items,
        "cache": cache_descriptor(path, "detect_scenes", step_cfg, "2"),
    }
    save_json(out_json, data)
    print(f"[完成] {len(items)} 个镜头 → {out_json}，关键帧在 {kf_dir}")


def main():
    ap = argparse.ArgumentParser(description="PySceneDetect 镜头切分")
    ap.add_argument("files", nargs="*")
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--threshold", type=float, default=27.0, help="检测灵敏度，越小切得越碎")
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--job", help="任务 ID；--all 仅处理该任务 input")
    args = ap.parse_args()

    job = resolve_job(args.job) if args.job else None
    files = [resolve_source(f, job) for f in args.files]
    if args.all or not files:
        files = job_input_files(job, VIDEO_EXT) if job else (
            sorted(p for p in (ROOT / "input").iterdir() if p.suffix.lower() in VIDEO_EXT)
            if (ROOT / "input").exists() else []
        )
    if not files:
        print("未找到视频素材")
        sys.exit(1)

    cfg = load_config()
    for f in files:
        detect(f, args.threshold, cfg, force=args.force)


if __name__ == "__main__":
    main()
