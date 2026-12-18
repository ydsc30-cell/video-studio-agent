"""仅供结构测试的合成策划记录，不代表真实素材创作或审美验收。"""
from copy import deepcopy



def silent_audio_contract(policy="optional"):
    return {
        "policy": policy,
        "original_audio": {
            "preserve": False, "gain": 0,
            "normalize": {"enabled": False, "integrated_lufs": -14, "true_peak_db": -1.5, "lra": 11},
            "fade_in": 0, "fade_out": 0, "dialogue_priority": False,
        },
        "bgm": {
            "enabled": False, "asset": None, "fingerprint": None, "style": None, "volume": 0,
            "fade_in": 0, "fade_out": 0,
            "ducking": {"enabled": False, "target": "original_audio", "amount_db": 0},
            "license": None, "attribution": None,
        },
        "sfx": [],
    }


def original_audio_contract(policy="optional"):
    value = silent_audio_contract(policy)
    value["original_audio"].update(preserve=True, gain=1.0)
    return value


def execution_intent(index, count):
    return {
        "speed": 1.0, "speed_reason": "保持素材中的真实动作速度",
        "focus_x": 0.5, "focus_reason": "主体位于中央，竖屏裁切保留主体",
        "zoom": {"enabled": False, "type": None, "strength": 0},
        "zoom_reason": "不增加额外推近，避免改变动作关系",
        "transition_out": None,
        "transition_reason": "最后一镜自然结束" if index == count - 1 else "使用硬切承接下一信息点",
    }


def image_motion_contract(rows, asset):
    result = []
    for index, row in enumerate(rows):
        result.append({
            "asset_id": asset, "start": row["start"], "end": row["end"],
            "motion": {"zoom_start": 1.0, "zoom_end": 1.08, "x_start": 0.5, "x_end": 0.5, "y_start": 0.5, "y_end": 0.5},
            "motion_reason": "轻微推近帮助观众关注中央主体",
            "connection_out": None if index == len(rows) - 1 else "hard_cut",
            "connection_reason": "最后一段自然结束" if index == len(rows) - 1 else "当前执行器使用硬切连接下一段",
        })
    return result
def candidates(text, asset):
    return [
        {"id": f"c{i}", "text": value, "angle": angle,
         "evidence": [{"asset_id": asset, "observation_index": 0}],
         "audience_benefit": benefit, "strength": strength, "risk": risk}
        for i, (value, angle, benefit, strength, risk) in enumerate([
            (text, "具体事件", "知道画面中主体的位置", "直接交代观察对象", "避免暗示图外事件"),
            ("先看整体，再找中央的细节", "观察方法", "获得查看细节的顺序", "给出可执行观察方法", "不能承诺隐藏功能"),
            ("原来最想留住的是这个细节", "主观情绪", "体会记录者的关注点", "表达个人视角", "主观判断不能当作事实"),
        ])
    ]


def add_publish(plan, asset):
    title = plan["viewer_plan"]["publish_title"]
    description = "这次只呈现原图细节，没有补拍动作。"
    plan["publish"] = {"title": title, "description": description, "hashtags": ["日常记录"]}
    plan["viewer_plan"]["publish_description"] = description
    plan["publish_planning"] = {
        "shareworthy_point": "原图中央主体的具体细节", "click_reason": "想看中央细节与全图的关系",
        "title_promise": "展示原图中的主体", "description_added_value": "补充没有补拍的创作语境",
        "interaction": {"enabled": False, "reason": "记录目的不需要观众回答"},
        "evidence": [{"asset_id": asset, "observation_index": 0}],
        "creative_expression": "关注细节是导演视角，不是图中人物的原话",
        "title_candidates": candidates(title, asset), "description_candidates": candidates(description, asset),
        "selection": {"title_id": "c0", "description_id": "c0", "comparison": "事件切口直接；观察方法更实用但偏教程；情绪切口有主观误读风险",
                      "title_reason": "选事件角度准确交代本片内容", "description_reason": "补充拍摄边界而不重复标题"},
        "hashtag_reasons": [{"tag": "日常记录", "reason": "归入实际内容类别"}],
    }
    plan.setdefault("publish_direction", "用主体细节分享观察视角")
    return plan


