# 本地工具使用说明

从项目根目录运行：

```powershell
.\.venv\Scripts\python.exe tools\job.py create --topic "示例主题"
.\.venv\Scripts\python.exe tools\job.py import --job yyyy-mm-dd-示例主题 D:\素材\原片.mp4
```

`--job` 可用任务 ID 或 `jobs/...` 路径。任务模式是默认工作方式；直接传文件路径只作为旧流程兼容。FFmpeg 固定使用 `tools/bin/`，全局规格在 `tools/config.json`。

## 创作前入口

先按 `playbooks/00` 接收素材和可选自然语言要求；只有用户主动索取时才给选题模板。新任务创建后为 `awaiting_materials`，创意默认由 LLM 基于素材提出，原声可用则保留、无 BGM、默认允许无声。Agent 整理 brief 后：

```powershell
.\.venv\Scripts\python.exe tools\preproduction.py check-inputs --job <job>
# 按01～04写素材事实；先09参考/规律/匹配，再写director_brief
.\.venv\Scripts\python.exe tools\preproduction.py check-analysis --job <job>
# creative 写 A/B/C；符合严格条件的 direct_edit 只写一份 DIRECT 执行清单
.\.venv\Scripts\python.exe tools\preproduction.py propose --job <job>
.\.venv\Scripts\python.exe tools\preproduction.py show-plans --job <job>
# 展示当前计划后停止，等用户明确选择或授权
.\.venv\Scripts\python.exe tools\preproduction.py confirm --job <job> --select A --user-message "用户真实确认原话"
.\.venv\Scripts\python.exe tools\preproduction.py check-confirmation --job <job>
```

配音默认关闭。三案展示时只问是否需要；用户明确需要并选定方案后，再列音色并收齐“音色、是否要配音字幕、文案由用户提供或AI导演生成”三项：

```powershell
.\.venv\Scripts\python.exe tools\voiceover.py list-voices
.\.venv\Scripts\python.exe tools\voiceover.py generate --job <job> --voice zh-CN-XiaoxiaoNeural --text "完整配音文案" --script-source ai_director --subtitles
```

第二条命令只生成任务内资产并返回`audio_contract.voiceover`片段，不直接修改计划。把片段写入所选候选后，用`apply-feedback`记录用户原话并生成新版授权。用户不要字幕时省略`--subtitles`。

「我的音色」使用本地 OpenVoice V2 音色配置和 Edge TTS 云希底音。只向 Edge TTS 发送授权口播文字。已保存的配置位于项目的 .voice-local/openvoice/profiles/my-voice.pt，后续任务直接复用。命令行配音使用 voiceover.py generate 的 --voice openvoice:my-voice，可加 --subtitles。

`voiceover.revise_recorded_voiceover(job, voice, rate, end_with_voiceover, subtitle_background)` 可对已登记并指纹匹配的任务配音做本地调速、同步字幕、按实际口播定长及字幕黑底。返回更新后的声音合同，按既有修改授权流程登记后交给渲染器。

`confirm --mode authorized_delegate` 只用于用户明确授权代选。明确要求跳过展示、直接出预览时，按 04c 登记和确认内部候选，完成执行校验后直接交付低清预览。三案后用户改选、修改或混合计划用apply-feedback直接生成新版授权，无需重复确认；明确要求再看方案时才展示等待；新提案自动使旧确认不可用，旧快照保留。check-confirmation 通过后才按 05 细化 plan 并调用原制作链。

计划必须填写 `creative_basis`、`creative_dimensions`、`viewer_plan`（实际主副标题、封面/发布标题、画面时间表、完整屏幕文字、声音）及音频风格/选曲状态/配音/音效。creative中用户有方向时A是用户方向专业扩展版，B/C是不同演绎；用户无方向时三案均由素材驱动。direct_edit只登记用户唯一明确的执行清单。propose 生成并归档完整 `plan_presentation.md`；show-plans 从有效登记数据重新生成展示文本。需要展示时，按 `../docs/创作计划展示规范.md` 完整发给用户，不能缩成术语摘要。制作工具行为不受该展示功能影响。

