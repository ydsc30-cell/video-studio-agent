"""创作前输入检查、三套提案登记、用户确认与制作交接；不调用制作工具。"""
from __future__ import annotations

import argparse
from copy import deepcopy
import hashlib
import json
import re
from pathlib import Path
from content_design import validate_content, check_content_execution, transfer_content
from contracts import image_segment_assets
from plan_presentation import render_presentation, validate_viewer_plan
from plan_consistency import validate_candidate_semantics, validate_execution_timeline
from shot_review import validate as validate_shot_review
from storylines import render_storylines, validate_storylines, write_storylines

from common import (
    file_fingerprint, find_output_video, job_input_files, load_brief, load_config, load_job_sources, load_json,
    normalize_version, resolve_job, save_json, shanghai_now, validate_document, validate_output_spec, version_paths,
)
from render import resolve_visual_settings
from reference_analysis import check_references, check_mapping, check_plan_mapping, check_material

VISUAL_EXTENSIONS = {
    ".mp4", ".mov", ".mkv", ".avi", ".flv", ".webm", ".m4v",
    ".jpg", ".jpeg", ".png", ".webp", ".bmp",
}
NEUTRAL_VISUAL = {"mode": "none"}


def digest(data):
    raw = json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def check_preview_artifacts(job, version):
    paths = version_paths(job, version)
    approval = check_execution(job, version)
    plan_path = paths["work"] / "plan.json"
    output = paths["output"]
    plan = load_json(plan_path)
    if plan.get("format") == "hyperframes":
        check_report = load_json(paths["qa"] / "hyperframes_check.json")
        snapshot_path = paths["qa"] / "hyperframes_snapshot.json"
        snapshot_report = load_json(snapshot_path)
        studio = load_json(paths["work"] / "studio.json")
        frames = snapshot_report.get("frames") or snapshot_report.get("snapshots") or []
        if check_report.get("ok") is not True or snapshot_report.get("ok") is not True or len(frames) < 6:
            raise ValueError("HyperFrames 预览前必须完成检查和至少六张复查快照")
        for report in (check_report, snapshot_report):
            if (report.get("composition_fingerprint") != plan["composition_fingerprint"]
                    or report.get("spec_fingerprint") != plan["spec_fingerprint"]):
                raise ValueError("HyperFrames 检查或快照与当前 SPEC/工程指纹不一致")
        for frame in frames:
            frame_path = Path(frame.get("archived_path") or frame.get("path", ""))
            if not frame_path.is_file():
                raise ValueError("HyperFrames 快照文件不存在，需重新抓取")
        if not studio.get("running") or not re.match(r"^https?://(127\.0\.0\.1|localhost)(:\d+)?/", studio.get("url", "")):
            raise ValueError("当前版本没有可访问的本地 HyperFrames Studio 预览")
        if studio.get("composition_fingerprint") != plan["composition_fingerprint"]:
            raise ValueError("Studio 预览与当前工程指纹不一致")
        if not all(path.is_file() for path in (output / "preview_cover.png", output / "publish.txt")):
            raise ValueError("HyperFrames 预览缺少封面或发布文案")
        return {"version": paths["version"], "approval": digest(approval),
                "plan": file_fingerprint(plan_path), "spec": plan["spec_fingerprint"],
                "composition": plan["composition_fingerprint"], "snapshot": file_fingerprint(snapshot_path),
                "studio_url": studio["url"]}
    preview = output / ("preview.png" if plan["format"] == "static_image" else "preview.mp4")
    if not all(path.is_file() for path in (preview, output / "preview_cover.png", output / "publish.txt")):
        raise ValueError("项目未交付完整预览、封面和发布文案。")
    return {"version": paths["version"], "approval": digest(approval),
            "plan": file_fingerprint(plan_path), "video": file_fingerprint(preview)}


def check_published_version(job, version, *, preview_pin=None, require_manifest=False):
    approval = check_execution(job, version)
    paths = version_paths(job, version)
    plan_path = paths["work"] / "plan.json"
    if preview_pin and preview_pin["version"] == paths["version"]:
        if digest(approval) != preview_pin["approval"] or file_fingerprint(plan_path) != preview_pin["plan"]:
            raise ValueError("正式版的制作计划与已确认预览不一致。")
        if preview_pin.get("composition") and (
                preview_pin["spec"] != check_spec(paths)
                or preview_pin["composition"] != composition_fingerprint(paths["work"] / "composition")):
            raise ValueError("正式版的 SPEC 或 HyperFrames 工程与已确认预览不一致。")
    out = paths["output"]
    still = load_json(plan_path)["format"] == "static_image"
    media = out / "image.png" if still else find_output_video(out)
    report = load_json(paths["qa"] / "review_report.json")
    if not media or not media.is_file() or report.get("status") != "passed" or report.get("issues"):
        raise ValueError("项目还没有交付通过技术质检的正式版。")
    fingerprint = file_fingerprint(media)
    if report.get("output_fingerprint") not in (None, fingerprint):
        raise ValueError("正式成片已变化，技术质检需要重新执行。")
    if not all((out / name).is_file() for name in ("cover.png", "publish.txt")):
        raise ValueError("正式版缺少封面或发布文案。")
    if require_manifest:
        manifest = load_json(out / "manifest.json")
        kind = "image" if still else "video"
        if (manifest.get("job_id") != job.name or manifest.get("version") != paths["version"]
                or manifest["outputs"][kind]["fingerprint"] != fingerprint):
            raise ValueError("项目的交付清单与正式成片不一致。")


def timestamp():
    return shanghai_now().isoformat(timespec="seconds")


def active_change_request(job):
    path = job / "work" / "change_request.json"
    if not path.exists():
        return None
    request = validate_document(load_json(path), "change_request")
    if request["job_id"] != job.name:
        raise ValueError("修改请求不属于当前任务")
    archived = load_json(job / "work" / "change_requests" / f"{request['id']}.json")
    if archived != request:
        raise ValueError("当前修改请求与归档不一致")
    parent = version_paths(job, request["parent_version"])["work"] / "plan.json"
    if not parent.exists() or file_fingerprint(parent) != request["parent_plan_fingerprint"]:
        raise ValueError("父版本方案已改变，不能继续沿用当前修改请求")
    return request


