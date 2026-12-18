# 用户想法与素材驱动的创作流程

每次制作只处理一个 `jobs/yyyy-mm-dd-主题/`。所有命令显式指定 `--job`，不跨任务读取创意或会话。

## 1. 收素材与可选创意

识别到实际创作意图后执行 `playbooks/00`。默认只请用户上传原视频/照片或提供本地路径；用户可不提供创意，只有主动索取时才发送选题模板。

```powershell
.\.venv\Scripts\python.exe tools\job.py create --topic "主题"
.\.venv\Scripts\python.exe tools\job.py import --job yyyy-mm-dd-主题 <素材路径>
.\.venv\Scripts\python.exe tools\job.py inspect --job yyyy-mm-dd-主题
```

任务已存在时使用 `--resume`。brief 分开记录用户原话、硬要求、Agent 推断和系统默认值。默认视频、1 个成品、8～15 秒、1080×1920、9:16、30fps；不加 BGM、配音、滤镜或画质增强，用户要求优先。

## 2. 先理解素材，再做导演判断

先运行 `preproduction.py check-inputs`。按 01 分析每份素材并写 `material_understanding.json`，只记录实际事实。原声转录默认关闭，只有用户明确要求理解、整理或使用人物说话内容时才执行。

完成 check-material 和参考匹配后，导演写 `director_brief.json`，再运行 check-analysis。客观缓存位于本工作区 `cache/media/<asset_id>/`，任务创意只写任务 work。

## 3. 三条故事线

creative 按 04b 登记 A/B/C 三条故事线，每案包含 world/device/form、观众体验、前两秒、beats、look、sound、素材依据、时长和取舍。任意两案至少两项核心形式不同，恰好一案大胆但可执行。推荐案排第一，不强制 A 延伸用户方向。

direct_edit 仅用于唯一明确的机械操作，只登记 DIRECT。

```powershell
.\.venv\Scripts\python.exe tools\preproduction.py propose --job <job>
```

完整展示后停止等待。只有用户明确授权“方案你定，直接预览”时才采用推荐案继续。选择前不写三份 SPEC、不制作工程、不生成预览。

配音、BGM 和其他可选项只在用户明确需要时开启；不把配音问题当成每次三案的固定问卷。

## 4. 选中、SPEC 与交接

```powershell
.\.venv\Scripts\python.exe tools\preproduction.py confirm --job <job> --selected A --message "用户真实确认原话"
.\.venv\Scripts\python.exe tools\preproduction.py check-confirmation --job <job>
```

选中故事线后按 04c 和 05 创建版本、数字化 `SPEC.md`、execution_draft 和 HyperFrames composition 或 FFmpeg 执行内容，再运行：

```powershell
.\.venv\Scripts\python.exe tools\preproduction.py build-execution-plan --job <job> --version v001
.\.venv\Scripts\python.exe tools\preproduction.py check-execution --job <job> --version v001
```

计划绑定选中故事线、输入、SPEC 和工程指纹。需求、素材、SPEC 或工程变化后旧授权失效；用户修改用 apply-feedback 记录真实原话。

## 5. 预览、正式渲染与交付

HyperFrames 每轮运行 check、至少六帧 snapshot 并实际查看，再启动本地 Studio 预览。FFmpeg/图片工具使用 `--preview`。选择故事线只授权当前版本预览，不授权正式渲染。

用户看过当前预览并明确批准后，HyperFrames 才运行 `hyperframes_pipeline.py render --workers 1`，普通媒体才运行不带 `--preview` 的正式工具。

发布文案由 make_publish 导出。正式成品完成 QA、cover、publish、manifest 后进入作品库；视频和静态图均可管理。

## 6. 素材、音乐与参考

- 多素材属于同一任务的素材池，可横向比较和混剪；不能混用其他任务。
- BGM 未提及则不加。用户要求时先选本工作区曲库，没有契合曲目须先获得联网授权。
- 配音使用任务内资产和指纹；时长超出时先缩短文案，不静默截断或加速。
- 用户指定参考片时按 09 分析；无参考记录 skipped，不擅自联网。参考不能作为成片资产。
- 视频选段用 shot_review 生成起点、中点、终点复核图并实际查看。

状态依次为 `awaiting_materials → ready_for_analysis → ready_for_planning → awaiting_plan_selection → plan_confirmed`。状态只用于展示，真正授权取决于当前输入、候选和归档指纹。
