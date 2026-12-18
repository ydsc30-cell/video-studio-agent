"""日期主题任务管理：创建、导入素材、查看状态、生成交付清单。"""
from __future__ import annotations

import argparse
import platform
import shutil
import subprocess
from importlib.metadata import PackageNotFoundError, version as package_version
from pathlib import Path

from common import (
    ROOT, create_job, ffmpeg_path, file_fingerprint, find_output_video, load_brief,
    load_job_sources, load_json, normalize_version, refresh_job_sources, resolve_job,
    save_json, shanghai_now, validate_document, version_paths,
)


def cmd_create(args):
    job = create_job(args.topic, args.date, args.resume)
    print(f"[任务] {job.name} → {job}")


def cmd_import(args):
    job = resolve_job(args.job)
    if getattr(args, "role", "original") == "reference":
        from reference_analysis import import_references
        if args.replace:
            raise SystemExit("参考片不可覆盖；请新增登记并重新分析、提案")
        if not args.reason:
            raise SystemExit("导入参考片须填写 --reason，说明选择依据")
        result = import_references(job, args.files, args.origin, args.reason, args.source_url)
        print(f"[参考登记] {len(result['sources'])} 条，仅供分析，不进入成片素材池")
        return
    imported = []
    for raw in args.files:
        src = Path(raw).resolve()
        if not src.is_file():
            raise SystemExit(f"素材不存在: {src}")
        dst = job / "input" / src.name
        if dst.exists() and not args.replace:
            raise SystemExit(f"目标已存在: {dst}；需要覆盖时使用 --replace")
        shutil.copy2(src, dst)
        if file_fingerprint(src)["sha256"] != file_fingerprint(dst)["sha256"]:
            raise SystemExit(f"导入校验失败: {src}")
        imported.append(dst)
        print(f"[导入] {src} → {dst}")
    data = refresh_job_sources(job)
    print(f"[完成] 本任务共 {len(data['sources'])} 个素材")


def cmd_inspect(args):
    job = resolve_job(args.job)
    brief = load_brief(job)
    sources = load_job_sources(job).get("sources", [])
    versions = sorted(p.name for p in (job / "output").glob("v[0-9][0-9][0-9]*") if p.is_dir())
    print(f"任务: {job.name}")
    print(f"主题: {brief.get('topic', '')}")
    print(f"状态: {brief.get('status', '')}")
    print(f"素材: {len(sources)}")
    for item in sources:
        print(f"  - {item['asset_id']}  {item['path']}  {item['size']} bytes")
    print(f"输出版本: {', '.join(versions) if versions else '暂无'}")


def _tool_versions():
    packages = {}
    for name in ["faster-whisper", "scenedetect", "pillow", "opencv-python-headless", "jsonschema", "edge-tts"]:
        try:
            packages[name] = package_version(name)
        except PackageNotFoundError:
            packages[name] = None
    ff = subprocess.run([ffmpeg_path(), "-version"], capture_output=True, text=True, errors="replace")
    return {
        "python": platform.python_version(),
        "ffmpeg": (ff.stdout.splitlines() or [None])[0],
        "packages": packages,
    }