shots 必须记录 observation；引用视频需 source_start/source_end，每个 viewer_plan.timeline 行需 source_asset_ids。所有观看参数和audio_contract在候选中锁定。确认后运行 `preproduction.py build-execution-plan --job <job> --version <version>` 生成正式plan，再运行check-execution。交付前用 `plan_alignment.py init/check/render-md` 完成结构化复查；程序校验绑定和结果，实际目检与试听仍由Agent完成。

前置程序只做字段、素材登记、指纹、数量与参数匹配检查；用户授权语义、三个创意的实质差异、素材表现和意图契合由 Agent 判断。大素材指纹仍沿用项目首尾采样规则。render.py 与 manifest 检查确认；其他制作工具仍须 Agent 先执行交接检查。

任务 `brief.output_spec` 指定 width、height、aspect_ratio；前置工具校验宽高与比例一致，creative 三套提案或 direct_edit 清单必须匹配。制作、字幕、图片和QA入口使用 `load_config(job)` 读取任务宽高，未填写的历史任务回退全局 config。视频预览宽不超过540px、高度按任务比例换算到偶数像素，默认仍为540×960。全局配置不被改写。

## 工具清单

| 工具 | 作用 | 任务模式示例 |
|---|---|---|
| `job.py` | 创建、导入、查看任务、生成 manifest | `job.py inspect --job <job>` |
| `preproduction.py` | 检查素材/导演记录、登记计划、确认与制作前检查 | `preproduction.py check-confirmation --job <job>` |
| `plan_alignment.py` | 初始化、校验并生成计划一致性复查报告 | `plan_alignment.py init --job <job> --version v001` |
| `probe_media.py` | 图片/视频规格 | `probe_media.py --job <job> --all` |
| `transcribe.py` | 有声视频转录 | `transcribe.py --job <job> --all` |
| `detect_scenes.py` | 镜头检测与 540px 关键帧 | `detect_scenes.py --job <job> --all` |
| `make_contact_sheet.py` | 低成本镜头拼图 | `make_contact_sheet.py --job <job> --all` |
| `extract_frames.py` | 只对候选段精抽帧 | `extract_frames.py --job <job> --asset-id <id> --start 10 --end 20` |
| `make_subtitles.py` | ASS 字幕、换行、多关键词高亮 | `make_subtitles.py --job <job> --version v001` |
| `voiceover.py` | 用户明确需要后列音色、生成配音与可选SRT | `voiceover.py list-voices` |
| `render.py` | 时间轴预检、渲染 MP4 和封面（支持转场、音效打点、封面标题模板） | `render.py --job <job> --version v001` |
| `make_publish.py` | 发布文案导出工具，不是创作工具；仅导出 plan.publish 已确定的最终文案 | `make_publish.py --job <job> --version v001` |
| `image_edit.py` | 计划驱动的静态图片、预览、封面与图片QA | `image_edit.py --job <job> --version v001 --preview` |
| `image_to_video.py` | 计划驱动的图片动效 MP4 + 封面 | `image_to_video.py --job <job> --version v001 --preview` |
| `check_output.py` | 每版规格、解码、黑屏、冻结、音量、6 帧 | `check_output.py --job <job> --version v001` |
| `bgm_fetch.py` | 联网查找 CC BY 候选（须经用户同意） | `bgm_fetch.py "funny quirky" --job <job>` |

运行任一工具的 `--help` 查看完整参数。

## 版本目录与成品命名

- 版本目录：`vNNN-简短描述`（work/versions/ 与 output/ 下同名）。工具按 `vNNN` 前缀自动解析，`--version` 只传 `v001`；同前缀多个目录会报错。
- 视频成品名由 render.py 按 plan 生成：`简短描述-bgm风格-配音风格.mp4`（描述取 plan.title，bgm 风格取合同风格，配音风格为 原声、配音、原声+配音或无人声；完全无声时省略后两段）。重渲会自动清理同目录旧 mp4。
- 图片成片：`image_edit.py`任务模式生成固定`image.png`与`cover.png`；图片动效按plan中的BGM/SFX命名，有声音但无原声时标记“无人声”，完全无声时省略声音后缀。
- `check_output.py` / `job.py manifest` 自动定位目录内唯一 mp4；时长区间以 `brief.json.target_duration_sec` 为准（默认 8~15 秒）。

