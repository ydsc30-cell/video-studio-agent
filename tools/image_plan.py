"""图片计划编译为临时画面片段，再复用视频的文字、混音和封面渲染。"""
from __future__ import annotations
import copy
import math
import subprocess
import tempfile
from pathlib import Path
from PIL import Image, ImageOps
from common import (load_json, load_config, source_for_asset, version_paths, resolve_source,
                    ffmpeg_path, validate_document)
from make_subtitles import all_approved_cues, build_ass
from contracts import image_segment_assets
from render import (build_command, validate_timeline, output_video_name, ensure_version_output_writable,
                    build_cover_vf, find_font, preview_artifact_paths, cleanup_preview_artifacts)


def validate_image_plan(job, plan, selected):
    validate_document(plan, "plan")
    if plan.get("text_source") != "approved_viewer_plan":
        raise ValueError("图片动效必须直接执行已确认文字")
    rows = selected["viewer_plan"]["timeline"]
    segments = plan.get("image_segments")
    if not segments or len(segments) != len(rows) or plan.get("segments") or plan.get("image_motion"):
        raise ValueError("图片动效须用image_segments逐段对应viewer_plan，不得混入旧CLI或视频segments")
    for seg, row in zip(segments, rows):
        if not math.isclose(seg["start"], row["start"], abs_tol=1e-6) or not math.isclose(seg["end"], row["end"], abs_tol=1e-6):
            raise ValueError("图片动效段落时序与viewer_plan不一致")
        assets = image_segment_assets(seg)
        if row["source_asset_ids"] != assets or any(asset not in plan["source_asset_ids"] for asset in assets):
            raise ValueError("图片段落必须与确认的原素材及拼接顺序一致")
        for asset in assets:
            with Image.open(source_for_asset(job, asset)) as image:
                image.verify()
        if seg["end"] <= seg["start"] or not all(math.isfinite(v) for v in seg["motion"].values()):
            raise ValueError("图片运动参数或时长无效")
    if not math.isclose(segments[-1]["end"], plan["duration_sec"], abs_tol=1e-6):
        raise ValueError("图片动效未覆盖完整时长")
    fades = plan.get("edge_fades")
    if fades is None or any(not math.isfinite(v) or v > plan["duration_sec"] for v in fades.values()):
        raise ValueError("图片动效须明确edge_fades，时长不得超出成片")


def run_media(command):
    result = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if result.returncode:
        raise ValueError("图片计划渲染失败：" + result.stderr[-1800:])


def motion_filter(motion, frames, width, height, fps):
    def lerp(start, end):
        return f"({start}+({end}-{start})*on/{max(1, frames - 1)})"
    z = lerp(motion["zoom_start"], motion["zoom_end"])
    x = lerp(motion["x_start"], motion["x_end"])
    y = lerp(motion["y_start"], motion["y_end"])
    return f"scale={width * 2}:{height * 2},zoompan=z='{z}':x='(iw-iw/zoom)*{x}':y='(ih-ih/zoom)*{y}':d={frames}:s={width}x{height}:fps={fps},setsar=1,format=yuv420p"


def compose_vertical_stack(job, segment, width, height, output):
    from image_edit import compose_cover
    stack = segment["vertical_stack"]
    top_height = round(height * stack["top_fraction"])
    canvas = Image.new("RGB", (width, height))
    with Image.open(source_for_asset(job, segment["asset_id"])) as top:
        canvas.paste(compose_cover(ImageOps.exif_transpose(top).convert("RGB"), stack["top_focus_x"], width, top_height), (0, 0))
    with Image.open(source_for_asset(job, stack["bottom_asset_id"])) as bottom:
        canvas.paste(compose_cover(ImageOps.exif_transpose(bottom).convert("RGB"), stack["bottom_focus_x"], width, height - top_height),
                     (0, top_height))
    canvas.save(output)