def create_change_request(job, parent_version, scopes, user_message):
    if not user_message.strip():
        raise ValueError("必须记录用户提出修改的真实原话")
    parent_version = normalize_version(parent_version)
    paths = version_paths(job, parent_version)
    parent_plan_path = paths["work"] / "plan.json"
    if not parent_plan_path.exists():
        raise ValueError(f"父版本方案不存在: {parent_version}")
    if not (paths["output"] / "manifest.json").exists():
        raise ValueError("父版本尚未完成交付清单，不能作为成片后修改的父版本")
    directory = job / "work" / "change_requests"
    ids = [int(p.stem[1:]) for p in directory.glob("c*.json") if re.fullmatch(r"c\d+", p.stem)] if directory.exists() else []
    request_id = f"c{max(ids, default=0) + 1:03d}"
    request = {
        "schema_version": 1, "job_id": job.name, "id": request_id, "created_at": timestamp(),
        "parent_version": parent_version, "parent_plan_fingerprint": file_fingerprint(parent_plan_path),
        "scope": sorted(set(scopes)), "user_message": user_message,
    }
    validate_document(request, "change_request")
    save_json(directory / f"{request_id}.json", request)
    save_json(job / "work" / "change_request.json", request)
    brief = load_brief(job)
    brief["reference_policy"] = "derive_from_version"
    parent_plan = load_json(parent_plan_path)
    brief["quality_enhancement_requested"] = bool(parent_plan.get("quality_enhancement", False))
    if "visual" in request["scope"]:
        brief["visual_preferences"] = {"mode": "agent_choice", "settings": NEUTRAL_VISUAL}
    if "quality" in request["scope"]:
        brief["quality_enhancement_requested"] = True
    brief["status"] = "awaiting_revision_proposal"
    save_json(job / "brief.json", brief)
    return request


def load_analysis_records(job, inputs):
    """读取并绑定客观素材理解与导演判断；两者都属于制作前输入。"""
    material_path = job / "work" / "material_understanding.json"
    director_path = job / "work" / "director_brief.json"
    if not material_path.exists() or not director_path.exists():
        missing = [path.name for path in (material_path, director_path) if not path.exists()]
        raise ValueError("尚未完成素材理解与导演策划：缺少 " + "、".join(missing))
    material = validate_document(load_json(material_path), "material_understanding")
    director = validate_document(load_json(director_path), "director_brief")
    if material["job_id"] != job.name or director["job_id"] != job.name:
        raise ValueError("素材理解或导演策划记录不属于当前任务")
    expected_ids = {item["asset_id"] for item in inputs["sources"]}
    understood_ids = [item["asset_id"] for item in material["sources"]]
    if len(understood_ids) != len(set(understood_ids)) or set(understood_ids) != expected_ids:
        raise ValueError("material_understanding 必须逐一覆盖当前登记的全部原素材")
    for source in material["sources"]:
        for observation in source["observations"]:
            has_start, has_end = "source_start" in observation, "source_end" in observation
            if has_start != has_end or (has_start and observation["source_end"] <= observation["source_start"]):
                raise ValueError("素材观察的原片时间必须成对填写且结束时间晚于开始时间")
    if director["material_understanding_digest"] != digest(material):
        raise ValueError("director_brief 未绑定当前 material_understanding，请重新完成导演判断")
    if director["user_direction"] != inputs["brief"]["user_direction"]:
        raise ValueError("director_brief 中的用户创意方向与当前 brief 不一致")
    workflow_mode = inputs["brief"].get("workflow_mode", "creative")
    expected_strategy = ["DIRECT"] if workflow_mode == "direct_edit" else ["A", "B", "C"]
    if sorted(item["id"] for item in director["plan_strategy"]) != expected_strategy:
        label = "DIRECT执行清单" if workflow_mode == "direct_edit" else "A/B/C三个方向"
        raise ValueError(f"director_brief 必须预先说明 {label}")
    records = {"material_understanding": material, "director_brief": director}
    references = check_mapping(job, inputs, material)
    if director.get("creative_mapping_digest") != digest(references["creative_mapping"]):
        raise ValueError("导演判断未绑定当前素材匹配，须先匹配再构思")
    records.update(references)
    return records


def current_inputs(job, require_analysis=False):
    """按登记的指纹检查原素材；只读，不修改来源登记或客观缓存。"""
    brief = validate_document(load_brief(job), "brief")
    if brief.get("job_id") != job.name:
        raise ValueError("brief 的 job_id 与当前任务不一致")
    required = [
        "output_format", "output_spec", "bgm_requested", "preserve_original_audio", "target_duration_sec",
        "reference_learning", "intake_mode", "workflow_mode", "routing_reason", "creative_authority",
        "user_direction", "user_constraints", "inference_sources", "blocking_questions",
    ]
    questions = brief.get("blocking_questions", [])
    if any(key not in brief for key in required):
        raise ValueError("前期输入记录不完整，请按 playbooks/00 整理 brief；不要求用户填写模板")
    if questions:
        raise ValueError("仍待用户补充：" + "；".join(questions))
    if brief["workflow_mode"] == "direct_edit":
        operations = brief.get("direct_edit_operations") or []
        if not brief["user_direction"]["provided"] or not operations:
            raise ValueError("direct_edit 只接受用户已明确给出的确定性操作；否则回退 creative")
        open_ended = ("更有趣", "更好看", "更高级", "爆款", "帮我想", "你来设计", "优化节奏")
        if not brief.get("workbench_direct_narration") and any(term in brief["user_direction"]["raw_text"] for term in open_ended):
            raise ValueError("当前要求包含未授权的创意判断，必须回退 creative 流程")
    lo, hi = brief["target_duration_sec"]
    validate_output_spec(brief["output_spec"])
    if lo > hi:
        raise ValueError("目标时长下限不能大于上限")
    data = validate_document(load_job_sources(job), "sources")
    if data["job_id"] != job.name:
        raise ValueError("素材登记的 job_id 与当前任务不一致")
    records = data["sources"]
    if not records:
        raise ValueError("尚未导入原素材，请使用 job.py import --job <job> <文件>")
    registered = set()
    snapshots = []
    for record in records:
        path = (job / record["path"]).resolve()
        if not path.is_relative_to((job / "input").resolve()) or not path.is_file():
            raise ValueError(f"原素材路径无效：{record['path']}")
        if path in registered:
            raise ValueError(f"重复素材路径：{record['path']}")
        registered.add(path)
        actual = file_fingerprint(path)
        if actual != record["fingerprint"] or actual["sha256"][:16] != record["asset_id"]:
            raise ValueError(f"原素材内容与登记不一致：{record['path']}；请重新 import 登记并提案")
        snapshots.append({"asset_id": record["asset_id"], "path": record["path"], "fingerprint": actual})
    if registered != {path.resolve() for path in job_input_files(job)}:
        raise ValueError("input 中存在未登记或已缺失素材，请使用 job.py import 正确登记")
    if not any(path.suffix.lower() in VISUAL_EXTENSIONS for path in registered):
        raise ValueError("尚无可用视频或图片原素材，不能仅凭音频制作当前流程的视频")
    # status 是进度，不参与需求指纹；其他用户或执行要求的改变都会使确认失效。
    creative_input = {key: value for key, value in brief.items() if key != "status"}
    overlay = brief.get("gif_overlay")
    if overlay:
        overlay_path = (job / overlay["path"]).resolve()
        if (not overlay_path.is_relative_to((job / "work/overlays").resolve())
                or overlay_path.suffix.lower() != ".gif" or not overlay_path.is_file()
                or file_fingerprint(overlay_path) != overlay["fingerprint"]):
            raise ValueError("GIF 贴图缺失或内容已变化，请重新添加。")
    result = {"brief": creative_input, "sources": sorted(snapshots, key=lambda item: item["path"])}
    change_request = active_change_request(job)
    if change_request:
        result["change_request"] = change_request
    if require_analysis:
        result["analysis"] = load_analysis_records(job, result)
    return result


