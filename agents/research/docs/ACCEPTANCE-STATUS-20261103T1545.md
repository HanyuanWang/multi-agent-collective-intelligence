# 2024-11-03 至 2026-11-02：整改与验收状态

**整体验收尚未通过。** 已补入并验证 GIM 已知成果，完成固定官方快照及 OAI 尾段的入库对账，修复日期误用、月末漏查和后台任务互相阻塞的问题。550 个分类月份的独立参考与全部来源的历史覆盖仍未全部验证，不能宣称全部 AI 论文和研究成果已覆盖。

本报告记录这次任务整体实际执行的修改；[逐项来源明细报告](SOURCE-COVERAGE-DELIVERY-20261103T151852717568Z-8e0b2de6.md) 中“只读”描述的是该报告的检查过程，并非本轮没有修改代码或采集数据。旧工作台、investment-os、原始源码备份、任务、研究版本和证据均保留。

## 可以实际使用的结果

服务：[独立科研工作台](http://127.0.0.1:18790)。在研究库搜索 `GIM AI`、`Grace Investment Machine`、项目名或旧标题可以检索已核实关联成果：

| 成果 | 原始来源 | 研究日期与边界 |
| --- | --- | --- |
| CogAlpha | [arXiv 2511.18850](https://arxiv.org/abs/2511.18850) | 首次提交 2025-11-24；已保存 v4 和 ACL 2026 DOI，旧版本保留 |
| X-Alpha | [arXiv 2607.08332](https://arxiv.org/abs/2607.08332) | 首次提交 2026-07-09；已保存 v3，旧 XALPHA 标题可检索 |
| HASE | [arXiv 2607.03935](https://arxiv.org/abs/2607.03935) | 首次提交 2026-07-04；机构关联有论文 affiliation 证据 |
| MicroTSM | [GIM 官方研究预览](https://graceim.ai/research/microtsm-financial-time-series-market-microstructure/) | 2026-07 月精度的预览，未虚构 arXiv ID、论文或首次提交日 |

[重载后的实际 GIM 查询验收](../data/acceptance/gim-coverage-acceptance-20261103T154140557361Z.json)：48 项已知样本检查全部通过。它证明上述已知正例与关联证据可检索，不建立“GIM 全部成果”的源端分母。

三篇论文均保存真正的全文内容与版本；CogAlpha 132 个 Table 1 数值已逐格核验并入库，带行、单元格、实验条件和原文证据，标记为作者报告结果、未独立复现。Prompt 仓库不冒充完整官方实现；不同论文的不同评测协议不直接作性能排名。[数值入库证据](../data/acceptance/gim-reviewed-experiments-20261103T120541445994Z.json)。

## 实际数据及其适用范围

[23:40:51 左右实际 HTTP 快照](../data/acceptance/delivery-live-service-20261103T154055246910Z-2100e648.json)：health、database-summary、GIM 查询均返回 200。

| 数据阶段 | 该快照实际值 | 解释 |
| --- | ---: | --- |
| 已能归属目标期的元数据记录 | 334,869 | 不是全部应收录研究的分母；跨源未识别同一作品仍可能存在 |
| 其中具有验证日期/出版区间 | 334,869 | 不意味着日期未知记录已全部解决 |
| 其中 AI/核心范围已判定 | 273,029 | 科学交叉论文没有直接全部计为 AI |
| 相关性待判定 | 61,840 | 保留元数据；没有因为未匹配关键词而删除 |
| 目标期取得全文 | 15 | 与完成深度技术分析区分 |
| 完成深度技术分析 | 0 | 全文取得、规则摘录与表格核验不冒充完整深度研究 |

**日期未知的记录仍在库中。** 328 条确认仅有 structured OAI `created` 的记录已取消不受支持的首次提交断言，归属 `unknown_date`，并非判为窗口外；后续同类记录也按该规则处理。目标期卡片“日期待核验为 0”仅描述已归属该窗口的记录，不能用来宣称全库日期已全部核验或刷掉遗漏风险。

固定官方 Cornell/Kaggle 第 310 版快照扫描到真实 EOF：3,233,620 行；在本次 22 分类、日期范围中选中 316,572 个唯一 arXiv ID。来源 ID、数据库候选、来源观察和强日期证明逐 ID 核对无缺失，22 个 OAI Raw 尾段及其 28 个标准化任务均已完成。[精确来源对账证明](../data/acceptance/snapshot-index-verification-20261103T133100224827Z.json)。原文件中 93 个重复发生次数涉及的旧年代记录异常及全局 `completed_with_gaps` 状态保留，仅有充分证据说明其不影响本目标区间；不抹去异常或扩称全站覆盖。

这只验证固定来源集合到数据库的采集链路。550 个独立分类月份参考、跨分类去重分母、其他来源、机构/作者完整成果清单及 L2/L3 必须分别验证。

## 已落实的修复及真实验证

1. 对冻结的 1,167 条既有弱日期记录逐一找到官方版本历史：44 条仍在窗口内、1,123 条有证据归入窗口外，旧版本和原日期证据保留。[完整任务证明](../data/acceptance/existing-date-repair-status-20261103T143627018301Z.json)。
2. 修复 structured OAI `created` 生产入口；328 条旧错误断言经备份后常规归一化，保留原始元数据、328 个版本和 347 条观察，全部成为未知日期而非虚假 v1。[固定组验收](../data/acceptance/oai-created-reclassification-verification-20261103T151008635424Z-feb6e03f.json)。两个真实 API 例外随后取得官方 Raw v1，证明首次日期分别为 2024-03-07、2024-07-16，均归入窗口外；保留一次真实网络失败和重试历史。[两条 Raw 验证](../data/acceptance/excluded-api-raw-v1-repair-verification-20261103T152030280365Z-71e5f563.json)。
3. 修复月末 `23:59:00` 上界漏掉最后一分钟后续秒数。原始 API 对照证明旧查询漏掉 2024-11-30T23:59:14Z 的提交；新查询使用完整 UTC 日历半开区间，源端 total 和全部记录保持原样。[原始反例](../data/acceptance/census-boundary-probe-20261103T145353360444Z-3fc44187.json)。旧原始分页证据全部保留，新代际重新枚举，未用本地记录数替代分母。[重验及备份回执](../data/acceptance/calendar-revalidation-applied-20261103T150741551669Z-2e72b4cd.json)。7 个已知边界差异对应的完整月份已在原生后台重新通过，非已知 ID 注入或只查样本。[原生检查记录](../data/acceptance/queue-runtime-diagnostic-20261103T153340514482Z-a4a38642.json)。
4. 将长完整验收、抽检、普通关联分成三条执行通道，保留原角色锁、共享限流、重试和检查点。实际观察同一 worker 同时执行三类任务，抽检在 12 秒内从 20 增至 22，另有分页未完成任务；没有用心跳替代生产证明。[调度验证](../data/acceptance/linking-three-lane-validation-20261103T153200939407Z.json)。
5. 避免每次月份核对扫描全库大 JSON：仅改变执行计划，日期索引后按候选主键读取。相同只读快照内，完整 2,485 行投影多重集及哈希一致，一次实测 13.845 → 2.597 秒；绝对性能受缓存和负载影响。33 项 Census 回归通过，包含旧验收不能回写覆盖新来源代际的并发保护。[查询等价验证](../data/acceptance/census-date-first-query-validation-20261103T153942160931Z-400922de.json)。
6. 固定 7,350 个 PMLR 计划 ID 全部逐条复核，84 份原始官方卷页 SHA、出版日、正文 abs 链接归属均吻合；firstSubmitted 保持 NULL。300 条后续版本变化与“证据是否有效”分开记录。[精确 PMLR 验收](../data/acceptance/pmlr-fixed-plan-exact-audit-20261103T145544835654Z-174668de.json)。

曾在后台高负载和进程更新期间观察到接口超时，已保存[失败观测](../data/acceptance/delivery-live-service-20261103T153836604684Z-8a8e7f61.json)，后续真实 200 与 GIM 48 项回归记录另存，没有覆盖失败。没有依据一次健康检查承诺永不超时。

## 尚不能验收通过的具体部分

最新逐范围台账：[23:44:47 检查点](../data/acceptance/census-progress-20261103T154447428658Z-076c2bf2.json)。新规则下，550 个分类月份中 91 个为 verified，另有 35 个枚举中、1 个已枚举待比较及 9 个待重对账状态；其余尚未完成新规则参考。66 个分层抽检全部按新规则通过。旧规则的 verified 数量不能补充成新规则通过。完整源端唯一分母保持 NULL，剩余精确分类、起止日期、代际、任务游标和错误均在该 JSON 内。

以下也仍是实质缺口，不能在没有证据时标为完成：

- 52 个科研负责 P0/P1 来源均已实际检查，但各机构/作者历史成果完整清单和可信分母没有全部验证；部分来源正文不可取、动态页面或连接失败。逐项最近状态与原因见来源明细，入口检查不等于历史收录。
- ACL 全部目标事件/卷及新 PMLR 卷任务还在执行；OpenReview 有匿名 group 可读而 notes 请求 403 的真实区别，不能将其统称已接通或无条件要求账户。
- OpenAlex、Crossref、Semantic Scholar、Hugging Face/ModelScope 深度清单或引用关联仍有未连接/未覆盖部分，不凭注册 URL 计为成功。
- GitHub 有真实官方 API 发现、候选、仓库快照和变化事件，历史版本、官方实现身份以及全组织/主题范围尚未全部验证，匿名限流和失败重试保留。
- 高价值论文的深度技术分析、模型/数据集/Benchmark 清单、企业/人员完整成果归属及全部独立复现未完成。GIM 正例和 132 个作者报告数值不能替代这些分母与验收。
- 22 分类及已有主题/作者候选来源不等于全世界 AI 研究全集；其他分类、未链接论文、机构身份不明及不可访问来源仍有遗漏风险。

## 运行、保存与验证入口

API 与六个逻辑 worker 由当前用户计划任务 `ResearchTechnologyIntelligenceAgent` 的独立宿主管理，不依赖 Codex 对话；电脑需要登录、唤醒且 PostgreSQL 可用。预算等待、来源限流、失败和未完成游标保留在持久队列，自动重试不代表已经完成。运行记录在 `data/service/runtime.json`、`data/service/worker_*.log`、数据库 `pipeline_events` 和各原始页账本。

[原始数据保留验收](../data/acceptance/preservation-20261103T151509531948Z.json) 检查 17 类原始记录，全部原 ID、原文档及证据均保留。完整基准 475 项测试初次有 2 项旧夹具缺新来源策略；修正夹具后所属 19 项全部复测通过，其余 473 项原已通过，[合并记录保留初次失败事实](../data/acceptance/regression-consolidated-20261103T152230278455Z-df30670c.json)。后续调度和 Census 的新代码另有上述聚焦回归；这些测试证明程序行为，不证明实际科研覆盖。

只读刷新当前状态可运行：

```powershell
python scripts/census_progress_snapshot.py
python scripts/capture_delivery_service.py
```

后台会继续处理剩余任务；在独立月份参考、来源历史清单、全文/技术层和关联验收全部满足之前，整体验收保持未通过。
