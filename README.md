# Video Studio Agent

[English](README.en.md) · 简体中文

本地单用户 AI 视频创作工作台：网页负责素材、对话、故事线、版本和作品管理；本地 Agent（Codex CLI 或自定义 OpenAI 兼容模型）负责理解需求与创作；项目内的确定性工具负责可复现的媒体处理、渲染和质检。

- 全流程本地运行：素材分析、任务记录、FFmpeg / HyperFrames 渲染、QA 和交付清单都在本目录完成，不依赖云渲染或云存储。
- 默认成片规格：抖音 / TikTok 竖屏 1080×1920、9:16、30fps，通常 8～15 秒（以用户要求为准）。
- 默认不添加 BGM、配音、滤镜、调色或画质增强；只有用户明确授权后才启用。

## 界面预览

视频创作：在同一屏里描述需求、选择素材、切换执行模型，左侧管理任务列表。

![视频创作界面](docs/screenshots/01-creation.jpg)

素材库：按人物、场景、比例和类型检索可复用素材。

![素材库](docs/screenshots/02-library.jpg)

模型配置：除本机 Codex CLI 外，可接入自定义的 OpenAI 兼容接口。

![模型配置](docs/screenshots/03-model-config.jpg)

## 它能做什么

- **对话式创作**：上传视频 / 图片 / 音频并描述想做什么，Agent 先理解素材，再给出 A/B/C 三条不同的故事线（或一份确定性 DIRECT 执行清单），由你选择。
- **预览后再定稿**：选中故事线后 Agent 写数字化 `SPEC.md` 并制作当前版本，交付低清完整预览或本地 HyperFrames Studio 预览；你看过并明确说“按这版出正式”后才正式渲染。
- **两条制作链**：HyperFrames（HTML + GSAP 时间轴，适合图形动效、字幕卡、复杂排版）与 FFmpeg（视频剪辑时间轴、图片动效、静态图）。
- **成片质检与交付**：技术 QA（规格、解码、黑屏、冻结、音量、抽帧）、结构化计划一致性复查、封面、发布文案、可追溯 `manifest.json`，正式作品进入作品库。
- **素材库与作品库**：可复用素材管理、人物 / 场景标签、历史任务和版本回看。
- **可选能力**（需用户明确授权）：Edge TTS 配音、本地 OpenVoice 音色、BGM 联网检索（仅 Incompetech，CC BY）、原声转录（faster-whisper）。

## 也可以直接当本地工作空间用

网页只是入口之一。这个目录本身就是一个自包含的本地工作空间：创作规则写在 `AGENTS.md`，分步骤手册在 `playbooks/`，产物契约在 `schemas/`，确定性工具在 `tools/`，技能资料在 `.agents/skills/`。任何能读取项目文件并执行命令的 AI 编程或协作工具——例如 WorkBuddy、Claude Code、Codex CLI——都可以直接打开这个目录，按 `AGENTS.md` 的约定驱动同一套工具链完成创作，不必经过网页界面。

- **规则与边界**：工具先读 `AGENTS.md` 了解创作路由、授权边界和交付要求，再按需读取 `playbooks/` 里的分步手册。
- **技能**：`.agents/skills/` 随项目分发 HyperFrames、GSAP、Figma、参考片分析、风格采样等技能资料，按项目内约定的技能目录组织，支持该约定的工具可以直接读取。
- **工具链**：`tools/` 下的命令行工具负责导入、分析、渲染、质检和交付，与网页界面背后调用的是同一批命令。
- **同一份数据**：两种方式共用 `jobs/` 任务目录和产物，可以随时切换或混用。

## 工作原理

```text
浏览器 (http://127.0.0.1:8765)
   │  app/server.py  —— 单用户本机服务，管理任务、素材库、作品库
   ▼
app/agent_gateway.py —— 调用本机 Codex CLI（`codex exec`）或自定义 Chat Completions 桥接
   │  子进程读取项目 AGENTS.md、playbooks/、schemas/，调用 tools/ 下的命令行工具
   ▼
jobs/<日期-主题>/ —— brief、素材、故事线、SPEC、plan.json、composition、QA、成品
   │
   ├─ tools/hyperframes_pipeline.py → runtime/hyperframes + runtime/browser + tools/bin/ffmpeg
   └─ tools/render.py / image_*.py / voiceover.py / check_output.py / plan_alignment.py / job.py
```