CREATIVE_DIMENSIONS = (
    "hook_type", "narrative_structure", "pacing", "emotional_arc", "visual_strategy", "audio_strategy",
)


def validate_creative_strategy(plans, brief):
    """当前流程必须证明三案来源清楚、彼此存在实质创作差异。"""
    by_id = {plan["id"]: plan for plan in plans}
    user_has_direction = brief["user_direction"]["provided"]
    for plan in plans:
        if "creative_basis" not in plan or "creative_dimensions" not in plan:
            raise ValueError(f"计划 {plan['id']} 缺少创意来源或差异维度，不能证明三案真实不同")
        basis = plan["creative_basis"]
        dimensions = plan["creative_dimensions"]
        if any(not str(dimensions.get(key, "")).strip() for key in CREATIVE_DIMENSIONS):
            raise ValueError(f"计划 {plan['id']} 的创意差异维度未填写完整")
        if user_has_direction and not basis["user_direction_used"]:
            raise ValueError(f"计划 {plan['id']} 忽略了用户已经提出的创意方向")
        if not user_has_direction and basis["user_direction_used"]:
            raise ValueError(f"计划 {plan['id']} 把 Agent 创意误记成了用户创意")
    if user_has_direction:
        if by_id["A"]["creative_basis"]["origin"] != "user_direction_extension":
            raise ValueError("用户已有创意方向时，计划 A 必须是该方向的延伸、拓展和润色版")
        for plan_id in ("B", "C"):
            if by_id[plan_id]["creative_basis"]["origin"] != "llm_extension":
                raise ValueError(f"计划 {plan_id} 必须标记为基于用户方向继续拓展的 LLM 方案")
    else:
        if any(plan["creative_basis"]["origin"] != "llm_original" for plan in plans):
            raise ValueError("用户没有提供创意方向时，三套计划都应标记为 LLM 基于素材提出")
    for index, left in enumerate(plans):
        for right in plans[index + 1:]:
            differences = sum(
                left["creative_dimensions"][key].strip() != right["creative_dimensions"][key].strip()
                for key in CREATIVE_DIMENSIONS
            )
            if differences < 2:
                raise ValueError(f"计划 {left['id']} 与 {right['id']} 的实质差异不足：至少两个创意维度必须不同")


def is_storyline_document(document):
    plans = document.get("plans") or []
    return bool(plans) and all("world" in plan and "device" in plan and "form" in plan for plan in plans)


def validate_plans(job, document, inputs):
    if is_storyline_document(document):
        validate_storylines(job, document)
        brief = inputs["brief"]
        if document["workflow_mode"] != brief["workflow_mode"]:
            raise ValueError("故事线 workflow_mode 与 brief 不一致")
        lower, upper = brief["target_duration_sec"]
        for plan in document["plans"]:
            check_plan_mapping(plan, inputs["analysis"])
            if plan["output_spec"] != brief["output_spec"]:
                raise ValueError(f"故事线 {plan['id']} 的输出规格与用户要求不一致")
            if plan["duration_range"][0] < lower or plan["duration_range"][1] > upper:
                raise ValueError(f"故事线 {plan['id']} 超出用户时长范围")
        return document
    validate_document(document, "plan_candidates")
    if document["job_id"] != job.name:
        raise ValueError("候选计划的 job_id 与当前任务不一致")
    plans = document["plans"]
    mode = inputs["brief"].get("workflow_mode", "creative")
    if document.get("workflow_mode") != mode:
        raise ValueError("候选计划 workflow_mode 与 brief 不一致")
    if mode == "creative":
        if sorted(plan["id"] for plan in plans) != ["A", "B", "C"]:
            raise ValueError("creative 模式必须提供 A/B/C 各一套计划，不能重复 ID")
        if len({plan["concept"].strip() for plan in plans}) != 3:
            raise ValueError("三套计划的一句话创意不能完全相同；还需由 Agent 检查实质差异")
    elif len(plans) != 1 or plans[0]["id"] != "DIRECT":
        raise ValueError("direct_edit 模式只能提供一份 DIRECT 执行清单")
    source_ids = {item["asset_id"] for item in inputs["sources"]}
    source_paths = {item["asset_id"]: item["path"] for item in inputs["sources"]}
    brief = inputs["brief"]
    if mode == "creative":
        validate_creative_strategy(plans, brief)
    visual_preference = brief.get("visual_preferences")
    change_request = inputs.get("change_request")
    for plan in plans:
        check_plan_mapping(plan, inputs["analysis"])
        if plan["format"] == "video":
            if "text_strategy" not in plan:
                raise ValueError(f"计划 {plan['id']} 必须由导演明确字幕与画面文案策略")
            if any("text_elements" not in row for row in plan["viewer_plan"]["timeline"]):
                raise ValueError(f"计划 {plan['id']} 的每个时间段都必须明确文字设计；没有文字时使用空数组")
        validate_viewer_plan(plan)
        validate_candidate_semantics(plan)
        validate_content(plan, inputs["analysis"]["material_understanding"])
        validate_visual_intent(plan)
        if any(shot["asset_id"] not in source_ids for shot in plan["shots"]):
            raise ValueError(f"计划 {plan['id']} 引用了本任务之外的素材")
        planned_ids = {shot["asset_id"] for shot in plan["shots"]}
        for shot in plan["shots"]:
            if Path(source_paths[shot["asset_id"]]).suffix.lower() in {".mp4", ".mov", ".mkv", ".avi", ".flv", ".webm", ".m4v"}:
                if "source_start" not in shot or "source_end" not in shot or shot["source_end"] <= shot["source_start"]:
                    raise ValueError("视频素材依据必须记录实际查看的原片起止时间")
        for row in plan["viewer_plan"]["timeline"]:
            if not set(row["source_asset_ids"]).issubset(planned_ids):
                raise ValueError("每个成片时间段必须关联本计划实际评估过的原素材")
        if plan["format"] != brief["output_format"]:
            raise ValueError(f"计划 {plan['id']} 的形式与用户要求不一致")
        if plan["output_spec"] != brief["output_spec"]:
            raise ValueError(f"计划 {plan['id']} 的分辨率或比例与用户要求不一致")
        if visual_preference is not None:
            if "visual" not in plan:
                raise ValueError(f"计划 {plan['id']} 必须明确展示滤镜与调色决定")
            mode = visual_preference["mode"]
            requested = visual_preference["settings"]
            planned = plan["visual"]["settings"]
            if mode == "none" and (resolve_visual_settings(requested) or resolve_visual_settings(planned)):
                raise ValueError(f"计划 {plan['id']} 擅自添加了用户未选择的滤镜或调色")
            if mode == "specified" and resolve_visual_settings(planned) != resolve_visual_settings(requested):
                raise ValueError(f"计划 {plan['id']} 的滤镜或调色与用户指定不一致")
            if mode == "agent_choice" and resolve_visual_settings(requested):
                raise ValueError("授权 Agent 选择时，brief.settings 必须保持不调整，具体选择只写入三套候选计划")
            if "mode" in requested and "mode" not in planned:
                raise ValueError(f"计划 {plan['id']} 必须使用无歧义的新版滤镜结构")
        if bool(plan.get("quality_enhancement", False)) != bool(brief.get("quality_enhancement_requested", False)):
            raise ValueError(f"计划 {plan['id']} 的画质增强决定与用户要求不一致")
        if change_request:
            if plan.get("creative_origin") != "derive_from_version":
                raise ValueError(f"计划 {plan['id']} 必须标记为基于成片修改")
            if plan.get("parent_version") != change_request["parent_version"]:
                raise ValueError(f"计划 {plan['id']} 的父版本与修改请求不一致")
            if sorted(plan.get("change_scope") or []) != change_request["scope"]:
                raise ValueError(f"计划 {plan['id']} 的修改范围与用户请求不一致")
        if plan["format"] == "video":
            lo, hi = brief["target_duration_sec"]
            voiceover = plan["audio_contract"].get("voiceover") or {}
            if voiceover.get("end_with_voiceover"):
                fps = load_config(job)["output_fps"]
                if not 0 <= plan["duration_sec"] - voiceover["duration_sec"] < 1 / fps + 1e-6:
                    raise ValueError(f"计划 {plan['id']} 的片尾必须按实际口播音轨结束")
            elif not lo <= plan["duration_sec"] <= hi:
                raise ValueError(f"计划 {plan['id']} 超出用户时长要求")
            if plan["audio"]["bgm"] != brief["bgm_requested"]:
                raise ValueError(f"计划 {plan['id']} 的背景音乐决定与用户要求不一致")
            if plan["audio"]["preserve_original"] != brief["preserve_original_audio"]:
                raise ValueError(f"计划 {plan['id']} 的原声决定与用户要求不一致")
        elif plan["duration_sec"] != 0 or plan["audio"]["bgm"] or plan["audio"]["preserve_original"]:
            raise ValueError("静态图计划的时长必须为0，且不包含音频")
    validate_shot_review(job, document)
    return document


