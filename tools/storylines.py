"""HyperFrames 风格故事线的校验、展示与保存；不生成制作执行计划。"""
from __future__ import annotations

import math
import re

from common import load_json, resolve_job, validate_document, validate_output_spec


CREATIVE_IDS = ("A", "B", "C")
CORE_DIFFERENCE_FIELDS = ("world", "device", "form")
_SENTENCE = re.compile(r"[^.!?。！？]+[.!?。！？]+|[^.!?。！？]+$")


def _normalized(value):
    """比较创意字段时忽略大小写和排版空白，避免伪差异。"""
    return "".join(str(value).split()).casefold()


def _validate_viewer_experience(storyline):
    value = storyline["viewer_experience"].strip()
    sentences = [part.strip() for part in _SENTENCE.findall(value) if part.strip()]
    if len(sentences) != 2:
        raise ValueError(
            f"故事线 {storyline['id']} 的 viewer_experience 必须恰好两句，分别说明观众看到什么、感受到什么"
        )


def _validate_common(candidate):
    validate_document(candidate, "storylines")
    mode = candidate["workflow_mode"]
    storylines = candidate["plans"]

    if mode == "creative":
        ids = [storyline["id"] for storyline in storylines]
        if len(ids) != len(set(ids)) or set(ids) != set(CREATIVE_IDS):
            raise ValueError("creative 必须恰好包含 A/B/C 三个故事线，不能重复或替换 ID")
        if sum(storyline["bold"] for storyline in storylines) != 1:
            raise ValueError("creative 三套故事线中必须恰好一案 bold=true")
        if candidate["recommended_id"] not in ids:
            raise ValueError("recommended_id 必须指向当前 A/B/C 故事线之一")

        for index, left in enumerate(storylines):
            for right in storylines[index + 1:]:
                differences = sum(
                    _normalized(left[field]) != _normalized(right[field])
                    for field in CORE_DIFFERENCE_FIELDS
                )
                if differences < 2:
                    raise ValueError(
                        f"故事线 {left['id']} 与 {right['id']} 缺少实质差异："
                        "world/device/form 至少两项必须不同，不能只换标题或包装"
                    )
    elif len(storylines) != 1 or storylines[0]["id"] != "DIRECT":
        raise ValueError("direct_edit 只能包含一份 DIRECT，不能伪造 A/B/C 三案")

    for storyline in storylines:
        _validate_viewer_experience(storyline)
        lower, upper = storyline["duration_range"]
        if not math.isfinite(lower) or not math.isfinite(upper) or lower > upper:
            raise ValueError(f"故事线 {storyline['id']} 的 duration_range 必须有限且下限不大于上限")
        validate_output_spec(storyline["output_spec"])
    return candidate


def validate_storylines(job, candidate):
    """校验候选结构、故事差异、推荐与 bold，并核对素材属于当前任务。

    这里只读取 sources.json 中的 asset_id，不探测媒体、不检查指纹，也不修改任务。
    返回原始 candidate，便于 preproduction 继续登记同一份数据。
    """
    job_path = resolve_job(job)
    _validate_common(candidate)
    if candidate["job_id"] != job_path.name:
        raise ValueError("故事线候选的 job_id 与当前任务不一致")

    sources_path = job_path / "work" / "sources.json"
    sources_document = load_json(sources_path)
    try:
        registered_ids = {item["asset_id"] for item in sources_document["sources"]}
    except (KeyError, TypeError) as exc:
        raise ValueError("任务 sources.json 缺少有效的 sources/asset_id 登记") from exc

    for storyline in candidate["plans"]:
        unknown = set(storyline["source_asset_ids"]) - registered_ids
        if unknown:
            raise ValueError(
                f"故事线 {storyline['id']} 引用了任务 sources 之外的素材：{', '.join(sorted(unknown))}"
            )
    return candidate


def _md(value):
    """转义行内 Markdown 内容，保留用户文字并避免换行破坏列表。"""
    return (str(value).replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace("|", "&#124;")
            .replace("\r\n", "\n").replace("\r", "\n").replace("\n", "<br>"))


