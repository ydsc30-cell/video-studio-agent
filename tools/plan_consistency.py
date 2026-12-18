"""候选计划与正式执行计划的确定性一致性检查。"""
from __future__ import annotations

import math
import re

from contracts import (
    FLOAT_TOLERANCE, audio_components as contract_components,
    audio_summary as contract_summary, validate_audio_contract,
    validate_execution_intents,
)

NO_AUDIO = {"", "无", "不添加", "静音", "无声音", "不适用", "待确认", "待用户确认", "按用户选择"}


def has_sfx(audio):
    if "original_audio" in audio:
        return bool(audio.get("sfx"))
    return str(audio.get("sfx") or "").strip() not in NO_AUDIO


def has_voiceover(audio):
    if "original_audio" in audio:
        return bool(audio.get("voiceover"))
    value = str(audio.get("voiceover") or "").strip()
    return value not in NO_AUDIO and not value.startswith("待")


def audio_components(audio):
    if "original_audio" in audio:
        return contract_components(audio)
    parts = []
    if audio.get("preserve_original"):
        parts.append("原声")
    if audio.get("bgm"):
        parts.append("BGM")
    if has_voiceover(audio):
        parts.append("配音")
    if has_sfx(audio):
        parts.append("音效")
    return parts


def audio_summary(audio):
    if "original_audio" in audio:
        return contract_summary(audio)
    parts = audio_components(audio)
    return "、".join(parts) if parts else "完全静音"


def _positive_claim(text, token):
    text = str(text or "")
    if token not in text:
        return False
    return not any(neg + token in text for neg in ("无", "不加", "不使用", "不保留", "关闭", "去掉"))


def validate_candidate_semantics(plan):
    contract = plan["audio_contract"]
    validate_audio_contract(contract, plan["duration_sec"])
    validate_execution_intents(plan)
    audio = plan.get("audio") or {}
    rows = plan["viewer_plan"]["timeline"]
    voiceover_enabled = bool(contract.get("voiceover"))
    if audio and has_voiceover(audio) != voiceover_enabled:
        raise ValueError(f"计划 {plan['id']} 的旧配音说明与audio_contract决定冲突")
    if plan.get("execution_mode") == "static_image" and voiceover_enabled:
        raise ValueError(f"计划 {plan['id']} 是静态图，不能添加配音；请改为图片动效视频")
    components = contract_components(contract)
    silent = not components
    note = str(audio.get("note") or "")
    preserve = contract["original_audio"]["preserve"]
    bgm_enabled = contract["bgm"]["enabled"]
    has_effects = bool(contract["sfx"])
    if audio and bool(audio.get("preserve_original")) != preserve:
        raise ValueError(f"计划 {plan['id']} 的旧声音说明与audio_contract原声决定冲突")
    if audio and bool(audio.get("bgm")) != bgm_enabled:
        raise ValueError(f"计划 {plan['id']} 的旧声音说明与audio_contract BGM决定冲突")
    if not preserve and _positive_claim(note, "原声"):
        raise ValueError(f"计划 {plan['id']} 的原声说明与 preserve_original=false 冲突")
    if preserve and any(x in note for x in ("不保留原声", "去掉原声", "原声静音")):
        raise ValueError(f"计划 {plan['id']} 的原声说明与 preserve_original=true 冲突")
    if not silent and any(x in note for x in ("完全静音", "全静音", "无声音")):
        raise ValueError(f"计划 {plan['id']} 已配置声音，但旧声音说明仍承诺完全静音")
    for row in rows:
        sound = str(row.get("sound") or "")
        if not preserve and (_positive_claim(sound, "原声") or _positive_claim(sound, "现场声")):
            raise ValueError(f"计划 {plan['id']} 未保留原声，但时间轴承诺了原声")
        if not bgm_enabled and (_positive_claim(sound, "BGM") or _positive_claim(sound, "背景音乐")):
            raise ValueError(f"计划 {plan['id']} 未配置BGM，但时间轴承诺了BGM")
        if not has_effects and _positive_claim(sound, "音效"):
            raise ValueError(f"计划 {plan['id']} 未配置音效，但时间轴承诺了音效")
        if not voiceover_enabled and _positive_claim(sound, "配音"):
            raise ValueError(f"计划 {plan['id']} 未配置配音，但时间轴承诺了配音")
        if silent and re.sub(r"[\s，。；、/]+", "", sound) not in {"无声音", "静音", "无"}:
            raise ValueError(f"计划 {plan['id']} 为完全静音，但时间轴声音说明并非静音")
    fades = plan.get("edge_fades")
    if plan["format"] == "video":
        if not isinstance(fades, dict) or set(fades) != {"in", "out"}:
            raise ValueError(f"计划 {plan['id']} 必须明确 edge_fades.in/out")
        if any(not isinstance(v, (int, float)) or not math.isfinite(v) or v < 0 or v > 2 for v in fades.values()):
            raise ValueError(f"计划 {plan['id']} 的淡入淡出参数无效")
        if fades["in"] + fades["out"] > plan["duration_sec"]:
            raise ValueError(f"计划 {plan['id']} 的淡入淡出总时长超过成片")


