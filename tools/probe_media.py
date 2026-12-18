"""读取素材媒体信息 → cache/media/<asset_id>/media_info.json
用法:
  python probe_media.py input/xxx.mp4 [input/yyy.mp4 ...]
  python probe_media.py --all        # 扫描 input/ 下全部媒体
"""
import argparse
import subprocess
import sys
from pathlib import Path

from common import (
    ROOT, analysis_dir, cache_descriptor, ffprobe_path, fmt_time, job_input_files,
    media_signature, resolve_job, resolve_source, save_json, signature_matches,
)

VIDEO_EXT = {".mp4", ".mov", ".mkv", ".avi", ".flv", ".webm", ".m4v"}
IMAGE_EXT = {".jpg", ".jpeg", ".png", ".webp", ".bmp"}


def probe(path):
    cmd = [
        ffprobe_path(), "-v", "quiet", "-print_format", "json",
        "-show_format", "-show_streams", str(path),
    ]
    out = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if out.returncode != 0:
        raise RuntimeError(f"ffprobe 失败: {path}\n{out.stderr}")
    import json
    return json.loads(out.stdout)


def summarize(path, raw):
    p = Path(path)
    streams = raw.get("streams", [])
    video = next((s for s in streams if s.get("codec_type") == "video"), None)
    audio = next((s for s in streams if s.get("codec_type") == "audio"), None)
    is_image = p.suffix.lower() in IMAGE_EXT
    duration = float(raw.get("format", {}).get("duration", 0) or 0)
    return {
        "source": media_signature(path),
        "path": str(p),
        "type": "image" if is_image else ("video" if video else "audio"),
        "duration_sec": round(duration, 3),
        "duration_hms": fmt_time(duration),
        "width": video.get("width") if video else None,
        "height": video.get("height") if video else None,
        "fps": video.get("avg_frame_rate") if video else None,
        "video_codec": video.get("codec_name") if video else None,
        "has_audio": audio is not None,
        "audio_codec": audio.get("codec_name") if audio else None,
        "size_mb": round(p.stat().st_size / 1024 / 1024, 1),
    }


def process(path):
    adir = analysis_dir(path)
    meta_file = adir / "media_info.json"
    if signature_matches(meta_file, path, "probe_media", {}, "2"):
        print(f"[缓存] {path} 已有 media_info，跳过")
        return
    info = summarize(path, probe(path))
    info["cache"] = cache_descriptor(path, "probe_media", {}, "2")
    save_json(meta_file, info)
    print(f"[完成] {path} → {meta_file}")
    print(f"  类型={info['type']} 时长={info['duration_hms']} 分辨率={info['width']}x{info['height']} 音轨={info['has_audio']}")


def main():
    ap = argparse.ArgumentParser(description="读取素材媒体信息")
    ap.add_argument("files", nargs="*", help="素材路径")
    ap.add_argument("--all", action="store_true", help="扫描 input/ 全部媒体")
    ap.add_argument("--job", help="任务 ID（yyyy-mm-dd-主题）；--all 仅扫描该任务 input")
    args = ap.parse_args()

    job = resolve_job(args.job) if args.job else None
    files = [resolve_source(f, job) for f in args.files]
    if args.all or not files:
        if job:
            files = job_input_files(job, VIDEO_EXT | IMAGE_EXT)
        else:
            input_dir = ROOT / "input"
            files = sorted(p for p in input_dir.iterdir()
                           if p.suffix.lower() in VIDEO_EXT | IMAGE_EXT) if input_dir.exists() else []
    if not files:
        print("未找到素材，请将文件放入 input/")
        sys.exit(1)
    for f in files:
        process(f)


if __name__ == "__main__":
    main()
