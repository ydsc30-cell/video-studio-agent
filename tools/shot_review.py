"""为候选视频选段生成起点/中点/终点复核图，并验证人工核对记录。"""
from __future__ import annotations

import argparse
import math
import shutil
import subprocess
from pathlib import Path

from common import ffmpeg_path, file_fingerprint, load_json, resolve_job, save_json, shanghai_now, source_for_asset

VIDEO_EXTENSIONS = {".mp4", ".mov", ".mkv", ".avi", ".flv", ".webm", ".m4v"}


def _key(plan_id, shot_id):
    return f"{plan_id}:{shot_id}"


def expected_entries(job, document):
    entries = []
    for plan in document["plans"]:
        for shot in plan["shots"]:
            if "source_start" not in shot:
                continue
            source = source_for_asset(job, shot["asset_id"])
            if source.suffix.lower() not in VIDEO_EXTENSIONS:
                continue
            start, end = float(shot["source_start"]), float(shot["source_end"])
            if end <= start:
                raise ValueError("选段结束时间必须晚于开始时间")
            entries.append({
                "key": _key(plan["id"], shot["shot_id"]),
                "plan_id": plan["id"], "shot_id": shot["shot_id"], "asset_id": shot["asset_id"],
                "source_start": start, "source_end": end, "source_fingerprint": file_fingerprint(source),
                "source": source,
            })
    return entries


def _extract(source, target, at):
    target.parent.mkdir(parents=True, exist_ok=True)
    result = subprocess.run(
        [ffmpeg_path(), "-y", "-v", "error", "-ss", f"{at:.3f}", "-i", str(source),
         "-frames:v", "1", "-vf", "scale=540:-2", str(target)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    if result.returncode or not target.is_file():
        raise ValueError(result.stderr.strip() or f"无法抽取复核图：{target}")


def generate(job, document=None):
    document = document or load_json(job / "work/plan_drafts.json")
    root = job / "work/shot_review"
    old = {}
    index_path = root / "index.json"
    if index_path.exists():
        old = {x.get("key"): x for x in load_json(index_path).get("entries", [])}
    expected = expected_entries(job, document)
    keep = {item["key"] for item in expected}
    root.mkdir(parents=True, exist_ok=True)
    for child in root.iterdir():
        if child.is_dir() and child.name not in {x.replace(":", "__") for x in keep}:
            shutil.rmtree(child)
    output = []
    for item in expected:
        folder = root / item["key"].replace(":", "__")
        prior = old.get(item["key"], {})
        signature = {k: item[k] for k in ("asset_id", "source_start", "source_end", "source_fingerprint")}
        same = all(prior.get(k) == v for k, v in signature.items())
        conclusion = prior.get("review_conclusion", "") if same else ""
        span = item["source_end"] - item["source_start"]
        times = [
            item["source_start"] + min(0.05, span * 0.1),
            (item["source_start"] + item["source_end"]) / 2,
            item["source_end"] - min(0.05, span * 0.1),
        ]
        frame_paths = []
        for label, at in zip(("start", "middle", "end"), times):
            path = folder / f"{label}.jpg"
            if not same or not path.exists():
                _extract(item["source"], path, max(item["source_start"], min(at, item["source_end"])))
            frame_paths.append(path.relative_to(job).as_posix())
        output.append({
            "key": item["key"], "plan_id": item["plan_id"], "shot_id": item["shot_id"],
            **signature, "frames": frame_paths, "generated_at": shanghai_now().isoformat(timespec="seconds"),
            "review_conclusion": conclusion,
        })
    index = {"schema_version": 1, "job_id": job.name, "entries": output}
    save_json(index_path, index)
    return index


def record(job, key, conclusion):
    if not conclusion.strip():
        raise ValueError("复核结论不能为空")
    path = job / "work/shot_review/index.json"
    index = load_json(path)
    entry = next((x for x in index["entries"] if x["key"] == key), None)
    if not entry:
        raise ValueError("不存在该复核条目")
    entry["review_conclusion"] = conclusion.strip()
    save_json(path, index)
    return entry


def validate(job, document):
    expected = expected_entries(job, document)
    if not expected:
        return
    path = job / "work/shot_review/index.json"
    if not path.exists():
        raise ValueError("缺少选段复核证据；先生成起点/中点/终点复核图")
    actual = {x.get("key"): x for x in load_json(path).get("entries", [])}
    for item in expected:
        entry = actual.get(item["key"])
        if not entry:
            raise ValueError(f"缺少选段复核证据：{item['key']}")
        for field in ("asset_id", "source_start", "source_end", "source_fingerprint"):
            if entry.get(field) != item[field]:
                raise ValueError(f"选段复核证据已过期：{item['key']}")
        if not str(entry.get("review_conclusion") or "").strip():
            raise ValueError(f"Agent尚未记录选段复核结论：{item['key']}")
        for raw in entry.get("frames", []):
            frame = (job / raw).resolve()
            if not frame.is_relative_to((job / "work/shot_review").resolve()) or not frame.is_file():
                raise ValueError(f"选段复核图缺失或路径越界：{item['key']}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    gen = sub.add_parser("generate")
    gen.add_argument("--job", required=True)
    rec = sub.add_parser("record")
    rec.add_argument("--job", required=True)
    rec.add_argument("--key", required=True)
    rec.add_argument("--conclusion", required=True)
    args = parser.parse_args()
    job = resolve_job(args.job)
    if args.command == "generate":
        index = generate(job)
        print(f"[选段复核图] {len(index['entries'])} 个镜头 → {job / 'work/shot_review/index.json'}")
    else:
        record(job, args.key, args.conclusion)
        print("[已记录复核结论]")


if __name__ == "__main__":
    main()
