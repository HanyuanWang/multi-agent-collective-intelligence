# 全文分析与 D 盘运行配置

科研运行数据位于 `D:/ResearchTechnologyIntelligenceAgent-runtime/data`，原始档案位于 `source-archives`，进程临时文件、Python 缓存与中间结果位于 `work`。旧绝对证据路径通过目录连接继续可用。迁移校验见新目录中的 `migration-verified.json`；仅改变本项目子进程环境，没有修改其他应用或系统页面文件。

全文技术分析是独立持久任务：读取全部正文和附录，逐块保存检查点；每条结论需要原文精确引文，并经过第二次语义审查；原始论文版本保持不变，新增分析版本。作者报告结果始终与独立复现分开。缺失关键方法/实验/结果证据、正文截断、引用无法匹配、模型拒绝或输出截断不会标记完成。

当前独立项目尚未配置后台推理服务，自动分析任务保持 `analysis_provider_not_configured`，没有后台模型 API 计费调用。GIM 的 CogAlpha、X-Alpha、HASE 已通过当前会话完整阅读和另一独立会话审查，经严格导入器实际新增分析版本；三篇计入完成分析。会话审查不能代替持续运行的后台推理服务。要让后台自动分析，在本项目 `.env` 本地填写以下字段，不要在聊天中发送密钥：

```dotenv
RT_ANALYSIS_URL=https://YOUR_PROVIDER/v1/chat/completions
RT_ANALYSIS_MODEL=YOUR_EXACT_MODEL_NAME
RT_ANALYSIS_API_KEY=YOUR_LOCAL_SECRET
```

支持明确配置的兼容 Chat Completions 服务，或本机 `http://127.0.0.1:PORT/v1/chat/completions`；本机无需认证时可以不填密钥。不会自动选择付费模型、读取其他项目授权或跟随携带凭据的重定向。接口依据 [OpenAI 官方创建接口文档](https://developers.openai.com/api/reference/resources/chat/subresources/completions/methods/create) 实现；JSON 输出后仍做严格的程序校验和证据审查，符合 [结构化输出说明](https://developers.openai.com/api/docs/guides/structured-outputs?api-mode=chat) 对 JSON 有效性与语义正确性区别的要求。

独立模型调用预算在 `budget_windows` 的 `technical_analysis` 行，默认每日最多 100 次实际请求。解释和审查分别计一次，已缓存请求恢复不重复计费；达到预算保留检查点，次日继续。新填配置后等待分析队列下一次重试即可；替换已有非空进程环境中的模型配置后需重新加载本项目关联 worker。

只读状态与验收工具：

```powershell
python scripts/configure_technical_analysis.py
python scripts/inspect_fulltext_backlog.py
python scripts/audit_fulltext_equivalence.py
python scripts/source_history_status.py
```

已复核的会话分析通过 `scripts/import_session_analysis.py --draft PATH --review PATH` 进行只读校验；显式加 `--apply` 才新增版本。草稿和审查文件必须位于本项目 `data/acceptance`，包含固定 source version/raw SHA、全部章节字符数与 SHA、所有结论及实验的逐项独立审查、字面精确引文和原位置。审查员与草稿作者不同，审查文件绑定最终草稿 SHA。当前源版本已变化、任务手动暂停、漏读新增正文、引文或实验条件无法对应时拒绝写入；成功时原始版本、原始证据和原任务历史完整保留。会话中不能获得的实际模型 ID 如实标记 `not_exposed`。

当前三篇全文的 442 个解析文本块（覆盖正文、附录、提示词及算法）已完整阅读，形成184条技术结论、317条作者报告实验结果/数值记录和24条经审查的类型化关系。CogAlpha 的 298 条为四张原表的逐格数值，其余论文按实验组记录；这些计数不是相互独立的重复实验。全部结果标为作者报告、未独立复现，不声称图片视觉或 OCR 已核验。实际入库与独立 API 检索回执见 `data/acceptance/three-gim-dom16-final-independent-production-db-audit-20261104T055117724903Z.json`、`three-gim-dom16-final-independent-api-and-search-proof-20261104T055444713787Z.json`。

整个系统是否覆盖全部约定来源，需要同时核对逐月来源、机构清单、全文、代码关联及增量运行；模型分析任务已登记或三篇重点分析完成均不代表整体验收已经全部通过。

