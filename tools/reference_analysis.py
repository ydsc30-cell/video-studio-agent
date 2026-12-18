"""参考片登记、证据及迁移契约校验。内容判断由 Agent 完成；不调用外部模型。"""
from __future__ import annotations

import hashlib
import json
import math
import shutil
from pathlib import Path

from common import file_fingerprint, load_json, save_json, validate_document
from probe_media import VIDEO_EXT, probe, summarize


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                     separators=(",", ":")).encode("utf-8")).hexdigest()


def read_record(job, name):
    value = validate_document(load_json(job / "work" / f"{name}.json"), name)
    if value["job_id"] != job.name:
        raise ValueError(f"{name} 不属于当前任务")
    return value


def empty_sources(job):
    return {"schema_version": 1, "job_id": job.name, "status": "skipped",
            "reason": "未提供参考片且未要求查找参考，按原素材创作", "sources": []}


def import_references(job, files, origin, reason, url=None):
    path = job / "work" / "reference_sources.json"
    registry = read_record(job, "reference_sources") if path.exists() else empty_sources(job)
    staged = []
    # 先检查所有文件，避免坏文件造成半份登记；文件名使用内容 ID 隔离同名参考。
    for raw in files:
        source = Path(raw).resolve()
        if not source.is_file() or source.suffix.lower() not in VIDEO_EXT:
            raise ValueError(f"参考片须为可读的本地视频：{source}")
        info = summarize(source, probe(source))
        if info["type"] != "video" or info["duration_sec"] <= 0:
            raise ValueError(f"参考片无有效视频或时长：{source}")
        fingerprint = file_fingerprint(source)
        ref_id = "ref_" + fingerprint["sha256"][:16]
        if any(item["reference_id"] == ref_id for item in registry["sources"] + [x[1] for x in staged]):
            raise ValueError(f"参考片已登记：{source.name}")
        destination = job / "references" / (ref_id + source.suffix.lower())
        if destination.exists():
            raise ValueError(f"参考目标已存在，需核实登记后处理：{destination}")
        record = {"reference_id": ref_id, "path": destination.relative_to(job).as_posix(),
                  "name": source.name, "fingerprint": fingerprint, "origin": origin,
                  "selection_reason": reason, "source_url": url, "duration_sec": info["duration_sec"],
                  "has_audio": info["has_audio"], "usage": "analysis_only", "performance": None}
        staged.append((source, record))
    for source, record in staged:
        destination = job / record["path"]
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, destination)
        if file_fingerprint(destination) != record["fingerprint"]:
            raise ValueError("参考复制校验失败，请核实文件后重试")
        registry["sources"].append(record)
    registry.update(status="selected", reason=reason)
    validate_document(registry, "reference_sources")
    save_json(path, registry)
    return registry


def checked_sources(job, brief):
    registry = read_record(job, "reference_sources")
    config = brief.get("reference_learning", {})
    if registry["status"] == "pending":
        raise ValueError("参考片仍待确定，不能提前进入导演构思")
    if registry["status"] == "skipped":
        if registry["sources"] or config.get("required") or config.get("mode") == "provided":
            raise ValueError("已指定/必需参考不能被静默跳过")
        if config.get("mode") == "find" and registry["reason"] == empty_sources(job)["reason"]:
            raise ValueError("用户要求查找参考，须记录实际查找结果或无法查找原因")
    elif not registry["sources"]:
        raise ValueError("selected 状态至少需要一条参考片")
    ids, paths = set(), set()
    for item in registry["sources"]:
        path = (job / item["path"]).resolve()
        if not path.is_relative_to((job / "references").resolve()) or not path.is_file():
            raise ValueError("参考片路径无效或越过任务 references 目录")
        actual = file_fingerprint(path)
        if actual != item["fingerprint"] or item["reference_id"] != "ref_" + actual["sha256"][:16]:
            raise ValueError("参考片内容已变化，须重新导入和分析")
        if item["reference_id"] in ids or path in paths:
            raise ValueError("参考片重复登记")
        ids.add(item["reference_id"])
        paths.add(path)
    actual_paths = {p.resolve() for p in (job / "references").rglob("*")
                    if p.is_file() and p.suffix.lower() in VIDEO_EXT}
    if paths != actual_paths:
        raise ValueError("参考目录存在未登记或缺失视频")
    return registry


