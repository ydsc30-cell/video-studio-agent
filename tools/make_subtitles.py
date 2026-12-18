"""根据版本 plan/timeline 与素材转录缓存生成 ASS 字幕。"""
from __future__ import annotations

import argparse
import re
from pathlib import Path

from common import (
    analysis_dir, ass_time, load_config, load_json, resolve_job, resolve_source,
    source_for_asset, version_paths,
)

CJK_PUNCT_BREAK = "。！？!?…"
CJK_PUNCT_SOFT = "，,；;、"


def text_len(s):
    return sum(1.0 if ord(c) > 0x2E7F else 0.5 for c in s)


def wrap_line(text, max_chars, keep=()):
    """只对纯文本换行；英文/数字词整体换行，不从单词中间拆开。keep 中的重点词短语视为一个整体。
    ASS 样式必须在此步骤之后插入。"""
    parts = [text]
    for phrase in keep:
        if phrase and " " in phrase:
            parts = [piece for part in parts
                     for piece in re.split(f"({re.escape(phrase)})", part, flags=re.IGNORECASE) if piece]
    units = []
    for part in parts:
        if " " in part and any(part.lower() == phrase.lower() for phrase in keep if phrase):
            units.append(part)
        else:
            units.extend(re.findall(r"[A-Za-z0-9]+(?:[.\-'][A-Za-z0-9]+)*|\s+|.", part, re.S))

    def width(value):
        return sum(1.0 if ord(c) > 0x2E7F else 0.5 for c in value)

    lines, cur = [], ""
    for unit in units:
        candidate = unit.lstrip()
        if cur and width(cur) + width(candidate) > max_chars:
            lines.append(cur.rstrip())
            cur = candidate
        else:
            cur += unit
    if cur.strip():
        lines.append(cur.rstrip())
    if len(lines) > 2:
        lines = [lines[0], "".join(lines[1:])]
    return "\\N".join(lines)


def highlight(text, keywords, color, scale):
    """高亮最多三个关键词的全部非重叠命中，不破坏纯文本换行。"""
    spans = []
    for kw in [x for x in keywords if x][:3]:
        for match in re.finditer(re.escape(kw), text, re.IGNORECASE):
            spans.append((match.start(), match.end()))
    selected = []
    for start, end in sorted(spans, key=lambda x: (x[0], -(x[1] - x[0]))):
        if any(start < e and end > s for s, e in selected):
            continue
        selected.append((start, end))
    if not selected:
        return text
    pct = int(scale * 100)
    result, cursor = [], 0
    for start, end in sorted(selected):
        result.append(text[cursor:start])
        result.append(f"{{\\1c{color}&\\b1\\fscx{pct}\\fscy{pct}}}{text[start:end]}{{\\r}}")
        cursor = end
    result.append(text[cursor:])
    return "".join(result)


def _segment_source(seg, job):
    if seg.get("asset_id"):
        if not job:
            raise ValueError("使用 asset_id 的方案必须提供 --job")
        return source_for_asset(job, seg["asset_id"])
    return resolve_source(seg["source"], job)


def collect_words(timeline, job=None):
    cues_words = []
    offset = 0.0
    for seg_i, seg in enumerate(timeline["segments"]):
        src = _segment_source(seg, job)
        speed = float(seg.get("speed", 1.0))
        dur = (float(seg["out"]) - float(seg["in"])) / speed
        tj = analysis_dir(src) / "transcript.json"
        keywords = seg.get("keywords", [])
        if tj.exists():
            transcript = load_json(tj)
            for tr_seg in transcript.get("segments", []):
                words = [w for w in tr_seg.get("words", [])
                         if w["end"] > seg["in"] and w["start"] < seg["out"]]
                for w in words:
                    cues_words.append({
                        "start": offset + max(0.0, w["start"] - seg["in"]) / speed,
                        "end": offset + (min(w["end"], seg["out"]) - seg["in"]) / speed,
                        "word": w["word"], "keywords": keywords, "seg_i": seg_i,
                    })
        overlap = float(seg.get("transition", {}).get("duration", 0.5)) if seg.get("transition") and seg_i < len(timeline["segments"]) - 1 else 0.0
        offset += dur - overlap
    return cues_words, offset