def validate_visual_intent(plan):
    visual = plan.get("visual") or {}
    resolved = resolve_visual_settings(visual.get("settings"))
    note = str(visual.get("note") or "")
    temperature = float(resolved.get("temperature", 0))
    saturation = float(resolved.get("saturation", 1))
    if temperature < 0 and any(word in note for word in ["暖色", "暖调", "偏暖"]):
        raise ValueError(f"计划 {plan.get('id')} 的滤镜说明写暖色，但最终色温为负值")
    if temperature > 0 and any(word in note for word in ["冷色", "冷调", "青蓝", "偏冷"]):
        raise ValueError(f"计划 {plan.get('id')} 的滤镜说明写冷色，但最终色温为正值")
    if saturation < 1 and any(word in note for word in ["鲜艳", "高饱和"]):
        raise ValueError(f"计划 {plan.get('id')} 的滤镜说明写高饱和，但最终饱和度低于原片")
    if saturation > 1 and "低饱和" in note:
        raise ValueError(f"计划 {plan.get('id')} 的滤镜说明写低饱和，但最终饱和度高于原片")


def set_status(job, status):
    brief = load_brief(job)
    brief["status"] = status
    save_json(job / "brief.json", brief)


def propose(job, feedback=None):
    inputs = current_inputs(job, require_analysis=True)
    drafts = load_json(job / "work" / "plan_drafts.json")
    validate_plans(job, drafts, inputs)
    archive = job / "work" / "preproduction"
    revisions = [int(p.name[1:]) for p in archive.glob("r*") if p.is_dir() and re.fullmatch(r"r\d+", p.name)]
    revision = f"r{max(revisions, default=0) + 1:03d}"
    candidate = {
        "schema_version": 1, "job_id": job.name, "revision": revision,
        "created_at": timestamp(), "inputs_digest": digest(inputs), "workflow_mode": inputs["brief"]["workflow_mode"], "plans": drafts["plans"],
        "source_names": {item["asset_id"]: Path(item["path"]).name for item in inputs["sources"]},
    }
    if is_storyline_document(drafts) and drafts["workflow_mode"] == "creative":
        candidate["recommended_id"] = drafts["recommended_id"]
        candidate["recommendation_reason"] = drafts["recommendation_reason"]
    if inputs.get("change_request"):
        candidate["change_request_id"] = inputs["change_request"]["id"]
        candidate["change_request_digest"] = digest(inputs["change_request"])
    if feedback is not None:
        candidate["user_feedback"] = feedback
    snapshot = {"inputs": inputs, "candidate": candidate}
    presentation = render_storylines(candidate) if is_storyline_document(candidate) else render_presentation(candidate)
    save_json(archive / revision / "proposal.json", snapshot)
    (archive / revision / "plan_presentation.md").write_text(presentation, encoding="utf-8")
    save_json(job / "work" / "plan_candidates.json", candidate)
    (job / "work" / "plan_presentation.md").write_text(presentation, encoding="utf-8")
    if is_storyline_document(candidate):
        write_storylines(job, candidate)
    set_status(job, "awaiting_plan_selection")
    return candidate


def active_proposal(job):
    inputs = current_inputs(job, require_analysis=True)
    candidate = load_json(job / "work" / "plan_candidates.json")
    validate_plans(job, candidate, inputs)
    revision = candidate.get("revision", "")
    if not re.fullmatch(r"r\d{3,}", revision):
        raise ValueError("候选计划尚未登记，请运行 propose 并向用户展示")
    snapshot = load_json(job / "work" / "preproduction" / revision / "proposal.json")
    if candidate.get("inputs_digest") != digest(inputs) or snapshot["inputs"] != inputs:
        raise ValueError("用户需求或原素材已改变，请刷新依赖并重新登记；用户修改用apply-feedback承接授权")
    if snapshot["candidate"] != candidate:
        raise ValueError("候选计划已改变，请重新登记；用户修改用apply-feedback，要求再看方案时才等待")
    return candidate


