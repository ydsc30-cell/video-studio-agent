"""生成、校验并渲染结构化的计划一致性复查。"""
from __future__ import annotations

import argparse
from copy import deepcopy
from pathlib import Path

from common import (
    file_fingerprint, find_output_video, load_json, resolve_job, save_json,
    validate_document, version_paths,
)
from contracts import audio_components, audio_contract_from_plan, audio_summary
from preproduction import check_execution, digest


COMMON_RESULT_FIELDS = ("picture_result", "text_result")


def result_fields(kind):
    if kind == "static_image":
        return COMMON_RESULT_FIELDS + ("composition_result",)
    return COMMON_RESULT_FIELDS + ("audio_result", "transition_result")


def _product(paths, plan):
    if plan["format"] == "static_image":
        path = paths["output"] / "image.png"
    else:
        path = find_output_video(paths["output"])
        if path is not None and path.name == "preview.mp4":
            path = None
    if path is None or not path.is_file():
        raise ValueError("结构化plan alignment只能绑定已经生成的正式成品")
    return path


def _render_command(paths):
    path = paths["work"] / "render_command.txt"
    if not path.is_file() or not path.read_text(encoding="utf-8").strip():
        raise ValueError("缺少当前版本render_command.txt")
    return path


def _review_evidence(job, paths):
    report_path = paths["qa"] / "review_report.json"
    if not report_path.is_file():
        return []
    report = load_json(report_path)
    values = report.get("review_views") or report.get("review_frames") or []
    return [value for value in values if isinstance(value, str) and (job / value).is_file()]


def _checks(job, paths, plan):
    contract, _ = audio_contract_from_plan(plan)
    sound = audio_summary(contract)
    evidence = _review_evidence(job, paths)
    checks = []
    if plan["format"] == "hyperframes":
        expected = {
            "output_start": 0.0, "output_end": plan["duration_sec"],
            "storyline": deepcopy(plan["approved_storyline"]),
            "spec_fingerprint": deepcopy(plan["spec_fingerprint"]),
            "composition_fingerprint": deepcopy(plan["composition_fingerprint"]),
            "audio_summary": sound,
        }
        checks.append(_empty_check(
            "hyperframes:main", "hyperframes_composition", expected, evidence=evidence,
        ))
    elif plan["format"] == "video_timeline":
        cursor = 0.0
        rows = plan["approved_viewer_plan"]["timeline"]
        for index, segment in enumerate(plan["segments"]):
            duration = (segment["out"] - segment["in"]) / segment["speed"]
            output_start, output_end = cursor, cursor + duration
            transition = segment.get("transition")
            expected = {
                "output_start": output_start, "output_end": output_end,
                "asset_id": segment["asset_id"],
                "speed": segment["speed"], "focus_x": segment["focus_x"], "zoom": deepcopy(segment["zoom"]),
                "transition_out": deepcopy(transition),
                "text": deepcopy(rows[segment["viewer_segment_index"]].get("text_elements", [])),
                "audio_summary": sound,
            }
            if segment.get("still_image"):
                expected["still_duration"] = duration
            else:
                expected.update(source_start=segment["in"], source_end=segment["out"])
            checks.append(_empty_check(
                f"shot:{segment['shot_id']}", "image_motion_segment" if segment.get("still_image") else "video_shot", expected,
                shot_id=segment["shot_id"], viewer_segment_index=segment["viewer_segment_index"],
                evidence=evidence[index:index + 1],
            ))
            cursor = output_end - (transition["duration"] if transition else 0)
    elif plan["format"] == "image_motion":
        rows = plan["approved_viewer_plan"]["timeline"]
        for index, segment in enumerate(plan["image_segments"]):
            expected = deepcopy(segment)
            expected.update(text=deepcopy(rows[index].get("text_elements", [])), audio_summary=sound)
            checks.append(_empty_check(
                f"image:{index}", "image_motion_segment", expected,
                viewer_segment_index=index, evidence=evidence[index:index + 1],
            ))
    else:
        expected = deepcopy(plan["static_image"])
        expected.update({
            "video_title": plan["approved_viewer_plan"]["video_title"],
            "video_subtitle": plan["approved_viewer_plan"]["video_subtitle"],
            "cover_title": plan["approved_viewer_plan"]["cover_title"],
            "cover_subtitle": plan["approved_viewer_plan"]["cover_subtitle"],
        })
        checks.append(_empty_check("static:image", "static_image", expected, evidence=evidence))
    return checks


def _empty_check(check_id, kind, expected, shot_id=None, viewer_segment_index=None, evidence=None):
    item = {
        "check_id": check_id, "kind": kind, "expected": expected,
        "actual": {"render_parameters_verified": False},
        "picture_result": "unverified", "text_result": "unverified",
        "evidence": evidence or [], "finding": "待Agent完整查看成品后填写",
    }
    for field in result_fields(kind)[2:]:
        item[field] = "unverified"
    if shot_id is not None:
        item["shot_id"] = shot_id
    if viewer_segment_index is not None:
        item["viewer_segment_index"] = viewer_segment_index
    return item


def current_skeleton(job, version):
    paths = version_paths(job, version)
    raw_plan = load_json(paths["work"] / "plan.json")
    plan = validate_document(raw_plan, "hyperframes_plan" if raw_plan.get("format") == "hyperframes" else "plan")
    approval = check_execution(job, version)
    product = _product(paths, plan)
    command = _render_command(paths)
    contract, _ = audio_contract_from_plan(plan)
    silent = not audio_components(contract)
    return {
        "schema_version": 1, "job_id": job.name, "version": paths["version"], "format": plan["format"],
        "plan_digest": digest(plan), "approval_digest": digest(approval),
        "output_fingerprint": file_fingerprint(product),
        "render_command_digest": digest(command.read_text(encoding="utf-8")),
        "review": {
            "full_playback_completed": False, "audio_reviewed": False,
            "audio_review_note": "完全静音计划，声音复查不适用" if silent else "待完整回听",
            "review_method": "待Agent完整查看成片并按镜头边界复查",
            "limitations": [],
        },
        "checks": _checks(job, paths, plan), "issues": [],
    }


