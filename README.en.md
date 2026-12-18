# Video Studio Agent

English · [简体中文](README.md)

A local, single-user AI video production workbench: the web app manages assets, conversations, storylines, versions and finished works; a local agent (Codex CLI or a custom OpenAI-compatible model) understands the request and directs the creative work; deterministic tools inside the project handle reproducible media processing, rendering and QA.

- Everything runs locally: asset analysis, task records, FFmpeg / HyperFrames rendering, QA and delivery manifests all happen in this directory — no cloud rendering or cloud storage.
- Default output: Douyin / TikTok vertical 1080×1920, 9:16, 30 fps, usually 8–15 seconds (your own requirements take precedence).
- No BGM, voiceover, filters, colour grading or upscaling by default; they are enabled only after you explicitly authorise them.

## Interface

Video creation: describe the request, pick assets and switch the execution model on a single screen, with the task list on the left.

![Video creation](docs/screenshots/01-creation.jpg)

Asset library: search reusable assets by person, scene, aspect ratio and type.

![Asset library](docs/screenshots/02-library.jpg)

Model configuration: besides the local Codex CLI, you can connect a custom OpenAI-compatible endpoint.

![Model configuration](docs/screenshots/03-model-config.jpg)

## What it does

- **Conversational creation**: upload video / image / audio and describe what you want; the agent first understands the material, then proposes three different storylines (A/B/C) — or one deterministic DIRECT checklist — for you to choose from.
- **Preview before the final render**: once a storyline is selected the agent writes a numeric `SPEC.md`, builds the current version and delivers a low-res full preview or a local HyperFrames Studio preview; the final render happens only after you have watched it and explicitly said "render this version".
- **Two production chains**: HyperFrames (HTML + GSAP timeline, suited to motion graphics, caption cards and complex layouts) and FFmpeg (video timelines, image motion, static images).
- **QA and delivery**: technical QA (specs, decoding, black frames, freezes, loudness, frame sampling), a structured plan-alignment review, cover image, publish copy and a traceable `manifest.json`; finished works enter the works library.
- **Asset and works libraries**: reusable asset management, person / scene tags, and history of tasks and versions.
- **Optional capabilities** (explicit authorisation required): Edge TTS voiceover, local OpenVoice voice, online BGM search (Incompetech only, CC BY) and transcription of original audio (faster-whisper).

## It also works as a local workspace

The web app is only one entry point. The directory itself is a self-contained local workspace: creative rules live in `AGENTS.md`, step-by-step playbooks in `playbooks/`, output contracts in `schemas/`, deterministic tools in `tools/` and skill material in `.agents/skills/`. Any AI coding or collaboration tool that can read project files and run commands — WorkBuddy, Claude Code and Codex CLI, for example — can open this directory and drive the same toolchain under the conventions in `AGENTS.md`, without going through the web interface.

- **Rules and boundaries**: the tool reads `AGENTS.md` first for creative routing, authorisation boundaries and delivery requirements, then loads the step-by-step playbooks in `playbooks/` as needed.
- **Skills**: `.agents/skills/` ships skill material for HyperFrames, GSAP, Figma, reference-video analysis, style sampling and more, organised as the skill directory convention used inside the project, so tools that support that convention can read it directly.
- **Toolchain**: the command-line tools in `tools/` handle import, analysis, rendering, QA and delivery — the same commands the web interface calls under the hood.
- **One set of data**: both ways share the `jobs/` task directories and their artefacts, so you can switch between them or mix them at any time.

## How it works

```text
Browser (http://127.0.0.1:8765)
   │  app/server.py  — single-user local service: tasks, asset library, works library
   ▼
app/agent_gateway.py — calls the local Codex CLI (`codex exec`) or a custom Chat Completions bridge
   │  the subprocess reads AGENTS.md, playbooks/ and schemas/, and calls the CLI tools in tools/
   ▼
jobs/<date-topic>/ — brief, assets, storylines, SPEC, plan.json, composition, QA, final output
   │
   ├─ tools/hyperframes_pipeline.py → runtime/hyperframes + runtime/browser + tools/bin/ffmpeg
   └─ tools/render.py / image_*.py / voiceover.py / check_output.py / plan_alignment.py / job.py
```

