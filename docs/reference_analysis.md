# 参考学习数据与操作契约

面向 Agent/维护者。普通用户只需给原素材、可选参考和自然语言要求。所有任务使用本文件定义的当前流程。

## 阶段与文件

| 阶段 | 任务文件 | 校验 |
|---|---|---|
| 原素材事实 | work/material_understanding.json | check-material |
| 参考确定 | work/reference_sources.json | 被check-references读取 |
| 参考事实 | work/reference_understanding.json | check-references |
| 机制假设 | work/reference_patterns.json | check-references |
| 素材匹配 | work/creative_mapping.json | check-mapping |
| 导演构思 | work/director_brief.json | check-analysis |
| 三案/确认 | plan_drafts → plan_candidates → approval | propose / confirm / check-confirmation |
| 执行 | work/versions/<version>/plan.json | build-execution-plan / check-execution |
| 计划一致性复查 | work/versions/<version>/qa/plan_alignment.json | plan_alignment.py check |
| 对标复查 | work/versions/<version>/qa/reference_alignment.json | manifest时校验 |

## 命令顺序

以下 <job> 为真实任务ID，不可照抄占位值：

```powershell
.\.venv\Scripts\python.exe tools\preproduction.py check-material --job <job>
.\.venv\Scripts\python.exe tools\job.py import --job <job> --role reference --origin user --reason "用户指定参考叙事" <本地参考.mp4>
.\.venv\Scripts\python.exe tools\probe_media.py --job <job> references/<登记文件.mp4>
.\.venv\Scripts\python.exe tools\transcribe.py --job <job> references/<登记文件.mp4>
.\.venv\Scripts\python.exe tools\detect_scenes.py --job <job> references/<登记文件.mp4>
.\.venv\Scripts\python.exe tools\make_contact_sheet.py --job <job> references/<登记文件.mp4>
# 实际查看/回听后写参考事实、规律（无音轨不转录）
.\.venv\Scripts\python.exe tools\preproduction.py check-references --job <job>
.\.venv\Scripts\python.exe tools\preproduction.py mapping-digest --job <job>
# 用上一步输出作为creative_mapping.inputs_digest，完成匹配
.\.venv\Scripts\python.exe tools\preproduction.py check-mapping --job <job>
# 完成导演判断后
.\.venv\Scripts\python.exe tools\preproduction.py check-analysis --job <job>
```

原素材和参考处理共享客观缓存，但参考分析不能使用 --all（其默认只扫input），必须显式传登记后的路径。需要精看时 extract_frames 的位置参数传 references/<文件>，保留 --job，不能把 reference_id 传给只解析原素材的 --asset-id。

只分析参考：创建独立job、导入参考，直接分析并check-references，不调用check-inputs/check-material/propose。

## 参考配置与无参考分支

brief.reference_learning = {mode: optional/provided/find, required: true/false, search_allowed: true/false}。默认optional、false、false。用户指定参考即provided；查找意图是find，但联网授权与可用检索工具仍需核实。该配置不改变历史创意复用 reference_policy。

reference_sources.status=selected 时至少有一条本地参考；pending阻止导演阶段；skipped须写真实原因且sources=[]，必需或provided参考不能跳过。find模式不能沿用新任务默认的未提供参考理由。不要手删已导入参考来跳过要求；要改变参考范围，明确记录本次要求，重新分析提案。

无参考时：不用reference_understanding/reference_patterns，只写creative_mapping的空mappings及summary，仍绑定需求、原素材与skipped记录。导演可正常提出三案。若已导入参考却不想采用其规律，保留事实分析和拒绝匹配，方案mapping_ids=[]并解释即可。

## 摘要与ID

所有JSON摘要使用 tools/reference_analysis.py 的 digest（与preproduction.digest一致）：UTF-8、键排序、紧凑分隔符、ensure_ascii=False 的SHA-256。

- facts.reference_sources_digest = digest(reference_sources)
- patterns.reference_understanding_digest = digest(reference_understanding)
- mapping.inputs_digest 用 mapping-digest 命令，绑定 brief（不含status）、当前原素材指纹、material_understanding与全部有效参考记录。
- director.creative_mapping_digest = digest(creative_mapping)，并继续绑定material_understanding_digest与user_direction。
- reference_id来自导入文件指纹；evidence_id全局唯一；pattern_id、mapping_id各自文件内唯一。
- source_evidence.observation_index是对应素材observations数组的零基索引；视频区间须落在已观察区间内，图片不带时间。

每案新增 reference_application = {mapping_ids: [采用的ID], explanation: 面向用户的说明}。未采用允许空ID数组，不允许空理由。导演和方案不得采用reject/needs_material或executable=false的项。规律数组可为空，但须说明无可迁移结论的原因。

## 制作与对标复查

video_timeline 与 image_motion 均填 text_source="approved_viewer_plan"。render.py 从确认快照重建ASS文字，保留完整文字、出现时段和五类位置；seg.text_overlay不重复叠加。无文字不读取残留ASS。

reference_alignment.json 严格结构见同名Schema：schema_version、job_id、plan_digest、approval_digest、output_fingerprint、review_method、checks、limitations。digest基于实际plan与完整approval；输出指纹使用common.file_fingerprint。每条check包含mapping_id、result、output_start/end、evidence、finding。无采用规律时checks=[]，review_method说明不适用；不能因此略过常规QA。

manifest会再次校验当前确认、执行参数与该复查，记录归档proposal/approval路径、输入摘要、采用项与复查摘要。归档proposal包含完整素材理解、参考事实、规律和匹配快照。重渲后输出指纹改变，必须回看、更新复查，不能仅改指纹而不检查。

`reference_alignment.json`只核对参考规律迁移；`plan_alignment.json`逐镜头核对确认计划与实际成品。后者同时绑定plan、approval、正式输出和render_command，必须先由init生成骨架、实际回看填写、check通过，再由render-md生成可读报告。

程序证明的是字段、文件指纹和引用一致；不证明观看真实性、心理机制或传播效果。主观内容仍由Agent实际查看/回听。

## 三案后修改与图片执行更新

三案完整展示后记录mark-presented。用户修改默认用apply-feedback更新授权并直接制作，只有明确要求再看方案才加--show-again；详见04c。图片按07的image_segments直接执行viewer_plan每段素材/时长，文字使用确认快照，音频与封面复用视频能力。命令行不得覆盖计划。