## plan.json（内含执行时间轴）核心字段

发布与画面文案候选、素材依据及镜头理由见 [文案与镜头创作契约](../docs/文案与镜头创作契约.md)。每案内部先完成候选比较，并在候选中锁定 execution_mode、逐镜头execution_intent或图片合同及audio_contract；展示最终选择和会改变观看感受的参数。`build-execution-plan --job <job> --version <version>` 从当前授权确定性生成正式plan，`check-execution`逐字段防止丢失或擅改。导出阶段不创作文案，也不补创意默认值。

```json
{
  "schema_version": 1,
  "job_id": "yyyy-mm-dd-主题",
  "version": "v001",
  "title": "标题",
  "source_asset_ids": ["0123456789abcdef"],
  "creative_origin": "original",
  "reference_policy": "analysis_only",
  "parent_version": null,
  "format": "video_timeline",
  "cover_time": 0.5,
  "cover": {"template": "top_banner", "title": "封面大标题", "subtitle": "可选副标题"},
  "audio_contract": {
    "policy": "silent_allowed",
    "original_audio": {"preserve": false, "gain": 0, "normalize": {"enabled": false, "integrated_lufs": -16, "true_peak_db": -1.5, "lra": 11}, "fade_in": 0, "fade_out": 0, "dialogue_priority": false},
    "bgm": {"enabled": false, "asset": null, "fingerprint": null, "style": null, "volume": 0, "fade_in": 0, "fade_out": 0, "ducking": {"enabled": false, "target": "original_audio", "amount_db": 0}, "license": null, "attribution": null},
    "voiceover": {"asset": "work/audio/voiceover/<id>/voiceover.mp3", "fingerprint": {"algorithm": "sha256-full", "sha256": "...", "size": 12345}, "voice": "zh-CN-XiaoxiaoNeural", "voice_name": "晓晓", "text": "完整配音文案", "script_source": "ai_director", "subtitles": true, "subtitle_asset": "work/audio/voiceover/<id>/voiceover.srt", "subtitle_fingerprint": {"algorithm": "sha256-full", "sha256": "...", "size": 456}, "volume": 1.0, "duration_sec": 4.2},
    "sfx": []
  },
  "publish": {"title": "发布标题(≤55字)", "description": "发布正文描述", "hashtags": ["话题1"]},
  "segments": [{"asset_id": "0123456789abcdef", "in": 10.0, "out": 14.0, "speed": 1.0, "focus_x": 0.5,
                "transition": {"type": "fade", "duration": 0.5}, "keywords": ["关键词"], "reason": "选段理由"}]
}
```

- `speed` 仅允许 0.5～2.0，音画使用同一速度；越界在渲染前拒绝。
- `focus_x` 为 0～1；`cover_time` 必须处于成片时间内（`cover.time` 可单独覆盖）。
- `transition` 写在前一片段上，对下一段生效；类型见 schemas/plan.schema.json 枚举，duration 0.2~1.5s 且短于相邻两段；转场重叠会缩短成片总时长。
- `sfx` 最多 10 个，`at` 为成片时间轴秒数，volume 0~1；音效在指定时刻叠加，不参与 `audio.policy=required` 判定。
- `cover.template`：`top_banner` / `center_pop` / `lower_bar`；title 自动换行最多 2 行；缺省为纯抽帧封面。
- `publish` 供 `make_publish.py` 生成 `output/vNNN/publish.txt`；`check_output.py` 会把缺失 publish.txt 记为 issue。
- 新计划的 `audio_contract` 是唯一声音执行依据：原声、BGM、可选配音、音效分别记录开关、具体资产指纹、音色/文案来源、字幕决定、增益/音量、淡入淡出、标准化、ducking和叙事作用。没有配音时省略`voiceover`字段。完全静音输出无音轨MP4；policy=required与空声音合同冲突时拒绝。使用CC BY BGM时必须记录license和attribution。
- 旧计划缺少audio_contract时仍可读取旧audio/sfx字段，但工具明确输出legacy fallback提示；新计划不能依赖旧默认值。
- 数据结构见 `schemas/`；更严格的媒体范围、路径和音频校验由渲染预检完成。