def group_cues(words, cfg):
    sc = cfg["subtitle"]
    max_line, max_dur, min_dur = sc["max_chars_per_line"], sc["max_cue_duration"], sc["min_cue_duration"]
    cues, cur, cur_text = [], [], ""
    for w in words:
        if cur and w.get("seg_i") != cur[0].get("seg_i"):
            cues.append(cur)
            cur, cur_text = [], ""
        cur.append(w)
        cur_text += w["word"]
        hard = cur_text.rstrip().endswith(tuple(CJK_PUNCT_BREAK))
        soft = cur_text.rstrip().endswith(tuple(CJK_PUNCT_SOFT)) and text_len(cur_text) >= max_line
        too_long = text_len(cur_text) >= max_line * 2
        too_old = w["end"] - cur[0]["start"] >= max_dur
        if hard or soft or too_long or too_old:
            cues.append(cur)
            cur, cur_text = [], ""
    if cur:
        cues.append(cur)

    out = []
    for i, cue_words in enumerate(cues):
        text = "".join(w["word"] for w in cue_words).strip()
        if not text:
            continue
        start, end = cue_words[0]["start"], cue_words[-1]["end"]
        if end - start < min_dur:
            end = start + min_dur
            if i + 1 < len(cues):
                end = min(end, cues[i + 1][0]["start"] - 0.05)
        if end > start:
            out.append({"start": start, "end": end, "text": text, "keywords": cue_words[0]["keywords"]})
    return out


def approved_cues(timeline):
    """执行已确认的文字原文、成片时间与位置，不从转录推定字幕。"""
    cues, seen = [], set()
    for row in timeline["approved_viewer_plan"]["timeline"]:
        for item in row["text_elements"]:
            key = (item["text"], item["start"], item["end"], item["position"])
            if key not in seen:
                cues.append({"text": item["text"], "start": item["start"], "end": item["end"],
                             "position": item["position"], "keywords": []})
                seen.add(key)
    return sorted(cues, key=lambda c: (c["start"], c["end"]))


def all_approved_cues(timeline, job=None):
    """合并已确认画面文字与用户明确选择的配音字幕。"""
    cues = approved_cues(timeline)
    from voiceover import voiceover_cues
    cues.extend(voiceover_cues(timeline, job))
    return sorted(cues, key=lambda cue: (cue["start"], cue["end"], cue["text"]))


def build_ass(cues, cfg):
    sc = cfg["subtitle"]
    w, h = cfg["output_width"], cfg["output_height"]
    box_style = ""
    if any(cue.get("background") == "black" for cue in cues):
        box_style = f"Style: VoiceBox,{sc['font']},{sc['font_size']},&H00FFFFFF,&H000000FF,&H00000000,&H00000000,-1,0,0,0,100,100,0,0,3,4,0,2,60,60,{sc['margin_v']},1\n"
    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {w}
PlayResY: {h}
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,{sc['font']},{sc['font_size']},&H00FFFFFF,&H000000FF,&H00000000,&H64000000,-1,0,0,0,100,100,0,0,1,3,1,2,60,60,{sc['margin_v']},1
{box_style}
[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    lines = [header]
    for cue in cues:
        safe = cue["text"].replace(chr(92), "＼").replace("{", "｛").replace("}", "｝")
        plain = wrap_line(safe, sc["max_chars_per_line"], cue["keywords"])
        styled = highlight(plain, cue["keywords"], sc["keyword_color_ass"], sc["keyword_scale"])
        if cue.get("position"):
            fraction = {"top_safe": 0.15, "upper": 0.28, "center": 0.5, "lower": 0.68, "bottom_safe": 0.82}[cue["position"]]
            styled = f"{{\\an5\\pos({w // 2},{round(h * fraction)})}}" + styled
        style = "VoiceBox" if cue.get("background") == "black" else "Default"
        lines.append(f"Dialogue: 0,{ass_time(cue['start'])},{ass_time(cue['end'])},{style},,0,0,0,,{styled}")
    return "\n".join(lines) + "\n"


def main():
    ap = argparse.ArgumentParser(description="生成成片 ASS 字幕")
    ap.add_argument("--timeline", help="plan/timeline.json；job 模式可省略")
    ap.add_argument("--job", help="任务 ID")
    ap.add_argument("--version", default="v001")
    ap.add_argument("--out", help="输出 ASS 路径")
    args = ap.parse_args()

    job = resolve_job(args.job) if args.job else None
    if args.timeline:
        timeline_path = resolve_source(args.timeline, job)
    elif job:
        timeline_path = version_paths(job, args.version)["work"] / "plan.json"
    else:
        raise SystemExit("必须提供 --timeline，或同时提供 --job/--version")
    cfg = load_config(job)
    timeline = load_json(timeline_path)
    if timeline.get("text_source") == "approved_viewer_plan":
        cues = all_approved_cues(timeline, job)
        total = max((row["end"] for row in timeline["approved_viewer_plan"]["timeline"]), default=0)
    else:
        words, total = collect_words(timeline, job)
        cues = group_cues(words, cfg)
    ass = build_ass(cues, cfg)
    out = Path(args.out).resolve() if args.out else timeline_path.parent / "subtitles.ass"
    out.parent.mkdir(parents=True, exist_ok=True)
    with open(out, "w", encoding="utf-8-sig") as f:
        f.write(ass)
    print(f"[完成] {len(cues)} 条字幕（成片时长 {total:.1f}s）→ {out}")


if __name__ == "__main__":
    main()
