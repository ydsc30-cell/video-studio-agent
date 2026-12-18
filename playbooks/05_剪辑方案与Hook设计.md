# Playbook 05：SPEC 与制作

三故事线阶段见 04b；本阶段只处理用户已经选中的故事线。

## 数字化 SPEC

读 `.agents/skills/hyperframes/references/spec.md`，在版本目录创建 `SPEC.md`。用数字替代形容词，并明确 GOAL、OUTPUT、TIME、LOOK、OBJECTS、MOTION、SHOTS、BANNED、QA。每个画面承诺必须能由素材和本地工具实现。

## HyperFrames

- 建立 `composition/index.html` 和所需本地 assets/compositions。
- 使用 paused、可 seek 的根 GSAP timeline，所有状态由时间决定。
- 不用墙上时间、非固定随机数或运行时网络 fetch；整体变速必须改实际 tween/字幕/音频时间，不能只改 timeScale。
- 写 `execution_draft.json`，运行 `preproduction.py build-execution-plan` 和 `check-execution`。
- 每轮运行 `hyperframes_pipeline.py check`、至少六帧 snapshot 并实际查看，再启动 Studio 预览。
- 用户明确批准当前预览后才正式 render，默认单 worker、关闭浏览器 GPU。
- 正式渲染后运行 `check_output.py`；完整查看成片并填写 `plan_alignment.py init` 生成的复查骨架，校验后生成 Markdown。采用参考规律时同时完成 `reference_alignment.json`，最后由 `job.py manifest` 生成交付清单。

## FFmpeg 剪辑、图片动效和静态图

保留 `video_timeline / image_motion / static_image` 三种本地执行模式。选中故事线并写 SPEC 后，在 execution_draft 中形成完整 `schemas/plan.schema.json` 执行计划，再由 `build-execution-plan` 绑定故事线和 SPEC 指纹。

选段仍须用 `shot_review.py` 生成起点、中点、终点复核图并实际查看；素材或时间码变化后证据失效。变速、构图、缩放、转场、图片运动、静态图构图、文字和完整 audio_contract 都在 SPEC/执行草稿中确定，不能渲染时临时创作。

预览只调用带 `--preview` 的原有工具。用户看过当前预览并明确批准后才正式渲染，随后按 08 复查和生成 manifest。
