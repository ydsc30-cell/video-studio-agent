"""faster-whisper 语音转录 → cache/media/<asset_id>/transcript.json + transcript.srt
用法:
  python transcribe.py input/xxx.mp4
  python transcribe.py --all [--force]
缓存: transcript.json 已存在且源文件未变时自动跳过。
"""
import argparse
import json
import subprocess
import sys
from pathlib import Path

from common import (
    ROOT, analysis_dir, cache_descriptor, ffprobe_path, fmt_time, job_input_files,
    load_config, media_signature, resolve_job, resolve_source, save_json, signature_matches,
)

VIDEO_EXT = {".mp4", ".mov", ".mkv", ".avi", ".flv", ".webm", ".m4v"}


def srt_line_ts(sec):
    h = int(sec // 3600); m = int((sec % 3600) // 60); s = sec % 60
    return f"{h:02d}:{m:02d}:{s:06.3f}".replace(".", ",")


def has_audio(path):
    r = subprocess.run(
        [ffprobe_path(), "-v", "quiet", "-print_format", "json", "-show_streams", str(path)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    if r.returncode != 0:
        return False
    return any(s.get("codec_type") == "audio" for s in json.loads(r.stdout).get("streams", []))


def transcribe(path, cfg, force=False):
    adir = analysis_dir(path)
    out_json = adir / "transcript.json"
    out_srt = adir / "transcript.srt"
    step_cfg = {
        "model": cfg["whisper_model"], "device": cfg["whisper_device"],
        "compute_type": cfg["whisper_compute_type"], "language": cfg.get("whisper_language"),
        "vad_filter": True, "min_silence_duration_ms": 500,
    }
    if not force and signature_matches(out_json, path, "transcribe", step_cfg, "2"):
        print(f"[缓存] {path} 已有转录结果，跳过")
        return
    if not has_audio(path):
        print(f"[跳过] {path} 无音轨")
        return

    from faster_whisper import WhisperModel
    model_name = cfg["whisper_model"]
    print(f"[转录] 加载模型 {model_name} ({cfg['whisper_device']}/{cfg['whisper_compute_type']})，首次运行会自动下载模型")
    model = WhisperModel(model_name, device=cfg["whisper_device"], compute_type=cfg["whisper_compute_type"])

    print(f"[转录] {path} 处理中（长视频需要耐心等待，切勿并行运行其他重型任务）...")
    segments_iter, info = model.transcribe(
        str(path),
        language=cfg.get("whisper_language") or None,
        word_timestamps=True,
        vad_filter=True,
        vad_parameters={"min_silence_duration_ms": 500},
    )

    segments = []
    for seg in segments_iter:
        item = {
            "id": seg.id,
            "start": round(seg.start, 3),
            "end": round(seg.end, 3),
            "text": seg.text.strip(),
            "words": [
                {"start": round(w.start, 3), "end": round(w.end, 3), "word": w.word}
                for w in (seg.words or []) if w.start is not None
            ],
        }
        segments.append(item)
        print(f"  [{fmt_time(seg.start)} → {fmt_time(seg.end)}] {item['text'][:40]}")

    data = {
        "source": media_signature(path),
        "language": info.language,
        "language_probability": round(info.language_probability, 3),
        "duration_sec": round(info.duration, 3),
        "model": model_name,
        "segments": segments,
        "cache": cache_descriptor(path, "transcribe", step_cfg, "2"),
    }
    save_json(out_json, data)

    with open(out_srt, "w", encoding="utf-8") as f:
        for i, seg in enumerate(segments, 1):
            f.write(f"{i}\n{srt_line_ts(seg['start'])} --> {srt_line_ts(seg['end'])}\n{seg['text']}\n\n")

    print(f"[完成] 共 {len(segments)} 句，语言={info.language} → {out_json}")


def main():
    ap = argparse.ArgumentParser(description="faster-whisper 语音转录")
    ap.add_argument("files", nargs="*", help="视频路径")
    ap.add_argument("--all", action="store_true", help="处理 input/ 全部视频")
    ap.add_argument("--force", action="store_true", help="忽略缓存强制重跑（仅当结果不足时使用）")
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
    for f in files:  # 串行，低配红线
        transcribe(f, cfg, force=args.force)


if __name__ == "__main__":
    main()
