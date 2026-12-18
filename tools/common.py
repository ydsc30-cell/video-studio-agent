"""项目共享函数：任务目录、素材指纹、缓存、配置与路径解析。"""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

os.environ.setdefault("PYTHONDONTWRITEBYTECODE", "1")
sys.dont_write_bytecode = True

ROOT = Path(__file__).resolve().parent.parent
TOOLS_DIR = ROOT / "tools"
JOBS_DIR = ROOT / "jobs"
CACHE_DIR = ROOT / "cache" / "media"
LIBRARY_DIR = ROOT / "library"
JOB_ID_RE = re.compile(r"^\d{4}-\d{2}-\d{2}-.+$")
INVALID_WINDOWS_CHARS = re.compile(r'[\\/:*?"<>|]+')
MEDIA_EXTENSIONS = {
    ".mp4", ".mov", ".mkv", ".avi", ".flv", ".webm", ".m4v",
    ".jpg", ".jpeg", ".png", ".webp", ".bmp", ".wav", ".mp3", ".m4a", ".aac",
}
SHANGHAI_TZ = timezone(timedelta(hours=8), name="Asia/Shanghai")


def shanghai_now():
    """不依赖 Windows 外部 tzdata 的上海时间。"""
    return datetime.now(SHANGHAI_TZ)


def validate_output_spec(spec):
    """尺寸属于单个任务；比例以宽:高表示。"""
    width, height = spec.get("width"), spec.get("height")
    if any(type(value) is not int or value < 2 or value % 2 for value in (width, height)):
        raise ValueError("输出宽高必须是大于等于2的偶数像素")
    ratio = spec.get("aspect_ratio", "")
    if not isinstance(ratio, str) or not re.fullmatch(r"[1-9]\d*:[1-9]\d*", ratio):
        raise ValueError("画面比例须为宽:高，例如9:16")
    rw, rh = map(int, ratio.split(":"))
    if width * rh != height * rw:
        raise ValueError("分辨率与画面比例不一致，请明确用户希望的尺寸/比例")
    return spec


def load_config(job=None):
    with open(TOOLS_DIR / "config.json", "r", encoding="utf-8") as f:
        config = json.load(f)
    if job:
        spec = load_brief(job).get("output_spec")
        if spec is not None:
            validate_output_spec(spec)
            config["output_width"], config["output_height"] = spec["width"], spec["height"]
    return config


def save_json(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def load_json(path):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def validate_document(data, schema_name: str):
    """按 schemas/<name>.schema.json 校验，并返回原数据。"""
    try:
        from jsonschema import Draft202012Validator, FormatChecker
    except ImportError as exc:
        raise RuntimeError("缺少 jsonschema；请按 tools/requirements-lock.txt 安装依赖") from exc
    schema_path = ROOT / "schemas" / f"{schema_name}.schema.json"
    schema = load_json(schema_path)
    # 仅从项目 schemas 解析共享创作契约，不联网获取 schema。
    from referencing import Registry, Resource
    resources = []
    for path in (ROOT / "schemas").glob("*.schema.json"):
        local = load_json(path)
        local["$id"] = path.as_uri()
        resources.append((path.as_uri(), Resource.from_contents(local)))
    schema["$id"] = schema_path.as_uri()
    validator = Draft202012Validator(schema, registry=Registry().with_resources(resources), format_checker=FormatChecker())
    errors = sorted(validator.iter_errors(data), key=lambda error: list(error.absolute_path))
    if errors:
        messages = []
        for error in errors[:20]:
            location = ".".join(str(part) for part in error.absolute_path) or "$"
            messages.append(f"{location}: {error.message}")
        raise ValueError(f"{schema_name} Schema 校验失败:\n- " + "\n- ".join(messages))
    return data


def ffmpeg_path():
    env = os.environ.get("FFMPEG_BIN")
    if env:
        p = Path(env) / "ffmpeg.exe"
        if p.exists():
            return str(p)
    local = TOOLS_DIR / "bin" / "ffmpeg.exe"
    return str(local) if local.exists() else "ffmpeg"


def ffprobe_path():
    env = os.environ.get("FFMPEG_BIN")
    if env:
        p = Path(env) / "ffprobe.exe"
        if p.exists():
            return str(p)
    local = TOOLS_DIR / "bin" / "ffprobe.exe"
    return str(local) if local.exists() else "ffprobe"


def venv_python():
    p = ROOT / ".venv" / "Scripts" / "python.exe"
    return str(p) if p.exists() else "python"


def sanitize_topic(topic: str) -> str:
    topic = INVALID_WINDOWS_CHARS.sub("-", (topic or "").strip())
    topic = re.sub(r"\s+", "-", topic)
    topic = re.sub(r"-+", "-", topic).strip("-. ")
    if not topic:
        raise ValueError("主题不能为空")
    return topic[:60]


def make_job_id(topic: str, date_text: str | None = None) -> str:
    date_text = date_text or shanghai_now().strftime("%Y-%m-%d")
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date_text):
        raise ValueError("日期必须使用 yyyy-mm-dd")
    return f"{date_text}-{sanitize_topic(topic)}"


