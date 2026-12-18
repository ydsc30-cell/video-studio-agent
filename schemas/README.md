# 数据契约

这里的 JSON Schema 定义 `brief`、`sources`、`plan`、`history` 和 `manifest` 的结构。Schema 负责字段和类型约束；素材时长、速度、焦点、封面时间、音频和路径存在性等运行时语义由渲染预检与质检工具校验。

创作前流程另有 `material_understanding.schema.json`、`director_brief.schema.json` 和 `plan_candidates.schema.json`。brief 记录接收方式、用户原话/限制和创意授权；素材理解只记录事实；导演 brief 记录推断；候选计划记录创意来源与六个差异维度。`preproduction.py` 校验三者绑定、A/B/C 唯一性、实质差异、素材引用与 brief 参数匹配。

`work/approval.json` 由 confirm 生成，交接时与归档确认、已登记提案和当前输入指纹比对。原 `plan`、`history`、`manifest` Schema 和制作端契约保持不变。

当前流程使用四份参考契约(reference_sources/reference_understanding/reference_patterns/creative_mapping)与reference_alignment复查契约。导演包含creative_mapping_digest，三案包含reference_application。字段类型在Schema校验，ID、时间范围、文件路径、指纹和摘要依赖在reference_analysis.py校验。
