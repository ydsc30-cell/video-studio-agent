"""发布文案导出工具，不是创作工具；仅导出计划已确定的最终文案。"""
from __future__ import annotations

import argparse

from common import load_json, resolve_job, validate_document, version_paths

TITLE_LIMIT = 55
MAX_HASHTAGS = 6


def render_publish_text(plan):
    publish = plan.get("publish") or {}
    title = str(publish.get("title", "")).strip()
    description = str(publish.get("description", "")).strip()
    hashtags = [str(tag).strip().lstrip("#").strip() for tag in publish.get("hashtags", [])]
    hashtags = [tag for tag in hashtags if tag]
    warnings = []
    if not title:
        raise ValueError("plan.publish.title 不能为空")
    if len(title) > TITLE_LIMIT:
        warnings.append(f"标题 {len(title)} 字，超过抖音 {TITLE_LIMIT} 字上限")
    if len(hashtags) > MAX_HASHTAGS:
        warnings.append(f"话题 {len(hashtags)} 个，建议不超过 {MAX_HASHTAGS} 个")
    sections = [
        "【标题】", title, "",
        "【描述】", description or "（无）", "",
        "【话题】", " ".join(f"#{tag}" for tag in hashtags) if hashtags else "（无）",
    ]
    attribution = (plan.get("audio") or {}).get("attribution")
    if attribution:
        sections += ["", "【音乐署名】", attribution]
    return "\n".join(sections) + "\n", warnings


def export_publish(job, version):
    """校验当前执行计划并覆盖导出最终发布文案。"""
    paths = version_paths(job, version)
    plan_path = paths["work"] / "plan.json"
    if not plan_path.exists():
        raise SystemExit(f"缺少版本方案: {plan_path}")
    plan = load_json(plan_path)
    validate_document(plan, "hyperframes_plan" if plan.get("format") == "hyperframes" else "plan")
    from preproduction import check_execution
    check_execution(job, version)
    if not plan.get("publish"):
        raise SystemExit("plan.json 缺少 publish 字段：请填写 publish.title / description / hashtags")
    try:
        text, warnings = render_publish_text(plan)
    except ValueError as exc:
        raise SystemExit(str(exc))
    paths["output"].mkdir(parents=True, exist_ok=True)
    out = paths["output"] / "publish.txt"
    out.write_text(text, encoding="utf-8")
    for warning in warnings:
        print(f"[警告] {warning}")
    print(f"[完成] 发布文案: {out}")
    return out


def main():
    ap = argparse.ArgumentParser(description="导出计划已确定的最终文案到 output/vNNN/publish.txt")
    ap.add_argument("--job", required=True, help="任务 ID")
    ap.add_argument("--version", default="v001")
    args = ap.parse_args()
    export_publish(resolve_job(args.job), args.version)


if __name__ == "__main__":
    main()
