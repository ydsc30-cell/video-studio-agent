"""候选计划与执行层共享的确定性执行/声音合同。"""
from __future__ import annotations

from copy import deepcopy
import math
from pathlib import Path

from common import LIBRARY_DIR, ROOT, file_fingerprint, load_json, resolve_source


FLOAT_TOLERANCE = 1e-6


def audio_contract_from_plan(plan):
    """读取新版合同；旧计划映射为带旧默认值的只读兼容合同。"""
    contract = plan.get("audio_contract")
    if contract is not None:
        return deepcopy(contract), False
    audio = plan.get("audio") or {}
    path = audio.get("path") or audio.get("bgm_path")
    sfx = []
    for item in plan.get("sfx") or []:
        asset = item.get("asset") or item.get("path")
        sfx.append({
            "asset": asset,
            "fingerprint": item.get("fingerprint"),
            "at": float(item.get("at", 0)),
            "volume": float(item.get("volume", 0.8)),
            "fade_in": float(item.get("fade_in", 0)),
            "fade_out": float(item.get("fade_out", 0)),
            "narrative_function": item.get("narrative_function") or "旧计划音效",
        })
    return {
        "policy": audio.get("policy") or plan.get("audio_policy") or "optional",
        "original_audio": {
            "preserve": bool(audio.get("preserve_original", True)),
            "gain": float(audio.get("original_volume", 1.0)),
            "normalize": {"enabled": True, "integrated_lufs": -14, "true_peak_db": -1.5, "lra": 11},
            "fade_in": 0.3,
            "fade_out": 0.4,
            "dialogue_priority": False,
        },
        "bgm": {
            "enabled": bool(path), "asset": path, "fingerprint": audio.get("fingerprint"),
            "style": audio.get("bgm_style"),
            "volume": float(audio.get("bgm_volume", audio.get("volume", 0.15 if path else 0))),
            "fade_in": float(audio.get("bgm_fade_in", 0)),
            "fade_out": float(audio.get("bgm_fade_out", 0)),
            "ducking": {"enabled": False, "target": "original_audio", "amount_db": 0},
            "license": audio.get("license"), "attribution": audio.get("attribution"),
        },
        "sfx": sfx,
    }, True


def audio_components(contract):
    parts = []
    if contract["original_audio"]["preserve"]:
        parts.append("original")
    if contract["bgm"]["enabled"]:
        parts.append("bgm")
    if contract.get("voiceover"):
        parts.append("voiceover")
    if contract["sfx"]:
        parts.append("sfx")
    return parts


def audio_summary(contract):
    labels = {"original": "原声", "bgm": "BGM", "voiceover": "配音", "sfx": "音效"}
    components = audio_components(contract)
    return "、".join(labels[item] for item in components) if components else "完全静音"


def legacy_audio_projection(contract):
    """只为仍读取plan.audio的旧工具生成兼容投影；合同始终是事实来源。"""
    bgm = contract["bgm"]
    original = contract["original_audio"]
    return {
        "policy": contract["policy"],
        "preserve_original": original["preserve"],
        "path": bgm["asset"] if bgm["enabled"] else None,
        "volume": bgm["volume"] if bgm["enabled"] else 0,
        "bgm_style": bgm["style"] if bgm["enabled"] else None,
        "license": bgm["license"] if bgm["enabled"] else None,
        "attribution": bgm["attribution"] if bgm["enabled"] else None,
    }