def copy_design(text, asset):
    return {
        "benefit": "提供记录者选择中央细节的视角，而非复述物体外观", "removal_loss": "失去记录者关注此处的动机",
        "beyond_picture_and_speech": "静态图只能显示外观，无法表达观察者选择", "context_relation": "承接全图展示，提示后面的细节观察",
        "basis": "creative_inference", "evidence": [{"asset_id": asset, "observation_index": 0}],
        "basis_detail": "依据主体位置提出观看视角，不推断人物情绪",
        "duplication_review": {"picture": "补充观看视角而非复述动作", "speech": "无人物原声", "titles": "正文补充关注动机"},
        "key_copy": True, "candidates": candidates(text, asset), "selected_id": "c0",
        "selection_reason": "明确表达当前段关注点，其他角度改变叙事重点",
        "comparison": {k: "c0接当前细节；c1偏方法指导；c2偏主观感受，选c0" for k in
                       ("visual_fit", "information_gain", "naturalness", "material_specificity", "non_repetition", "tone", "narrative_progress")},
    }


def title_design(text, asset):
    return {
        "function": "在开场建立整条视频的观看入口",
        "benefit": "让观众知道接下来要关注中央主体的具体细节",
        "removal_loss": "观众失去开场的观看重点和后续期待",
        "basis": "creative_inference",
        "evidence": [{"asset_id": asset, "observation_index": 0}],
        "material_relation": "标题围绕素材中位于中央、可被继续展示的主体组织表达",
        "candidates": candidates(text, asset),
        "selected_id": "c0",
        "comparison": "具体事件角度最直接；观察方法偏教程；主观情绪角度可能超出素材事实",
        "selection_reason": "最终表达能准确建立观看入口，并与当前素材主体直接对应",
    }


def enrich(plan, asset):
    add_publish(plan, asset)
    for row in plan["viewer_plan"]["timeline"]:
        for item in row.get("text_elements", []):
            if item["type"] == "creative_copy":
                item["copy_design"] = copy_design(item["text"], asset)
            elif item["type"] in {"video_title", "video_subtitle"}:
                item["title_design"] = title_design(item["text"], asset)
    return plan


def shot_design(index, fact):
    return {"narrative_function": "推进观察", "material_fact": fact,
            "selection_reason": "主体清晰，能看到当前信息变化", "alternative_rejection": "相邻部分重复展示，未增加信息",
            "viewer_gain": "看见主体在这个阶段的状态", "removal_loss": "缺少后续变化的比较基准",
            "in_reason": "从主体完整进入可读状态开始", "out_reason": "变化完成后结束",
            "entry_cleanup": "避开前方拍摄准备", "exit_completeness": "保留本段完整变化与反应",
            "cut_basis": "按信息变化断开", "previous_relation": "开场建立观察对象" if index == 0 else "承接上一段状态",
            "next_relation": "为下一状态提供比较" if index < 2 else "结束观察收束",
            "expected_effect": "观众能理解当前状态与前后变化", "timeline_index": index}


def video_shots(plan, asset, fact):
    rows = plan["viewer_plan"]["timeline"]
    plan["execution_mode"] = "video_timeline"
    plan.pop("image_motion_contract", None)
    plan["audio_contract"] = original_audio_contract()
    plan.setdefault("audio", {}).update(bgm=False, preserve_original=True, note="保留原声，不添加BGM或音效",
                                          bgm_style="不适用", bgm_status="不添加", voiceover="不添加", sfx="不添加")
    plan["shots"] = [{"shot_id": f"s{i}", "asset_id": asset, "observation": fact, "usage": "测试镜头交接",
                      "source_start": row["start"], "source_end": row["end"], "design": shot_design(i, fact),
                      "execution_intent": execution_intent(i, len(rows))}
                     for i, row in enumerate(rows)]
    return plan