def _inside(path: Path, parent: Path) -> bool:
    try:
        path.resolve().relative_to(parent.resolve())
        return True
    except ValueError:
        return False


def resolve_job(job: str | Path, must_exist: bool = True) -> Path:
    raw = Path(job)
    if raw.is_absolute():
        result = raw
    elif raw.parts and raw.parts[0].lower() == "jobs":
        result = ROOT / raw
    else:
        result = JOBS_DIR / raw
    result = result.resolve()
    if not _inside(result, JOBS_DIR):
        raise ValueError(f"任务目录必须位于 {JOBS_DIR}")
    if not JOB_ID_RE.match(result.name):
        raise ValueError("任务目录名必须为 yyyy-mm-dd-主题")
    if must_exist and not result.exists():
        raise FileNotFoundError(f"任务不存在: {result}")
    return result


def create_job(topic: str, date_text: str | None = None, resume: bool = False) -> Path:
    job_id = make_job_id(topic, date_text)
    job = resolve_job(job_id, must_exist=False)
    if job.exists() and not resume:
        raise FileExistsError(f"任务已存在: {job_id}；如需继续请使用 --resume")
    for p in [job / "input", job / "work" / "versions", job / "output"]:
        p.mkdir(parents=True, exist_ok=True)
    brief = job / "brief.json"
    if not brief.exists():
        config = load_config()
        width, height = config["output_width"], config["output_height"]
        divisor = math.gcd(width, height)
        save_json(brief, {
            "schema_version": 1,
            "job_id": job_id,
            "created_at": shanghai_now().isoformat(timespec="seconds"),
            "topic": sanitize_topic(topic),
            "platform": ["抖音", "TikTok"],
            "scene": "",
            "style": [],
            "requested_versions": 1,
            "target_duration_sec": [8, 15],
            "audio_policy": "optional",
            "reference_policy": "analysis_only",
            "reference_learning": {"mode": "optional", "required": False, "search_allowed": False},
            "intake_mode": "autonomous",
            "workflow_mode": "creative",
            "routing_reason": "默认进入需要导演判断的创意流程",
            "creative_authority": "llm",
            "user_direction": {
                "provided": False,
                "raw_text": "",
                "hard_requirements": [],
                "preferences": [],
            },
            "user_constraints": {"must_use": [], "must_avoid": [], "other": []},
            "inference_sources": ["system_default"],
            "blocking_questions": [],
            "output_format": "video",
            "output_spec": {"width": width, "height": height, "aspect_ratio": f"{width // divisor}:{height // divisor}"},
            "bgm_requested": False,
            "bgm_search_allowed": False,
            "preserve_original_audio": True,
            "quality_enhancement_requested": False,
            "visual_preferences": {"mode": "none", "settings": {"mode": "none"}},
            "status": "awaiting_materials",
        })
    if not (job / "work" / "sources.json").exists():
        save_json(job / "work" / "sources.json", {"schema_version": 1, "job_id": job_id, "sources": []})
    if not (job / "work" / "history.json").exists():
        save_json(job / "work" / "history.json", {"schema_version": 1, "job_id": job_id, "versions": []})
    if not (job / "work" / "reference_sources.json").exists():
        from reference_analysis import empty_sources
        save_json(job / "work" / "reference_sources.json", empty_sources(job))
    validate_document(load_json(brief), "brief")
    validate_document(load_json(job / "work" / "sources.json"), "sources")
    validate_document(load_json(job / "work" / "history.json"), "history")
    return job


def normalize_version(version: str | int) -> str:
    if isinstance(version, int) or str(version).isdigit():
        return f"v{int(version):03d}"
    value = str(version).lower()
    if re.fullmatch(r"v\d{3}", value):
        return value
    raise ValueError("版本必须为数字或 v001 形式")


def slugify(text, limit: int = 20) -> str:
    """概括描述转目录/文件名片段：去 Windows 非法字符，空白转短横线。"""
    text = INVALID_WINDOWS_CHARS.sub("", str(text or "").strip())
    text = re.sub(r"\s+", "-", text)
    return text[:limit] or "未命名"


def resolve_version_name(job: Path, version: str | int, slug: str | None = None) -> str:
    """版本目录名：vNNN-简短描述。已存在时按 vNNN 前缀解析，兼容无后缀旧目录。"""
    version = normalize_version(version)
    matches = set()
    for parent in [job / "work" / "versions", job / "output"]:
        if parent.exists():
            for p in parent.iterdir():
                if p.is_dir() and (p.name == version or p.name.startswith(version + "-")):
                    matches.add(p.name)
    if len(matches) > 1:
        raise ValueError(f"版本 {version} 存在多个目录: {sorted(matches)}")
    if matches:
        return matches.pop()
    return f"{version}-{slugify(slug)}" if slug else version


def version_paths(job: Path, version: str | int, slug: str | None = None):
    version = normalize_version(version)
    name = resolve_version_name(job, version, slug)
    return {
        "version": version,
        "name": name,
        "work": job / "work" / "versions" / name,
        "qa": job / "work" / "versions" / name / "qa",
        "output": job / "output" / name,
    }


