"""从已登记的创作计划生成用户可读文本，不调用媒体制作工具。"""
from __future__ import annotations

import math
from content_design import validate_copy, validate_publish
from render import resolve_visual_settings
from plan_consistency import audio_summary


PRESET_NAMES = {
    "none": "不添加",
    "natural": "自然增强",
    "warm": "暖色",
    "cool": "冷色",
    "vivid": "鲜艳",
    "cinematic": "电影感",
    "vintage": "复古",
    "black_and_white": "黑白",
}
PARAMETER_NAMES = {
    "exposure": "曝光",
    "brightness": "亮度",
    "contrast": "对比度",
    "saturation": "饱和度",
    "gamma": "明暗层次",
    "temperature": "色温",
    "tint": "色调",
    "sharpen": "锐度",
}
ORIGIN_NAMES = {
    "user_direction_extension": "以你的创意为主线，由导演补全并润色",
    "llm_extension": "在你的创意基础上拓展出的另一种表达",
    "llm_original": "导演根据原素材主动提出",
}
TEXT_MODE_NAMES = {
    "none": "无字幕、无画面文案",
    "dialogue_subtitles": "仅使用对白字幕",
    "creative_copy": "仅使用创意文案",
    "mixed": "对白字幕与创意文字混合使用",
}
TEXT_TYPE_NAMES = {
    "video_title": "视频标题",
    "video_subtitle": "视频副标题",
    "time_label": "时间标识",
    "dialogue_subtitle": "对白字幕",
    "creative_copy": "创意文案",
    "person_label": "人物标识",
    "location_label": "地点标识",
}
TEXT_POSITION_NAMES = {
    "top_safe": "顶部安全区",
    "upper": "画面上部",
    "center": "画面中央",
    "lower": "画面下部",
    "bottom_safe": "底部安全区",
}
SUBTITLE_SCOPE_NAMES = {"none": "不使用", "selective": "仅保留关键对白", "full": "完整对白字幕"}
TEXT_PLACEHOLDERS = {"同上", "字幕待定", "标题＋提问", "标题+提问", "待定", "……", "..."}


def validate_text_design(plan, rows):
    """校验新版文字设计；没有 text_strategy 时保留旧计划兼容性。"""
    strategy = plan.get("text_strategy")
    if strategy is None:
        for row in rows:
            for value in row["screen_text"]:
                if value.strip() in TEXT_PLACEHOLDERS:
                    raise ValueError("必须写出屏幕实际文字，不能用占位内容")
        displayed = "\n".join(text for row in rows for text in row["screen_text"])
    else:
        if any("text_elements" not in row for row in rows):
            raise ValueError("新版文字策略必须为每个时间段填写 text_elements；没有文字时填写空数组")
        if any("screen_text" in row for row in rows):
            raise ValueError("新版文字策略不能再混用旧 screen_text 字段")
        elements = []
        for row in rows:
            for element in row["text_elements"]:
                validate_copy(element, plan["viewer_plan"])
                if element["text"].strip() in TEXT_PLACEHOLDERS:
                    raise ValueError("必须写出屏幕实际文字，不能用占位内容")
                if element["end"] <= element["start"]:
                    raise ValueError("文字出现与消失时间无效")
                if element["start"] < row["start"] - 1e-6 or element["end"] > row["end"] + 1e-6:
                    raise ValueError("文字出现时间必须落在所属画面时间段内")
                if element["type"] == "dialogue_subtitle" and element["source"] != "transcript":
                    raise ValueError("对白字幕必须来自已核对的原声转录")
                if element["source"] == "transcript" and element["type"] != "dialogue_subtitle":
                    raise ValueError("转录稿只能作为对白字幕来源，不能冒充导演文案")
                elements.append(element)
        mode, scope = strategy["mode"], strategy["subtitle_scope"]
        dialogue = [item for item in elements if item["type"] == "dialogue_subtitle"]
        other = [item for item in elements if item["type"] != "dialogue_subtitle"]
        if mode == "none":
            if elements or scope != "none":
                raise ValueError("无文字方案不能包含字幕或画面文案")
            if any(plan["viewer_plan"][key].strip() != "不添加" for key in ("video_title", "video_subtitle")):
                raise ValueError("无文字方案的视频主标题和副标题必须写不添加")
        elif mode == "dialogue_subtitles":
            if not dialogue or other or scope not in {"selective", "full"}:
                raise ValueError("仅对白字幕方案必须包含对白字幕，且不能混入其他画面文字")
        elif mode == "creative_copy":
            if not other or dialogue or scope != "none":
                raise ValueError("仅创意文案方案不能包含对白字幕")
        elif mode == "mixed":
            if not dialogue or not other or scope not in {"selective", "full"}:
                raise ValueError("混合文字方案必须同时包含对白字幕和非对白文字")
        displayed = "\n".join(item["text"] for item in elements)
    view = plan["viewer_plan"]
    for role in ("video_title", "video_subtitle"):
        title = view[role].strip()
        role_items = [item for row in rows for item in row.get("text_elements", []) if item["type"] == role]
        if title == "不添加":
            if role_items:
                raise ValueError("主/副标题填写不添加时，时间表不能出现对应标题")
        elif not role_items or any(item["text"] != title for item in role_items):
            raise ValueError("视频主/副标题的完整原文必须逐字出现在对应类型的时间表元素中")


