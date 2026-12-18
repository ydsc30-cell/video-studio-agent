"""HyperFrames 本地执行适配器；只执行当前版本已有的 composition。"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

from common import ROOT, load_json, resolve_job, save_json, slugify, version_paths
from preproduction import check_execution, check_preview_artifacts

RUNTIME_DIR = ROOT / "runtime"
NODE_EXE = RUNTIME_DIR / "node" / "node.exe"
HYPERFRAMES_CLI = RUNTIME_DIR / "hyperframes" / "bin" / "hyperframes.mjs"
BROWSER_EXE = RUNTIME_DIR / "browser" / "chrome-headless-shell-win64" / "chrome-headless-shell.exe"
FFMPEG_EXE = ROOT / "tools" / "bin" / "ffmpeg.exe"
FFPROBE_EXE = ROOT / "tools" / "bin" / "ffprobe.exe"
CACHE_DIR = RUNTIME_DIR / "cache"
FONT_CACHE_DIR = RUNTIME_DIR / "font-cache"
CONFIG_DIR = RUNTIME_DIR / "config"
SETTINGS_LOCK = CONFIG_DIR / "config.json.lock"
STALE_LOCK_SECONDS = 10
_TRANSACTION_DIR = re.compile(r"^\..+\.hf-transaction-[A-Za-z0-9]{6}$")
HOME_DIR = RUNTIME_DIR / "home"
TEMP_DIR = RUNTIME_DIR / "temp"

CHECK_REPORT = "hyperframes_check.json"
SNAPSHOT_REPORT = "hyperframes_snapshot.json"
RENDER_REPORT = "hyperframes_render.json"
STUDIO_STATE = "studio.json"
_WINDOWS_RESERVED = re.compile(r"^(con|prn|aux|nul|com[1-9]|lpt[1-9])(?:\..*)?$", re.IGNORECASE)


class HyperFramesError(RuntimeError):
    """本地 HyperFrames 调用失败。"""

    def __init__(self, message, *, payload=None, returncode=None):
        super().__init__(message)
        self.payload = payload
        self.returncode = returncode


def local_environment():
    """构造只使用本工作区运行资源的子进程环境。"""
    env = os.environ.copy()
    # 不接受调用方注入另一套 CLI、浏览器、编码器或缓存。
    for key in list(env):
        if key.upper().startswith(("HYPERFRAMES_", "HF_")) or key.upper() in {
            "NODE_PATH", "NODE_OPTIONS", "FFMPEG_BIN", "XDG_CACHE_HOME", "FONTCONFIG_CACHE",
        }:
            env.pop(key, None)
    system_root = env.get("SystemRoot") or env.get("WINDIR")
    for directory in (CACHE_DIR, FONT_CACHE_DIR, CONFIG_DIR, HOME_DIR, TEMP_DIR,
                      HOME_DIR / "AppData" / "Local", HOME_DIR / "AppData" / "Roaming"):
        directory.mkdir(parents=True, exist_ok=True)
    path_entries = [str(NODE_EXE.parent), str(FFMPEG_EXE.parent)]
    if system_root:
        path_entries.append(str(Path(system_root) / "System32"))
    env.update({
        "PATH": os.pathsep.join(path_entries),
        "HYPERFRAMES_BROWSER_PATH": str(BROWSER_EXE),
        "HYPERFRAMES_FFMPEG_PATH": str(FFMPEG_EXE),
        "HYPERFRAMES_FFPROBE_PATH": str(FFPROBE_EXE),
        "HYPERFRAMES_CACHE_DIR": str(CACHE_DIR),
        "HYPERFRAMES_FONT_CACHE_DIR": str(FONT_CACHE_DIR),
        "HYPERFRAMES_CONFIG_DIR": str(CONFIG_DIR),
        "HOME": str(HOME_DIR),
        "USERPROFILE": str(HOME_DIR),
        "APPDATA": str(HOME_DIR / "AppData" / "Roaming"),
        "LOCALAPPDATA": str(HOME_DIR / "AppData" / "Local"),
        "TEMP": str(TEMP_DIR),
        "TMP": str(TEMP_DIR),
        "FFMPEG_BIN": str(FFMPEG_EXE.parent),
        "XDG_CACHE_HOME": str(CACHE_DIR),
        "FONTCONFIG_CACHE": str(FONT_CACHE_DIR),
        "HYPERFRAMES_NO_TELEMETRY": "1",
        "HYPERFRAMES_NO_UPDATE_CHECK": "1",
        "HYPERFRAMES_SKIP_SKILLS": "1",
        "DO_NOT_TRACK": "1",
        "CI": "1",
    })
    return env


def clear_stale_settings_lock():
    """删除超时未释放的 HyperFrames 配置锁（`runtime/config/config.json.lock`）。

    HyperFrames 用该锁串行化配置读写，写入本身是瞬时操作；进程异常退出会留下锁
    文件，之后所有命令都报 `Settings lock: Locked`。超过阈值仍未释放的锁按陈旧锁
    处理（HyperFrames 自身也把 5 秒以上的锁视为遗留）。
    """
    try:
        age = time.time() - SETTINGS_LOCK.stat().st_mtime
    except OSError:
        return False
    if age < STALE_LOCK_SECONDS:
        return False
    try:
        SETTINGS_LOCK.unlink()
    except OSError:
        return False
    return True


def cleanup_render_transactions(output_dir):
    """删除渲染事务残留目录（`..*.hf-transaction-xxxxxx`），返回被删除的目录名。"""
    removed = []
    output_dir = Path(output_dir)
    if not output_dir.is_dir():
        return removed
    for entry in output_dir.iterdir():
        if entry.is_dir() and _TRANSACTION_DIR.match(entry.name):
            shutil.rmtree(entry, ignore_errors=True)
            if not entry.exists():
                removed.append(entry.name)
    return removed


def run_hyperframes(arguments, cwd):
    """直接运行固定的 node.exe 与 hyperframes.mjs，不经过 shell 或包管理器。"""
    clear_stale_settings_lock()
    command = [str(NODE_EXE), str(HYPERFRAMES_CLI), *(str(item) for item in arguments)]
    try:
        return subprocess.run(
            command,
            cwd=str(Path(cwd).resolve()),
            env=local_environment(),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            shell=False,
            check=False,
        )
    except OSError as exc:
        raise HyperFramesError(f"无法启动本地 HyperFrames: {exc}") from exc


def _json_result(result):
    try:
        payload = json.loads(result.stdout or "")
    except json.JSONDecodeError as exc:
        detail = (result.stderr or result.stdout or "").strip()
        if len(detail) > 2000:
            detail = detail[-2000:]
        raise HyperFramesError(
            f"HyperFrames 未返回有效 JSON（退出码 {result.returncode}）" + (f": {detail}" if detail else ""),
            returncode=result.returncode,
        ) from exc
    if not isinstance(payload, dict):
        raise HyperFramesError("HyperFrames JSON 结果必须是对象", payload=payload, returncode=result.returncode)
    return payload


def _raise_for_result(result, payload, *, gate_ok=True):
    if result.returncode != 0 or (gate_ok and payload.get("ok") is False):
        detail = (result.stderr or "").strip()
        if len(detail) > 2000:
            detail = detail[-2000:]
        message = f"HyperFrames 执行失败（退出码 {result.returncode}）"
        if detail:
            message += f": {detail}"
        elif payload:
            failed = [item for item in payload.get("checks", []) if item.get("ok") is False and not item.get("optional")]
            detail = payload.get("error") or payload.get("message") or "; ".join(
                f"{item.get('name')}: {item.get('detail')}" for item in failed)
            if detail:
                message += f": {detail}"
        raise HyperFramesError(message, payload=payload, returncode=result.returncode)


def _version_context(job, version):
    job_path = resolve_job(job)
    paths = version_paths(job_path, version)
    composition = paths["work"] / "composition"
    if not composition.is_dir():
        raise FileNotFoundError(f"当前版本缺少 HyperFrames composition: {composition}")
    if not (composition / "index.html").is_file():
        raise FileNotFoundError(f"HyperFrames composition 缺少 index.html: {composition}")
    return job_path, paths, composition


def _record(payload, job_path, paths, composition):
    return {
        **payload,
        "job_id": job_path.name,
        "version": paths["version"],
        "composition": str(composition),
    }


def _operation_record(payload, job_path, paths, composition):
    operation = payload.get("result") if isinstance(payload.get("result"), dict) else {}
    record = _record({**payload, **operation}, job_path, paths, composition)
    url = operation.get("studioUrl") or operation.get("url") or payload.get("url")
    if url:
        record["url"] = url
    return record


def doctor(job=None, version="v001"):
    """运行环境诊断；doctor 自身可能总返回 0，因此必须检查 JSON 的 ok。"""
    if job:
        _, _, composition = _version_context(job, version)
        cwd = composition
    else:
        cwd = ROOT
    result = run_hyperframes(["doctor", "--json"], cwd)
    payload = _json_result(result)
    _raise_for_result(result, payload)
    return payload


def check(job, version, *, at=None, samples=None, timeout=None):
    """执行完整检查，并把包括失败在内的 JSON 结果保存到当前版本 qa。"""
    job_path, paths, composition = _version_context(job, version)
    arguments = ["check", "--json"]
    if at is not None:
        arguments += ["--at", str(at)]
    if samples is not None:
        arguments += ["--samples", str(samples)]
    if timeout is not None:
        arguments += ["--timeout", str(timeout)]
    result = run_hyperframes(arguments, composition)
    payload = _json_result(result)
    record = _record(payload, job_path, paths, composition)
    plan_path = paths["work"] / "plan.json"
    if plan_path.is_file():
        plan = load_json(plan_path)
        if plan.get("format") == "hyperframes":
            record["composition_fingerprint"] = plan["composition_fingerprint"]
            record["spec_fingerprint"] = plan["spec_fingerprint"]
    save_json(paths["qa"] / CHECK_REPORT, record)
    _raise_for_result(result, payload)
    return record


def _snapshot_frames(record):
    return record.get("frames") or record.get("snapshots") or []


def export_preview_cover(job_path, paths, record):
    plan = load_json(paths["work"] / "plan.json")
    if plan.get("format") != "hyperframes":
        return None
    frames = [frame for frame in _snapshot_frames(record)
              if Path(frame.get("archived_path") or frame.get("path", "")).is_file()]
    if not frames:
        return None
    frame = min(frames, key=lambda item: abs(float(item.get("time", 0)) - float(plan["cover_time"])))
    from PIL import Image
    target = paths["output"] / "preview_cover.png"
    target.parent.mkdir(parents=True, exist_ok=True)
    with Image.open(frame.get("archived_path") or frame["path"]) as image:
        if image.width > 540:
            image = image.resize((540, round(image.height * 540 / image.width)), Image.Resampling.LANCZOS)
        image.convert("RGB").save(target, "PNG")
    return target


def export_formal_cover(job_path, paths, plan, video):
    target = paths["output"] / "cover.png"
    result = subprocess.run([
        str(FFMPEG_EXE), "-y", "-v", "error", "-ss", str(plan["cover_time"]),
        "-i", str(video), "-frames:v", "1", str(target),
    ], capture_output=True, text=True, encoding="utf-8", errors="replace", shell=False, check=False)
    if result.returncode != 0 or not target.is_file() or target.stat().st_size <= 0:
        raise HyperFramesError("正式封面导出失败: " + (result.stderr.strip() or "未生成图片"), returncode=result.returncode)
    return target


def snapshot(job, version, *, at=None, frames=None, time_range=None, composition_id=None):
    """抓取复查帧，并把 HyperFrames 返回的路径与时间信息保存到 qa。"""
    job_path, paths, composition = _version_context(job, version)
    arguments = ["snapshot", "--json"]
    if at is not None:
        arguments += ["--at", str(at)]
    if frames is not None:
        arguments += ["--frames", str(frames)]
    if time_range is not None:
        arguments += ["--range", str(time_range)]
    if composition_id is not None:
        arguments += ["--composition", str(composition_id)]
    result = run_hyperframes(arguments, composition)
    payload = _json_result(result)
    record = _record(payload, job_path, paths, composition)
    plan_path = paths["work"] / "plan.json"
    if plan_path.is_file():
        plan = load_json(plan_path)
        if plan.get("format") == "hyperframes":
            record["composition_fingerprint"] = plan["composition_fingerprint"]
            record["spec_fingerprint"] = plan["spec_fingerprint"]
    if result.returncode == 0 and payload.get("ok") is not False:
        archived = paths["qa"] / "hyperframes_frames"
        archived.mkdir(parents=True, exist_ok=True)
        for index, frame in enumerate(_snapshot_frames(record)):
            source = Path(frame.get("path", ""))
            if source.is_file():
                target = archived / f"frame-{index:02d}{source.suffix.lower() or '.png'}"
                shutil.copy2(source, target)
                frame["archived_path"] = str(target)
        sheets = [Path(item) for item in record.get("contactSheets", []) if Path(item).is_file()]
        if sheets:
            shutil.copy2(sheets[0], paths["qa"] / "hyperframes_contact_sheet.jpg")
        export_preview_cover(job_path, paths, record)
    save_json(paths["qa"] / SNAPSHOT_REPORT, record)
    _raise_for_result(result, payload)
    return record


def studio_state_path(job, version):
    job_path = resolve_job(job)
    return version_paths(job_path, version)["work"] / STUDIO_STATE


def preview(job, version, *, port=None):
    """启动当前 composition 的后台 Studio，不打开浏览器，并持久化连接信息。"""
    job_path, paths, composition = _version_context(job, version)
    check_execution(job_path, paths["version"])
    plan = load_json(paths["work"] / "plan.json")
    arguments = ["preview", "--background", "--no-open", "--json"]
    if port is not None:
        arguments += ["--port", str(port)]
    result = run_hyperframes(arguments, composition)
    payload = _json_result(result)
    _raise_for_result(result, payload)
    record = _operation_record(payload, job_path, paths, composition)
    record["composition_fingerprint"] = plan["composition_fingerprint"]
    record["spec_fingerprint"] = plan["spec_fingerprint"]
    record["running"] = bool(record.get("ready", True)) and record.get("state") in {"started", "running", None}
    record["state"] = "running" if record["running"] else "stopped"
    save_json(paths["work"] / STUDIO_STATE, record)
    if plan.get("format") == "hyperframes":
        from make_publish import export_publish
        export_publish(job_path, paths["version"])
    return record


def preview_status(job, version):
    """只查询当前 composition 对应的 Studio。"""
    job_path, paths, composition = _version_context(job, version)
    result = run_hyperframes(["preview", "--status", "--json"], composition)
    payload = _json_result(result)
    _raise_for_result(result, payload)
    state_path = paths["work"] / STUDIO_STATE
    previous = load_json(state_path) if state_path.exists() else {}
    record = {**previous, **_operation_record(payload, job_path, paths, composition)}
    operation = payload.get("result") if isinstance(payload.get("result"), dict) else payload
    running = bool(operation.get("running", operation.get("state", operation.get("status")) == "running"))
    record["running"] = running
    record["state"] = "running" if running else "stopped"
    save_json(state_path, record)
    return record


def stop_preview(job, version):
    """通过当前 composition 的工作目录停止它自己的预览，不操作其他项目或进程。"""
    job_path, paths, composition = _version_context(job, version)
    result = run_hyperframes(["preview", "--stop", "--json"], composition)
    payload = _json_result(result)
    _raise_for_result(result, payload, gate_ok=False)
    state_path = paths["work"] / STUDIO_STATE
    previous = load_json(state_path) if state_path.exists() else {}
    record = {**previous, **_operation_record(payload, job_path, paths, composition)}
    record["running"] = False
    record["state"] = "stopped"
    save_json(state_path, record)
    return record


def output_name(plan):
    """仅从已确认标题生成安全的 MP4 文件名。"""
    title = str(plan.get("title") or "").strip() or "成片"
    stem = slugify(title, 60)
    stem = "".join(char for char in stem if ord(char) >= 32).strip(". ")
    if not stem:
        stem = "成片"
    if _WINDOWS_RESERVED.fullmatch(stem):
        stem = "_" + stem
    return stem + ".mp4"


def render(job, version, *, workers=1):
    """校验已确认计划后本地渲染；临时文件成功后才原子替换目标。"""
    if isinstance(workers, bool) or not isinstance(workers, int) or workers < 1:
        raise ValueError("workers 必须是大于等于 1 的整数")
    job_path, paths, composition = _version_context(job, version)
    plan_path = paths["work"] / "plan.json"
    plan = load_json(plan_path)
    check_execution(job_path, version)
    if plan.get("format") == "hyperframes":
        check_preview_artifacts(job_path, version)
    paths["output"].mkdir(parents=True, exist_ok=True)
    cleanup_render_transactions(paths["output"])
    target = paths["output"] / output_name(plan)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{target.stem}.", suffix=".tmp.mp4", dir=str(paths["output"])
    )
    os.close(descriptor)
    temporary = Path(temporary_name)
    arguments = [
        "render", "--workers", str(workers), "--no-browser-gpu", "--strict",
        "--output", str(temporary),
    ]
    try:
        result = run_hyperframes(arguments, composition)
        if result.returncode != 0:
            detail = (result.stderr or result.stdout or "").strip()
            if len(detail) > 2000:
                detail = detail[-2000:]
            raise HyperFramesError(
                f"HyperFrames 渲染失败（退出码 {result.returncode}）" + (f": {detail}" if detail else ""),
                returncode=result.returncode,
            )
        if not temporary.is_file() or temporary.stat().st_size <= 0:
            raise HyperFramesError("HyperFrames 渲染结束但没有生成非空视频", returncode=result.returncode)
        os.replace(temporary, target)
    finally:
        if temporary.exists():
            temporary.unlink()
        cleanup_render_transactions(paths["output"])
    record = _record({"ok": True, "output": str(target)}, job_path, paths, composition)
    save_json(paths["qa"] / RENDER_REPORT, record)
    if plan.get("format") == "hyperframes":
        export_formal_cover(job_path, paths, plan, target)
        from make_publish import export_publish
        export_publish(job_path, paths["version"])
        (paths["work"] / "render_command.txt").write_text(
            f'.venv\\Scripts\\python.exe tools\\hyperframes_pipeline.py render --job "{job_path.name}" '
            f'--version "{paths["version"]}" --workers {workers}\n', encoding="utf-8")
    return record


def _positive_int(value):
    parsed = int(value)
    if parsed < 1:
        raise argparse.ArgumentTypeError("必须是大于等于 1 的整数")
    return parsed


def build_parser():
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)

    doctor_parser = subparsers.add_parser("doctor", help="诊断本地 HyperFrames 运行环境")
    doctor_parser.add_argument("--job")
    doctor_parser.add_argument("--version", default="v001")

    def version_parser(name, help_text):
        command = subparsers.add_parser(name, help=help_text)
        command.add_argument("--job", required=True)
        command.add_argument("--version", default="v001")
        return command

    check_parser = version_parser("check", "检查当前版本 composition")
    check_parser.add_argument("--at")
    check_parser.add_argument("--samples", type=_positive_int)
    check_parser.add_argument("--timeout", type=_positive_int)

    snapshot_parser = version_parser("snapshot", "抓取当前版本复查帧")
    snapshot_parser.add_argument("--at")
    snapshot_parser.add_argument("--frames", type=_positive_int)
    snapshot_parser.add_argument("--range", dest="time_range")
    snapshot_parser.add_argument("--composition", dest="composition_id")

    preview_parser = version_parser("preview", "后台启动当前版本 Studio")
    preview_parser.add_argument("--port", type=_positive_int)
    version_parser("preview-status", "查询当前版本 Studio 状态")
    version_parser("stop-preview", "只停止当前版本 Studio")

    render_parser = version_parser("render", "按已确认 plan 渲染当前版本")
    render_parser.add_argument("--workers", type=_positive_int, default=1)
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        if args.command == "doctor":
            result = doctor(args.job, args.version)
        elif args.command == "check":
            result = check(args.job, args.version, at=args.at, samples=args.samples, timeout=args.timeout)
        elif args.command == "snapshot":
            result = snapshot(
                args.job, args.version, at=args.at, frames=args.frames,
                time_range=args.time_range, composition_id=args.composition_id,
            )
        elif args.command == "preview":
            result = preview(args.job, args.version, port=args.port)
        elif args.command == "preview-status":
            result = preview_status(args.job, args.version)
        elif args.command == "stop-preview":
            result = stop_preview(args.job, args.version)
        else:
            result = render(args.job, args.version, workers=args.workers)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    except (HyperFramesError, OSError, ValueError, KeyError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False), file=os.sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