def unique(items, field):
    result = {x[field]: x for x in items}
    if len(result) != len(items):
        raise ValueError(f"重复 {field}")
    return result


def check_range(start, end, duration):
    if not all(math.isfinite(x) for x in (start, end, duration)) or not 0 <= start < end <= duration + 0.001:
        raise ValueError("证据时间范围无效或越过原片时长")


def check_references(job, brief):
    sources = checked_sources(job, brief)
    if sources["status"] == "skipped":
        return {"reference_sources": sources}
    facts = read_record(job, "reference_understanding")
    patterns = read_record(job, "reference_patterns")
    if facts["reference_sources_digest"] != digest(sources):
        raise ValueError("参考事实未绑定当前参考登记")
    refs = unique(sources["sources"], "reference_id")
    observations = unique(facts["references"], "reference_id")
    if set(refs) != set(observations):
        raise ValueError("参考事实须覆盖全部选定参考片")
    evidence = {}
    for rid, row in observations.items():
        for shot in row["observations"]:
            if shot["evidence_id"] in evidence:
                raise ValueError("参考 evidence_id 须全局唯一")
            check_range(shot["start"], shot["end"], refs[rid]["duration_sec"])
            if not refs[rid]["has_audio"] and shot["modality"] in {"audio", "speech"}:
                raise ValueError("无音轨参考不能登记已听到的声音/对白")
            evidence[shot["evidence_id"]] = shot
    if patterns["reference_understanding_digest"] != digest(facts):
        raise ValueError("规律未绑定当前参考事实")
    unique(patterns["patterns"], "pattern_id")
    for pattern in patterns["patterns"]:
        if not set(pattern["evidence_ids"]).issubset(evidence):
            raise ValueError("规律引用了不存在的参考证据")
    return {"reference_sources": sources, "reference_understanding": facts, "reference_patterns": patterns}


def check_material(job, inputs, material):
    validate_document(material, "material_understanding")
    observed = unique(material["sources"], "asset_id")
    registered = {x["asset_id"]: x for x in inputs["sources"]}
    if material["job_id"] != job.name or set(observed) != set(registered):
        raise ValueError("原素材事实须覆盖当前任务全部素材")
    for aid, row in observed.items():
        duration = None
        for observation in row["observations"]:
            has_start, has_end = "source_start" in observation, "source_end" in observation
            if has_start != has_end:
                raise ValueError("原素材时间码须成对提供")
            if has_start:
                if row["media_type"] == "image":
                    raise ValueError("图片事实不能编造原片时间码")
                if duration is None:
                    path = job / registered[aid]["path"]
                    duration = summarize(path, probe(path))["duration_sec"]
                check_range(observation["source_start"], observation["source_end"], duration)
    return material


