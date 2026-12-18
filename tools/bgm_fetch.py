"""按任务搜索、登记并采用 Incompetech CC BY BGM；搜索需要用户明确联网授权。"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
from pathlib import Path
from urllib.parse import quote
from urllib.request import Request, urlopen

from common import LIBRARY_DIR, file_fingerprint, ffprobe_path, load_brief, load_json, resolve_job, save_json, shanghai_now

CATALOG_URL = "https://incompetech.com/music/royalty-free/pieces.json"
DOWNLOAD_BASE = "https://incompetech.com/music/royalty-free/mp3-royaltyfree/"
BGM_ROOT = LIBRARY_DIR / "bgm"
TRACK_DIR = BGM_ROOT / "tracks"
INDEX_FILE = BGM_ROOT / "index.json"
USER_AGENT = "SelfMediaAgent/3.0"
ATTRIBUTION = {
    "composer": "Kevin MacLeod", "composer_url": "https://incompetech.com/",
    "license": "CC-BY-4.0", "license_url": "https://creativecommons.org/licenses/by/4.0/",
}
FEEL_SYNONYMS = {
    "romantic": ["romantic", "love", "calm", "relaxed", "warm", "dream"],
    "warm": ["warm", "bright", "cozy"], "calm": ["calm", "relaxed", "peaceful", "soothing"],
    "acoustic": ["acoustic", "guitar"], "energetic": ["driving", "grooving", "intense", "epic", "uptempo"],
    "epic": ["epic", "intense", "driving"], "upbeat": ["upbeat", "bright", "bouncy", "driving", "grooving"],
    "sad": ["somber", "dark", "melancholy", "eerie"], "funny": ["humorous", "bouncy", "quirky"],
}


def safe_name(value):
    return re.sub(r"\s+", "_", re.sub(r'[\\/:*?"<>|]+', "_", value or "unknown"))[:80]


def load_catalog():
    with urlopen(Request(CATALOG_URL, headers={"User-Agent": USER_AGENT}), timeout=60) as response:
        data = json.loads(response.read().decode("utf-8"))
    return data.get("pieces", []) if isinstance(data, dict) else data


def search_catalog(query_words, items):
    scored = []
    for item in items:
        fields = " ".join(str(item.get(key) or "").lower() for key in ["title", "description", "genre", "instruments"])
        feel = str(item.get("feel") or "").lower()
        score = sum(1 for word in query_words if word in fields)
        score += sum(2 for word in query_words if any(syn in feel for syn in FEEL_SYNONYMS.get(word, [word])))
        if score:
            scored.append((score, item))
    scored.sort(key=lambda pair: -pair[0])
    return [item for _, item in scored]


def download_mp3(url, output):
    output.parent.mkdir(parents=True, exist_ok=True)
    with urlopen(Request(url, headers={"User-Agent": USER_AGENT}), timeout=90) as response, output.open("wb") as target:
        while block := response.read(1024 * 1024):
            target.write(block)


def probe_duration(path):
    result = subprocess.run(
        [ffprobe_path(), "-v", "error", "-show_entries", "format=duration", "-of", "json", str(path)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    if result.returncode:
        return 0.0
    return float(json.loads(result.stdout or "{}").get("format", {}).get("duration", 0.0))


def _registry(job):
    return job / "work/audio/candidates.json"


def download_candidates(query, count, job):
    if job is None:
        raise ValueError("BGM搜索必须显式提供 --job")
    if not 1 <= count <= 5:
        raise ValueError("单次BGM搜索数量必须在1到5首之间")
    brief = load_brief(job)
    if not brief.get("bgm_search_allowed", False):
        raise ValueError("用户尚未授权联网搜索BGM")
    record_path = job / "work/audio/search.json"
    if record_path.exists():
        raise ValueError("每个任务最多执行一次BGM联网搜索")
    query_words = [word.lower() for word in re.findall(r"[a-z0-9]+", query, re.I)]
    if not query_words:
        raise ValueError("当前目录只支持英文情绪或体裁关键词")
    ranked = search_catalog(query_words, load_catalog())
    if not ranked:
        raise ValueError(f"没有找到匹配「{query}」的音乐")
    candidate_dir = job / "work/audio/candidates"
    results = []
    for item in ranked:
        if len(results) >= count:
            break
        title = item.get("title") or "unknown"
        filename = str(item.get("filename") or f"{safe_name(title)}.mp3").strip()
        if not filename.lower().endswith(".mp3"):
            filename += ".mp3"
        candidate_name = safe_name(Path(filename).stem)
        target = candidate_dir / f"{candidate_name}.mp3"
        try:
            download_mp3(DOWNLOAD_BASE + quote(filename), target)
            duration = probe_duration(target)
            if duration <= 0:
                raise ValueError("FFprobe校验失败")
        except Exception as exc:
            if target.exists():
                target.unlink()
            print(f"[跳过] {title}: {exc}")
            continue
        result = {
            "name": candidate_name, "id": item.get("uuid"), "title": title,
            "creator": ATTRIBUTION["composer"], "file": target.relative_to(job).as_posix(),
            "fingerprint": file_fingerprint(target), "query": query,
            "license": ATTRIBUTION["license"], "license_url": ATTRIBUTION["license_url"],
            "source_page": DOWNLOAD_BASE + quote(filename), "composer_url": ATTRIBUTION["composer_url"],
            "genre": item.get("genre"), "feel": item.get("feel"), "bpm": item.get("bpm"),
            "instruments": item.get("instruments"), "duration": duration,
            "downloaded_at": shanghai_now().isoformat(timespec="seconds"),
            "attribution": f"{title} by Kevin MacLeod — CC BY 4.0 — https://incompetech.com/",
        }
        results.append(result)
        print(f"[候选] {title} → {target}")
    if not results:
        raise ValueError("搜索结果下载或校验全部失败，不能自动凑一首")
    registry = {"schema_version": 1, "job_id": job.name, "query": query, "results": results}
    save_json(_registry(job), registry)
    save_json(record_path, {"searched_at": shanghai_now().isoformat(timespec="seconds"), **registry})
    return results


def _update_index(entry):
    TRACK_DIR.mkdir(parents=True, exist_ok=True)
    tracks = load_json(INDEX_FILE).get("tracks", []) if INDEX_FILE.exists() else []
    tracks = [item for item in tracks if item.get("id") != entry.get("id") and item.get("file") != entry.get("file")]
    tracks.append(entry)
    save_json(INDEX_FILE, {"schema_version": 1, "tracks": tracks})


def adopt_candidate(name, job):
    if job is None:
        raise ValueError("adopt必须显式提供 --job")
    path = _registry(job)
    if not path.exists():
        raise ValueError("当前任务没有已登记的BGM候选")
    registry = load_json(path)
    choices = [item for item in registry.get("results", [])
               if name in {item.get("name"), item.get("id"), item.get("title")}]
    if len(choices) != 1:
        raise ValueError("未知或不唯一的候选名称")
    item = choices[0]
    source = (job / item["file"]).resolve()
    candidate_root = (job / "work/audio/candidates").resolve()
    if not source.is_relative_to(candidate_root) or not source.is_file():
        raise ValueError("候选文件未登记或路径越界")
    if file_fingerprint(source) != item.get("fingerprint"):
        raise ValueError("候选文件指纹已变化，不能采用")
    TRACK_DIR.mkdir(parents=True, exist_ok=True)
    target = (TRACK_DIR / f"{safe_name(item['name'])}.mp3").resolve()
    if not target.is_relative_to(TRACK_DIR.resolve()):
        raise ValueError("正式曲库路径越界")
    shutil.copy2(source, target)
    adopted = dict(item)
    adopted.update({
        "file": target.relative_to(LIBRARY_DIR.parent).as_posix(),
        "fingerprint": file_fingerprint(target),
        "adopted_from_job": job.name,
        "adopted_at": shanghai_now().isoformat(timespec="seconds"),
        "manifest_attribution": item["attribution"],
    })
    _update_index(adopted)
    save_json(job / "work/audio/adopted.json", adopted)
    return adopted


def validate_plan_bgm(job, plan):
    contract = plan.get("audio_contract")
    if contract is not None:
        bgm = contract["bgm"]
        if not bgm["enabled"]:
            return
        path_value = bgm["asset"]
        expected_fingerprint = bgm["fingerprint"]
        expected_license = bgm["license"]
        expected_attribution = bgm["attribution"]
    else:
        audio = plan.get("audio") or {}
        if not audio.get("path"):
            return
        path_value = audio["path"]
        expected_fingerprint = None
        expected_license = audio.get("license")
        expected_attribution = audio.get("attribution")
    from common import ROOT, resolve_source
    actual = resolve_source(path_value, job)
    tracks = load_json(INDEX_FILE).get("tracks", []) if INDEX_FILE.exists() else []
    entry = next((item for item in tracks
                  if (ROOT / item.get("file", "")).resolve() == actual.resolve()), None)
    actual_fingerprint = file_fingerprint(actual) if actual.is_file() else None
    if not entry or actual_fingerprint != entry.get("fingerprint"):
        raise ValueError("执行BGM不是已采用且指纹有效的正式曲库条目")
    if expected_fingerprint is not None and expected_fingerprint != actual_fingerprint:
        raise ValueError("声音合同中的BGM指纹与正式曲库不一致")
    attribution = entry.get("manifest_attribution", entry.get("attribution"))
    if expected_license != entry.get("license") or expected_attribution != attribution:
        raise ValueError("执行BGM许可证或署名未从已采用条目完整进入声音合同")

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("query", nargs="?", help="英文音乐情绪/风格")
    parser.add_argument("--count", type=int, default=5)
    parser.add_argument("--job", required=True)
    parser.add_argument("--adopt", metavar="NAME")
    args = parser.parse_args()
    job = resolve_job(args.job)
    if args.adopt:
        if args.query:
            parser.error("--adopt 与搜索词不能同时使用")
        item = adopt_candidate(args.adopt, job)
        print(f"[已采用] {item['title']} → {item['file']}")
    else:
        if not args.query:
            parser.error("搜索时必须提供 query")
        results = download_candidates(args.query, args.count, job)
        print(f"[完成] {len(results)} 首候选；选定后运行 --adopt")


if __name__ == "__main__":
    main()