def render_text_elements(row, *, voiceover_subtitles=False, workbench_voice=False):
    parts = ["底部口播字幕（随配音出现）"] if voiceover_subtitles else []
    if "text_elements" not in row:
        return "<br>".join([*parts, *(md(text) for text in row["screen_text"])])
    if not row["text_elements"]:
        if parts:
            return parts[0]
        if workbench_voice:
            return "无额外画面文字"
        return "无字幕、无画面文案"
    for item in row["text_elements"]:
        parts.append(
            f"{TEXT_TYPE_NAMES[item['type']]}｜{TEXT_POSITION_NAMES[item['position']]}｜"
            f"{item['start']:g}～{item['end']:g}秒：{md(item['text'])}（{md(item['reason'])}）"
        )
    return "<br>".join(parts)


def validate_viewer_plan(plan):
    validate_publish(plan)
    view = plan["viewer_plan"]
    contract = plan.get("audio_contract")
    audio = plan.get("audio") or {}
    if contract is not None:
        bgm = contract["bgm"]
        if bgm["enabled"] and (not bgm["asset"] or not bgm["fingerprint"] or not bgm["style"]):
            raise ValueError("添加BGM时必须在确认前锁定精确资产、指纹和风格")
    elif audio["bgm"]:
        if audio["bgm_status"] == "不添加" or audio["bgm_style"].strip() in {"不适用", "不添加", "无", "待定"}:
            raise ValueError("添加BGM时必须说明音乐风格与真实选曲状态")
    elif audio["bgm_status"] != "不添加" or audio["bgm_style"] != "不适用":
        raise ValueError("不加BGM时，选曲状态须为不添加、音乐风格须为不适用")
    rows = view["timeline"]
    if plan["format"] == "static_image":
        if rows:
            raise ValueError("静态图计划不应包含视频时间表")
        return
    if len(rows) < 3:
        raise ValueError("视频计划必须明确开头、中间、结尾，至少三个连续时间段")
    cursor = 0.0
    for row in rows:
        start, end = row["start"], row["end"]
        if not all(math.isfinite(v) for v in (start, end)) or end <= start:
            raise ValueError("时间表起止时间无效")
        if not math.isclose(start, cursor, abs_tol=1e-6):
            raise ValueError("时间表必须从0连续覆盖，不得空缺或重叠")
        cursor = end
    if not math.isclose(cursor, plan["duration_sec"], abs_tol=1e-6):
        raise ValueError("时间表必须覆盖计划总时长")
    validate_text_design(plan, rows)


def md(value):
    """保护表格布局，防止文案中的竖线/换行破坏展示。"""
    return str(value).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace("|", "&#124;").replace("\r\n", "\n").replace("\n", "<br>")


def visual_lines(plan):
    visual = plan.get("visual") or {"settings": {"mode": "none"}, "note": "不加滤镜，不调整画面参数"}
    settings = visual["settings"]
    resolved = resolve_visual_settings(settings)
    changes = [f"{PARAMETER_NAMES[key]} {value:+g}" for key, value in resolved.items() if key in PARAMETER_NAMES]
    if settings.get("mode") == "manual":
        preset = "手动调色"
    else:
        preset = PRESET_NAMES[settings.get("preset", "none")]
    return preset, "、".join(changes) if changes else "不调整", visual["note"]


