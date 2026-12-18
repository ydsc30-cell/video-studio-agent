"""创作记录的结构、证据引用及交接检查；不评价文案优劣、不生成文案。"""
from copy import deepcopy
import re

from common import ROOT, load_json


def validate_part(value, name):
    from jsonschema import Draft202012Validator
    schema = load_json(ROOT / "schemas/content_design.schema.json")
    schema["$ref"] = f"#/$defs/{name}"
    errors = list(Draft202012Validator(schema).iter_errors(value))
    if errors:
        raise ValueError(f"{name} 创作记录不完整: {errors[0].message}")


def normalized(text):
    return re.sub(r"[\W_]+", "", text).casefold()


def check_candidates(candidates):
    validate_part(candidates, "candidates")
    for field in ("id", "text", "angle"):
        values = [normalized(c[field]) for c in candidates]
        if len(set(values)) != len(values):
            raise ValueError(f"候选 {field} 重复；须重新创作不同表达角度，不能只换词")


def validate_publish(plan):
    publish, planning = plan.get("publish"), plan.get("publish_planning")
    validate_part(publish, "publish")
    validate_part(planning, "publish_planning")
    choice = planning["selection"]
    for role in ("title", "description"):
        candidates = planning[f"{role}_candidates"]
        check_candidates(candidates)
        selected = next((c for c in candidates if c["id"] == choice[f"{role}_id"]), None)
        if selected is None or selected["text"] != publish[role]:
            raise ValueError(f"最终发布 {role} 必须逐字来自选中候选")
    if normalized(publish["title"]) == normalized(publish["description"]):
        raise ValueError("发布描述不能重复发布标题")
    tags = [r["tag"] for r in planning["hashtag_reasons"]]
    if len(tags) != len(set(tags)) or set(tags) != set(publish["hashtags"]):
        raise ValueError("每个最终话题必须有对应分类/检索理由")
    view = plan.get("viewer_plan", plan.get("approved_viewer_plan", {}))
    for role in ("title", "description"):
        if view.get(f"publish_{role}") != publish[role]:
            raise ValueError("展示发布标题/描述必须与最终发布文案一致")


def validate_copy(item, view):
    kind = item["type"]
    if kind != "dialogue_subtitle" and "verified_speech" in item:
        raise ValueError("原声核实记录只能绑定原声字幕")
    if kind != "creative_copy" and "copy_design" in item:
        raise ValueError("导演文案策划只能绑定导演画面文案")
    if kind not in {"video_title", "video_subtitle"} and "title_design" in item:
        raise ValueError("主副标题策划只能绑定视频主标题或视频副标题")
    if kind in {"video_title", "video_subtitle"}:
        design = item.get("title_design")
        validate_part(design, "title_design")
        expected_source = {"material_fact": "material_fact", "user_requirement": "user_text", "creative_inference": "director"}[design["basis"]]
        if item["source"] != expected_source:
            raise ValueError("视频主副标题 source 与策划依据不一致")
        check_candidates(design["candidates"])
        selected = next((c for c in design["candidates"] if c["id"] == design["selected_id"]), None)
        if selected is None or selected["text"] != item["text"]:
            raise ValueError("视频主副标题必须逐字来自选中候选")
    if kind == "creative_copy":
        design = item.get("copy_design")
        validate_part(design, "copy_design")
        expected_source = {"material_fact": "material_fact", "user_requirement": "user_text", "creative_inference": "director"}[design["basis"]]
        if item["source"] != expected_source:
            raise ValueError("导演文案 source 与事实/用户要求/创意推断的 basis 不一致")
        if normalized(design["benefit"]) in {"增强氛围", "更有感染力", "更吸引人"}:
            raise ValueError("内容利益点不能只写空泛理由")
        if design["key_copy"]:
            check_candidates(design["candidates"])
            selected = next((c for c in design["candidates"] if c["id"] == design["selected_id"]), None)
            if selected is None or selected["text"] != item["text"]:
                raise ValueError("关键导演文案必须逐字来自选中候选")
        titles = [view.get(k, "") for k in ("video_title", "video_subtitle", "cover_title", "cover_subtitle", "publish_title", "publish_description")]
        dialogue = [e["text"] for row in view["timeline"] for e in row.get("text_elements", []) if e["type"] == "dialogue_subtitle"]
        if normalized(item["text"]) in {normalized(t) for t in titles + dialogue if t and t != "不添加"}:
            raise ValueError("导演文案不能机械重复标题、发布文案或人物原声")
    elif kind == "dialogue_subtitle":
        speech = item.get("verified_speech")
        validate_part(speech, "verified_speech")
        if item["source"] != "transcript" or speech["source_end"] <= speech["source_start"]:
            raise ValueError("原声字幕须绑定经核实的原片台词和有效时间码")
    elif kind in {"person_label", "location_label", "time_label"}:
        validate_part(item.get("evidence"), "evidence")
        if item["source"] != "material_fact":
            raise ValueError("人物、地点、时间标签必须是素材事实")