def validate_execution_timeline(selected, plan):
    """逐项比对确认合同，不能用相同总时长掩盖执行参数变化。"""
    mode = selected.get("execution_mode")
    if plan.get("contract_version") == 1 and plan.get("audio_contract") != selected.get("audio_contract"):
        raise ValueError("正式plan的audio_contract与确认合同不一致")
    if mode != "static_image" and plan.get("edge_fades") != selected.get("edge_fades"):
        raise ValueError("执行淡入淡出与已确认计划不一致")
    if mode == "image_motion":
        if plan.get("image_segments") != selected.get("image_motion_contract"):
            raise ValueError("图片动效执行参数与已确认运动合同不一致")
        return
    if mode == "static_image":
        if plan.get("static_image") != selected.get("static_image_contract"):
            raise ValueError("静态图构图参数与已确认合同不一致")
        return
    if selected["format"] != "video":
        return
    rows = selected["viewer_plan"]["timeline"]
    segments = plan.get("segments") or []
    shots = {shot.get("shot_id"): shot for shot in selected["shots"] if shot.get("shot_id")}
    if not segments:
        raise ValueError("视频执行计划缺少 segments")
    mapped = {i: [] for i in range(len(rows))}
    for segment in segments:
        index = segment.get("viewer_segment_index")
        if not isinstance(index, int) or index not in mapped:
            raise ValueError("每个执行片段必须用 viewer_segment_index 绑定已确认计划时间段")
        mapped[index].append(segment)
        shot = shots.get(segment.get("shot_id"))
        if not shot:
            raise ValueError("执行片段的 shot_id 未绑定已确认镜头")
        if segment.get("asset_id") != shot["asset_id"]:
            raise ValueError("执行片段素材与已确认镜头不一致")
        if bool(segment.get("still_image")) != ("still_duration" in shot):
            raise ValueError("执行片段的图片类型偏离确认合同")
        if "still_duration" in shot:
            if segment["in"] != 0 or not math.isclose(segment["out"], shot["still_duration"], abs_tol=FLOAT_TOLERANCE):
                raise ValueError("图片停留时长偏离确认合同")
        elif "source_start" in shot:
            if not math.isclose(segment["in"], shot["source_start"], abs_tol=FLOAT_TOLERANCE) or not math.isclose(segment["out"], shot["source_end"], abs_tol=FLOAT_TOLERANCE):
                raise ValueError("执行片段 source in/out 与已确认镜头不一致")
        intent = shot["execution_intent"]
        comparisons = {
            "speed": intent["speed"], "focus_x": intent["focus_x"],
            "zoom": intent["zoom"], "transition": intent["transition_out"],
            "viewer_segment_index": shot["design"]["timeline_index"],
        }
        for name, expected in comparisons.items():
            actual = segment.get(name)
            if isinstance(expected, (int, float)) and not isinstance(expected, bool):
                if not isinstance(actual, (int, float)) or not math.isclose(actual, expected, abs_tol=FLOAT_TOLERANCE):
                    raise ValueError(f"执行片段{name}偏离确认合同")
            elif actual != expected:
                raise ValueError(f"执行片段{name}偏离确认合同")
    for index, row in enumerate(rows):
        group = mapped[index]
        if not group:
            raise ValueError("已确认计划时间段没有对应执行片段")
        ids = {item["asset_id"] for item in group}
        if ids != set(row["source_asset_ids"]):
            raise ValueError("执行片段与对应计划时间段的素材不一致")
        duration = sum((item["out"] - item["in"]) / item["speed"] for item in group)
        duration -= sum(item["transition"]["duration"] for item in group if item.get("transition"))
        if not math.isclose(duration, row["end"] - row["start"], abs_tol=1 / 30 + FLOAT_TOLERANCE):
            raise ValueError("速度或转场使执行时长偏离已确认时间轴")