def render_presentation(candidate, *, voiceover_choice=None, voiceover_script=None):
    direct = candidate.get("workflow_mode") == "direct_edit"
    lines = (["# 直接执行清单", "", "这是一项唯一明确的机械剪辑指令；先按清单生成低清完整预览。", ""]
             if direct else ["# 三套创作计划", "", "默认只制作你选中的一套。可以直接选 A/B/C，也可以指出要改的标题、字幕、画面或声音。", ""])
    for plan in sorted(candidate["plans"], key=lambda p: p["id"]):
        validate_viewer_plan(plan)
        view, audio, spec = plan["viewer_plan"], plan.get("audio") or {}, plan["output_spec"]
        contract = plan.get("audio_contract")
        voiceover = (contract or {}).get("voiceover")
        voiceover_subtitles = bool(voiceover and voiceover["subtitles"])
        editable_voice = voiceover_choice is not None and plan["format"] == "video"
        planned_voice = editable_voice and voiceover_choice != "off"
        planned_subtitles = editable_voice and voiceover_choice == "subtitles"
        sound_summary = audio_summary(contract or audio)
        if editable_voice:
            sound_summary = audio_summary({**contract, "voiceover": None}) if contract else audio_summary(audio)
            if planned_voice:
                sound_summary = "我的音色口播" if sound_summary == "完全静音" else f"{sound_summary}、我的音色口播"
        sound_label = "预览声音组成" if editable_voice else "实际声音组成"
        preset_name, parameter_text, visual_note = visual_lines(plan)
        duration = f"{plan['duration_sec']:g}秒" if plan["format"] == "video" else "静态图"
        lines.extend([
            f"## {plan['id']}｜{md(plan['title'])}", "",
            f"**成片看起来：** {md(view['finished_feel'])}", "",
            f"**设置：** {duration}｜{spec['width']}×{spec['height']}｜{md(spec['aspect_ratio'])}", "",
        ])
        basis, dimensions = plan.get("creative_basis"), plan.get("creative_dimensions")
        if basis and dimensions:
            lines.extend([
                f"**创意来源：** {md(ORIGIN_NAMES[basis['origin']])}；{md(basis['description'])}", "",
                "**这个方向的做法：** "
                f"开头用{md(dimensions['hook_type'])}，按{md(dimensions['narrative_structure'])}展开，"
                f"节奏为{md(dimensions['pacing'])}，情绪走向是{md(dimensions['emotional_arc'])}；"
                f"画面采用{md(dimensions['visual_strategy'])}，{sound_label}为{md(sound_summary)}。", "",
            ])
        if plan.get("reference_application"):
            lines.extend([f"**参考如何用于这套方案：** {md(plan['reference_application']['explanation'])}", ""])
        lines.extend(["**原素材依据：**", ""])
        for shot in plan.get("shots", []):
            name = candidate.get("source_names", {}).get(shot["asset_id"], "用户提供的原素材")
            time = f"（原片{shot['source_start']:g}～{shot['source_end']:g}秒）" if "source_start" in shot else ""
            if "still_duration" in shot:
                time = f"（图片停留 {shot['still_duration']:g} 秒）"
            lines.append(f"- {md(name)}{time}：{md(shot['observation'])}；本方案用来{md(shot['usage'])}。")
            intent = shot.get("execution_intent")
            if intent:
                focus_label = "居中" if 0.4 <= intent["focus_x"] <= 0.6 else ("偏左" if intent["focus_x"] < 0.4 else "偏右")
                zoom = intent["zoom"]
                zoom_text = "不推近或拉远" if not zoom["enabled"] else f"{'推近' if zoom['type'] == 'in' else '拉远'}，强度{zoom['strength']:g}"
                transition = intent["transition_out"]
                transition_text = "硬切" if transition is None else f"{transition['type']}转场 {transition['duration']:g}秒"
                speed_text = "" if "still_duration" in shot else f"{intent['speed']:g}倍速（{md(intent['speed_reason'])}）；"
                lines.append(f"  - 执行：{speed_text}裁切焦点{focus_label} {intent['focus_x']:g}（{md(intent['focus_reason'])}）；{zoom_text}（{md(intent['zoom_reason'])}）；{transition_text}（{md(intent['transition_reason'])}）。")
        if plan.get("execution_mode") == "image_motion":
            lines.extend(["", "### 图片运动与连接", ""])
            for index, segment in enumerate(plan["image_motion_contract"], 1):
                motion = segment["motion"]
                connection = "自然结束" if segment["connection_out"] is None else "硬切到下一段"
                stack = segment.get("vertical_stack")
                if stack:
                    assets = candidate.get("source_names", {})
                    top = md(assets.get(segment["asset_id"], "上图"))
                    bottom = md(assets.get(stack["bottom_asset_id"], "下图"))
                    lines.append(f"- 第{index}段 {segment['start']:g}～{segment['end']:g}秒：{top} 在上，{bottom} 在下，等比铺满、保持静止。")
                else:
                    lines.append(f"- 第{index}段 {segment['start']:g}～{segment['end']:g}秒：缩放 {motion['zoom_start']:g}→{motion['zoom_end']:g}，位置 X {motion['x_start']:g}→{motion['x_end']:g}、Y {motion['y_start']:g}→{motion['y_end']:g}；{md(segment['motion_reason'])}；{connection}（{md(segment['connection_reason'])}）。")
        elif plan.get("execution_mode") == "static_image":
            static = plan["static_image_contract"]
            lines.extend(["", "### 静态图构图", "",
                          f"- 构图方式：{md(static['mode'])}；横向焦点：{md(static['focus_x'])}。",
                          f"- 标题来源：{md(static['title_source'])}；副标题来源：{md(static['subtitle_source'])}。",
                          f"- 构图理由：{md(static['composition_reason'])}", ""])
        lines.extend(["",
            "### 标题与封面", "",
            f"- 视频主标题：{md(view['video_title'])}",
            f"- 视频副标题：{md(view['video_subtitle'])}",
            f"- 封面主标题：{md(view['cover_title'])}",
            f"- 封面副标题：{md(view['cover_subtitle'])}",
            f"- 封面画面：{md(plan['cover'])}",
            f"- 发布标题（平台文案栏）：{md(view['publish_title'])}",
            f"- 发布描述：{md(view['publish_description'])}",
            f"- 发布方向：{md(plan['publish_direction'])}",
            f"- 发布话题：{md('、'.join(plan['publish']['hashtags']) or '不添加')}", "",
            "### 画面滤镜与调色", "",
            f"- 滤镜：{md(preset_name)}",
            f"- 画面参数：{md(parameter_text)}",
            f"- 画质增强：{'启用' if plan.get('quality_enhancement', False) else '不启用'}",
            f"- 说明：{md(visual_note)}", "",
        ])
        if plan["format"] == "video":
            strategy = plan.get("text_strategy")
            if strategy:
                scoped_text = editable_voice or voiceover_subtitles
                mode = ("无原声对白字幕、无额外画面文案" if scoped_text and strategy["mode"] == "none"
                        else TEXT_MODE_NAMES[strategy["mode"]])
                lines.extend([
                    "### 字幕与画面文案", "",
                    f"- {'画面文字方案' if scoped_text else '方案'}：{md(mode)}",
                    f"- {'原声对白字幕范围' if scoped_text else '对白字幕范围'}：{md(SUBTITLE_SCOPE_NAMES[strategy['subtitle_scope']])}",
                    f"- 导演判断：{md(strategy['reason'])}",
                ])
                if editable_voice:
                    caption_status = "添加，随口播同步显示，时间码在选案后生成。" if planned_subtitles else "关闭。"
                    if planned_subtitles and voiceover and voiceover.get("subtitle_background") == "black":
                        caption_status = "添加，黑底，按实际口播时间显示。"
                    lines.append(f"- 底部口播字幕：{caption_status}")
                elif voiceover_subtitles:
                    style = "黑底，" if voiceover.get("subtitle_background") == "black" else ""
                    lines.append(f"- 底部口播字幕：添加，{style}按配音时间码显示。")
                lines.append("")
            fades = plan["edge_fades"]
            lines.extend([
                "### 画面边缘过渡", "",
                f"- 淡入：{'不添加' if fades['in'] == 0 else f"{fades['in']:g}秒"}",
                f"- 淡出：{'不添加' if fades['out'] == 0 else f"{fades['out']:g}秒"}", "",
                "### 从开头到结尾，你会看到什么", "",
                          "| 段落 / 成片时间 | 画面 | 字幕与画面文案 | 听到的声音 |",
                          "|---|---|---|---|"])
            rows = view["timeline"]
            for i, row in enumerate(rows):
                stage = "开头" if i == 0 else "结尾" if i == len(rows) - 1 else "中间"
                text = render_text_elements(
                    row, workbench_voice=editable_voice,
                    voiceover_subtitles=planned_subtitles or (
                        not editable_voice and voiceover_subtitles and row["start"] < voiceover["duration_sec"]
                    ),
                )
                sound = row["sound"]
                if editable_voice:
                    sound = sound.removesuffix("、配音")
                    if sound == "配音":
                        sound = "无声音"
                    if planned_voice:
                        sound = "我的音色口播" if sound in {"无声音", "静音", "无"} else f"{sound}、我的音色口播"
                lines.append(f"| {stage} · {row['start']:g}～{row['end']:g}秒 | {md(row['picture'])} | {text} | {md(sound)} |")
            lines.append("")
        lines.extend(["### 声音安排", ""])
        if contract:
            original, bgm, effects = contract["original_audio"], contract["bgm"], contract["sfx"]
            normalize = original["normalize"]
            normalize_text = (f"启用，目标 {normalize['integrated_lufs']:g} LUFS / {normalize['true_peak_db']:g} dBTP / LRA {normalize['lra']:g}"
                              if normalize["enabled"] else "不启用")
            lines.extend([
                f"- {sound_label}：{md(sound_summary)}",
                f"- 原声：{'保留' if original['preserve'] else '不保留'}；增益 {original['gain']:g}；淡入 {original['fade_in']:g}秒；淡出 {original['fade_out']:g}秒；响度标准化：{normalize_text}；对白优先：{'是' if original['dialogue_priority'] else '否'}。",
            ])
            if bgm["enabled"]:
                duck = bgm["ducking"]
                duck_text = f"启用，对原声侧链闪避 {duck['amount_db']:g}dB" if duck["enabled"] else "不启用"
                lines.append(f"- BGM：{md(bgm['asset'])}；风格 {md(bgm['style'])}；音量 {bgm['volume']:g}；淡入 {bgm['fade_in']:g}秒；淡出 {bgm['fade_out']:g}秒；ducking：{duck_text}。")
            else:
                lines.append("- BGM：不添加。")
            if editable_voice:
                if planned_voice:
                    lines.append("- 配音：使用我的音色逐字朗读，选案后合成。")
                    if dimensions:
                        lines.append(f"- 讲述安排：{md(dimensions['audio_strategy'])}")
                    lines.append(f"- 口播原稿：{md(voiceover_script)}" if voiceover_script else "- 口播原稿：待补充，可在修改意见中提供。")
                else:
                    lines.append("- 配音：关闭。")
            elif voiceover:
                source = "用户提供" if voiceover["script_source"] == "user" else "AI导演生成"
                lines.append(
                    f"- 配音：{md(voiceover['voice_name'])}（{md(voiceover['voice'])}）；文案来源：{source}；"
                    f"配音字幕：{'添加' if voiceover['subtitles'] else '不添加'}；文案：{md(voiceover['text'])}。"
                )
            else:
                lines.append("- 配音：当前不添加；只有你明确需要时才进入音色、字幕和文案选择。")
            if voiceover and voiceover.get("playback_rate", 1) != 1:
                lines.append(f"- 口播语速：原音轨的 {voiceover['playback_rate']:g} 倍。")
            if voiceover and voiceover.get("end_with_voiceover"):
                lines.append(f"- 片尾：跟随实际口播结束，成片 {plan['duration_sec']:.2f} 秒。")
            if effects:
                for item in effects:
                    lines.append(f"- 音效 {item['at']:g}秒：{md(item['asset'])}；音量 {item['volume']:g}；淡入 {item['fade_in']:g}秒；淡出 {item['fade_out']:g}秒；作用：{md(item['narrative_function'])}。")
            else:
                lines.append("- 音效：不添加。")
            lines.append("")
        else:
            lines.extend([
                f"- 背景音乐：{'添加' if audio['bgm'] else '不添加'}。",
                f"- 音乐风格：{md(audio['bgm_style'])}",
                f"- 选曲状态：{md(audio['bgm_status'])}",
                f"- 实际声音组成：{md(audio_summary(audio))}",
                f"- 原声决定说明：{md(audio['note'])}",
                f"- 配音：{md(audio['voiceover'])}",
                f"- 音效：{md(audio['sfx'])}", "",
            ])
        lines.extend([            f"**为什么适合你：** {md(plan['user_fit'])}", "",
            f"**取舍：** {md(plan['tradeoffs'])}", "",
        ])
    if (not direct and voiceover_choice is None
            and any(plan.get("execution_mode") != "static_image" for plan in candidate["plans"])
            and not any((plan.get("audio_contract") or {}).get("voiceover") for plan in candidate["plans"])):
        lines.extend([
            "---", "",
            "**配音确认：是否需要配音？** 默认不添加。只有你明确回答需要，才会继续让你选择音色、是否添加配音字幕，以及文案由你提供还是由 AI 导演生成。", "",
        ])
    return "\n".join(lines).rstrip() + "\n"