def confirm(job, selected, message, mode="user_selected"):
    if not message.strip():
        raise ValueError("必须记录真实用户确认原话")
    if mode not in {"user_selected", "authorized_delegate", "user_revision"}:
        raise ValueError("无效确认模式")
    candidate = active_proposal(job)
    if mode == "user_revision" and (not candidate.get("user_feedback") or candidate["user_feedback"].get("show_again") or candidate["user_feedback"]["user_message"] != message):
        raise ValueError("修改授权必须来自apply-feedback登记的真实修改原话")
    plan = next((plan for plan in candidate["plans"] if plan["id"] == selected), None)
    if plan is None:
        raise ValueError("只能确认当前展示过的计划")
    archived = job / "work" / "preproduction" / candidate["revision"] / "approval.json"
    if archived.exists():
        raise ValueError("本轮已有确认记录；需要改选时请重新 propose，保留原确认记录")
    approval = {
        "schema_version": 1, "job_id": job.name, "revision": candidate["revision"],
        "selected_id": selected, "user_message": message, "mode": mode,
        "confirmed_at": timestamp(), "candidate_digest": digest(candidate),
        "inputs_digest": candidate["inputs_digest"], "selected_plan": plan,
    }
    if candidate.get("change_request_id"):
        approval["change_request_id"] = candidate["change_request_id"]
        approval["change_request_digest"] = candidate["change_request_digest"]
    save_json(archived, approval)
    save_json(job / "work" / "approval.json", approval)
    set_status(job, "plan_confirmed")
    return approval


def mark_presented(job):
    """Agent完整展示三案后记录；生成文本本身不等于已经展示。"""
    candidate = active_proposal(job)
    record = {"revision": candidate["revision"], "candidate_digest": digest(candidate), "presented_at": timestamp()}
    path = job / "work/preproduction" / candidate["revision"] / "presented.json"
    if not path.exists():
        save_json(path, record)
    return record


def apply_feedback(job, from_revision, selected, message, summary, show_again=False):
    """三案后的修改默认授权按修改执行；用户要求再看方案时只登记，不确认。"""
    if not message.strip() or not summary.strip():
        raise ValueError("须记录真实修改原话与实际改动说明")
    if not re.fullmatch(r"r\d{3,}", from_revision):
        raise ValueError("无效来源提案编号")
    previous = load_json(job / "work/preproduction" / from_revision / "proposal.json")["candidate"]
    current = load_json(job / "work/plan_candidates.json")
    if previous != current:
        raise ValueError("修改须基于当前已登记的提案，不能套用过期版本")
    folder = job / "work/preproduction" / from_revision
    shown = load_json(folder / "presented.json") if (folder / "presented.json").exists() else None
    approved = load_json(folder / "approval.json") if (folder / "approval.json").exists() else None
    if not ((shown and shown.get("candidate_digest") == digest(previous)) or
            (approved and approved.get("candidate_digest") == digest(previous))):
        raise ValueError("首次三案尚未完整展示，不能把提前的创意输入当修改授权")
    valid_ids = {plan["id"] for plan in previous["plans"]}
    if selected not in valid_ids:
        raise ValueError("修改须落到当前具体执行方案；目标不明时仅澄清必要信息")
    feedback = {"from_revision": from_revision, "from_candidate_digest": digest(previous),
                "selected_id": selected, "user_message": message, "change_summary": summary,
                "show_again": bool(show_again)}
    candidate = propose(job, feedback=feedback)
    if show_again:
        return candidate
    return confirm(job, selected, message, mode="user_revision")


def check_confirmation(job):
    candidate = active_proposal(job)
    path = job / "work" / "approval.json"
    if not path.exists():
        raise ValueError("用户尚未确认计划，不能进入制作")
    approval = load_json(path)
    if (approval.get("job_id") != job.name
            or approval.get("revision") != candidate["revision"]
            or approval.get("candidate_digest") != digest(candidate)
            or approval.get("inputs_digest") != candidate["inputs_digest"]):
        raise ValueError("确认不属于当前提案，请更新确认记录；用户修改用apply-feedback承接授权")
    archived = load_json(job / "work" / "preproduction" / candidate["revision"] / "approval.json")
    if approval != archived or not approval.get("user_message", "").strip():
        raise ValueError("确认记录与归档不一致或缺少用户原话")
    plan = next((p for p in candidate["plans"] if p["id"] == approval.get("selected_id")), None)
    if plan is None or approval.get("selected_plan") != plan:
        raise ValueError("确认的计划内容不一致")
    return approval


def composition_fingerprint(composition):
    excluded = {".git", ".hyperframes", ".cache", "node_modules", "snapshots", "renders", "dist", "__pycache__"}
    files = sorted(path for path in Path(composition).rglob("*") if path.is_file()
                   and not any(part in excluded for part in path.relative_to(composition).parts))
    if not files:
        raise ValueError("HyperFrames composition 没有可执行源文件")
    digestor = hashlib.sha256()
    total = 0
    for path in files:
        relative = path.relative_to(composition).as_posix().encode("utf-8")
        digestor.update(len(relative).to_bytes(4, "big") + relative)
        with path.open("rb") as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                digestor.update(block)
                total += len(block)
    return {"algorithm": "sha256-tree-v1", "sha256": digestor.hexdigest(), "size": total, "files": len(files)}


def check_spec(paths):
    spec_path = paths["work"] / "SPEC.md"
    if not spec_path.is_file():
        raise ValueError("选定故事线后必须先编写 SPEC.md")
    text = spec_path.read_text(encoding="utf-8")
    missing = [name for name in ("GOAL", "OUTPUT", "TIME", "LOOK", "OBJECTS", "MOTION", "SHOTS", "BANNED", "QA")
               if not re.search(rf"(?m)^\s*{name}\s*:", text)]
    if missing:
        raise ValueError("SPEC.md 缺少数字化段落：" + "、".join(missing))
    return file_fingerprint(spec_path)


def check_hyperframes_execution(job, version):
    approval = check_confirmation(job)
    selected = approval["selected_plan"]
    paths = version_paths(job, version)
    plan = validate_document(load_json(paths["work"] / "plan.json"), "hyperframes_plan")
    if plan["job_id"] != job.name or plan["version"] != paths["version"]:
        raise ValueError("HyperFrames 执行方案的任务或版本不一致")
    if plan["selected_candidate_id"] != approval["selected_id"] or plan["proposal_revision"] != approval["revision"]:
        raise ValueError("HyperFrames 执行方案未绑定当前故事线确认")
    if plan["approved_storyline"] != selected:
        raise ValueError("HyperFrames 执行方案必须保留选中故事线的完整快照")
    if plan["source_asset_ids"] != selected["source_asset_ids"]:
        raise ValueError("HyperFrames 使用素材与选中故事线不一致")
    if plan["output_spec"] != selected["output_spec"]:
        raise ValueError("HyperFrames 输出规格与选中故事线不一致")
    if not selected["duration_range"][0] <= plan["duration_sec"] <= selected["duration_range"][1]:
        raise ValueError("HyperFrames 时长不在选中故事线范围内")
    if plan["spec_fingerprint"] != check_spec(paths):
        raise ValueError("SPEC.md 已变化，请重新生成交接计划并获得有效授权")
    composition = paths["work"] / "composition"
    if not (composition / "index.html").is_file():
        raise ValueError("HyperFrames composition 缺少 index.html")
    if plan["composition_fingerprint"] != composition_fingerprint(composition):
        raise ValueError("HyperFrames 工程已变化，请重新登记计划、检查和预览")
    from contracts import legacy_audio_projection, validate_audio_contract
    validate_audio_contract(plan["audio_contract"], plan["duration_sec"], job=job, verify_assets=True)
    if plan["audio"] != legacy_audio_projection(plan["audio_contract"]):
        raise ValueError("HyperFrames plan.audio 与 audio_contract 不一致")
    brief = load_brief(job)
    if plan["audio_contract"]["bgm"]["enabled"] != brief["bgm_requested"]:
        raise ValueError("HyperFrames BGM 决定与用户授权不一致")
    if plan["audio_contract"]["original_audio"]["preserve"] != brief["preserve_original_audio"]:
        raise ValueError("HyperFrames 原声决定与用户授权不一致")
    if plan["cover_time"] > plan["duration_sec"]:
        raise ValueError("封面时间超出成片时长")
    return approval