def _ordered_storylines(candidate):
    storylines = candidate["plans"]
    if candidate["workflow_mode"] == "direct_edit":
        return storylines
    by_id = {storyline["id"]: storyline for storyline in storylines}
    recommended = candidate["recommended_id"]
    return [by_id[recommended], *(by_id[key] for key in CREATIVE_IDS if key != recommended)]


def _render_validated(candidate):
    direct = candidate["workflow_mode"] == "direct_edit"
    lines = [
        "# 直接执行清单" if direct else "# 三套故事线",
        "",
    ]
    if direct:
        lines.extend(["只登记用户已经明确的 DIRECT 操作，不补造创意三案。", ""])
    else:
        recommended = next(
            storyline for storyline in candidate["plans"]
            if storyline["id"] == candidate["recommended_id"]
        )
        lines.extend([
            f"**推荐 {recommended['id']}｜{_md(recommended['name'])}**：{_md(candidate['recommendation_reason'])}",
            "",
            "推荐只表示导演选择，不改变各案原有 ID。选定故事线后才进入后续 SPEC 与制作。",
            "",
        ])

    for storyline in _ordered_storylines(candidate):
        labels = []
        if not direct and storyline["id"] == candidate["recommended_id"]:
            labels.append("推荐")
        if storyline["bold"]:
            labels.append("大胆方案")
        suffix = f"（{' / '.join(labels)}）" if labels else ""
        lower, upper = storyline["duration_range"]
        spec = storyline["output_spec"]
        source_ids = storyline["source_asset_ids"]
        source_text = "、".join(f"`{asset_id}`" for asset_id in source_ids) if source_ids else "不引用原素材，采用纯动效"

        lines.extend([
            f"## {storyline['id']}｜{_md(storyline['name'])}{suffix}",
            "",
            f"- **One thing（观众应记住的一件事）：** {_md(storyline['one_thing'])}",
            f"- **Viewer（一个具体观众）：** {_md(storyline['viewer'])}",
            f"- **World（故事世界）：** {_md(storyline['world'])}",
            f"- **Device（叙事装置）：** {_md(storyline['device'])}",
            f"- **Form（镜头与剪辑形式）：** {_md(storyline['form'])}",
            f"- **观众看到 / 感受到：** {_md(storyline['viewer_experience'])}",
            f"- **前两秒：** {_md(storyline['first_two_seconds'])}",
            "",
            "**Beats（按顺序）：**",
            "",
        ])
        lines.extend(f"{index}. {_md(beat)}" for index, beat in enumerate(storyline["beats"], 1))
        lines.extend([
            "",
            f"- **Look：** {_md(storyline['look'])}",
            f"- **Sound：** {_md(storyline['sound'])}",
            f"- **时长 / 比例：** {lower:g}～{upper:g} 秒；{spec['width']}×{spec['height']}；{_md(spec['aspect_ratio'])}",
            f"- **Engine：** {storyline['engine']}",
            f"- **素材 ID：** {source_text}",
            f"- **素材依据：** {_md(storyline['source_notes'])}",
            f"- **假设：** {_md(storyline['assumptions'])}",
            f"- **取舍：** {_md(storyline['tradeoffs'])}",
            "",
        ])
    return "\n".join(lines).rstrip() + "\n"


def render_storylines(candidate):
    """从候选生成完整用户可读 Markdown；推荐案第一，其余保留原 ID。"""
    _validate_common(candidate)
    return _render_validated(candidate)


def write_storylines(job, candidate):
    """校验后把同一份展示文本写入任务 work/STORYLINES.md，并返回路径。"""
    job_path = resolve_job(job)
    validate_storylines(job_path, candidate)
    path = job_path / "work" / "STORYLINES.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(_render_validated(candidate), encoding="utf-8")
    return path


__all__ = ["validate_storylines", "render_storylines", "write_storylines"]
