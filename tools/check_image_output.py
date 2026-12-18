"""静态图片正式成品QA与复查视图。"""
from __future__ import annotations

import argparse
from pathlib import Path

from PIL import Image, ImageStat

from common import file_fingerprint, load_config, load_json, resolve_job, save_json, version_paths


def _save_views(image, directory):
    directory.mkdir(parents=True, exist_ok=True)
    width, height = image.size
    views = {
        "full.png": image,
        "top_safe.png": image.crop((0, 0, width, max(1, int(height * 0.22)))),
        "center.png": image.crop((int(width * 0.2), int(height * 0.2), int(width * 0.8), int(height * 0.8))),
        "bottom_safe.png": image.crop((0, int(height * 0.78), width, height)),
        "left_edge.png": image.crop((0, 0, max(1, int(width * 0.12)), height)),
        "right_edge.png": image.crop((int(width * 0.88), 0, width, height)),
    }
    for name, view in views.items():
        view.save(directory / name, format="PNG")
    return list(views)


def check_image(job, version):
    paths = version_paths(job, version)
    plan = load_json(paths["work"] / "plan.json")
    image_path = paths["output"] / "image.png"
    cover_path = paths["output"] / "cover.png"
    publish_path = paths["output"] / "publish.txt"
    issues = []
    width = height = None
    mode = None
    alpha = False
    if not image_path.is_file():
        issues.append("缺少正式图片 image.png")
    else:
        try:
            with Image.open(image_path) as raw:
                raw.verify()
            with Image.open(image_path) as raw:
                raw.load()
                width, height = raw.size
                mode = raw.mode
                alpha = "A" in raw.getbands()
                expected = load_config(job)
                if (width, height) != (expected["output_width"], expected["output_height"]):
                    issues.append(f"图片尺寸 {width}x{height} 与计划不一致")
                if mode != "RGB" or alpha:
                    issues.append("正式图片须为RGB且不含透明通道")
                rgb = raw.convert("RGB")
                stat = ImageStat.Stat(rgb)
                extrema = rgb.getextrema()
                span = max(high - low for low, high in extrema)
                variance = max(stat.var)
                if span <= 3 and variance <= 1:
                    issues.append("图片近似纯色或空白，需人工排查")
        except Exception as exc:
            issues.append(f"图片无法完整解码：{exc}")
    if not cover_path.is_file():
        issues.append("缺少正式封面 cover.png")
    if not publish_path.is_file():
        issues.append("缺少发布文案 publish.txt")
    paths["qa"].mkdir(parents=True, exist_ok=True)
    review_paths = []
    if image_path.is_file():
        try:
            with Image.open(image_path) as raw:
                review_paths = _save_views(raw.convert("RGB"), paths["qa"] / "review_views")
        except Exception:
            pass
    report = {
        "schema_version": 1, "kind": "static_image",
        "file": image_path.relative_to(job).as_posix(),
        "output_fingerprint": file_fingerprint(image_path) if image_path.is_file() else None,
        "width": width, "height": height, "color_mode": mode, "has_alpha": alpha,
        "review_views": [(paths["qa"] / "review_views" / name).relative_to(job).as_posix() for name in review_paths],
        "issues": issues, "status": "passed" if not issues else "failed",
    }
    save_json(paths["qa"] / "review_report.json", report)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--job", required=True)
    parser.add_argument("--version", required=True)
    args = parser.parse_args()
    report = check_image(resolve_job(args.job), args.version)
    print("[图片QA通过]" if not report["issues"] else "[图片QA失败] " + "；".join(report["issues"]))
    raise SystemExit(0 if not report["issues"] else 2)


if __name__ == "__main__":
    main()