def find_output_video(output_dir: Path) -> Path | None:
    videos = sorted(output_dir.glob("*.mp4"))
    if len(videos) > 1:
        raise ValueError(f"{output_dir} 存在多个 mp4: {[v.name for v in videos]}")
    return videos[0] if videos else None


def file_fingerprint(path: str | Path):
    path = Path(path)
    size = path.stat().st_size
    h = hashlib.sha256()
    if size <= 8 * 1024 * 1024:
        mode = "sha256-full"
        with open(path, "rb") as f:
            for block in iter(lambda: f.read(1024 * 1024), b""):
                h.update(block)
    else:
        mode = "sha256-head-tail-4m"
        with open(path, "rb") as f:
            h.update(f.read(4 * 1024 * 1024))
            f.seek(max(0, size - 4 * 1024 * 1024))
            h.update(f.read(4 * 1024 * 1024))
        h.update(str(size).encode("ascii"))
    return {"algorithm": mode, "sha256": h.hexdigest(), "size": size}


def source_record(path: str | Path, job: Path | None = None):
    path = Path(path).resolve()
    fp = file_fingerprint(path)
    rel = str(path)
    if job and _inside(path, job):
        rel = path.relative_to(job).as_posix()
    return {
        "asset_id": fp["sha256"][:16],
        "path": rel,
        "name": path.name,
        "size": fp["size"],
        "mtime": path.stat().st_mtime,
        "fingerprint": fp,
    }


def media_signature(path):
    return source_record(path)


def config_digest(value) -> str:
    raw = json.dumps(value or {}, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def cache_descriptor(source_path, step: str, step_config=None, step_version: str = "1"):
    return {
        "step": step,
        "step_version": str(step_version),
        "config_digest": config_digest(step_config),
        "source": source_record(source_path),
    }


def signature_matches(meta_file, source_path, step=None, step_config=None, step_version="1"):
    meta_file = Path(meta_file)
    if not meta_file.exists():
        return False
    try:
        meta = load_json(meta_file)
        current = cache_descriptor(source_path, step or "legacy", step_config, step_version)
        cached = meta.get("cache")
        if not cached:
            return False
        return (
            cached.get("step") == current["step"]
            and cached.get("step_version") == current["step_version"]
            and cached.get("config_digest") == current["config_digest"]
            and cached.get("source", {}).get("asset_id") == current["source"]["asset_id"]
        )
    except (OSError, ValueError, json.JSONDecodeError):
        return False


def analysis_dir(source_path):
    rec = source_record(source_path)
    d = CACHE_DIR / rec["asset_id"]
    d.mkdir(parents=True, exist_ok=True)
    return d


def refresh_job_sources(job: str | Path):
    job = resolve_job(job)
    files = sorted(
        p for p in (job / "input").rglob("*")
        if p.is_file() and p.name != ".gitkeep" and p.suffix.lower() in MEDIA_EXTENSIONS
    )
    data = {
        "schema_version": 1,
        "job_id": job.name,
        "sources": [source_record(p, job) for p in files],
    }
    save_json(job / "work" / "sources.json", data)
    validate_document(data, "sources")
    return data


def load_job_sources(job: str | Path):
    job = resolve_job(job)
    path = job / "work" / "sources.json"
    return load_json(path) if path.exists() else refresh_job_sources(job)


def resolve_source(value: str | Path, job: Path | None = None) -> Path:
    value = Path(value)
    if value.is_absolute():
        result = value
    elif job:
        candidates = [job / value, job / "input" / value, ROOT / value]
        result = next((p for p in candidates if p.exists()), candidates[0])
    else:
        result = ROOT / value if (ROOT / value).exists() else value
    return result.resolve()


def source_for_asset(job: str | Path, asset_id: str) -> Path:
    job = resolve_job(job)
    for item in load_job_sources(job).get("sources", []):
        if item.get("asset_id") == asset_id:
            return resolve_source(item["path"], job)
    raise KeyError(f"任务 {job.name} 中不存在 asset_id={asset_id}")


def job_input_files(job: str | Path, extensions=None):
    job = resolve_job(job)
    allowed = {e.lower() for e in extensions} if extensions else MEDIA_EXTENSIONS
    return sorted(p for p in (job / "input").rglob("*") if p.is_file() and p.suffix.lower() in allowed)


def load_brief(job: str | Path):
    job = resolve_job(job)
    return load_json(job / "brief.json")


def fmt_time(seconds):
    seconds = max(0.0, float(seconds))
    h = int(seconds // 3600)
    m = int((seconds % 3600) // 60)
    s = seconds % 60
    return f"{h:02d}:{m:02d}:{s:06.3f}" if h else f"{m:02d}:{s:06.3f}"


def ass_time(seconds):
    seconds = max(0.0, float(seconds))
    h = int(seconds // 3600)
    m = int((seconds % 3600) // 60)
    s = seconds % 60
    return f"{h}:{m:02d}:{s:05.2f}"

