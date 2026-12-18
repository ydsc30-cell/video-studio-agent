"""在用户明确选择配音后生成任务内配音资产与可选字幕。"""
from __future__ import annotations

import argparse
import asyncio
import difflib
import hashlib
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

from common import ROOT, ffmpeg_path, file_fingerprint, load_json, resolve_job, resolve_source, save_json
from openvoice_voice import OPENVOICE, PROFILE, VOICE_ID

OPENVOICE_NAME = "我的音色（OpenVoice V2）"


VOICES = (
    {"id": "zh-CN-XiaoxiaoNeural", "name": "晓晓", "description": "温暖自然女声"},
    {"id": "zh-CN-XiaoyiNeural", "name": "晓伊", "description": "活泼明亮女声"},
    {"id": "zh-CN-YunxiNeural", "name": "云希", "description": "阳光自然男声"},
    {"id": "zh-CN-YunyangNeural", "name": "云扬", "description": "稳重专业男声"},
    {"id": "zh-CN-YunjianNeural", "name": "云健", "description": "有力热情男声"},
    {"id": "zh-CN-YunxiaNeural", "name": "云夏", "description": "年轻可爱男声"},
)
VOICE_BY_ID = {item["id"]: item for item in VOICES}


def list_voices(include_clones=False):
    """返回稳定、简短的可选音色；不依赖联网查询。"""
    voices = [dict(item) for item in VOICES]
    if include_clones and PROFILE.is_file():
        voices.append({"id": VOICE_ID, "name": OPENVOICE_NAME, "description": "复用已保存的音色"})
    return voices


def _srt_seconds(value):
    match = re.fullmatch(r"(\d{2}):(\d{2}):(\d{2})[,.](\d{3})", value.strip())
    if not match:
        raise ValueError(f"无效SRT时间码: {value}")
    hours, minutes, seconds, millis = map(int, match.groups())
    return hours * 3600 + minutes * 60 + seconds + millis / 1000


def parse_srt(path):
    """把本工具生成的 SRT 转成渲染器可直接使用的字幕提示。"""
    text = Path(path).read_text(encoding="utf-8-sig")
    cues = []
    pattern = re.compile(
        r"(?:^|\n)\d+\s*\n"
        r"(\d{2}:\d{2}:\d{2}[,.]\d{3})\s*-->\s*(\d{2}:\d{2}:\d{2}[,.]\d{3})\s*\n"
        r"(.*?)(?=\n{2,}|\Z)",
        re.S,
    )
    for match in pattern.finditer(text.replace("\r\n", "\n")):
        body = " ".join(line.strip() for line in match.group(3).splitlines() if line.strip())
        if body:
            cues.append({
                "start": _srt_seconds(match.group(1).replace(",", ".")),
                "end": _srt_seconds(match.group(2).replace(",", ".")),
                "text": body,
                "position": "bottom_safe",
                "keywords": [],
            })
    return cues


def voiceover_cues(plan, job=None):
    voiceover = (plan.get("audio_contract") or {}).get("voiceover")
    if not voiceover or not voiceover["subtitles"]:
        return []
    path = resolve_source(voiceover["subtitle_asset"], job)
    if not path.is_file():
        raise ValueError(f"配音字幕不存在: {path}")
    if file_fingerprint(path) != voiceover["subtitle_fingerprint"]:
        raise ValueError("配音字幕指纹已变化")
    cues = parse_srt(path)
    if voiceover.get("subtitle_background") == "black":
        for cue in cues:
            cue["background"] = "black"
    # 合同显式登记的口播重点词：每条字幕只高亮实际命中的词，沿用视频字幕同一高亮引擎。
    keywords = [kw for kw in voiceover.get("subtitle_keywords") or [] if kw]
    if keywords:
        for cue in cues:
            cue["keywords"] = [kw for kw in keywords
                               if re.search(re.escape(kw), cue["text"], re.IGNORECASE)][:3]
    return cues