def validate_content(plan, material):
    """登记前检查事实引用；素材真实性、语义及表达质量由 Agent 核实。"""
    validate_publish(plan)
    sources = {s["asset_id"]: s for s in material["sources"]}
    planned_ids = {s["asset_id"] for s in plan["shots"]}

    def evidence_walk(value):
        if isinstance(value, dict):
            if "evidence" in value and isinstance(value["evidence"], list):
                for ref in value["evidence"]:
                    source = sources.get(ref["asset_id"])
                    if ref["asset_id"] not in planned_ids or source is None or ref["observation_index"] >= len(source["observations"]):
                        raise ValueError("文案素材依据必须绑定本计划素材中存在的客观观察")
            for child in value.values():
                evidence_walk(child)
        elif isinstance(value, list):
            for child in value:
                evidence_walk(child)

    evidence_walk(plan)
    view = plan["viewer_plan"]
    ids = []
    for shot in plan["shots"]:
        if shot["asset_id"] not in sources:
            raise ValueError("镜头引用了本任务之外的素材")
        if plan["format"] != "video" or (sources[shot["asset_id"]]["media_type"] != "video"
                                        and plan.get("execution_mode") != "video_timeline"):
            continue
        if not str(shot.get("shot_id", "")).strip():
            raise ValueError("视频镜头必须填写唯一 shot_id")
        ids.append(shot["shot_id"])
        validate_part(shot.get("design"), "shot_design")
        index = shot["design"]["timeline_index"]
        if index >= len(view["timeline"]) or shot["asset_id"] not in view["timeline"][index]["source_asset_ids"]:
            raise ValueError("镜头须绑定已确认计划时间段与素材")
        if shot["design"]["material_fact"] != shot["observation"]:
            raise ValueError("镜头素材事实须与候选 observation 一致")
    if len(ids) != len(set(ids)):
        raise ValueError("视频镜头 shot_id 不能重复")
    for row_index, row in enumerate(view["timeline"]):
        for item in row.get("text_elements", []):
            validate_copy(item, view)
            if item["type"] == "dialogue_subtitle":
                speech = item["verified_speech"]
                source = sources.get(speech["asset_id"])
                if source is None or speech["asset_id"] not in row["source_asset_ids"] or source["media_type"] != "video":
                    raise ValueError("原声字幕须绑定当前画面采用的视频素材")
                if not any(s["asset_id"] == speech["asset_id"] and s.get("design", {}).get("timeline_index") == row_index and s.get("source_start", float("inf")) <= speech["source_start"] < speech["source_end"] <= s.get("source_end", -1) for s in plan["shots"]):
                    raise ValueError("原声字幕的原片时间须落在选中片段中")


def _text_or_empty(value):
    return "" if value == "不添加" else value