- Agent 后端有两种选择：
  1. **本机 Codex CLI**：需要已安装并登录（`codex login`，或设置 `CODEX_API_KEY`）。工作台会在 `PATH` 中查找 `codex.exe`，也会查找 Windows 应用商店版 `OpenAI.Codex` 包。
  2. **自定义模型**：在网页模型设置里添加 OpenAI 兼容的 Chat Completions 接口（必须 HTTPS，本机地址可用 HTTP）。接口需支持**图片输入、工具调用、工具结果续接和 JSON 输出**，保存前界面会逐项测试。Codex CLI 仍负责执行本机项目工具，只是模型换成你的接口；API Key 用 Windows DPAPI 加密保存在 `.workbench-local/models.json`。
- 工作台是单用户本机服务，只监听 `127.0.0.1`，校验 Host 和每次启动随机生成的本地 Token。

## 环境要求

当前面向 **Windows 10/11 x64**（PowerShell 5.1+）。

| 组件 | 要求 | 代码期望的位置 |
|---|---|---|
| Python | 3.12 | `.venv\Scripts\python.exe` |
| Python 依赖 | `tools/requirements.txt`（或锁定版本 `tools/requirements-lock.txt`） | 安装进 `.venv` |
| FFmpeg / FFprobe | Windows 构建（仓库不附带） | `tools\bin\ffmpeg.exe`、`tools\bin\ffprobe.exe`（或设 `FFMPEG_BIN`） |
| Node.js | >= 22.19（开发环境 v24.11.1） | `runtime\node\node.exe` |
| HyperFrames | npm 包 `hyperframes`（开发环境 0.10.25） | `runtime\hyperframes\bin\hyperframes.mjs` |
| Chrome | chrome-headless-shell win64 | `runtime\browser\chrome-headless-shell-win64\chrome-headless-shell.exe` |
| Agent 后端 | Codex CLI（已登录）或自定义 OpenAI 兼容接口 | 系统安装 / 网页配置 |
| 可选：OpenVoice | PyTorch + OpenVoice V2 运行时与模型文件 | `.voice-local\openvoice\`（约 1.4 GB，仓库不附带） |

> 仓库不包含 `.venv/`、`runtime/`、`tools/bin/*.exe`、`.voice-local/`，这些属于本地运行时；新机器按下面的部署步骤自备。

## 部署

以下命令均在项目根目录（PowerShell）执行。

### 1. Python 虚拟环境

安装 Python 3.12 后创建虚拟环境并安装依赖：

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r tools\requirements.txt
```

需要完全复现开发环境时改用 `tools\requirements-lock.txt`。`requirements.txt` 包含 `faster-whisper`（转录）、`scenedetect`、`opencv-python-headless`、`pillow`、`jsonschema`、`edge-tts`（配音）。

### 2. FFmpeg / FFprobe

从 ffmpeg.org 或可信的 Windows 构建（如 BtbN、gyan.dev）下载 `ffmpeg.exe` 与 `ffprobe.exe`，放到 `tools\bin\`。HyperFrames 适配器固定使用 `tools\bin\ffmpeg.exe` / `ffprobe.exe`，所以推荐直接放这里（`common.py` 也支持 `FFMPEG_BIN` 环境变量）。

### 3. Node 与 HyperFrames

1. 下载 Node.js 24.x Windows x64 便携包，把 `node.exe` 放到 `runtime\node\node.exe`。
2. 安装 HyperFrames：`npm install hyperframes@0.10.25`（或 `npx hyperframes`），把安装结果放到 `runtime\hyperframes\`，确认存在 `runtime\hyperframes\bin\hyperframes.mjs` 与 `runtime\hyperframes\node_modules\`。

### 4. Chrome headless shell

下载 Chrome for Testing 的 `chrome-headless-shell` win64 压缩包，解压到 `runtime\browser\chrome-headless-shell-win64\`，确认 `chrome-headless-shell.exe` 存在。

### 5. Agent 后端

- **方式 A（默认）**：安装 Codex CLI 并登录：

  ```powershell
  codex login        # 或设置环境变量 CODEX_API_KEY
  ```

- **方式 B**：不登录 Codex，在网页右上角模型设置中添加自定义 OpenAI 兼容接口（地址、模型 ID、API Key），通过界面连接测试后即可使用。

### 6. 可选组件

- **配音**：使用在线 Edge TTS（`edge-tts` 已在 requirements 中），只有用户明确要求配音后才会把文案发送出去。“我的音色”使用本地 OpenVoice V2，需要自行准备 `.voice-local\openvoice\`（converter 模型、engine、runtime）并安装 PyTorch，仓库默认不附带。
- **转录**：`faster-whisper` 已列入 requirements，首次使用会联网下载模型（默认 `small`，CPU / int8），之后复用缓存。
- **BGM / 音效 / 字体**：自行放入 `library\bgm\tracks\`、`library\sfx\`、`library\fonts\`，并确认可商用授权。

### 7. 启动与自检

```powershell
# 启动（默认 http://127.0.0.1:8765，自动打开浏览器）
.\.venv\Scripts\python.exe app\server.py
# 或双击 启动视频工作室.vbs；可选参数：--port 9000、--no-browser、--desktop

# 环境诊断（HyperFrames / 内存 / 浏览器 / FFmpeg）
.\.venv\Scripts\python.exe tools\hyperframes_pipeline.py doctor

# 回归测试（unittest，无需 pytest，约 5～6 分钟）
cd tests
..\.venv\Scripts\python.exe -m unittest discover -s . -p "test_*.py"
```

> 若 `doctor` 提示 `Settings lock: Locked`：适配器每次调用前会自动清理超过 10 秒的陈旧锁（`runtime\config\config.json.lock`）；若仍提示，确认没有 HyperFrames 进程在运行后手动删除该文件再试。
>
> `doctor` 的 Memory 检查要求可用内存不低于 2 GB；总内存足够但后台程序占用高时也会报这一项，关闭其他程序后重试即可。它不影响已通过 `check` 的渲染流程本身。

## 使用流程

1. 双击 `启动视频工作室.vbs`（或运行 `.venv\Scripts\python.exe app\server.py`），打开 `http://127.0.0.1:8765`。
2. 上传素材（视频 / 图片 / 音频 / GIF）并描述想做什么；工作台把真实用户操作转交给本地 Agent。
3. creative 模式下 Agent 展示三条不同故事线，你选择一条或组合、修改；唯一明确的机械操作使用 DIRECT。
4. 选中后 Agent 编写数字化 SPEC、制作当前版本并交付普通媒体预览或 HyperFrames Studio 预览。
5. 看过当前预览后提出修改，或明确说“按这版出正式”——只有这时才正式渲染。
6. 正式视频 / 静态图通过 QA、封面、发布文案和 `manifest.json` 后进入作品库。

关闭最后一个页签后，空闲服务会自动退出；有任务进行中时等任务完成再退出。

## Agent 命令（命令行）

正常使用网页即可，以下命令是 Agent 在任务中实际调用的项目工具，也可手工复现流程：

```powershell
# 创建任务、导入素材
.\.venv\Scripts\python.exe tools\job.py create --topic "主题"
.\.venv\Scripts\python.exe tools\job.py import --job yyyy-mm-dd-主题 D:\素材\a.mp4
.\.venv\Scripts\python.exe tools\job.py inspect --job yyyy-mm-dd-主题

# 素材检查、分析记录校验
.\.venv\Scripts\python.exe tools\preproduction.py check-inputs --job yyyy-mm-dd-主题
.\.venv\Scripts\python.exe tools\preproduction.py check-material --job yyyy-mm-dd-主题
.\.venv\Scripts\python.exe tools\preproduction.py check-analysis --job yyyy-mm-dd-主题

# 登记三条故事线、展示、记录用户真实选择
.\.venv\Scripts\python.exe tools\preproduction.py propose --job yyyy-mm-dd-主题
.\.venv\Scripts\python.exe tools\preproduction.py show-plans --job yyyy-mm-dd-主题
.\.venv\Scripts\python.exe tools\preproduction.py confirm --job yyyy-mm-dd-主题 --select A --user-message "用户真实确认原话"

# 选中后完成 SPEC、execution_draft 和 composition，再生成并检查执行计划
.\.venv\Scripts\python.exe tools\preproduction.py build-execution-plan --job yyyy-mm-dd-主题 --version v001
.\.venv\Scripts\python.exe tools\preproduction.py check-execution --job yyyy-mm-dd-主题 --version v001

# HyperFrames 检查、六帧复查和 Studio 预览
.\.venv\Scripts\python.exe tools\hyperframes_pipeline.py check --job yyyy-mm-dd-主题 --version v001
.\.venv\Scripts\python.exe tools\hyperframes_pipeline.py snapshot --job yyyy-mm-dd-主题 --version v001 --frames 6
.\.venv\Scripts\python.exe tools\hyperframes_pipeline.py preview --job yyyy-mm-dd-主题 --version v001

# 用户明确批准当前预览后正式渲染
.\.venv\Scripts\python.exe tools\hyperframes_pipeline.py render --job yyyy-mm-dd-主题 --version v001 --workers 1

# 技术 QA；实际查看完整成片后填写计划一致性与参考对齐复查
.\.venv\Scripts\python.exe tools\check_output.py --job yyyy-mm-dd-主题 --version v001
.\.venv\Scripts\python.exe tools\plan_alignment.py init --job yyyy-mm-dd-主题 --version v001
.\.venv\Scripts\python.exe tools\plan_alignment.py check --job yyyy-mm-dd-主题 --version v001
.\.venv\Scripts\python.exe tools\plan_alignment.py render-md --job yyyy-mm-dd-主题 --version v001

# 用户核对正式成片后生成交付清单
.\.venv\Scripts\python.exe tools\job.py manifest --job yyyy-mm-dd-主题 --version v001
```

普通 FFmpeg、图片动效和静态图继续使用原有工具；预览命令带 `--preview`，正式命令不带。发布文案由 `make_publish.py` 导出。运行任一工具的 `--help` 查看完整参数。

> HyperFrames composition 的 `index.html` 必须自己引入 GSAP，例如 `<script src="assets/gsap.min.js"></script>`，并把 `gsap.min.js` 放进 `composition\assets\`（可从 `runtime\hyperframes\dist\vendor\npm\gsap@3.15.0\dist\gsap.min.js` 复制）。缺少时 `check` 会报 `Composition uses GSAP but no GSAP script is loaded`。

## 目录

| 路径 | 用途 |
|---|---|
| `AGENTS.md` | 给 Agent 的总规则、授权边界与创作路由 |
| `app/` | 本地网页、任务会话、模型设置与作品库（`server.py` 入口） |
| `playbooks/` | 分步骤创作手册（00～09），Agent 按需读取 |
| `docs/` | 工作流、展示规范、参考分析、已知限制等说明 |
| `schemas/` | 故事线、计划、QA 和交付契约的 JSON Schema |
| `tools/` | 确定性媒体工具与依赖清单（详见 `tools/README.md`） |
| `tools/bin/` | FFmpeg / FFprobe（自行放置，不随仓库分发） |
| `tests/` | 回归测试（unittest） |
| `jobs/` | 任务目录：素材、故事线、SPEC、版本、QA 和成品（本地数据） |
| `cache/media/` | 可重建的客观素材分析缓存（本地数据） |
| `library/` | 本工作区 BGM、音效、字体和授权 |
| `runtime/` | 独立 Node、Chrome、HyperFrames、配置和缓存（本地运行时） |
| `.venv/` / `.voice-local/` | 独立 Python 与本地音色环境（本地运行时） |
| `.agents/skills/` | 随项目分发的技能资料（HyperFrames、GSAP、Figma、参考片分析、风格采样等） |

详细流程见 [工作流](docs/workflow.md)、[故事线展示规范](docs/创作计划展示规范.md) 和 [工具说明](tools/README.md)。参考片分析见 [参考分析说明](docs/reference_analysis.md)，使用边界见 [已知限制](docs/known-limitations.md)。

## 已知限制与注意

- 自动 QA 不能替代人工查看画面和试听；关键帧不代表完整动态过程。
- 8GB 内存机器请串行执行转录、场景检测和正式渲染；HyperFrames 默认单 worker（`--workers 1`）并关闭浏览器 GPU。
- 渲染结束（以及下次渲染开始）时适配器会清理 `output\` 下的事务残留目录（`..*.hf-transaction-*`）；若当时被其他程序占用未能删除，下次渲染时会自动重试。
- 修改 `input/` 中的素材必须通过 `job.py import --replace` 重新登记指纹，否则旧授权与计划失效。
- 不得编造素材中不存在的事实，不承诺流量或爆款。
- 发布到网络平台前请自行确认素材、音乐、字体和字效的授权与平台规则；`manifest.json` 记录所用素材与第三方资产信息。
- 当前版本面向 Windows 和本地单用户，未做多用户隔离、权限系统或跨平台适配。