## 缓存与资源

- `cache/media/<asset_id>/`：永久客观缓存，可删除后重建，不包含创意文案。
- `library/bgm/tracks/`：正式 BGM；`library/bgm/candidates/`：下载候选；`library/licenses/`：授权凭证。
- 重型步骤在 8GB 电脑上必须串行，不要同时跑转录、镜头检测和渲染。

## workflow 4 参考学习命令

新增 job.py import --role reference --origin user|agent --reason <依据> [--source-url <来源>]；参考仅复制入任务references，不参与input扫描。新增preproduction命令check-material、check-references、mapping-digest、check-mapping，均必须带--job。详细顺序、无参考路径和摘要算法见 `../docs/reference_analysis.md`。

video_timeline必须text_source=approved_viewer_plan，渲染直接按确认文字原文、时间及位置重建ASS。图片动效按image_segments逐段执行已确认时间轴，命令只传--job/--version，可加--preview。manifest要求qa/reference_alignment.json，并归档参考学习追溯。

## 用户修改与图片时间轴

- `mark-presented --job <job>`：与首次完整三案展示同步记录。
- `apply-feedback --job <job> --from-revision rNNN --select A --user-message "真实原话" --summary "修改说明"`：更新内部完整草案与依赖后调用，自动登记新版并按修改授权；加`--show-again`则只登记等待。
- image_motion填写image_segments（每段asset_id/start/end/motion）和edge_fades，text_source=approved_viewer_plan；每段与viewer_plan逐项一致。motion支持缩放1～1.5与x/y相对位置0～1起止插值，段落硬切，音频/音效/封面由plan执行。详见07。
- 图片段支持 `fill_frame: true` 做等比裁切铺满，`vertical_stack` 支持登记了两张素材的上下拼图。视频任务可将 GIF 放在任务的 `work/overlays/`，在 brief 的 `gif_overlay` 记录任务相对 `path` 和 `fingerprint`。执行校验绑定该附件，预览与正式版均在左下角全程循环。

## 预览、静态图与BGM

选择creative方案或授权direct_edit后，先完成同一份`plan.json（内含执行时间轴）`并运行check-execution。视频/图片动效带`--preview`输出`preview.mp4`、`preview_cover.png`、`publish.txt`；静态图输出`preview.png`、`preview_cover.png`、`publish.txt`。用户看过并明确同意后才运行正式命令。

静态图任务模式只接受`--job`、`--version`、`--preview`、`--replace-delivered`，内容全部来自plan。

用户明确授权联网后，在brief设置`bgm_search_allowed=true`。每任务只搜索一次，count为1至5。搜索命令：`bgm_fetch.py "funny quirky" --count 5 --job <job>`；采用命令：`bgm_fetch.py --adopt <候选名称> --job <job>`。adopt只接受当前任务登记且指纹未变化的候选，CC BY署名进入plan和manifest。

## 正式成片一致性复查

```powershell
.\.venv\Scripts\python.exe tools\plan_alignment.py init --job <job> --version v001
# Agent完整查看成品后填写 qa/plan_alignment.json
.\.venv\Scripts\python.exe tools\plan_alignment.py check --job <job> --version v001
.\.venv\Scripts\python.exe tools\plan_alignment.py render-md --job <job> --version v001
```

该JSON绑定当前plan、approval、正式输出指纹和render_command，并逐项覆盖全部确认镜头或图片段。manifest同时验证JSON与由其生成的Markdown；手写一句“计划一致”不能通过。