def transfer_content(selected, execution):
    """从确认候选确定性生成受控执行字段；不允许确认后重新发明创意参数。"""
    validate_publish(selected)
    result = deepcopy(execution)
    for field in ("publish", "publish_planning"):
        result[field] = deepcopy(selected[field])
    result["approved_viewer_plan"] = deepcopy(selected["viewer_plan"])
    result["approved_shots"] = deepcopy(selected["shots"])

    mode = selected.get("execution_mode")
    if not mode:
        # 旧候选只保留原有交接行为；新版候选必须有execution_mode。
        if result["format"] == "video_timeline":
            shots = {s.get("shot_id"): s for s in selected["shots"] if s.get("shot_id")}
            for segment in result.get("segments", []):
                shot = shots.get(segment.get("shot_id"))
                if shot is None:
                    raise ValueError("执行片段须用 shot_id 关联确认镜头")
                for actual, expected in (("asset_id", "asset_id"), ("in", "source_start"), ("out", "source_end")):
                    if segment.get(actual) != shot.get(expected):
                        raise ValueError("执行片段素材或入出点偏离确认镜头")
                validate_part(shot.get("design"), "shot_design")
                segment["design"] = deepcopy(shot["design"])
        return result

    from contracts import legacy_audio_projection
    result["contract_version"] = 1
    result["format"] = mode
    result["duration_sec"] = selected["duration_sec"]
    result["source_asset_ids"] = list(dict.fromkeys(shot["asset_id"] for shot in selected["shots"]))
    result["audio_contract"] = deepcopy(selected["audio_contract"])
    result["audio"] = legacy_audio_projection(selected["audio_contract"])
    result.pop("sfx", None)
    result["visual"] = deepcopy((selected.get("visual") or {"settings": {"mode": "none"}})["settings"])
    result["quality_enhancement"] = bool(selected.get("quality_enhancement", False))
    view = selected["viewer_plan"]
    cover = deepcopy(result.get("cover") or {})
    cover["title"] = _text_or_empty(view["cover_title"])
    cover["subtitle"] = _text_or_empty(view["cover_subtitle"])
    result["cover"] = cover
    result["text_source"] = "approved_viewer_plan"
    result.pop("segments", None)
    result.pop("image_segments", None)
    result.pop("static_image", None)

    if mode == "video_timeline":
        result["edge_fades"] = deepcopy(selected["edge_fades"])
        result["segments"] = []
        for shot in selected["shots"]:
            intent = shot["execution_intent"]
            still = "still_duration" in shot
            segment = {
                "shot_id": shot["shot_id"], "asset_id": shot["asset_id"],
                "in": 0 if still else shot["source_start"],
                "out": shot["still_duration"] if still else shot["source_end"],
                "viewer_segment_index": shot["design"]["timeline_index"],
                "speed": intent["speed"], "focus_x": intent["focus_x"],
                "zoom": deepcopy(intent["zoom"]),
                "transition": deepcopy(intent["transition_out"]),
                "design": deepcopy(shot["design"]),
            }
            if still:
                segment["still_image"] = True
            result["segments"].append(segment)
    elif mode == "image_motion":
        result["edge_fades"] = deepcopy(selected["edge_fades"])
        result["image_segments"] = deepcopy(selected["image_motion_contract"])
    elif mode == "static_image":
        result.pop("edge_fades", None)
        result["static_image"] = deepcopy(selected["static_image_contract"])
    else:
        raise ValueError(f"不支持的execution_mode: {mode}")
    return result

def check_content_execution(selected, execution):
    expected = transfer_content(selected, execution)
    for field in ("publish", "publish_planning", "approved_shots", "approved_viewer_plan"):
        if execution.get(field) != expected[field]:
            raise ValueError(f"执行计划 {field} 丢失或偏离已确认创作信息")
    if execution["format"] != "video_timeline":
        return
    segments = execution.get("segments", [])
    if not segments:
        raise ValueError("视频执行计划缺少镜头")
    if [s.get("shot_id") for s in segments] != [s.get("shot_id") for s in selected["shots"]]:
        raise ValueError("执行镜头顺序、数量与确认计划不一致")
    cursor = 0.0
    for index, (actual, copied) in enumerate(zip(segments, expected["segments"])):
        if actual.get("design") != copied["design"]:
            raise ValueError("执行镜头的叙事功能或剪切理由与确认计划不一致")
        row = selected["viewer_plan"]["timeline"][actual["design"]["timeline_index"]]
        speed = actual.get("speed", 1)
        if speed <= 0 or actual["out"] <= actual["in"]:
            raise ValueError("镜头入出点或速度无效")
        end = cursor + (actual["out"] - actual["in"]) / speed
        overlap = (actual.get("transition") or {}).get("duration", 0.5) if actual.get("transition") and index < len(segments) - 1 else 0
        if cursor < row["start"] - 1/30 or end - overlap > row["end"] + 1/30:
            raise ValueError("执行镜头不在对应的已确认计划时间段内")
        cursor = end - overlap

