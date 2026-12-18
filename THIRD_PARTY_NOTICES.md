# Third-Party Notices

本仓库的 MIT 许可证只覆盖本项目自己编写的代码与文档。`.agents/skills/` 下的第三方
技能资料、音效和字体适用各自原有的许可证，不因本仓库的 MIT 许可证而改变。

## 1. HyperFrames 官方技能

- 路径：`.agents/skills/figma/`、`.agents/skills/gsap/`、`.agents/skills/hyperframes/`、
  `.agents/skills/hyperframes-cli/`、`.agents/skills/hyperframes-registry/`、
  `.agents/skills/media-use/`、`.agents/skills/remotion-to-hyperframes/`、
  `.agents/skills/reverse-any-video/`、`.agents/skills/slideshow/`、
  `.agents/skills/style-sampling/`
- 来源：<https://github.com/heygen-com/hyperframes>（npm 包 `hyperframes`）
- 许可证：Apache License 2.0
- 说明：这些目录随 HyperFrames 插件分发，本项目未修改其源文件，仅作为运行时依赖随仓库
  提供。Apache-2.0 要求再分发时保留版权声明与许可证文本；上游仓库的完整许可证见
  <https://github.com/heygen-com/hyperframes/blob/main/LICENSE>。
- 版本说明：`.agents/skills/` 来自 HyperFrames 插件分发版，与 npm 包
  `hyperframes@0.10.25` 内置的 `dist/skills/` 存在版本差异（例如
  `media-use/scripts/resolve.mjs` 在插件版是转发 shim，npm 版是完整实现）。这是上游两个
  分发渠道的差异，不是本项目的修改。
- 升级方式：`npx hyperframes skills update`（本项目渲染管线设置
  `HYPERFRAMES_SKIP_SKILLS=1`，不会自动改动这些文件）。

## 2. 音效（Pixabay）

- 路径：`.agents/skills/media-use/audio/assets/sfx/*.mp3`
- 来源：<https://pixabay.com/sound-effects/>
- 许可证：Pixabay Content License（允许商用、修改和作为衍生作品再分发，无需署名）
- 逐文件说明见同目录 `CREDITS.md` 与 `manifest.json`。

## 3. 字体（SIL Open Font License 1.1）

- 路径：`.agents/skills/hyperframes/assets/frame-presets/code-editorial/fonts/`
- EB Garamond、Inter、JetBrains Mono，均为 SIL OFL 1.1
- 许可证文本：`OFL-eb-garamond.txt`、`OFL-inter.txt`、`OFL-jetbrains-mono.txt`

## 4. 本项目自研技能

- 路径：`.agents/skills/short-video-reference-analysis/`
- 许可证：MIT（与本仓库一致）
- 方法来源与改写边界见 `references/provenance.md`：该技能参考了若干公开项目的方法思路，
  但未复制其代码、提示词或媒体资源，运行时不下载也不导入上游仓库。

## 5. 运行时依赖（不随仓库分发）

以下组件由使用者按 `README.md` 自行安装，不在本仓库内，各自适用其原有许可证：

| 组件 | 许可证 |
|---|---|
| FFmpeg / FFprobe | LGPL/GPL（取决于构建配置） |
| Python 依赖（`tools/requirements.txt`） | 见各包元数据 |
| Node.js | MIT |
| Chrome headless shell | BSD 风格（Chromium） |
| HyperFrames（`runtime/hyperframes/`） | Apache-2.0 |
| OpenVoice V2（`.voice-local/`） | MIT |

## 6. 使用者自备内容

`library/` 下的 BGM、音效、字体由使用者自行放入并确认授权，仓库不附带任何第三方媒体
素材。发布成片前请自行核对所用素材、音乐、字体和字效的授权与平台规则。
