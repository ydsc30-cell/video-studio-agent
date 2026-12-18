"""按已确认的任务计划执行图片动效短视频。"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from PIL import Image, ImageFilter, ImageOps

from common import resolve_job
from image_plan import render_image_plan


CONTENT_OVERRIDES = {
    "--asset-id", "--duration", "--title", "--subtitle", "--motion", "--motion-strength",
    "--bgm", "--bgm-style", "--bgm-volume", "--audio-policy", "--out",
}


def prep_canvas(image_path, output, width, height):
    image = ImageOps.exif_transpose(Image.open(image_path)).convert("RGB")
    background = image.resize((width, height), Image.Resampling.LANCZOS).filter(
        ImageFilter.GaussianBlur(max(20, width // 20))
    )
    background = Image.blend(background, Image.new("RGB", (width, height), "black"), 0.20)
    scale = min(width * 0.94 / image.width, height * 0.94 / image.height)
    foreground = image.resize((int(image.width * scale), int(image.height * scale)), Image.Resampling.LANCZOS)
    background.paste(foreground, ((width - foreground.width) // 2, (height - foreground.height) // 2))
    background.save(Path(output))


def main():
    if any(token.split("=", 1)[0] in CONTENT_OVERRIDES for token in sys.argv[1:]):
        raise SystemExit(
            "图片动效只接受--job/--version/--preview；"
            "素材、文字、时长、运动和声音请写入plan.json，CLI不能覆盖计划"
        )

    ap = argparse.ArgumentParser(description="按已确认计划生成图片动效短视频")
    ap.add_argument("--job", required=True)
    ap.add_argument("--version", default="v001")
    ap.add_argument("--preview", action="store_true")
    ap.add_argument("--replace-delivered", action="store_true", help="显式允许覆盖已有 manifest 的已交付版本")
    args = ap.parse_args()

    render_image_plan(
        resolve_job(args.job),
        args.version,
        args.preview,
        args.replace_delivered,
    )


if __name__ == "__main__":
    main()