def check_storyline_ffmpeg_execution(job, version):
    approval = check_confirmation(job)
    selected = approval["selected_plan"]
    paths = version_paths(job, version)
    plan = validate_document(load_json(paths["work"] / "plan.json"), "plan")
    if plan.get("approved_storyline") != selected:
        raise ValueError("FFmpeg 执行方案未保留选中故事线")
    if plan.get("selected_candidate_id") != approval["selected_id"] or plan.get("proposal_revision") != approval["revision"]:
        raise ValueError("FFmpeg 执行方案未绑定当前故事线确认")
    if plan.get("spec_fingerprint") != check_spec(paths):
        raise ValueError("FFmpeg 执行方案与当前 SPEC.md 不一致")
    if set(plan["source_asset_ids"]) != set(selected["source_asset_ids"]):
        raise ValueError("FFmpeg 使用素材与选中故事线不一致")
    if plan.get("output_spec", selected["output_spec"]) != selected["output_spec"]:
        raise ValueError("FFmpeg 输出规格与选中故事线不一致")
    if not selected["duration_range"][0] <= plan["duration_sec"] <= selected["duration_range"][1] + 1 / 30:
        raise ValueError("FFmpeg 执行时长不在选中故事线范围内")
    from contracts import validate_audio_contract
    if plan.get("audio_contract"):
        validate_audio_contract(plan["audio_contract"], plan["duration_sec"], job=job, verify_assets=True)
    return approval


def check_execution(job, version):
    """制作前对照确认快照。字幕时序和画面语义仍须Agent逐项复核。"""
    approval = check_confirmation(job)
    selected = approval["selected_plan"]
    paths = version_paths(job, version)
    raw_plan = load_json(paths["work"] / "plan.json")
    if raw_plan.get("format") == "hyperframes":
        return check_hyperframes_execution(job, version)
    if is_storyline_document(load_json(job / "work/plan_candidates.json")):
        return check_storyline_ffmpeg_execution(job, version)
    plan = validate_document(raw_plan, "plan")
    if plan["job_id"] != job.name or plan["version"] != paths["version"]:
        raise ValueError("执行方案的任务或版本不一致")
    if plan.get("selected_candidate_id") != approval["selected_id"] or plan.get("proposal_revision") != approval["revision"]:
        raise ValueError("执行方案未绑定当前用户确认")
    if plan.get("gif_overlay") != load_brief(job).get("gif_overlay"):
        raise ValueError("执行方案的 GIF 贴图与确认时的任务要求不一致")
    if plan.get("approved_viewer_plan") != selected["viewer_plan"]:
        raise ValueError("执行方案必须保留已确认展示计划的完整快照，不得擅改文案")
    check_content_execution(selected, plan)
    if plan["format"] in {"video_timeline", "image_motion"}:
        if plan.get("text_source") != "approved_viewer_plan":
            raise ValueError("视频须以 approved_viewer_plan 执行已确认文字，不能自动套转录")
    expected_ids = {shot["asset_id"] for shot in selected["shots"]}
    if set(plan["source_asset_ids"]) != expected_ids:
        raise ValueError("执行方案使用的素材与用户选中计划不一致")
    if plan["format"] == "image_motion":
        from image_plan import validate_image_plan
        validate_image_plan(job, plan, selected)
    if plan["format"] == "static_image":
        spec = plan.get("static_image") or {}
        if spec.get("asset_id") not in {shot["asset_id"] for shot in selected["shots"]}:
            raise ValueError("静态图片执行素材与已确认计划不一致")
    validate_execution_timeline(selected, plan)
    if selected.get("execution_mode"):
        expected_plan = transfer_content(selected, plan)
        controlled = ["contract_version", "format", "duration_sec", "source_asset_ids", "audio_contract", "audio",
                      "publish", "publish_planning", "approved_shots", "approved_viewer_plan", "visual",
                      "quality_enhancement", "text_source", "cover", "edge_fades", "segments", "image_segments", "static_image"]
        for field in controlled:
            if plan.get(field) != expected_plan.get(field):
                raise ValueError(f"执行计划受控字段 {field} 偏离确认快照；请更新候选并重新授权")
        from contracts import legacy_audio_projection, validate_audio_contract
        validate_audio_contract(plan["audio_contract"], plan.get("duration_sec", 0), job=job, verify_assets=True)
        if plan["audio"] != legacy_audio_projection(plan["audio_contract"]):
            raise ValueError("plan.audio兼容投影与audio_contract不一致")
        if plan["audio_contract"]["bgm"]["enabled"]:
            from bgm_fetch import validate_plan_bgm
            validate_plan_bgm(job, plan)
    actual_ids = {seg.get("asset_id") for seg in plan.get("segments", [])}
    actual_ids.update(asset for seg in plan.get("image_segments", []) for asset in image_segment_assets(seg))
    if plan.get("image_motion"):
        actual_ids.add(plan["image_motion"].get("asset_id"))
    if plan.get("static_image"):
        actual_ids.add(plan["static_image"].get("asset_id"))
    if actual_ids and actual_ids != expected_ids:
        raise ValueError("执行时间轴与已确认素材不一致")
    if (selected["format"] == "video") != (plan["format"] in {"video_timeline", "image_motion"}):
        raise ValueError("执行输出形式与选中计划不一致")
    if not selected.get("execution_mode"):
        if bool(plan["audio"].get("path")) != selected["audio"]["bgm"]:
            raise ValueError("执行BGM决定与用户选中计划不一致")
        if plan["audio"].get("path"):
            from bgm_fetch import validate_plan_bgm
            validate_plan_bgm(job, plan)
        if plan["audio"]["preserve_original"] != selected["audio"]["preserve_original"]:
            raise ValueError("执行原声保留决定与用户选中计划不一致")
        from plan_consistency import has_sfx
        if bool(plan.get("sfx")) != has_sfx(selected["audio"]):
            raise ValueError("执行音效决定与用户选中计划不一致")
        if selected["audio"]["bgm"] and plan["audio"].get("bgm_style") != selected["audio"]["bgm_style"]:
            raise ValueError("执行BGM风格与选中计划不一致")
    view = selected["viewer_plan"]
    cover = plan.get("cover") or {}
    for key, role in [("title", "cover_title"), ("subtitle", "cover_subtitle")]:
        expected = "" if view[role] == "不添加" else view[role]
        if (cover.get(key) or "") != expected:
            raise ValueError("执行封面主/副标题与已确认文字不一致")
    if (plan.get("publish") or {}).get("title") != view["publish_title"]:
        raise ValueError("执行发布标题与已确认文字不一致")
    expected_visual = (selected.get("visual") or {"settings": NEUTRAL_VISUAL})["settings"]
    if "mode" in expected_visual and "mode" not in plan.get("visual", {}):
        raise ValueError("执行方案必须使用无歧义的新版滤镜结构")
    if resolve_visual_settings(plan.get("visual", NEUTRAL_VISUAL)) != resolve_visual_settings(expected_visual):
        raise ValueError("执行滤镜或调色参数与用户选中计划不一致")
    if bool(plan.get("quality_enhancement", False)) != bool(selected.get("quality_enhancement", False)):
        raise ValueError("执行画质增强决定与用户选中计划不一致")
    change_request = active_change_request(job)
    if change_request:
        if approval.get("change_request_id") != change_request["id"] or approval.get("change_request_digest") != digest(change_request):
            raise ValueError("执行确认未绑定当前成片修改请求")
        if plan.get("creative_origin") != "derive_from_version" or plan.get("parent_version") != change_request["parent_version"]:
            raise ValueError("执行方案没有正确绑定修改请求的父版本")
        if paths["version"] == change_request["parent_version"]:
            raise ValueError("修改版必须使用新的版本号，不能覆盖父版本")
        enforce_change_scope(job, plan, change_request)
    if selected["format"] == "video":
        if plan["format"] == "video_timeline":
            duration = sum((s["out"] - s["in"]) / s.get("speed", 1) for s in plan.get("segments", []))
            duration -= sum((s.get("transition") or {}).get("duration", 0.5) for s in plan.get("segments", [])[:-1] if s.get("transition"))
        else:
            duration = plan.get("duration_sec", -1)
        if abs(duration - selected["duration_sec"]) > 1 / 30 + 1e-6:
            raise ValueError("执行时长与已确认计划不一致")
    return approval