def render_image_plan(job, version, preview=False, replace_delivered=False):
    from preproduction import check_execution
    from image_to_video import prep_canvas
    approval = check_execution(job, version)
    paths = version_paths(job, version)
    plan = load_json(paths["work"] / "plan.json")
    if plan["format"] != "image_motion":
        raise ValueError("此入口只执行image_motion计划")
    validate_image_plan(job, plan, approval["selected_plan"])
    cfg = load_config(job)
    width = min(540, cfg["output_width"]) if preview else cfg["output_width"]
    height = max(2, round(width * cfg["output_height"] / cfg["output_width"] / 2) * 2)
    fps = cfg["output_fps"]
    paths["output"].mkdir(parents=True, exist_ok=True)
    if not preview:
        ensure_version_output_writable(paths["output"], replace_delivered)
    if preview:
        output, cover = preview_artifact_paths(paths["output"])
    else:
        output = paths["output"] / output_video_name(plan, False)
        cover = paths["output"] / "cover.png"
    with tempfile.TemporaryDirectory(prefix="image-plan-") as directory:
        tmp = Path(directory)
        execution = copy.deepcopy(plan)
        execution["segments"] = []
        for i, seg in enumerate(plan["image_segments"]):
            canvas, clip = tmp / f"canvas-{i}.png", tmp / f"clip-{i}.mp4"
            if "vertical_stack" in seg:
                compose_vertical_stack(job, seg, width, height, canvas)
            elif seg.get("fill_frame"):
                from image_edit import compose_cover
                with Image.open(source_for_asset(job, seg["asset_id"])) as source:
                    image = ImageOps.exif_transpose(source).convert("RGB")
                    compose_cover(image, seg["motion"]["x_start"], width, height).save(canvas)
            else:
                prep_canvas(source_for_asset(job, seg["asset_id"]), canvas, width, height)
            # 使用成片累计边界取整，避免逐段四舍五入累计漂移。
            frames = round(seg["end"] * fps) - round(seg["start"] * fps)
            if frames < 1:
                raise ValueError("图片段落不足一帧，需调整计划")
            run_media([ffmpeg_path(), "-y", "-v", "error", "-i", str(canvas),
                       "-vf", motion_filter(seg["motion"], frames, width, height, fps),
                       "-frames:v", str(frames), "-c:v", "libx264", "-threads", "1", "-preset", "veryfast", "-crf", "18", str(clip)])
            execution["segments"].append({"source": str(clip), "in": 0, "out": frames / fps})
        if execution["audio"].get("path"):
            execution["audio"]["path"] = str(resolve_source(execution["audio"]["path"], job))
        voiceover = execution.get("audio_contract", {}).get("voiceover")
        if voiceover:
            voiceover["asset"] = str(resolve_source(voiceover["asset"], job))
        if execution.get("gif_overlay"):
            execution["gif_overlay"]["path"] = str(resolve_source(execution["gif_overlay"]["path"], job))
        for hit in execution.get("sfx", []):
            hit["path"] = str(resolve_source(hit["path"], job))
        errors = validate_timeline(execution, None, plan["audio"]["policy"])
        if errors:
            raise ValueError("图片时间轴预检失败：" + "；".join(errors))
        cues = all_approved_cues(plan, job)
        ass = tmp / "text.ass" if cues else None
        if ass:
            ass.write_text(build_ass(cues, cfg), encoding="utf-8-sig")
        # 最终封装成功后才替换交付文件，临时片段不进入source登记或manifest。
        staged_output = tmp / "final.mp4"
        command, _ = build_command(execution, cfg, staged_output, ass, preview)
        command[-1:-1] = ["-threads", "1", "-filter_complex_threads", "1"]
        (paths["work"] / "render_command.txt").write_text(" ".join(map(str, command)), encoding="utf-8")
        run_media(command)
        cover_spec = plan.get("cover") or {}
        cover_cmd = [ffmpeg_path(), "-y", "-v", "error", "-ss", str(cover_spec.get("time", plan["cover_time"])), "-i", str(staged_output)]
        if cover_spec.get("title") or cover_spec.get("subtitle"):
            font = find_font()
            if not font:
                raise ValueError("封面有已确认文字但没有可用字体")
            spec = {"template": "top_banner", **cover_spec}
            cover_cmd += ["-vf", build_cover_vf(spec, font, width / 1080, tmp / "cover.txt")]
        staged_cover = tmp / "cover.png"
        run_media(cover_cmd + ["-frames:v", "1", str(staged_cover)])
        import shutil
        shutil.copy2(staged_output, output)
        shutil.copy2(staged_cover, cover)
        if preview:
            from make_publish import export_publish
            export_publish(job, version)
        else:
            for old in paths["output"].glob("*.mp4"):
                if old != output and old.name != "preview.mp4":
                    old.unlink()
            cleanup_preview_artifacts(paths["output"], output, cover)
    print(f"[按图片计划完成] {output}")
    return output