- Two agent backends:
  1. **Local Codex CLI**: must be installed and signed in (`codex login`, or set `CODEX_API_KEY`). The workbench looks for `codex.exe` on `PATH` and also checks the Microsoft Store package `OpenAI.Codex`.
  2. **Custom model**: add an OpenAI-compatible Chat Completions endpoint (address, model ID, API key) in the model settings of the web app; HTTPS is required, plain HTTP is allowed for local addresses. The endpoint must support **image input, tool calls, tool-result continuation and JSON output**, and the UI tests each of these before saving. Codex CLI still executes the local project tools — only the model is replaced; the API key is encrypted with Windows DPAPI in `.workbench-local/models.json`.
- The workbench is a single-user local service that listens on `127.0.0.1` only, validates the Host header and uses a local token regenerated on every start.

## Requirements

Currently targets **Windows 10/11 x64** (PowerShell 5.1+).

| Component | Requirement | Where the code expects it |
|---|---|---|
| Python | 3.12 | `.venv\Scripts\python.exe` |
| Python packages | `tools/requirements.txt` (or the pinned `tools/requirements-lock.txt`) | installed into `.venv` |
| FFmpeg / FFprobe | Windows builds (not shipped) | `tools\bin\ffmpeg.exe`, `tools\bin\ffprobe.exe` (or set `FFMPEG_BIN`) |
| Node.js | >= 22.19 (developed on v24.11.1) | `runtime\node\node.exe` |
| HyperFrames | npm package `hyperframes` (developed on 0.10.25) | `runtime\hyperframes\bin\hyperframes.mjs` |
| Chrome | chrome-headless-shell win64 | `runtime\browser\chrome-headless-shell-win64\chrome-headless-shell.exe` |
| Agent backend | Codex CLI (signed in) or a custom OpenAI-compatible endpoint | system install / web configuration |
| Optional: OpenVoice | PyTorch + OpenVoice V2 runtime and model files | `.voice-local\openvoice\` (about 1.4 GB, not shipped) |

> The repository does not include `.venv/`, `runtime/`, `tools/bin/*.exe` or `.voice-local/` — these are local runtimes; prepare them on a new machine with the deployment steps below.

## Deployment

Run all commands in the project root (PowerShell).

### 1. Python virtual environment

Install Python 3.12, then create the virtual environment and install the dependencies:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r tools\requirements.txt
```

Use `tools\requirements-lock.txt` to reproduce the development environment exactly. `requirements.txt` includes `faster-whisper` (transcription), `scenedetect`, `opencv-python-headless`, `pillow`, `jsonschema` and `edge-tts` (voiceover).

### 2. FFmpeg / FFprobe

Download `ffmpeg.exe` and `ffprobe.exe` from ffmpeg.org or a trusted Windows build (BtbN, gyan.dev) and put them in `tools\bin\`. The HyperFrames adapter always uses `tools\bin\ffmpeg.exe` / `ffprobe.exe`, so that location is recommended (`common.py` also honours the `FFMPEG_BIN` environment variable).

### 3. Node and HyperFrames

1. Download the Node.js 24.x Windows x64 portable archive and put `node.exe` at `runtime\node\node.exe`.
2. Install HyperFrames: `npm install hyperframes@0.10.25` (or `npx hyperframes`), place the result in `runtime\hyperframes\`, and make sure `runtime\hyperframes\bin\hyperframes.mjs` and `runtime\hyperframes\node_modules\` exist.

### 4. Chrome headless shell

Download the `chrome-headless-shell` win64 archive from Chrome for Testing, extract it to `runtime\browser\chrome-headless-shell-win64\` and confirm that `chrome-headless-shell.exe` exists.

### 5. Agent backend

- **Option A (default)**: install Codex CLI and sign in:

  ```powershell
  codex login        # or set the CODEX_API_KEY environment variable
  ```

- **Option B**: skip the Codex sign-in and add a custom OpenAI-compatible endpoint (address, model ID, API key) in the model settings at the top right of the web app; it is ready once the connection test passes.

### 6. Optional components

- **Voiceover**: online Edge TTS (`edge-tts` is already in requirements); text is sent out only after you explicitly ask for a voiceover. "My voice" uses local OpenVoice V2: prepare `.voice-local\openvoice\` yourself (converter model, engine, runtime) and install PyTorch; nothing is shipped by default.
- **Transcription**: `faster-whisper` is in requirements; the first run downloads the model (default `small`, CPU / int8) and later runs reuse the cache.
- **BGM / sound effects / fonts**: put your own files in `library\bgm\tracks\`, `library\sfx\` and `library\fonts\`, and make sure their licences allow commercial use.

### 7. Start and self-check

```powershell
# start (http://127.0.0.1:8765 by default, opens the browser automatically)
.\.venv\Scripts\python.exe app\server.py
# or double-click 启动视频工作室.vbs; options: --port 9000, --no-browser, --desktop

# environment diagnostics (HyperFrames / memory / browser / FFmpeg)
.\.venv\Scripts\python.exe tools\hyperframes_pipeline.py doctor

# regression tests (unittest, no pytest needed, about 5–6 minutes)
cd tests
..\.venv\Scripts\python.exe -m unittest discover -s . -p "test_*.py"
```

> If `doctor` reports `Settings lock: Locked`: the adapter clears stale locks older than 10 seconds before every call (`runtime\config\config.json.lock`); if the message persists, make sure no HyperFrames process is running, delete the file and retry.
>
> The Memory check in `doctor` requires at least 2 GB of available memory; it can also fail when total memory is fine but background programs hold a lot of it — close other programs and retry. It does not affect a render that already passed `check`.

## Usage flow

1. Double-click `启动视频工作室.vbs` (or run `.venv\Scripts\python.exe app\server.py`) and open `http://127.0.0.1:8765`.
2. Upload assets (video / image / audio / GIF) and describe what you want; the workbench hands the real user action to the local agent.
3. In creative mode the agent presents three different storylines; you pick one, combine them or ask for changes. A single unambiguous mechanical operation uses DIRECT.
4. After the selection the agent writes the numeric SPEC, builds the current version and delivers a regular media preview or a HyperFrames Studio preview.
5. Watch the current preview and request changes, or say explicitly "render this version" — only then the final render happens.
6. Final videos / static images enter the works library after QA, cover image, publish copy and `manifest.json`.

The idle service exits by itself after the last tab is closed; if a task is running, wait until it finishes.

## Agent commands (CLI)

Normal use goes through the web app. The commands below are the project tools the agent actually calls during a task, and you can reproduce the flow by hand:

```powershell
# create a task and import assets
.\.venv\Scripts\python.exe tools\job.py create --topic "topic"
.\.venv\Scripts\python.exe tools\job.py import --job yyyy-mm-dd-topic D:\assets\a.mp4
.\.venv\Scripts\python.exe tools\job.py inspect --job yyyy-mm-dd-topic

# asset checks and analysis-record validation
.\.venv\Scripts\python.exe tools\preproduction.py check-inputs --job yyyy-mm-dd-topic
.\.venv\Scripts\python.exe tools\preproduction.py check-material --job yyyy-mm-dd-topic
.\.venv\Scripts\python.exe tools\preproduction.py check-analysis --job yyyy-mm-dd-topic

# register the three storylines, show them and record the user's real choice
.\.venv\Scripts\python.exe tools\preproduction.py propose --job yyyy-mm-dd-topic
.\.venv\Scripts\python.exe tools\preproduction.py show-plans --job yyyy-mm-dd-topic
.\.venv\Scripts\python.exe tools\preproduction.py confirm --job yyyy-mm-dd-topic --select A --user-message "the user's actual confirmation"

# after the selection: finish SPEC, execution_draft and composition, then generate and check the execution plan
.\.venv\Scripts\python.exe tools\preproduction.py build-execution-plan --job yyyy-mm-dd-topic --version v001
.\.venv\Scripts\python.exe tools\preproduction.py check-execution --job yyyy-mm-dd-topic --version v001

# HyperFrames check, six-frame review and Studio preview
.\.venv\Scripts\python.exe tools\hyperframes_pipeline.py check --job yyyy-mm-dd-topic --version v001
.\.venv\Scripts\python.exe tools\hyperframes_pipeline.py snapshot --job yyyy-mm-dd-topic --version v001 --frames 6
.\.venv\Scripts\python.exe tools\hyperframes_pipeline.py preview --job yyyy-mm-dd-topic --version v001

# final render, only after the user explicitly approves the current preview
.\.venv\Scripts\python.exe tools\hyperframes_pipeline.py render --job yyyy-mm-dd-topic --version v001 --workers 1

# technical QA; fill in the plan-alignment and reference reviews after actually watching the final video
.\.venv\Scripts\python.exe tools\check_output.py --job yyyy-mm-dd-topic --version v001
.\.venv\Scripts\python.exe tools\plan_alignment.py init --job yyyy-mm-dd-topic --version v001
.\.venv\Scripts\python.exe tools\plan_alignment.py check --job yyyy-mm-dd-topic --version v001
.\.venv\Scripts\python.exe tools\plan_alignment.py render-md --job yyyy-mm-dd-topic --version v001

# delivery manifest, after the user has checked the final output
.\.venv\Scripts\python.exe tools\job.py manifest --job yyyy-mm-dd-topic --version v001
```

Regular FFmpeg work, image motion and static images keep using the existing tools; preview commands take `--preview`, final commands do not. Publish copy is exported by `make_publish.py`. Run any tool with `--help` for the full parameter list.

> A HyperFrames composition must load GSAP itself, for example `<script src="assets/gsap.min.js"></script>`, with `gsap.min.js` placed in `composition\assets\` (copy it from `runtime\hyperframes\dist\vendor\npm\gsap@3.15.0\dist\gsap.min.js`). Without it `check` reports `Composition uses GSAP but no GSAP script is loaded`.

## Directory layout

| Path | Purpose |
|---|---|
| `AGENTS.md` | master rules, authorisation boundaries and creative routing for the agent |
| `app/` | local web app, task sessions, model settings and works library (`server.py` entry point) |
| `playbooks/` | step-by-step creative playbooks (00–09), read on demand by the agent |
| `docs/` | workflow, presentation rules, reference analysis, known limitations and other notes |
| `schemas/` | JSON Schemas for storylines, plans, QA and delivery contracts |
| `tools/` | deterministic media tools and dependency lists (see `tools/README.md`) |
| `tools/bin/` | FFmpeg / FFprobe (placed by you, not distributed with the repository) |
| `tests/` | regression tests (unittest) |
| `jobs/` | task directories: assets, storylines, SPEC, versions, QA and outputs (local data) |
| `cache/media/` | rebuildable objective asset-analysis cache (local data) |
| `library/` | BGM, sound effects, fonts and licences for this workspace |
| `runtime/` | standalone Node, Chrome, HyperFrames, configuration and caches (local runtime) |
| `.venv/` / `.voice-local/` | standalone Python and local voice environments (local runtime) |
| `.agents/skills/` | skill material shipped with the project (HyperFrames, GSAP, Figma, reference-video analysis, style sampling, …) |

See [workflow](docs/workflow.md), [storyline presentation rules](docs/创作计划展示规范.md) and [tool reference](tools/README.md) for the detailed flow. Reference-video analysis is described in [reference analysis](docs/reference_analysis.md), and usage boundaries in [known limitations](docs/known-limitations.md).

## Known limitations and notes

- Automated QA does not replace watching the video and listening to the audio; key frames do not represent the full motion.
- On 8 GB machines run transcription, scene detection and final renders serially; HyperFrames defaults to a single worker (`--workers 1`) with browser GPU disabled.
- When a render finishes (and when the next render starts) the adapter cleans leftover transaction directories under `output\` (`..*.hf-transaction-*`); if one is locked by another program at that moment, it is retried at the next render.
- Changing assets in `input/` requires re-registering the fingerprints through `job.py import --replace`; otherwise previous approvals and plans become invalid.
- Never invent facts that are not in the material, and never promise traffic or virality.
- Before publishing to an online platform, confirm the licences of assets, music, fonts and effects and the platform rules yourself; `manifest.json` records the assets and third-party material used.
- This version targets Windows and a single local user; there is no multi-user isolation, permission system or cross-platform support.
