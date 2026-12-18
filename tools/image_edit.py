"""静态图文封面：任务化输出、EXIF 修正、自动换行与安全区。"""
from __future__ import annotations

import argparse
import shutil
import tempfile
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps

from common import (
    ROOT, load_config, load_json, resolve_job, resolve_source, source_for_asset, version_paths,
)
from render import ensure_version_output_writable


def find_font(size, bold=True):
    candidates = []
    local = ROOT / "library" / "fonts"
    if local.exists():
        candidates += [local / "SourceHanSansSC-Bold.otf", local / "SourceHanSansSC-Regular.otf"]
    windows = Path("C:/Windows/Fonts")
    candidates += [windows / ("msyhbd.ttc" if bold else "msyh.ttc"), windows / "msyh.ttc", windows / "simhei.ttf"]
    for path in candidates:
        if path.exists():
            return ImageFont.truetype(str(path), size)
    return ImageFont.load_default(size=size)


def detect_focus_x(image):
    try:
        import cv2
        import numpy as np
        arr = cv2.cvtColor(np.array(image.convert("RGB")), cv2.COLOR_RGB2BGR)
        gray = cv2.cvtColor(arr, cv2.COLOR_BGR2GRAY)
        cascade = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
        faces = cascade.detectMultiScale(gray, 1.1, 5, minSize=(60, 60))
        if len(faces):
            x, _, width, _ = max(faces, key=lambda face: face[2] * face[3])
            return (x + width / 2) / image.width
    except Exception:
        pass
    return None


def compose_cover(image, focus_x, width, height):
    target = width / height
    if image.width / image.height > target:
        crop_width = int(image.height * target)
        focus = 0.5 if focus_x is None else min(1.0, max(0.0, focus_x))
        left = int(min(max((image.width - crop_width) * focus, 0), image.width - crop_width))
        image = image.crop((left, 0, left + crop_width, image.height))
    else:
        crop_height = int(image.width / target)
        top = int(min(max((image.height - crop_height) * 0.35, 0), image.height - crop_height))
        image = image.crop((0, top, image.width, top + crop_height))
    return image.resize((width, height), Image.Resampling.LANCZOS)