def init(job, version):
    paths = version_paths(job, version)
    data = current_skeleton(job, version)
    paths["qa"].mkdir(parents=True, exist_ok=True)
    target = paths["qa"] / "plan_alignment.json"
    save_json(target, data)
    return data


def check(job, version, require_markdown=False):
    paths = version_paths(job, version)
    target = paths["qa"] / "plan_alignment.json"
    if not target.is_file():
        raise ValueError("缺少qa/plan_alignment.json")
    data = validate_document(load_json(target), "plan_alignment")
    current = current_skeleton(job, version)
    for field in ("job_id", "version", "format", "plan_digest", "approval_digest", "output_fingerprint", "render_command_digest"):
        if data[field] != current[field]:
            raise ValueError(f"plan_alignment绑定的{field}已过期")
    expected = {item["check_id"]: item for item in current["checks"]}
    actual = {item["check_id"]: item for item in data["checks"]}
    if len(actual) != len(data["checks"]) or set(actual) != set(expected):
        raise ValueError("plan_alignment必须且只能覆盖每个确认镜头或图片段一次")
    qa_root = paths["qa"].resolve()
    for check_id, item in actual.items():
        if item["expected"] != expected[check_id]["expected"]:
            raise ValueError(f"{check_id}的expected已偏离当前plan")
        if not item["actual"].get("render_parameters_verified"):
            raise ValueError(f"{check_id}尚未核实实际渲染参数")
        if any(item[field] != "passed" for field in result_fields(item["kind"])):
            raise ValueError(f"{check_id}存在gap或unverified")
        if not item["evidence"] or not item["finding"].strip():
            raise ValueError(f"{check_id}缺少复查证据或finding")
        for relative in item["evidence"]:
            path = (job / relative).resolve()
            if not path.is_relative_to(qa_root) or not path.is_file():
                raise ValueError(f"{check_id}的evidence不属于当前版本QA目录或不存在")
        if item["kind"] != "static_image":
            for field in ("output_start", "output_end"):
                expected_time = item["expected"].get(field)
                if expected_time is None:
                    expected_time = item["expected"].get("start" if field == "output_start" else "end")
                if field not in item["actual"] or expected_time is None or abs(float(item["actual"][field]) - float(expected_time)) > 1e-6:
                    raise ValueError(f"{check_id}的实际输出时间未与当前plan核对")
    if not data["review"]["full_playback_completed"]:
        raise ValueError("尚未声明已完整查看成品")
    raw_plan = load_json(paths["work"] / "plan.json")
    contract, _ = audio_contract_from_plan(validate_document(
        raw_plan, "hyperframes_plan" if raw_plan.get("format") == "hyperframes" else "plan"))
    if audio_components(contract) and not data["review"]["audio_reviewed"]:
        raise ValueError("有声音计划必须完成回听")
    if data["issues"]:
        raise ValueError("plan_alignment仍有未解决issues")
    if require_markdown:
        report = paths["qa"] / "plan_alignment.md"
        marker = f"JSON摘要：`{digest(data)}`"
        if not report.is_file() or marker not in report.read_text(encoding="utf-8"):
            raise ValueError("plan_alignment.md不是由当前通过校验的JSON生成")
    return data


def render_md(job, version):
    data = check(job, version)
    paths = version_paths(job, version)
    lines = [
        "# 计划一致性复查", "", f"JSON摘要：`{digest(data)}`", "",
        f"- 任务：{data['job_id']}", f"- 版本：{data['version']}", f"- 格式：{data['format']}",
        f"- 复查方式：{data['review']['review_method']}",
        f"- 完整查看：{'是' if data['review']['full_playback_completed'] else '否'}",
        f"- 声音复查：{'已完成' if data['review']['audio_reviewed'] else data['review']['audio_review_note']}", "",
        "## 逐项结果", "",
    ]
    for item in data["checks"]:
        lines.extend([
            f"### {item['check_id']}", "", f"- 画面：{item['picture_result']}",
            f"- 文字：{item['text_result']}",
        ])
        if item["kind"] == "static_image":
            lines.append(f"- 构图：{item['composition_result']}")
        else:
            lines.extend([f"- 声音：{item['audio_result']}", f"- 转场：{item['transition_result']}"])
        lines.extend([f"- 结论：{item['finding']}", f"- 证据：{', '.join(item['evidence'])}", ""])
    target = paths["qa"] / "plan_alignment.md"
    target.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")
    return target


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("init", "check", "render-md"):
        command = sub.add_parser(name)
        command.add_argument("--job", required=True)
        command.add_argument("--version", required=True)
    args = parser.parse_args()
    job = resolve_job(args.job)
    try:
        if args.command == "init":
            init(job, args.version)
            print("[alignment骨架] 已生成未完成JSON；必须实际查看成品后填写")
        elif args.command == "check":
            check(job, args.version)
            print("[alignment通过] 当前计划、授权、命令和成品指纹一致")
        else:
            print(f"[alignment报告] {render_md(job, args.version)}")
    except (ValueError, KeyError, OSError, TypeError) as exc:
        raise SystemExit(f"[plan alignment未通过] {exc}") from exc


if __name__ == "__main__":
    main()
