"""对候选片段高密度抽帧（供 Agent 精细看图）
用法:
  python extract_frames.py input/xxx.mp4 --start 43.0 --end 58.5 [--fps 1.0]
输出: cache/media/<asset_id>/candidate_frames/<start>-<end>/f_0001.jpg ...
"""
import argparse
import subprocess
from pathlib import Path

from common import (
    analysis_dir, cache_descriptor, ffmpeg_path, load_config, resolve_job,
    resolve_source, save_json, signature_matches,
)


def main():
    ap = argparse.ArgumentParser(description="候选片段高密度抽帧")
    ap.add_argument("video", nargs="?")
    ap.add_argument("--asset-id", help="任务素材 ID，可替代 video 路径")
    ap.add_argument("--start", type=float, required=True, help="片段起点(秒)")
    ap.add_argument("--end", type=float, required=True, help="片段终点(秒)")
    ap.add_argument("--fps", type=float, default=1.0, help="抽帧密度，默认1帧/秒")
    ap.add_argument("--force", action="store_true", help="忽略本候选片段缓存")
    ap.add_argument("--job", help="任务 ID；相对素材路径从该任务 input 解析")
    args = ap.parse_args()

    if args.end <= args.start:
        raise SystemExit("end 必须大于 start")
    if args.end - args.start > 120:
        print("[警告] 片段超过120秒，将产生大量帧。精看候选建议控制在短片段。")

    cfg = load_config()
    width = int(cfg.get("keyframe_width", 540))
    job = resolve_job(args.job) if args.job else None
    if args.asset_id:
        if not job:
            raise SystemExit("--asset-id 必须配合 --job")
        from common import source_for_asset
        video = source_for_asset(job, args.asset_id)
    elif args.video:
        video = resolve_source(args.video, job)
    else:
        raise SystemExit("必须提供 video 或 --asset-id")
    out_dir = analysis_dir(video) / "candidate_frames" / f"{args.start:.1f}-{args.end:.1f}"
    out_dir.mkdir(parents=True, exist_ok=True)
    meta_file = out_dir / "meta.json"
    step_cfg = {"start": args.start, "end": args.end, "fps": args.fps, "width": width}
    if not args.force and signature_matches(meta_file, video, "extract_frames", step_cfg, "2"):
        print(f"[缓存] 候选片段已抽帧，跳过 → {out_dir}")
        return
    for old in out_dir.glob("f_*.jpg"):
        old.unlink()

    cmd = [
        ffmpeg_path(), "-y", "-v", "error",
        "-ss", f"{args.start:.3f}", "-to", f"{args.end:.3f}", "-i", str(video),
        "-vf", f"fps={args.fps},scale={width}:-2", "-q:v", "4",
        str(out_dir / "f_%04d.jpg"),
    ]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        raise SystemExit(f"抽帧失败:\n{r.stderr}")
    n = len(list(out_dir.glob("f_*.jpg")))
    save_json(meta_file, {
        "frame_count": n,
        "cache": cache_descriptor(video, "extract_frames", step_cfg, "2"),
    })
    print(f"[完成] {n} 帧 → {out_dir}")


if __name__ == "__main__":
    main()