def compose_fit(image, width, height):
    background = image.resize((width, height), Image.Resampling.LANCZOS).filter(ImageFilter.GaussianBlur(max(20, width // 18)))
    background = Image.blend(background, Image.new("RGB", (width, height), "black"), 0.25)
    scale = min(width * 0.92 / image.width, height * 0.68 / image.height)
    foreground = image.resize((int(image.width * scale), int(image.height * scale)), Image.Resampling.LANCZOS)
    background.paste(foreground, ((width - foreground.width) // 2, (height - foreground.height) // 2))
    return background


def wrap_text(text, font, max_width, draw):
    lines, current = [], ""
    for char in text:
        if draw.textlength(current + char, font=font) > max_width and current:
            lines.append(current)
            current = char
        else:
            current += char
    if current:
        lines.append(current)
    return lines


def fit_lines(text, base_size, min_size, max_width, max_lines, draw, bold=True):
    for size in range(base_size, min_size - 1, -4):
        font = find_font(size, bold)
        lines = wrap_text(text, font, max_width, draw)
        if len(lines) <= max_lines:
            return font, lines
    font = find_font(min_size, bold)
    lines = wrap_text(text, font, max_width, draw)
    if len(lines) > max_lines:
        lines = lines[:max_lines]
        lines[-1] = lines[-1][:-1] + "…" if lines[-1] else "…"
    return font, lines


def draw_centered(draw, lines, font, start_y, gap, width, fill, stroke_width):
    for index, line in enumerate(lines):
        draw.text((width // 2, start_y + index * gap), line, font=font, fill=fill,
                  anchor="mm", stroke_width=stroke_width, stroke_fill="black")


def render_canvas(source, width, height, mode="cover", focus_x=None, title="", subtitle=""):
    image = ImageOps.exif_transpose(Image.open(source)).convert("RGB")
    if mode == "cover":
        focus = focus_x if focus_x is not None else detect_focus_x(image)
        canvas = compose_cover(image, focus, width, height)
    else:
        canvas = compose_fit(image, width, height)
    draw = ImageDraw.Draw(canvas)
    if title and title != "不添加":
        font, lines = fit_lines(title, int(width * 0.089), int(width * 0.056), width * 0.86, 2, draw)
        draw_centered(draw, lines, font, int(height * 0.10), int(font.size * 1.2), width, "white", max(3, width // 180))
    if subtitle and subtitle != "不添加":
        font, lines = fit_lines(subtitle, int(width * 0.048), int(width * 0.034), width * 0.84, 2, draw, bold=False)
        gap = int(font.size * 1.25)
        start = min(int(height * 0.83), int(height * 0.88) - gap * max(0, len(lines) - 1))
        draw_centered(draw, lines, font, start, gap, width, (255, 240, 180), max(2, width // 270))
    return canvas


def task_render(job, version, preview=False, replace_delivered=False):
    from preproduction import check_execution
    from make_publish import export_publish
    approval = check_execution(job, version)
    paths = version_paths(job, version)
    plan = load_json(paths["work"] / "plan.json")
    if plan["format"] != "static_image":
        raise ValueError("image_edit任务模式只执行static_image计划")
    spec = plan["static_image"]
    source = source_for_asset(job, spec["asset_id"])
    cfg = load_config(job)
    width, height = int(cfg["output_width"]), int(cfg["output_height"])
    command_text = f"image_edit.py --job {job.name} --version {paths['version']}" + (" --preview" if preview else "")
    paths["work"].mkdir(parents=True, exist_ok=True)
    (paths["work"] / "render_command.txt").write_text(command_text, encoding="utf-8")
    if preview:
        preview_width = min(540, width)
        preview_height = max(2, round(preview_width * height / width))
        preview_height -= preview_height % 2
        width, height = preview_width, preview_height
    view = approval["selected_plan"]["viewer_plan"]
    image_title = view["video_title"] if spec["title_source"] == "viewer_plan.video_title" and view["video_title"] != "不添加" else ""
    image_subtitle = view["video_subtitle"] if spec["subtitle_source"] == "viewer_plan.video_subtitle" and view["video_subtitle"] != "不添加" else ""
    cover_title = "" if view["cover_title"] == "不添加" else view["cover_title"]
    cover_subtitle = "" if view["cover_subtitle"] == "不添加" else view["cover_subtitle"]
    image = render_canvas(source, width, height, spec["mode"], spec.get("focus_x"), image_title, image_subtitle)
    cover = render_canvas(source, width, height, spec["mode"], spec.get("focus_x"), cover_title, cover_subtitle)
    paths["output"].mkdir(parents=True, exist_ok=True)
    if preview:
        image_path = paths["output"] / "preview.png"
        cover_path = paths["output"] / "preview_cover.png"
        image.save(image_path, format="PNG")
        cover.save(cover_path, format="PNG")
        export_publish(job, version)
        print(f"[静态图低清预览] {image_path}")
        return image_path
    try:
        ensure_version_output_writable(paths["output"], replace_delivered)
    except ValueError as exc:
        raise SystemExit(f"{exc}（CLI 参数：--replace-delivered）") from exc
    with tempfile.TemporaryDirectory(prefix="static-image-") as directory:
        staged_image = Path(directory) / "image.png"
        staged_cover = Path(directory) / "cover.png"
        image.save(staged_image, format="PNG")
        cover.save(staged_cover, format="PNG")
        image_path = paths["output"] / "image.png"
        cover_path = paths["output"] / "cover.png"
        shutil.copy2(staged_image, image_path)
        shutil.copy2(staged_cover, cover_path)
    export_publish(job, version)
    from check_image_output import check_image
    report = check_image(job, version)
    if report["issues"]:
        raise ValueError("静态图片QA未通过：" + "；".join(report["issues"]))
    for name in ("preview.png", "preview_cover.png"):
        target = (paths["output"] / name).resolve()
        if target.parent == paths["output"].resolve() and target.exists():
            target.unlink()
    print(f"[静态图正式成片] {image_path}")
    return image_path


def standalone_render(args):
    if not args.image:
        raise SystemExit("兼容模式必须提供图片路径")
    source = resolve_source(args.image)
    cfg = load_config()
    canvas = render_canvas(source, int(cfg["output_width"]), int(cfg["output_height"]),
                           args.mode, args.focus_x, args.title or "", args.subtitle or "")
    output = Path(args.out).resolve() if args.out else ROOT / "output" / f"{source.stem}_poster.jpg"
    output.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(output, quality=92)
    print(f"[兼容模式完成] {output}")
    return output


def main():
    ap = argparse.ArgumentParser(description="计划驱动的静态图片制作")
    ap.add_argument("image", nargs="?", help="仅兼容模式使用")
    ap.add_argument("--job")
    ap.add_argument("--version")
    ap.add_argument("--preview", action="store_true")
    ap.add_argument("--replace-delivered", action="store_true", help="显式允许覆盖已有 manifest 的已交付版本")
    # 以下参数只属于不带 --job 的兼容模式。
    ap.add_argument("--title")
    ap.add_argument("--subtitle")
    ap.add_argument("--mode", choices=["cover", "fit"], default="cover")
    ap.add_argument("--focus-x", type=float)
    ap.add_argument("--out")
    args = ap.parse_args()
    if args.job:
        if not args.version:
            ap.error("任务模式必须提供 --version")
        forbidden = [name for name in ("image", "title", "subtitle", "out") if getattr(args, name)]
        if args.mode != "cover" or args.focus_x is not None:
            forbidden += ["mode/focus-x"]
        if forbidden:
            ap.error("任务模式禁止命令行覆盖制作内容，只能使用 --job/--version/--preview/--replace-delivered")
        task_render(resolve_job(args.job), args.version, args.preview, args.replace_delivered)
    else:
        if args.preview or args.replace_delivered or args.version:
            ap.error("兼容模式不接受任务专用参数")
        standalone_render(args)


if __name__ == "__main__":
    main()