def cmd_manifest(args):
    job = resolve_job(args.job)
    paths = version_paths(job, args.version)
    plan_path = Path(args.plan).resolve() if args.plan else paths["work"] / "plan.json"
    if not plan_path.exists():
        raise SystemExit(f"缺少版本方案: {plan_path}")
    plan = load_json(plan_path)
    validate_document(plan, "hyperframes_plan" if plan.get("format") == "hyperframes" else "plan")
    required = ["schema_version", "job_id", "version", "title", "source_asset_ids", "creative_origin", "reference_policy", "audio"]
    absent = [key for key in required if key not in plan]
    if absent:
        raise SystemExit(f"方案缺少必填字段: {absent}")
    if plan.get("job_id") != job.name or normalize_version(plan.get("version")) != paths["version"]:
        raise SystemExit("方案的 job_id/version 与目标任务版本不一致")
    if plan.get("reference_policy") == "derive_from_version" and not plan.get("parent_version"):
        raise SystemExit("derive_from_version 必须填写 parent_version")
    sources_by_id = {x["asset_id"]: x for x in load_job_sources(job).get("sources", [])}
    used_ids = plan.get("source_asset_ids", [])
    missing = [x for x in used_ids if x not in sources_by_id]
    if missing:
        raise SystemExit(f"方案引用了不存在的素材: {missing}")

    is_static = plan["format"] == "static_image"
    if is_static:
        if args.video:
            raise SystemExit("static_image manifest 不接受 --video，也不伪造MP4")
        product = paths["output"] / "image.png"
        product_kind = "image"
    else:
        product = Path(args.video).resolve() if args.video else find_output_video(paths["output"])
        product_kind = "video"
        if product is None:
            raise SystemExit(f"成片不存在: {paths['output']} 下没有 mp4")
    cover = Path(args.cover).resolve() if args.cover else paths["output"] / "cover.png"
    qa = Path(args.qa).resolve() if args.qa else paths["qa"] / "review_report.json"
    outputs = {}
    for kind, path in [(product_kind, product), ("cover", cover), ("publish", paths["output"] / "publish.txt")]:
        if path.exists():
            outputs[kind] = {
                "path": path.relative_to(job).as_posix(),
                "fingerprint": file_fingerprint(path),
            }
    qa_data = load_json(qa) if qa.exists() else None
    audio = plan.get("audio_contract") or plan.get("audio", {})
    attribution = (audio.get("bgm") or {}).get("attribution") if plan.get("audio_contract") else audio.get("attribution")
    manifest = {
        "schema_version": 1,
        "job_id": job.name,
        "version": normalize_version(args.version),
        "created_at": shanghai_now().isoformat(timespec="seconds"),
        "source_assets": [sources_by_id[x] for x in used_ids],
        "plan": plan_path.relative_to(job).as_posix(),
        "creative_origin": plan.get("creative_origin", "original"),
        "reference_policy": plan.get("reference_policy", load_brief(job).get("reference_policy", "analysis_only")),
        "execution_contract_version": plan.get("contract_version"),
        "parent_version": plan.get("parent_version"),
        "references_used": plan.get("references_used", []),
        "audio": audio,
        "publishing_attribution": attribution,
        "outputs": outputs,
        "qa": {
            "path": qa.relative_to(job).as_posix() if qa.exists() else None,
            "status": "passed" if qa_data and not qa_data.get("issues") else "failed_or_missing",
            "issues": qa_data.get("issues", []) if qa_data else [],
        },
        "tool_versions": _tool_versions(),
    }
    from preproduction import check_execution, active_proposal
    from reference_analysis import check_benchmark, digest
    if plan_path.resolve() != (paths["work"] / "plan.json").resolve():
        raise SystemExit("manifest必须使用当前版本plan.json")
    if not product.is_file() or not product.resolve().is_relative_to(paths["output"].resolve()):
        raise SystemExit("manifest不能指向版本目录以外的成品")
    required_outputs = {product_kind, "cover", "publish"}
    if set(outputs) != required_outputs or not qa_data or qa_data.get("issues"):
        raise SystemExit("交付须有对应类型成品、封面、发布文案与无issue的QA")
    if qa_data.get("output_fingerprint") and qa_data["output_fingerprint"] != file_fingerprint(product):
        raise SystemExit("QA未绑定当前成品；重生成后旧QA已失效")
    if plan.get("audio_contract") and not is_static:
        from contracts import plan_contract_digest
        if qa_data.get("audio_contract_digest") != plan_contract_digest(plan):
            raise SystemExit("QA未绑定当前声音合同；合同变化后必须重新执行正式QA")
    if is_static:
        views = qa_data.get("review_views") or []
        if len(views) < 5 or any(not (job / item).is_file() for item in views):
            raise SystemExit("静态图缺少完整复查视图")
    approval = check_execution(job, args.version)
    if plan.get("gif_overlay"):
        manifest["gif_overlay"] = plan["gif_overlay"]
    if plan.get("contract_version") == 1:
        from plan_alignment import check as check_plan_alignment
        try:
            alignment = check_plan_alignment(job, args.version, require_markdown=True)
        except ValueError as exc:
            raise SystemExit(f"计划一致性复查未通过: {exc}") from exc
        manifest["plan_alignment"] = {
            "path": (paths["qa"] / "plan_alignment.json").relative_to(job).as_posix(),
            "report": (paths["qa"] / "plan_alignment.md").relative_to(job).as_posix(),
            "digest": digest(alignment),
        }
    else:
        legacy_alignment = paths["qa"] / "plan_alignment.md"
        if not legacy_alignment.is_file() or not legacy_alignment.read_text(encoding="utf-8").strip():
            raise SystemExit("旧计划缺少plan_alignment.md；仅旧计划允许此兼容门禁")
    review = check_benchmark(job, paths, plan, approval)
    analysis = active_proposal(job)["inputs_digest"]
    manifest["reference_learning"] = {
        "proposal_inputs_digest": analysis,
        "approval_path": f"work/preproduction/{approval['revision']}/approval.json",
        "proposal_path": f"work/preproduction/{approval['revision']}/proposal.json",
        "application": approval["selected_plan"].get("reference_application") or {
            "mapping_ids": [], "explanation": "未采用参考片创作规律"
        },
        "review_path": (paths["qa"] / "reference_alignment.json").relative_to(job).as_posix(),
        "review_digest": digest(review),
    }
    validate_document(manifest, "manifest")
    paths["output"].mkdir(parents=True, exist_ok=True)
    out = paths["output"] / "manifest.json"
    history_path = job / "work" / "history.json"
    history = validate_document(load_json(history_path), "history")
    entry = {
        "version": normalize_version(args.version),
        "source_asset_ids": used_ids,
        "parent_version": plan.get("parent_version"),
        "creative_origin": plan.get("creative_origin", "original"),
        "reference_policy": plan.get("reference_policy", "analysis_only"),
        "change_note": plan.get("change_note") or (
            f"基于 {plan.get('parent_version')} 的修改版" if plan.get("parent_version") else "原始制作版本"
        ),
        "proposal_revision": plan.get("proposal_revision"),
        "manifest": out.relative_to(job).as_posix(),
    }
    existing = next((item for item in history["versions"] if item.get("version") == entry["version"]), None)
    if existing and existing != entry:
        raise SystemExit("history 中已有同版本但内容不同的记录；禁止静默改写已交付版本")
    save_json(out, manifest)
    if not existing:
        history["versions"].append(entry)
        history["versions"].sort(key=lambda item: item["version"])
        validate_document(history, "history")
        save_json(history_path, history)
    print(f"[清单] {out}")