def build_execution_plan(job, version):
    """从当前有效确认确定性生成执行骨架；相同确认可重复得到相同受控字段。"""
    approval = check_confirmation(job)
    selected = approval["selected_plan"]
    paths = version_paths(job, version)
    if "world" in selected and "device" in selected and "form" in selected:
        draft_path = paths["work"] / "execution_draft.json"
        if not draft_path.is_file():
            raise ValueError("选中故事线并完成 SPEC 后，需提供本版本 execution_draft.json")
        draft = load_json(draft_path)
        brief = load_brief(job)
        if selected["engine"] == "hyperframes":
            if brief.get("quality_enhancement_requested"):
                raise ValueError("当前 HyperFrames 交接不支持另行画质增强")
            required = ("duration_sec", "fps", "audio_contract", "publish", "publish_planning", "cover", "cover_time")
            missing = [key for key in required if key not in draft]
            if missing:
                raise ValueError("HyperFrames execution_draft 缺少：" + "、".join(missing))
            from contracts import legacy_audio_projection
            result = {
                "schema_version": 1, "contract_version": 1, "job_id": job.name, "version": paths["version"],
                "title": selected["name"], "selected_candidate_id": approval["selected_id"],
                "proposal_revision": approval["revision"], "format": "hyperframes",
                "duration_sec": draft["duration_sec"], "fps": draft["fps"],
                "output_spec": deepcopy(selected["output_spec"]),
                "source_asset_ids": deepcopy(selected["source_asset_ids"]),
                "approved_storyline": deepcopy(selected), "spec_fingerprint": check_spec(paths),
                "composition_fingerprint": composition_fingerprint(paths["work"] / "composition"),
                "audio_contract": deepcopy(draft["audio_contract"]),
                "audio": legacy_audio_projection(draft["audio_contract"]),
                "publish": deepcopy(draft["publish"]), "publish_planning": deepcopy(draft["publish_planning"]),
                "cover": deepcopy(draft["cover"]), "cover_time": draft["cover_time"],
                "creative_origin": "derive_from_version" if brief.get("reference_policy") == "derive_from_version" else "original",
                "reference_policy": brief.get("reference_policy", "analysis_only"), "quality_enhancement": False,
            }
            if brief.get("reference_policy") == "derive_from_version" and brief.get("parent_version"):
                result["parent_version"] = brief["parent_version"]
            validate_document(result, "hyperframes_plan")
        else:
            result = deepcopy(draft.get("plan") or draft)
            result.update({
                "job_id": job.name, "version": paths["version"], "title": selected["name"],
                "selected_candidate_id": approval["selected_id"], "proposal_revision": approval["revision"],
                "approved_storyline": deepcopy(selected), "spec_fingerprint": check_spec(paths),
                "output_spec": deepcopy(selected["output_spec"]),
            })
            validate_document(result, "plan")
        paths["work"].mkdir(parents=True, exist_ok=True)
        save_json(paths["work"] / "plan.json", result)
        if result["format"] == "hyperframes":
            check_hyperframes_execution(job, paths["version"])
        else:
            check_storyline_ffmpeg_execution(job, paths["version"])
        return result
    if (paths["output"] / "manifest.json").exists():
        raise ValueError("已交付版本不能静默覆盖；请创建新版本或走明确修改流程")
    path = paths["work"] / "plan.json"
    existing = load_json(path) if path.exists() else {}
    if existing and (existing.get("job_id") != job.name or existing.get("version") != paths["version"]):
        raise ValueError("已有执行方案的任务或版本不一致，不能覆盖")
    brief = load_brief(job)
    base = {
        "schema_version": 1,
        "job_id": job.name,
        "version": paths["version"],
        "title": selected["title"],
        "source_asset_ids": [],
        "creative_origin": existing.get("creative_origin", "derive_from_version" if brief.get("reference_policy") == "derive_from_version" else "original"),
        "reference_policy": existing.get("reference_policy", brief.get("reference_policy", "analysis_only")),
        "format": selected["execution_mode"],
        "duration_sec": selected["duration_sec"],
        "cover_time": existing.get("cover_time", 0 if selected["execution_mode"] == "static_image" else min(0.5, selected["duration_sec"])),
    }
    for field in ("parent_version", "references_used", "change_note"):
        if field in existing:
            base[field] = deepcopy(existing[field])
    if existing.get("cover"):
        base["cover"] = deepcopy(existing["cover"])
    result = transfer_content(selected, base)
    if brief.get("gif_overlay"):
        result["gif_overlay"] = deepcopy(brief["gif_overlay"])
    result["selected_candidate_id"] = approval["selected_id"]
    result["proposal_revision"] = approval["revision"]
    change_request = active_change_request(job)
    if change_request:
        result["creative_origin"] = "derive_from_version"
        result["parent_version"] = change_request["parent_version"]
    validate_document(result, "plan")
    validate_execution_timeline(selected, result)
    paths["work"].mkdir(parents=True, exist_ok=True)
    save_json(path, result)
    return result