def _write_srt(path, cues):
    def stamp(seconds):
        ms = round(seconds * 1000)
        return f"{ms//3600000:02}:{ms//60000%60:02}:{ms//1000%60:02},{ms%1000:03}"

    blocks = [f"{index}\n{stamp(start)} --> {stamp(end)}\n{text}"
              for index, (start, end, text) in enumerate(cues, 1)]
    path.write_text("\n\n".join(blocks) + "\n", encoding="utf-8")


def revise_recorded_voiceover(job, voice, rate, end_with_voiceover, subtitle_background):
    """Create a local derivative of an approved voice track and keep its subtitles synchronized."""
    from render import probe_audio_duration

    plan = {"audio_contract": {"voiceover": voice}}
    cues = voiceover_cues(plan, job)
    if voice["subtitles"] and not cues:
        raise ValueError("现有口播字幕缺少可同步的时间码")
    source = resolve_source(voice["asset"], job)
    if file_fingerprint(source) != voice["fingerprint"]:
        raise ValueError("原配音的文件指纹已变化")
    duration = probe_audio_duration(source)
    limit = duration
    if end_with_voiceover:
        silence = subprocess.run([ffmpeg_path(), "-nostdin", "-hide_banner", "-i", str(source),
                                  "-af", "silencedetect=n=-45dB:d=0.18", "-f", "null", "-"],
                                 capture_output=True, text=True, encoding="utf-8", errors="replace", check=True)
        starts = re.findall(r"silence_start:\s*([\d.]+)", silence.stderr)
        ends = re.findall(r"silence_end:\s*([\d.]+)", silence.stderr)
        if starts and ends and abs(float(ends[-1]) - duration) <= 0.1:
            last_caption = max((cue["end"] for cue in cues), default=0)
            limit = min(duration, max(last_caption, float(starts[-1])) + 0.05)

    updated = dict(voice)
    if subtitle_background:
        if not voice["subtitles"]:
            raise ValueError("请先启用口播字幕，再设置字幕黑底")
        updated["subtitle_background"] = subtitle_background
    if end_with_voiceover:
        updated["end_with_voiceover"] = True
    if rate == 1 and limit == duration:
        return updated

    key = hashlib.sha256(json.dumps([voice, rate, limit], ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()[:16]
    home = job / "work/audio/voiceover"
    folder = home / f"edit-{key}"
    with tempfile.TemporaryDirectory(prefix="voice-edit-", dir=home) as temporary:
        stage = Path(temporary)
        output = stage / "voiceover.wav"
        subprocess.run([ffmpeg_path(), "-nostdin", "-v", "error", "-i", str(source), "-map", "0:a:0",
                        "-af", f"atrim=end={limit:.6f},asetpts=PTS-STARTPTS,atempo={rate:g}",
                        "-c:a", "pcm_s16le", str(output)], check=True)
        measured = probe_audio_duration(output)
        if measured <= 0:
            raise ValueError("无法读取调整后的配音时长")
        if cues:
            # atempo preserves the spoken order. Scale against the measured result to avoid accumulated drift.
            scaled = [(cue["start"] * measured / limit, min(cue["end"], limit) * measured / limit, cue["text"])
                      for cue in cues if cue["start"] < limit]
            _write_srt(stage / "voiceover.srt", scaled)
        folder.mkdir(exist_ok=True)
        for file in stage.iterdir():
            file.replace(folder / file.name)
    audio = folder / "voiceover.wav"
    updated.update(asset=audio.relative_to(job).as_posix(), fingerprint=file_fingerprint(audio),
                   duration_sec=round(measured, 3), playback_rate=round(voice.get("playback_rate", 1) * rate, 4))
    if cues:
        subtitle = folder / "voiceover.srt"
        updated.update(subtitle_asset=subtitle.relative_to(job).as_posix(), subtitle_fingerprint=file_fingerprint(subtitle))
    return updated


async def _edge_synthesize(text, voice, audio_path, subtitle_path=None):
    try:
        edge_tts = _edge_module()
    except ImportError as exc:
        raise RuntimeError("缺少 edge-tts；请按 tools/requirements-lock.txt 安装依赖") from exc
    communicator = edge_tts.Communicate(text, voice)
    submaker = edge_tts.SubMaker() if subtitle_path else None
    with open(audio_path, "wb") as audio_file:
        async for chunk in communicator.stream():
            if chunk["type"] == "audio":
                audio_file.write(chunk["data"])
            elif submaker is not None and chunk["type"] in {"WordBoundary", "SentenceBoundary"}:
                submaker.feed(chunk)
    if submaker is not None:
        Path(subtitle_path).write_text(submaker.get_srt(), encoding="utf-8")


def _edge_module():
    bundle = OPENVOICE / "edge"
    if bundle.is_dir() and str(bundle) not in sys.path:
        sys.path.insert(0, str(bundle))
    import edge_tts
    return edge_tts


async def _yunxi(text, path, progress=None):
    edge_tts = _edge_module()
    for delay in (0, 8, 20, 40):
        if delay:
            if progress:
                progress(f"Edge TTS 暂未返回完整底音，{delay} 秒后重试")
            await asyncio.sleep(delay)
        if progress:
            progress("正在通过 Edge TTS 生成口播底音")
        boundaries = []
        try:
            async with asyncio.timeout(120):
                with path.open("wb") as audio:
                    stream = edge_tts.Communicate(text, "zh-CN-YunxiNeural", rate="+2%", boundary="WordBoundary")
                    async for item in stream.stream():
                        if item["type"] == "audio":
                            audio.write(item["data"])
                        elif item["type"] == "WordBoundary":
                            boundaries.append(item)
            if boundaries and path.stat().st_size:
                return boundaries
        except Exception as exc:
            code = getattr(exc, "status", None)
            if code is not None and code not in {429, 500, 502, 503, 504}:
                raise ValueError(f"Edge TTS 返回 HTTP {code}，请稍后重试。") from None
    raise ValueError("Edge TTS 暂时未返回完整底音，请稍后重试。")


def _aligned_subtitles(text, boundaries, duration):
    phrases = re.findall(r"[^。！？；，、：\n]+[。！？；，、：]*|[。！？；，、：]+", text)
    lines = []
    for phrase in phrases:
        phrase = phrase.strip()
        if not phrase:
            continue
        # Keep English words together while breaking long captions at a readable width.
        parts = re.findall(r"[A-Za-z0-9]+(?:[.\-][A-Za-z0-9]+)*|[^A-Za-z0-9]", phrase)
        line = ""
        for part in parts:
            if len(line) + len(part) > 26 and line.strip() and part not in "。！？；，、：":
                lines.append(line.strip())
                line = ""
            line += part
        if line.strip():
            lines.append(line.strip())

    def normalize(value):
        return "".join(ch.lower() for ch in value if ch.isalnum())

    expected = "".join(normalize(line) for line in lines)
    seen, times = [], []
    for word in boundaries:
        value = normalize(word["text"])
        seen.append(value)
        start, length = word["offset"] / 1e7, word["duration"] / 1e7
        times.extend((start + length * k / len(value), start + length * (k + 1) / len(value))
                     for k in range(len(value)))
    blocks = difflib.SequenceMatcher(a=expected, b="".join(seen), autojunk=False).get_matching_blocks()
    mapping = {start + k: other + k for start, other, size in blocks for k in range(size)}
    if not expected or len(mapping) < len(expected) * .72:
        raise ValueError("口播返回的时间点与文案差异过大，无法生成可靠字幕。可统一数字或英文名称后重试。")

    cues, offset = [], 0
    for line in lines:
        stop = offset + len(normalize(line))
        span = [mapping[k] for k in range(offset, stop) if k in mapping]
        if not span:
            if cues and stop == offset:
                cues[-1][2] += line
            else:
                raise ValueError(f"这一段未找到可靠字幕时间点：{line[:32]}")
        else:
            cues.append([times[span[0]][0], min(duration, times[span[-1]][1] + .08), line])
        offset = stop
    for cue, following in zip(cues, cues[1:]):
        cue[1] = min(cue[1], following[0])

    def stamp(seconds):
        ms = round(seconds * 1000)
        return f"{ms//3600000:02}:{ms//60000%60:02}:{ms//1000%60:02},{ms%1000:03}"

    if any(round(end*1000) <= round(start*1000) for start, end, _ in cues):
        raise ValueError("字幕时间超出有效音轨。")
    return "\n\n".join(f"{index}\n{stamp(start)} --> {stamp(end)}\n{line}"
                      for index, (start, end, line) in enumerate(cues, 1)) + "\n"


def _openvoice_synthesize(text, _voice, audio_path, subtitle_path, *, progress=None):
    import wave
    folder = audio_path.parent
    base = folder / "base.mp3"
    converted = folder / "converted.wav"
    boundaries = asyncio.run(_yunxi(text, base, progress))
    if progress:
        progress("OpenVoice 正在本机转换音色")
    command = [sys.executable, "-B", str(ROOT / "tools/openvoice_voice.py"), "--source", str(base),
               "--profile", str(PROFILE), "--output", str(converted)]
    result = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=900)
    if result.returncode:
        raise ValueError("OpenVoice 本地转换失败：" + result.stderr.strip()[-800:])
    with wave.open(str(converted), "rb") as raw:
        duration = raw.getnframes() / raw.getframerate()
    if subtitle_path:
        if progress:
            progress("正在按实际朗读时间对齐口播字幕")
        subtitle_path.write_text(_aligned_subtitles(text, boundaries, duration), encoding="utf-8")
    subprocess.run([ffmpeg_path(), "-nostdin", "-v", "error", "-i", str(converted),
                    "-c:a", "libmp3lame", "-q:a", "2", str(audio_path)], check=True)


def _asset_contract(job, directory, voice, text, script_source, subtitles, duration):
    audio = directory / "voiceover.mp3"
    subtitle = directory / "voiceover.srt"
    return {
        "asset": audio.relative_to(job).as_posix(),
        "fingerprint": file_fingerprint(audio),
        "voice": voice,
        "voice_name": OPENVOICE_NAME if voice == VOICE_ID else VOICE_BY_ID[voice]["name"],
        "text": text,
        "script_source": script_source,
        "subtitles": bool(subtitles),
        "subtitle_asset": subtitle.relative_to(job).as_posix() if subtitles else None,
        "subtitle_fingerprint": file_fingerprint(subtitle) if subtitles else None,
        "volume": 1.0,
        "duration_sec": round(float(duration), 3),
    }


def generate_voiceover(job, voice, text, script_source, subtitles=False, synthesize=None, probe=None, *, progress=None):
    """生成一次并返回可复制进 audio_contract.voiceover 的确定性合同。"""
    job = resolve_job(job)
    from preproduction import check_confirmation
    approval = check_confirmation(job)
    selected = approval["selected_plan"]
    if selected["execution_mode"] == "static_image":
        raise ValueError("静态图片不支持配音；请改为图片动效视频")
    return prepare_voiceover(job, voice, text, script_source, subtitles,
                             synthesize=synthesize, probe=probe, maximum=selected["duration_sec"],
                             revision=approval["revision"], progress=progress)


def prepare_voiceover(job, voice, text, script_source, subtitles=False, *, synthesize=None,
                      probe=None, maximum=300, revision=None, progress=None):
    clone = voice == VOICE_ID
    if clone and not PROFILE.is_file():
        raise ValueError("尚未找到已保存的我的音色。")
    if not clone and voice not in VOICE_BY_ID:
        raise ValueError(f"不支持的音色 {voice}；请先运行 list-voices")
    text = str(text or "").strip()
    if not text:
        raise ValueError("配音文案不能为空")
    if script_source not in {"user", "ai_director"}:
        raise ValueError("script_source 只能是 user 或 ai_director")

    inputs = {"voice": voice, "text": text, "script_source": script_source, "subtitles": bool(subtitles)}
    if clone:
        inputs["profile"] = file_fingerprint(PROFILE)
    key_data = json.dumps(inputs, ensure_ascii=False, sort_keys=True)
    key = hashlib.sha256(key_data.encode("utf-8")).hexdigest()[:16]
    directory = job / "work" / "audio" / "voiceover" / key
    metadata_path = directory / "metadata.json"
    audio_path = directory / "voiceover.mp3"
    subtitle_path = directory / "voiceover.srt"
    if metadata_path.is_file() and audio_path.is_file() and (not subtitles or subtitle_path.is_file()):
        try:
            metadata = load_json(metadata_path)
            contract = metadata.get("contract")
            current = _asset_contract(
                job, directory, voice, text, script_source, subtitles, contract["duration_sec"],
            )
            if contract == current and 0 < contract["duration_sec"] <= maximum + 1 / 30:
                if progress:
                    progress("复用本任务已生成的配音和字幕" if subtitles else "复用本任务已生成的配音")
                return contract
        except (KeyError, OSError, TypeError, ValueError):
            pass

    directory.mkdir(parents=True, exist_ok=True)
    if probe is None:
        from render import probe_audio_duration
        probe = probe_audio_duration
    with tempfile.TemporaryDirectory(prefix="voiceover-", dir=directory) as tmp_name:
        tmp = Path(tmp_name)
        tmp_audio = tmp / "voiceover.mp3"
        tmp_subtitle = tmp / "voiceover.srt" if subtitles else None
        if clone and synthesize is None:
            result = _openvoice_synthesize(text, voice, tmp_audio, tmp_subtitle, progress=progress)
        else:
            result = (synthesize or _edge_synthesize)(text, voice, tmp_audio, tmp_subtitle)
        if hasattr(result, "__await__"):
            asyncio.run(result)
        if not tmp_audio.is_file() or tmp_audio.stat().st_size == 0:
            raise ValueError("配音未生成有效音频")
        if subtitles and (not tmp_subtitle.is_file() or not parse_srt(tmp_subtitle)):
            raise ValueError("在线配音未生成有效字幕时间码")
        duration = float(probe(tmp_audio))
        if duration <= 0:
            raise ValueError("无法读取配音时长")
        if duration > maximum + 1 / 30:
            raise ValueError(
                f"配音时长 {duration:.2f} 秒，超过可用时长 {maximum:.2f} 秒；请缩短文案或选更长的视频"
            )
        tmp_audio.replace(audio_path)
        if tmp_subtitle:
            tmp_subtitle.replace(subtitle_path)
    contract = _asset_contract(job, directory, voice, text, script_source, subtitles, duration)
    save_json(metadata_path, {
        "schema_version": 1,
        "job_id": job.name,
        "approval_revision": revision,
        "contract": contract,
    })
    return contract


def main():
    parser = argparse.ArgumentParser(description="任务配音工具（用户明确需要配音后使用）")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("list-voices", help="列出简短音色选项")
    generate = sub.add_parser("generate", help="为已确认计划生成配音")
    generate.add_argument("--job", required=True)
    generate.add_argument("--voice", required=True)
    generate.add_argument("--text", required=True)
    generate.add_argument("--script-source", required=True, choices=["user", "ai_director"])
    generate.add_argument("--subtitles", action="store_true")
    args = parser.parse_args()
    if args.command == "list-voices":
        print(json.dumps({"voices": list_voices(include_clones=True)}, ensure_ascii=False, indent=2))
        return
    contract = generate_voiceover(
        args.job, args.voice, args.text, args.script_source, subtitles=args.subtitles,
    )
    print(json.dumps({"audio_contract": {"voiceover": contract}}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