def check_mapping(job, inputs, material):
    check_material(job, inputs, material)
    records = check_references(job, inputs["brief"])
    mapping = read_record(job, "creative_mapping")
    expected = {"brief": inputs["brief"], "sources": inputs["sources"], "material": material,
                "references": records}
    if mapping["inputs_digest"] != digest(expected):
        raise ValueError("素材匹配已过期，须根据当前需求、素材、参考重新匹配")
    patterns = {x["pattern_id"] for x in records.get("reference_patterns", {}).get("patterns", [])}
    entries = unique(mapping["mappings"], "mapping_id")
    if {x["pattern_id"] for x in entries.values()} != patterns:
        raise ValueError("匹配须逐一评估全部规律，包括拒绝采用的规律")
    originals = {x["asset_id"]: x for x in material["sources"]}
    for entry in entries.values():
        if entry["decision"] in {"usable", "adapt"} and (not entry["source_evidence"] or not entry["executable"]):
            raise ValueError("可用/变形规律必须有原素材证据且工具可执行")
        for source in entry["source_evidence"]:
            aid = source["asset_id"]
            if aid not in originals:
                raise ValueError("匹配不得把参考片或任务外素材作为原素材")
            observations = originals[aid]["observations"]
            index = source["observation_index"]
            if index >= len(observations):
                raise ValueError("原素材观察索引不存在")
            obs = observations[index]
            if originals[aid]["media_type"] != "image":
                if not all(k in source and k in obs for k in ("source_start", "source_end")):
                    raise ValueError("视频匹配必须引用带时间码的原素材观察")
                check_range(source["source_start"], source["source_end"], obs["source_end"])
                if source["source_start"] < obs["source_start"]:
                    raise ValueError("匹配区间超出已观察的原素材区间")
            elif "source_start" in source or "source_end" in source:
                raise ValueError("图片证据不应编造时间码")
    records["creative_mapping"] = mapping
    return records


def check_plan_mapping(plan, records):
    decision = plan.get("reference_application")
    if decision is None and not records["creative_mapping"]["mappings"]:
        decision = {"mapping_ids": []}
    if decision is None:
        raise ValueError("每套方案须说明参考采用或未采用的原因")
    entries = {x["mapping_id"]: x for x in records["creative_mapping"]["mappings"]}
    for mid in decision["mapping_ids"]:
        entry = entries.get(mid)
        if entry is None or entry["decision"] not in {"usable", "adapt"} or not entry["executable"]:
            raise ValueError("方案采用了不存在或不可执行的匹配")
        source_ids = ({x["asset_id"] for x in plan["shots"]} if "shots" in plan
                      else set(plan.get("source_asset_ids", [])))
        if not {x["asset_id"] for x in entry["source_evidence"]}.issubset(source_ids):
            raise ValueError("方案没有包含所采用规律的原素材证据")
        for source in entry["source_evidence"]:
            if "source_start" in source:
                if "shots" not in plan:
                    raise ValueError("故事线采用带时间码的参考证据时，须在素材依据中登记可核实的原片选段")
                if not any(
                    shot["asset_id"] == source["asset_id"]
                    and shot.get("source_start", float("inf")) <= source["source_start"]
                    and shot.get("source_end", -1) >= source["source_end"]
                    for shot in plan["shots"]
                ):
                    raise ValueError("方案选段未覆盖采用规律的原素材证据区间")


def check_benchmark(job, paths, plan, approval):
    report = read_record_at(paths["qa"] / "reference_alignment.json", "reference_alignment", job)
    if report["plan_digest"] != digest(plan) or report["approval_digest"] != digest(approval):
        raise ValueError("对标复查未绑定当前执行计划和确认")
    from common import find_output_video
    output = find_output_video(paths["output"])
    if output is None:
        formal_image = paths["output"] / "image.png"
        output = formal_image if formal_image.is_file() else None
    if output is None or report["output_fingerprint"] != file_fingerprint(output):
        raise ValueError("对标复查未绑定当前成品；重渲后须重新复查")
    selected = approval["selected_plan"]
    application = selected.get("reference_application") or {"mapping_ids": []}
    mids = application["mapping_ids"]
    if set(unique(report["checks"], "mapping_id")) != set(mids):
        raise ValueError("对标复查必须逐一覆盖采用的规律")
    duration = plan["duration_sec"]
    for item in report["checks"]:
        if selected.get("format", "video") == "static_image":
            if item["output_start"] != 0 or item["output_end"] != 0:
                raise ValueError("静态图复查时间须为0")
        else:
            check_range(item["output_start"], item["output_end"], duration)
    if any(x["result"] != "passed" for x in report["checks"]):
        raise ValueError("对标仍有差距：修正或重新提案，不能标记交付完成")
    return report


def read_record_at(path, name, job):
    result = validate_document(load_json(path), name)
    if result["job_id"] != job.name:
        raise ValueError("复查记录不属于当前任务")
    return result