def _finite(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _checked_asset(job, value, fingerprint, kind):
    if not value:
        raise ValueError(f"{kind}缺少精确资产")
    path = resolve_source(value, job)
    if kind in {"配音", "配音字幕"}:
        if job is None:
            raise ValueError(f"校验{kind}资产必须提供任务目录")
        allowed = (Path(job) / "work" / "audio" / "voiceover").resolve()
    else:
        allowed = (LIBRARY_DIR / ("bgm/tracks" if kind == "BGM" else "sfx")).resolve()
    if not path.is_file() or not path.is_relative_to(allowed):
        raise ValueError(f"{kind}资产必须位于允许目录: {allowed}")
    if not fingerprint or file_fingerprint(path) != fingerprint:
        raise ValueError(f"{kind}资产指纹缺失或已变化")
    return path


def validate_audio_contract(contract, duration, job=None, verify_assets=False):
    """检查合同内部一致性。听感优劣仍由Agent试听判断。"""
    from jsonschema import Draft202012Validator
    schema = load_json(ROOT / "schemas/execution_contract.schema.json")
    schema["$ref"] = "#/$defs/audio_contract"
    errors = list(Draft202012Validator(schema).iter_errors(contract))
    if errors:
        raise ValueError(f"audio_contract结构无效: {errors[0].message}")
    original, bgm, sfx = contract["original_audio"], contract["bgm"], contract["sfx"]
    voiceover = contract.get("voiceover")
    if not original["preserve"]:
        if original["gain"] != 0 or original["fade_in"] != 0 or original["fade_out"] != 0:
            raise ValueError("不保留原声时，原声增益及淡入淡出必须为0")
        if original["normalize"]["enabled"] or original["dialogue_priority"]:
            raise ValueError("不保留原声时不能启用原声标准化或对白优先")
    if bgm["enabled"]:
        if not bgm["asset"] or not bgm["fingerprint"] or not bgm["style"] or bgm["volume"] <= 0:
            raise ValueError("启用BGM时必须锁定资产、指纹、风格和非零音量")
        if verify_assets:
            _checked_asset(job, bgm["asset"], bgm["fingerprint"], "BGM")
    else:
        if any([bgm["asset"] is not None, bgm["fingerprint"] is not None, bgm["style"] is not None,
                bgm["volume"] != 0, bgm["fade_in"] != 0, bgm["fade_out"] != 0,
                bgm["ducking"]["enabled"], bgm["ducking"]["amount_db"] != 0,
                bgm["license"] is not None, bgm["attribution"] is not None]):
            raise ValueError("BGM关闭时不得残留资产、音量、ducking、淡入淡出或授权字段")
    if bgm["ducking"]["enabled"]:
        if not bgm["enabled"] or not original["preserve"] or bgm["ducking"]["amount_db"] >= 0:
            raise ValueError("BGM ducking只可在保留原声时启用，且amount_db必须小于0")
    if voiceover:
        if voiceover.get("subtitle_background") and not voiceover["subtitles"]:
            raise ValueError("字幕关闭时不能设置字幕黑底")
        if voiceover["duration_sec"] > duration + 1 / 30 + FLOAT_TOLERANCE:
            raise ValueError("配音时长超过成片")
        if verify_assets:
            _checked_asset(job, voiceover["asset"], voiceover["fingerprint"], "配音")
            if voiceover["subtitles"]:
                _checked_asset(job, voiceover["subtitle_asset"], voiceover["subtitle_fingerprint"], "配音字幕")
    for index, item in enumerate(sfx):
        if item["at"] > duration + FLOAT_TOLERANCE:
            raise ValueError(f"第{index + 1}个音效时间超出成片")
        if verify_assets:
            _checked_asset(job, item["asset"], item["fingerprint"], "SFX")
    if contract["policy"] == "required" and not audio_components(contract):
        raise ValueError("audio policy=required与完全静音合同冲突")
    return contract


def image_segment_assets(segment):
    stack = segment.get("vertical_stack")
    if not stack:
        return [segment["asset_id"]]
    return [segment["asset_id"], stack["bottom_asset_id"]]


def validate_execution_intents(selected):
    mode = selected["execution_mode"]
    if mode == "video_timeline":
        shots = selected["shots"]
        for index, shot in enumerate(shots):
            intent = shot.get("execution_intent")
            if not intent:
                raise ValueError("video_timeline每个确认镜头必须包含execution_intent")
            if "still_duration" in shot and intent["speed"] != 1:
                raise ValueError("图片段的 speed 必须为 1，停留时长使用 still_duration")
            if index == len(shots) - 1 and intent["transition_out"] is not None:
                raise ValueError("最后一个镜头的transition_out必须为null")
            if intent["transition_out"] is not None:
                source_duration = (shot["still_duration"] if "still_duration" in shot
                                   else (shot["source_end"] - shot["source_start"]) / intent["speed"])
                if intent["transition_out"]["duration"] >= source_duration:
                    raise ValueError("转场时长必须短于当前镜头执行时长")
    elif mode == "image_motion":
        segments = selected.get("image_motion_contract") or []
        rows = selected["viewer_plan"]["timeline"]
        if len(segments) != len(rows):
            raise ValueError("图片运动合同必须逐段对应viewer timeline")
        for index, (segment, row) in enumerate(zip(segments, rows)):
            if not math.isclose(segment["start"], row["start"], abs_tol=FLOAT_TOLERANCE) or not math.isclose(segment["end"], row["end"], abs_tol=FLOAT_TOLERANCE):
                raise ValueError("图片运动合同时间与用户时间轴不一致")
            assets = image_segment_assets(segment)
            if row["source_asset_ids"] != assets or len(set(assets)) != len(assets):
                raise ValueError("图片运动合同素材与用户时间轴不一致")
            if "vertical_stack" in segment and segment["motion"] != {
                "zoom_start": 1, "zoom_end": 1, "x_start": 0.5, "x_end": 0.5, "y_start": 0.5, "y_end": 0.5,
            }:
                raise ValueError("全屏双图拼接使用静止画面，不能叠加移动或缩放")
            expected_connection = None if index == len(segments) - 1 else "hard_cut"
            if segment["connection_out"] != expected_connection:
                raise ValueError("图片动效当前只支持段间硬切，最后一段连接必须为null")
    elif mode == "static_image":
        contract = selected.get("static_image_contract")
        if not contract or contract["asset_id"] not in {shot["asset_id"] for shot in selected["shots"]}:
            raise ValueError("静态图构图合同未绑定确认素材")


def plan_contract_digest(plan):
    """供QA绑定声音合同；旧计划也能得到稳定摘要。"""
    import hashlib
    import json
    contract, legacy = audio_contract_from_plan(plan)
    raw = json.dumps({"legacy": legacy, "audio_contract": contract}, ensure_ascii=False,
                     sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()