def main():
    ap = argparse.ArgumentParser(description="日期主题任务管理")
    sub = ap.add_subparsers(dest="command", required=True)

    create = sub.add_parser("create", help="创建 yyyy-mm-dd-主题 任务")
    create.add_argument("--topic", required=True)
    create.add_argument("--date", default=None, help="默认使用 Asia/Shanghai 当前日期")
    create.add_argument("--resume", action="store_true", help="继续已存在任务")
    create.set_defaults(func=cmd_create)

    imp = sub.add_parser("import", help="复制素材到任务 input 并登记指纹")
    imp.add_argument("--job", required=True)
    imp.add_argument("files", nargs="+")
    imp.add_argument("--replace", action="store_true")
    imp.add_argument("--role", choices=["original", "reference"], default="original")
    imp.add_argument("--origin", choices=["user", "agent"], default="user")
    imp.add_argument("--reason")
    imp.add_argument("--source-url")
    imp.set_defaults(func=cmd_import)

    inspect = sub.add_parser("inspect", help="查看任务、素材和输出版本")
    inspect.add_argument("--job", required=True)
    inspect.set_defaults(func=cmd_inspect)

    manifest = sub.add_parser("manifest", help="为一个输出版本生成可追溯清单")
    manifest.add_argument("--job", required=True)
    manifest.add_argument("--version", required=True)
    manifest.add_argument("--plan")
    manifest.add_argument("--video")
    manifest.add_argument("--cover")
    manifest.add_argument("--qa")
    manifest.set_defaults(func=cmd_manifest)

    args = ap.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()




