"""缩略图拼图（带时间码）→ cache/media/<asset_id>/contact_sheets/sheet_XX.jpg
优先使用 scenes.json 中每镜头关键帧；无镜头文件时按固定间隔抽帧。
用法:
  python make_contact_sheet.py input/xxx.mp4 [--interval 10] [--force]
"""
import argparse
import subprocess
import sys
import tempfile
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from common import (
    analysis_dir, cache_descriptor, ffmpeg_path, fmt_time, job_input_files,
    load_config, load_json, resolve_job, resolve_source, save_json, signature_matches,
)

VIDEO_EXT = {".mp4", ".mov", ".mkv", ".avi", ".flv", ".webm", ".m4v"}
THUMB_W = 320
PER_SHEET = 20  # 5列 x 4行


def grab_frame(video, t, out_path, width):
    cmd = [ffmpeg_path(), "-y", "-v", "error", "-ss", f"{t:.3f}", "-i", str(video),
           "-frames:v", "1", "-vf", f"scale={width}:-2", "-q:v", "5", str(out_path)]
    r = subprocess.run(cmd, capture_output=True)
    return r.returncode == 0 and out_path.exists()


def get_duration(video):
    from common import ffprobe_path
    cmd = [ffprobe_path(), "-v", "quiet", "-print_format", "json", "-show_format", str(video)]
    import json
    out = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    return float(json.loads(out.stdout).get("format", {}).get("duration", 0) or 0)


def collect_points(video, adir, interval):
    """返回 [(时间秒, 已有帧文件或None)]，优先复用 keyframes。"""
    scenes_json = adir / "scenes.json"
    if scenes_json.exists():
        scenes = load_json(scenes_json)["scenes"]
        pts = []
        for s in scenes:
            kf = adir / s["keyframe"] if s.get("keyframe") else None
            pts.append(((s["start"] + s["end"]) / 2 if s.get("end") else s["start"], kf))
        if pts:
            return pts
    dur = get_duration(video)
    n = max(1, int(dur // interval))
    return [((i + 0.5) * interval, None) for i in range(n)]


def build_sheet(frames, out_path, columns):
    thumbs = []
    for t, fp in frames:
        im = Image.open(fp).convert("RGB")
        h = int(im.height * THUMB_W / im.width)
        im = im.resize((THUMB_W, h))
        canvas = Image.new("RGB", (THUMB_W, h + 26), (20, 20, 20))
        canvas.paste(im, (0, 26))
        d = ImageDraw.Draw(canvas)
        d.text((6, 4), fmt_time(t), fill=(255, 220, 0), font=ImageFont.load_default(size=16))
        thumbs.append(canvas)
    if not thumbs:
        return False
    cell_h = thumbs[0].height
    rows = (len(thumbs) + columns - 1) // columns
    sheet = Image.new("RGB", (columns * THUMB_W, rows * cell_h), (0, 0, 0))
    for i, im in enumerate(thumbs):
        sheet.paste(im, ((i % columns) * THUMB_W, (i // columns) * cell_h))
    sheet.save(out_path, quality=82)
    return True


def process(video, interval_arg=None, force=False):
    cfg = load_config()
    interval = interval_arg or float(cfg.get("contact_sheet_interval_sec", 10))
    columns = int(cfg.get("contact_sheet_columns", 5))
    adir = analysis_dir(video)
    out_dir = adir / "contact_sheets"
    meta_file = out_dir / "meta.json"
    scenes_file = adir / "scenes.json"
    scenes_info = load_json(scenes_file) if scenes_file.exists() else {}
    step_cfg = {
        "interval": interval, "columns": columns, "thumb_width": THUMB_W,
        "scenes_cache": scenes_info.get("cache"), "scene_count": scenes_info.get("scene_count"),
    }
    if not force and signature_matches(meta_file, video, "contact_sheet", step_cfg, "2"):
        print(f"[缓存] {video} 已有拼图，跳过")
        return

    pts = collect_points(video, adir, interval)
    out_dir.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("sheet_*.jpg"):
        old.unlink()

    with tempfile.TemporaryDirectory() as tmp:
        frames = []
        for idx, (t, kf) in enumerate(pts):
            if kf and kf.exists():
                frames.append((t, kf))
                continue
            fp = Path(tmp) / f"f_{idx:04d}.jpg"
            if grab_frame(video, t, fp, THUMB_W):
                frames.append((t, fp))

        sheets = []
        for i in range(0, len(frames), PER_SHEET):
            batch = frames[i:i + PER_SHEET]
            name = f"sheet_{i // PER_SHEET + 1:02d}.jpg"
            if build_sheet(batch, out_dir / name, columns):
                sheets.append(name)
                print(f"  生成 {name}（{len(batch)} 帧）")

    save_json(meta_file, {
        "sheets": sheets, "interval": interval,
        "cache": cache_descriptor(video, "contact_sheet", step_cfg, "2"),
    })
    print(f"[完成] {len(sheets)} 张拼图 → {out_dir}")


def main():
    ap = argparse.ArgumentParser(description="生成带时间码的缩略图拼图")
    ap.add_argument("videos", nargs="*", help="视频路径")
    ap.add_argument("--all", action="store_true", help="处理指定任务 input 下全部视频")
    ap.add_argument("--interval", type=float, default=None, help="无镜头索引时的抽帧间隔(秒)")
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--job", help="任务 ID；相对素材路径从该任务 input 解析")
    args = ap.parse_args()

    job = resolve_job(args.job) if args.job else None
    videos = [resolve_source(value, job) for value in args.videos]
    if args.all:
        if not job:
            raise SystemExit("--all 必须配合 --job，避免跨任务扫描")
        videos = job_input_files(job, VIDEO_EXT)
    if not videos:
        raise SystemExit("请提供视频，或使用 --job <job> --all")
    for video in videos:
        process(video, args.interval, args.force)


if __name__ == "__main__":
    main()