def handoff_content(job, version):
    """兼容命令：现在确定性生成受控执行骨架，不再只补创作记录。"""
    return build_execution_plan(job, version)

def enforce_change_scope(job, plan, change_request):
    """只允许用户明确授权的部分偏离父版本。"""
    parent = load_json(version_paths(job, change_request["parent_version"])["work"] / "plan.json")
    scope = set(change_request["scope"])
    groups = {
        "visual": ["visual"],
        "quality": ["quality_enhancement"],
        "audio": ["audio", "sfx"],
        "timing": ["segments", "image_segments", "edge_fades", "duration_sec", "cover_time"],
        "cover": ["cover"],
        "publish": ["publish"],
    }
    allowed = {key for name in scope for key in groups.get(name, [])}
    protected = {"source_asset_ids", "format", "image_segments", "edge_fades", "segments", "duration_sec", "cover_time", "audio", "sfx", "cover", "publish", "visual", "quality_enhancement"}
    for key in sorted(protected - allowed):
        if plan.get(key) != parent.get(key):
            raise ValueError(f"本次修改范围为 {sorted(scope)}，但执行方案同时修改了 {key}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ["check-inputs", "check-material", "check-references", "mapping-digest", "check-mapping", "check-analysis", "propose", "show-plans", "confirm", "check-confirmation", "check-execution", "build-execution-plan", "handoff-content", "mark-presented", "apply-feedback", "revise"]:
        command = sub.add_parser(name)
        command.add_argument("--job", required=True)
        if name in {"check-execution", "build-execution-plan", "handoff-content"}:
            command.add_argument("--version", required=True)
        if name == "apply-feedback":
            command.add_argument("--from-revision", required=True)
            command.add_argument("--select", choices=["A", "B", "C", "DIRECT"], required=True)
            command.add_argument("--user-message", required=True)
            command.add_argument("--summary", required=True)
            command.add_argument("--show-again", action="store_true")
        if name == "confirm":
            command.add_argument("--select", choices=["A", "B", "C", "DIRECT"], required=True)
            command.add_argument("--user-message", required=True)
            command.add_argument("--mode", choices=["user_selected", "authorized_delegate"], default="user_selected")
        if name == "revise":
            command.add_argument("--from-version", required=True)
            command.add_argument("--scope", action="append", required=True,
                                 choices=["visual", "quality", "audio", "subtitles", "timing", "cover", "publish", "other"])
            command.add_argument("--user-message", required=True)
    args = parser.parse_args()
    try:
        job = resolve_job(args.job)
        if args.command in {"build-execution-plan", "handoff-content"}:
            build_execution_plan(job, args.version)
            print("[执行骨架已生成] 受控参数来自当前确认快照；制作前继续 check-execution")
        elif args.command == "mark-presented":
            mark_presented(job)
            print("[已记录完整展示] 等待用户选择或修改；沉默不是授权")
        elif args.command == "apply-feedback":
            apply_feedback(job, args.from_revision, args.select, args.user_message, args.summary, args.show_again)
            print("[新版已登记] 请完整展示并等待选择" if args.show_again else "[修改已授权] 简述改动后继续制作，无需再次确认")
        elif args.command == "revise":
            request = create_change_request(job, args.from_version, args.scope, args.user_message)
            print(f"[修改请求 {request['id']}] 基于 {request['parent_version']}；请重新拟定并展示计划，等待用户确认")
        elif args.command == "check-inputs":
            current_inputs(job)
            if load_brief(job).get("status") in {"awaiting_materials", "awaiting_brief_and_materials"}:
                set_status(job, "ready_for_analysis")
            print("[就绪] 可开始分析素材；完成素材理解与导演策划后再拟定三套计划，尚不能制作")
        elif args.command == "check-references":
            check_references(job, load_brief(job))
            print("[参考就绪] 参考事实与规律已校验；尚未进行素材匹配或导演构思")
        elif args.command in {"check-material", "check-mapping", "mapping-digest"}:
            inputs = current_inputs(job)
            material = validate_document(load_json(job / "work/material_understanding.json"), "material_understanding")
            check_material(job, inputs, material)
            if args.command == "check-mapping":
                check_mapping(job, inputs, material)
            if args.command == "mapping-digest":
                references = check_references(job, inputs["brief"])
                print(digest({"brief": inputs["brief"], "sources": inputs["sources"], "material": material, "references": references}))
            else:
                print("[阶段检查通过] " + args.command)
        elif args.command == "check-analysis":
            current_inputs(job, require_analysis=True)
            set_status(job, "ready_for_planning")
            mode = load_brief(job).get("workflow_mode", "creative")
            print("[分析就绪] 下一步输出一份直接执行清单" if mode == "direct_edit" else "[分析就绪] 已绑定客观素材理解和导演策划；下一步仍须输出 A/B/C 三套计划")
        elif args.command == "propose":
            proposal = propose(job)
            label = "DIRECT执行清单" if proposal.get("workflow_mode") == "direct_edit" else "A/B/C三套计划"
            print(f"[提案 {proposal['revision']}] 请向用户展示{label}，然后等待选择或修改")
        elif args.command == "show-plans":
            # 总是从校验过的登记数据生成，不信任可能被手改的展示文件。
            candidate = active_proposal(job)
            print(render_storylines(candidate) if is_storyline_document(candidate) else render_presentation(candidate))
        elif args.command == "confirm":
            approval = confirm(job, args.select, args.user_message, args.mode)
            print(f"[已记录确认] {approval['selected_id']}；进入制作前再运行 check-confirmation")
        elif args.command == "check-execution":
            check_execution(job, args.version)
            print("[执行参数一致] 继续人工核对逐段字幕、画面及声音；不得只靠快照字段判定成片一致")
        else:
            approval = check_confirmation(job)
            print(f"[允许交接现有制作流程] {approval['revision']} / {approval['selected_id']} / {approval['selected_plan']['title']}")
    except (ValueError, KeyError, OSError, TypeError) as exc:
        raise SystemExit(f"[前置流程未通过] {exc}") from exc


if __name__ == "__main__":
    main()





