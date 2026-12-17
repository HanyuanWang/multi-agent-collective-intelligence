# 2024-11-03—2026-11-02 科研来源覆盖、实际运行与剩余缺口交付报告

报告生成：2026-11-03T15:18:52.717568+00:00（UTC）；北京时间 2026-11-03T23:18:52.717568+08:00。所有数字带各自证据时间，不代表未来后台进度。

**结论：当前不能验证“全部 AI 相关论文和研究成果已系统性完整覆盖”。** 已建立真实元数据、分页、全文证据及独立后台队列；GIM 已知三篇论文与一个研究预览可检索。arXiv 新日期边界口径的 550 范围及 66 抽样重验尚未全部完成，机构/人物完整成果分母、扩展来源和大部分全文/研究分析仍有明确缺口。本报告不将旧口径的 stored verified 数量当作新口径通过。

本次只读检查使用 PostgreSQL REPEATABLE READ READ ONLY、实际本机 HTTP 和已保存原始证据；仅创建新的 JSON/Markdown 文件。没有改源码、生产记录、队列、服务、原始论文、旧报告或用户数据。现有根目录研序及 investment-os 工作台继续保留，未新增简化产品页。

## 证据时间与计数口径

主检查点 [coverage-checkpoint-20261103T150718147909Z-be8472a1.json](C:/Users/23597/Documents/ChatGPT/投研agent/research-technology/data/acceptance/coverage-checkpoint-20261103T150718147909Z-be8472a1.json) 于 15:07:18Z 完成，用时 5.313 秒；补充只读事务 [source-delivery-readonly-20261103T151015905453Z-53245354.json](C:/Users/23597/Documents/ChatGPT/投研agent/research-technology/data/acceptance/source-delivery-readonly-20261103T151015905453Z-53245354.json) 保存于 15:10:15Z；GitHub/当前全文补充 [source-delivery-evidence-followup-20261103T151135854414Z-33d0dcdf.json](C:/Users/23597/Documents/ChatGPT/投研agent/research-technology/data/acceptance/source-delivery-evidence-followup-20261103T151135854414Z-33d0dcdf.json) 保存于 15:11:35Z；GIM 日期 [gim-current-source-delivery-20261103T151238178905Z-b8629403.json](C:/Users/23597/Documents/ChatGPT/投研agent/research-technology/data/acceptance/gim-current-source-delivery-20261103T151238178905Z-b8629403.json) 保存于 15:12:38Z。独立事务间后台继续生产，不能把不同时间的计数差当成遗漏、删改或覆盖率。

| 15:10:10.818444Z API 计数 | 实际值 | 含义/限制 |
| --- | --- | --- |
| 目标期元数据候选 | 332,832 | 保留相关性待判定研究；不是总体分母，也未证明跨源全部同一作品去重 |
| 有验证日期的目标期记录 | 332,830 | 原始 arXiv v1 或有证据的官方出版日/区间 |
| 目标期日期待核验 | 2 | 当时仍待处理；不设为 0 |
| 已判定 AI/核心范围 | 271,623 | 不是全部候选，亦非全部 AI 成果 |
| AI 相关性待判定 | 61,209 | 跨学科等不能全部直接计作 AI |
| 目标期取得全文 | 15 | 有原始全文内容；与深度分析区分 |
| 完成深度技术分析 | 0 | 原文摘录、表格数值不冒充完整研究分析 |
| 目标期已确认代码关联 | 0 | 当前严格 API 指标为 0；GIM 的 prompt 链接仍待正式关联入库/分类 |
| 受限/失败记录 | 83 | 与其他阶段计数可重叠，不等同永久遗漏 |

上述 HTTP /api/database-summary 实际 200、3.563 秒；/api/health 实际 200、0.062 秒。historical.verified_complete=false；source_total=null；live_recomputed=false。最新持久完整验收仍是 14:17:07Z 的 failed_gaps，不能假称当前已经重新验收通过。

## arXiv：已取得的来源证据与新口径待验范围

固定 Cornell/Kaggle 官方公开分发 cornell-arxiv-v310：ZIP 1,878,831,586 字节，SHA256 dcaa03258d7f1767520d4c73d0d3a1577712bc7073b69c07778a5833dc6f5795；成员 arxiv-metadata-oai-snapshot.json 5,667,572,509 字节。实际流式扫描 3,233,620 行，原始选中 316,572 个 ID，0 解析失败、0 未知 v1 日期；扫描 completed_with_gaps 和 93 条重复原始记录保留。[snapshot-index-verification-20261103T133100224827Z.json](C:/Users/23597/Documents/ChatGPT/投研agent/research-technology/data/acceptance/snapshot-index-verification-20261103T133100224827Z.json) 只证明固定来源清单到 L1 的精确关联及 22 分类 OAI 尾段；不等于全 AI 覆盖。

OAI 尾段 2026-10-24—2026-11-03 的 22 分类均实际走完分页，28 个尾段标准化任务完成、0 解析失败。OAI datestamp 是记录修改时间；不得作为论文首次提交日。新旧论文/后续版本与所属目标期由有证据的 v1/出版日期判断。原来的历史分区、来源页、全部旧版本仍保留。

已完成冻结 1,167 个既有弱日期 arXiv ID 的缓存全 ZIP 核验：3,233,620 行到真实 EOF，全部找到，20 个批量元数据子任务完成，0 原始解析错误，44 个仍在目标期、1,123 个移出目标期，原 316,572-ID 账本未改。[existing-date-repair-status-20261103T143627018301Z.json](C:/Users/23597/Documents/ChatGPT/投研agent/research-technology/data/acceptance/existing-date-repair-status-20261103T143627018301Z.json) 仅覆盖这组冻结 ID；后续旧队列新进入的弱日期记录另行核验，不将该任务扩称全库日期清理完成。

**新日期策略 utc-calendar-half-open-v2 尚未总体验收。** 官方原始反例 2412.00619 的 v1 为 2024-11-30T23:59:14Z：旧上界 23:59:00 查询返回 0，半开 UTC 整日区间返回 1。[arxiv-calendar-half-open-fix-20261103T145930195170Z.json](C:/Users/23597/Documents/ChatGPT/投研agent/research-technology/data/acceptance/arxiv-calendar-half-open-fix-20261103T145930195170Z.json) 保留修复前备份与原始响应。[calendar-revalidation-applied-20261103T150741551669Z-2e72b4cd.json](C:/Users/23597/Documents/ChatGPT/投研agent/research-technology/data/acceptance/calendar-revalidation-applied-20261103T150741551669Z-2e72b4cd.json) 已重新排队 607 个任务，涉及 542 个旧代际 census 和 66 个旧抽样；总范围仍为 550，另外 8 个当时已自动进入新代际或尚无旧页。没有删除旧页、编辑旧分母或覆盖旧证明。

新口径进度 [census-progress-20261103T150828147291Z-7030794c.json](C:/Users/23597/Documents/ChatGPT/投研agent/research-technology/data/acceptance/census-progress-20261103T150828147291Z-7030794c.json) 的观察时间为 15:08:27Z：当前 policy 仅 verified=2、source_enumerated=1、enumerating=1；66 抽样 current policy 通过数为 0。它是运行进度，不是重新执行全部双向 ID/日期证明的结果；所有旧 verified 计数不能补充为 v2 通过数。独立唯一来源分母仍为 null，不能把跨分类/月份或父子范围的计数求和充当分母。

### 新口径必须完成的具体 550 根范围

以下每个分类都需覆盖 25 个提交月份：2024-11-03—2024-11-30、2024-12，2025-01—2025-12，2026-01—2026-10、2026-11-01—2026-11-02；共 22×25=550。完整逐范围 ID、日期、generation、存储状态与任务信息在新进度 JSON 的 scopes/tasks 数组中。这里列出该快照仍非 stored verified 的具体月份仅便于定位工作；即使原状态写 verified，也必须检查新 policy 和来源版本。

| 分类 | 根范围数 | 旧/运行存储状态仍需处理的月份（非 v2 判定） | 最终边界 |
| --- | --- | --- | --- |
| cond-mat.mtrl-sci | 25 | 2024-11:reference_refresh_needed；2025-03:gaps_found | 全部 25 月均需匹配 v2 独立证明 |
| cond-mat.soft | 25 | 2024-11:gaps_found；2024-12:gaps_found；2025-02:gaps_found；2025-03:gaps_found；2025-05:gaps_found；2025-10:gaps_found；2025-11:gaps_found；2026-02:gaps_found；2026-07:gaps_found；2026-08:gaps_found；2026-09:gaps_found | 全部 25 月均需匹配 v2 独立证明 |
| cs.AI | 25 | 2024-12:enumerating；2025-01:gaps_found；2025-02:enumerating；2025-03:enumerating；2025-04:enumerating；2025-05:enumerating；2025-06:enumerating；2025-07:enumerating；2025-08:enumerating；2025-09:enumerating；2025-10:enumerating；2025-11:enumerating；2025-12:enumerating；2026-01:enumerating；2026-02:enumerating；2026-03:enumerating；2026-04:enumerating；2026-05:enumerating；2026-06:enumerating；2026-07:enumerating；2026-08:enumerating；2026-09:enumerating；2026-10:enumerating；2026-11:gaps_found | 全部 25 月均需匹配 v2 独立证明 |
| cs.CL | 25 | 2024-12:gaps_found；2025-01:gaps_found；2025-03:gaps_found；2025-04:gaps_found；2025-06:gaps_found；2025-08:gaps_found；2025-12:gaps_found；2026-01:enumerating；2026-04:reference_refresh_needed；2026-05:enumerating；2026-06:enumerating；2026-08:enumerating；2026-09:enumerating；2026-10:enumerating | 全部 25 月均需匹配 v2 独立证明 |
| cs.CR | 25 | 2024-11:gaps_found；2025-01:gaps_found；2025-03:gaps_found；2025-04:gaps_found；2025-09:gaps_found；2025-10:gaps_found；2025-11:gaps_found；2026-02:gaps_found；2026-03:gaps_found；2026-04:gaps_found；2026-06:gaps_found；2026-07:gaps_found；2026-08:gaps_found；2026-10:gaps_found | 全部 25 月均需匹配 v2 独立证明 |
| cs.CV | 25 | 2024-12:enumerating；2025-03:enumerating；2025-05:enumerating；2025-06:enumerating；2025-11:enumerating；2025-12:source_changed；2026-01:enumerating；2026-02:source_changed；2026-03:source_changed；2026-04:enumerating；2026-05:reference_refresh_needed；2026-06:enumerating；2026-07:enumerating；2026-08:enumerating；2026-09:enumerating；2026-10:enumerating | 全部 25 月均需匹配 v2 独立证明 |
| cs.DC | 25 | 2024-11:source_changed；2025-03:gaps_found；2025-06:reference_refresh_needed | 全部 25 月均需匹配 v2 独立证明 |
| cs.HC | 25 | 2024-11:gaps_found；2024-12:gaps_found；2025-01:gaps_found；2025-02:gaps_found；2025-03:gaps_found；2025-05:gaps_found；2025-11:gaps_found；2025-12:gaps_found；2026-01:gaps_found；2026-02:gaps_found；2026-03:gaps_found；2026-04:gaps_found；2026-05:gaps_found；2026-06:gaps_found；2026-07:gaps_found；2026-08:gaps_found；2026-09:gaps_found；2026-10:reference_refresh_needed；2026-11:gaps_found | 全部 25 月均需匹配 v2 独立证明 |
| cs.IR | 25 | 2024-11:gaps_found；2025-02:gaps_found；2025-06:gaps_found；2025-08:gaps_found；2025-09:gaps_found；2025-10:gaps_found；2025-11:gaps_found；2025-12:gaps_found；2026-01:gaps_found；2026-02:gaps_found；2026-03:gaps_found；2026-04:gaps_found；2026-05:reference_refresh_needed；2026-06:gaps_found；2026-07:gaps_found；2026-08:gaps_found；2026-09:gaps_found；2026-10:gaps_found | 全部 25 月均需匹配 v2 独立证明 |
| cs.LG | 25 | 2024-11:enumerating；2024-12:enumerating；2025-01:enumerating；2025-02:enumerating；2025-03:enumerating；2025-04:enumerating；2025-05:enumerating；2025-06:enumerating；2025-07:enumerating；2025-08:enumerating；2025-09:enumerating；2025-10:enumerating；2025-11:enumerating；2025-12:enumerating；2026-01:enumerating；2026-02:enumerating；2026-03:enumerating；2026-04:enumerating；2026-05:enumerating；2026-06:enumerating；2026-07:enumerating；2026-08:enumerating；2026-09:enumerating；2026-10:enumerating；2026-11:gaps_found | 全部 25 月均需匹配 v2 独立证明 |
| cs.MA | 25 | 2024-11:gaps_found；2025-01:gaps_found；2025-02:gaps_found；2025-03:gaps_found；2025-06:gaps_found；2025-07:gaps_found；2025-08:gaps_found；2025-09:gaps_found；2025-10:gaps_found；2025-11:gaps_found；2025-12:gaps_found；2026-01:gaps_found；2026-02:gaps_found；2026-03:gaps_found；2026-04:gaps_found；2026-05:gaps_found；2026-06:gaps_found；2026-07:gaps_found；2026-08:gaps_found；2026-09:gaps_found；2026-10:gaps_found | 全部 25 月均需匹配 v2 独立证明 |
| cs.NE | 25 | 2024-11:gaps_found；2025-01:gaps_found；2025-02:gaps_found；2025-03:gaps_found；2025-04:gaps_found；2025-05:gaps_found；2025-06:gaps_found；2025-07:gaps_found；2025-08:gaps_found；2025-09:gaps_found；2025-11:gaps_found；2025-12:gaps_found；2026-01:gaps_found；2026-02:gaps_found；2026-03:gaps_found；2026-06:gaps_found；2026-07:gaps_found；2026-08:gaps_found；2026-09:gaps_found；2026-10:gaps_found | 全部 25 月均需匹配 v2 独立证明 |
| cs.PF | 25 | 2024-11:source_changed；2025-04:gaps_found；2026-09:gaps_found；2026-10:gaps_found | 全部 25 月均需匹配 v2 独立证明 |
| cs.RO | 25 | 2026-09:enumerating；2026-10:enumerating | 全部 25 月均需匹配 v2 独立证明 |
| physics.bio-ph | 25 | 2025-02:gaps_found；2025-05:gaps_found；2025-07:gaps_found；2026-08:gaps_found；2026-11:gaps_found | 全部 25 月均需匹配 v2 独立证明 |
| physics.chem-ph | 25 | 2024-11:source_enumerated；2024-12:gaps_found；2025-01:gaps_found；2025-03:gaps_found；2025-04:gaps_found；2025-05:gaps_found；2025-07:gaps_found；2025-09:gaps_found；2025-10:gaps_found；2026-02:gaps_found；2026-03:gaps_found；2026-04:gaps_found；2026-08:gaps_found；2026-09:gaps_found；2026-10:gaps_found | 全部 25 月均需匹配 v2 独立证明 |
| physics.comp-ph | 25 | 2025-01:gaps_found；2025-04:gaps_found；2025-05:gaps_found；2025-06:gaps_found；2025-07:gaps_found；2025-08:gaps_found；2025-09:gaps_found；2025-10:gaps_found；2025-12:gaps_found；2026-01:gaps_found；2026-02:gaps_found；2026-03:reference_refresh_needed；2026-04:gaps_found；2026-05:gaps_found；2026-06:gaps_found；2026-07:gaps_found；2026-08:gaps_found；2026-09:gaps_found；2026-10:gaps_found；2026-11:gaps_found | 全部 25 月均需匹配 v2 独立证明 |
| physics.data-an | 25 | 2024-11:gaps_found；2025-09:gaps_found；2026-09:gaps_found | 全部 25 月均需匹配 v2 独立证明 |
| q-bio.BM | 25 | 2024-12:gaps_found；2025-01:gaps_found；2025-02:gaps_found；2025-03:gaps_found；2025-04:gaps_found；2025-05:gaps_found；2025-06:gaps_found；2025-07:gaps_found；2025-08:gaps_found；2025-09:gaps_found；2025-10:gaps_found；2025-11:gaps_found；2025-12:gaps_found；2026-01:gaps_found；2026-03:gaps_found；2026-06:gaps_found；2026-07:gaps_found；2026-09:gaps_found；2026-10:gaps_found | 全部 25 月均需匹配 v2 独立证明 |
| q-bio.NC | 25 | 2024-11:gaps_found；2025-07:gaps_found | 全部 25 月均需匹配 v2 独立证明 |
| q-bio.QM | 25 | 2024-11:source_changed；2025-02:gaps_found；2025-03:gaps_found；2025-04:gaps_found；2025-05:gaps_found；2025-06:gaps_found；2025-07:gaps_found；2025-08:gaps_found；2025-09:gaps_found；2025-10:gaps_found；2025-11:gaps_found；2025-12:gaps_found；2026-01:gaps_found；2026-02:gaps_found；2026-03:gaps_found；2026-04:gaps_found | 全部 25 月均需匹配 v2 独立证明 |
| stat.ML | 25 | 2024-11:source_changed；2025-01:gaps_found；2025-02:gaps_found；2025-03:gaps_found；2025-04:gaps_found；2025-05:gaps_found；2025-06:gaps_found；2025-07:gaps_found；2025-08:gaps_found；2025-09:gaps_found；2025-10:gaps_found；2025-11:gaps_found；2025-12:gaps_found；2026-01:gaps_found；2026-02:gaps_found；2026-03:gaps_found；2026-04:gaps_found；2026-05:gaps_found；2026-06:gaps_found；2026-07:gaps_found；2026-08:gaps_found；2026-09:gaps_found；2026-10:gaps_found；2026-11:gaps_found | 全部 25 月均需匹配 v2 独立证明 |

新口径最终验收回执位置：**待后台全部范围/抽样重验与当前双向证明完成后，由后续新时间戳验收报告给出。** 本报告保留此状态，不预填通过时间、完整分母或覆盖率；root 可在交付说明中链接新回执，不应覆盖旧证明。

## 52 个科研负责 P0/P1 白名单逐项实际检查

原版白名单共登记 148 条；科研负责 07/08/09 三类共 52 条，其中 P0=40、P1=12，包含 22 个公司/机构官方源、12 个 arXiv 机构白名单、18 个个人白名单。本检查点 52/52 均有实际 source_checks；最近一条检查 success=29、failed=23。成功记录多数为 entry_only 入口采集；**52 个来源均未在本报告获得近两年全历史清单验收**。正文短/导航、404、DNS、连接失败、403/限流等按实际记录列明，不归因于未证实的“必须登录”。

| 优先级 | 原始白名单来源 | 来源 ID | 累计成功/失败 check | 最近实际 check | checked_at（含时区） | 真实结果/原因 |
| --- | --- | --- | --- | --- | --- | --- |
| P0 | [清华 KEG](https://keg.cs.tsinghua.edu.cn/) | 0021e9418ddf5020711d546e | 0/19 | failed | 2026-11-03 23:03:59.419170+08:00 | body_unavailable 正文过短或入口仅有导航 |
| P0 | [Yejin Choi](https://arxiv.org/search/?query=Yejin+Choi&searchtype=all&source=header&order=-announced_date_first&size=50) | 022cadae6e6b0efb6f175533 | 1/0 | success | 2026-11-03 12:27:57.438237+08:00 | 入口读取成功（entry_only） |
| P0 | [AWS Machine Learning Blog](https://aws.amazon.com/blogs/machine-learning/) | 0330289d737df791a954e16a | 1/0 | success | 2026-11-03 12:20:39.371663+08:00 | 入口读取成功（entry_only） |
| P0 | [唐杰 Jie Tang](https://arxiv.org/search/?query=Jie+Tang&searchtype=all&source=header&order=-announced_date_first&size=50) | 05a273bded20906166db4f61 | 1/0 | success | 2026-11-03 12:28:31.479538+08:00 | 入口读取成功（entry_only） |
| P0 | [刘知远 Zhiyuan Liu](https://arxiv.org/search/?query=Zhiyuan+Liu&searchtype=all&source=header&order=-announced_date_first&size=50) | 0e064e5495e5d01acac03157 | 1/0 | success | 2026-11-03 12:28:14.202255+08:00 | 入口读取成功（entry_only） |
| P0 | [Matei Zaharia](https://arxiv.org/search/?query=Matei+Zaharia&searchtype=all&source=header&order=-announced_date_first&size=50) | 15a39b9fda1869e3eef152dd | 1/0 | success | 2026-11-03 12:27:22.228792+08:00 | 入口读取成功（entry_only） |
| P0 | [Fei-Fei Li](https://arxiv.org/search/?query=Fei-Fei+Li&searchtype=all&source=header&order=-announced_date_first&size=50) | 1dfe1eec913f31ed612b4053 | 1/0 | success | 2026-11-03 12:26:26.030188+08:00 | 入口读取成功（entry_only） |
| P0 | [周志华 Zhi-Hua Zhou](https://arxiv.org/search/?query=Zhi-Hua+Zhou&searchtype=all&source=header&order=-announced_date_first&size=50) | 241e33a233081fd49606f4be | 1/0 | success | 2026-11-03 12:28:22.686954+08:00 | 入口读取成功（entry_only） |
| P0 | [Mila](https://mila.quebec/en/research) | 2598397b9e6c6f3d4bd1dca3 | 0/19 | failed | 2026-11-03 23:04:04.328208+08:00 | http_404 HTTP 404: https://mila.quebec/en/research |
| P0 | [Princeton NLP](https://princeton-nlp.github.io/) | 2e48a26a32a2cadae814bb75 | 1/0 | success | 2026-11-03 12:25:24.888400+08:00 | 入口读取成功（entry_only） |
| P0 | [Danqi Chen](https://arxiv.org/search/?query=Danqi+Chen&searchtype=all&source=header&order=-announced_date_first&size=50) | 46d1a8dcc94227c5f7e05046 | 1/0 | success | 2026-11-03 12:25:58.663662+08:00 | 入口读取成功（entry_only） |
| P0 | [Yoshua Bengio](https://arxiv.org/search/?query=Yoshua+Bengio&searchtype=all&source=header&order=-announced_date_first&size=50) | 46e2f9e4a285b5072f81780d | 1/0 | success | 2026-11-03 12:28:05.868274+08:00 | 入口读取成功（entry_only） |
| P0 | [Ion Stoica](https://arxiv.org/search/?query=Ion+Stoica&searchtype=all&source=header&order=-announced_date_first&size=50) | 503bdaa6afdc985d5213aab0 | 1/0 | success | 2026-11-03 12:26:37.702240+08:00 | 入口读取成功（entry_only） |
| P0 | [Allen Institute for AI (Ai2)](https://allenai.org/papers) | 56b78998591da0f0a2cfc357 | 0/19 | failed | 2026-11-03 23:03:46.996275+08:00 | rate_limited HTTP 403；访问受限或上游限流 |
| P0 | [Stanford HAI](https://hai.stanford.edu/research) | 5cbfeb50fbae9be52d2e7eec | 0/19 | failed | 2026-11-03 23:03:57.992084+08:00 | body_unavailable 正文过短或入口仅有导航 |
| P0 | [Stanford CRFM](https://crfm.stanford.edu/) | 677382b7d272651c7d1fb311 | 1/0 | success | 2026-11-03 12:25:28.582063+08:00 | 入口读取成功（entry_only） |
| P0 | [Anthropic](https://www.anthropic.com/research) | 6d9e2eb8e720c1b5a1c413fe | 1/14 | failed | 2026-11-03 23:09:11.857705+08:00 | body_unavailable 正文过短或入口仅有导航 |
| P0 | [Qwen](https://qwen.ai/research) | 7095946d65ab4e0bb6a5c021 | 0/19 | failed | 2026-11-03 23:03:33.382428+08:00 | body_unavailable 正文过短或入口仅有导航 |
| P0 | [Meta AI](https://ai.meta.com/blog/) | 765c5699fc885b92e81602b2 | 0/19 | failed | 2026-11-03 23:02:20.811242+08:00 | network_error [WinError 10060] 由于连接方在一段时间后没有正确答复或连接的主机没有反应，连接尝试失败。 |
| P0 | [UC Berkeley BAIR](https://bair.berkeley.edu/blog/) | 786b39c0f070e8e256f8c25d | 1/0 | success | 2026-11-03 12:25:33.927074+08:00 | 入口读取成功（entry_only） |
| P0 | [Google AI](https://blog.google/innovation-and-ai/technology/ai/) | 7b1d90f89ec43c0e1eb2284c | 0/19 | failed | 2026-11-03 22:55:18.367980+08:00 | body_unavailable 正文过短或入口仅有导航 |
| P0 | [Richard Sutton](https://arxiv.org/search/?query=Richard+Sutton&searchtype=all&source=header&order=-announced_date_first&size=50) | 7bf7faddfbedd2cb66c65222 | 1/0 | success | 2026-11-03 12:27:40.141878+08:00 | 入口读取成功（entry_only） |
| P0 | [清华 THUNLP](https://github.com/thunlp) | 7f62da6f05e9ce6dee60295b | 1/2410 | failed | 2026-11-03 22:53:20.122096+08:00 | rate_limited 上游限流冷却中 |
| P0 | [上海人工智能实验室](https://www.shlab.org.cn/info) | 870048bcccaae9cb7a1100d8 | 1/0 | success | 2026-11-03 12:25:01.568505+08:00 | 入口读取成功（entry_only） |
| P0 | [字节跳动 Seed](https://seed.bytedance.com/) | 87f4235078e2c0ba4e34969f | 0/19 | failed | 2026-11-03 23:03:56.289249+08:00 | body_unavailable 正文过短或入口仅有导航 |
| P0 | [MIT CSAIL](https://www.csail.mit.edu/research) | 89a670e3607800ef44b0ff77 | 0/19 | failed | 2026-11-03 23:03:50.193434+08:00 | body_unavailable 正文过短或入口仅有导航 |
| P0 | [Yann LeCun](https://arxiv.org/search/?query=Yann+LeCun&searchtype=all&source=header&order=-announced_date_first&size=50) | 8e1d34b2951340bf0651fbbd | 1/0 | success | 2026-11-03 12:27:48.645076+08:00 | 入口读取成功（entry_only） |
| P0 | [Microsoft Research](https://www.microsoft.com/en-us/research/blog/) | a127fdf8f2d9f14aef5f2155 | 1/0 | success | 2026-11-03 12:24:11.697267+08:00 | 入口读取成功（entry_only） |
| P0 | [CMU Machine Learning](https://www.ml.cmu.edu/research/) | a3bec64aedc5071b2e7eefec | 1/0 | success | 2026-11-03 12:25:14.569363+08:00 | 入口读取成功（entry_only） |
| P0 | [Google DeepMind](https://deepmind.google/blog/) | a96b0e17267c6e657fef2a99 | 0/99 | failed | 2026-11-03 22:55:20.269675+08:00 | body_unavailable 正文过短或入口仅有导航 |
| P0 | [NVIDIA AI Blog](https://blogs.nvidia.com/blog/category/deep-learning/) | ae1f393aab26e6a4a86c64ad | 1/22 | failed | 2026-11-03 23:07:53.726664+08:00 | network_error [WinError 10054] 远程主机强迫关闭了一个现有的连接。 |
| P0 | [Percy Liang](https://arxiv.org/search/?query=Percy+Liang&searchtype=all&source=header&order=-announced_date_first&size=50) | bb02b1064f70ebd8cbcff14f | 1/0 | success | 2026-11-03 12:27:30.931635+08:00 | 入口读取成功（entry_only） |
| P0 | [Dawn Song](https://arxiv.org/search/?query=Dawn+Song&searchtype=all&source=header&order=-announced_date_first&size=50) | bc1b85883ce37f4b6068a4c7 | 1/0 | success | 2026-11-03 12:26:13.164349+08:00 | 入口读取成功（entry_only） |
| P0 | [MiniMax](https://www.minimaxi.com/news) | c9dbf75438899d046d8fe6ad | 0/19 | failed | 2026-11-03 22:55:23.235735+08:00 | body_unavailable 正文过短或入口仅有导航 |
| P0 | [DeepSeek](https://www.deepseek.com/news/) | cefd112c6e3576bfb8f9450d | 1/0 | success | 2026-11-03 12:20:43.962611+08:00 | 入口读取成功（entry_only） |
| P0 | [OpenAI](https://openai.com/news/) | dab2c9f4bd714970ed40b65d | 0/19 | failed | 2026-11-03 23:03:45.594450+08:00 | rate_limited HTTP 403；访问受限或上游限流 |
| P0 | [Christopher Manning](https://arxiv.org/search/?query=Christopher+Manning&searchtype=all&source=header&order=-announced_date_first&size=50) | e73828ddd8ba1fe9e29b8416 | 1/0 | success | 2026-11-03 12:25:43.698315+08:00 | 入口读取成功（entry_only） |
| P0 | [Mistral AI](https://mistral.ai/news) | f283948a4d677c9ae79acfb8 | 0/19 | failed | 2026-11-03 23:03:29.237102+08:00 | network_error [WinError 10060] 由于连接方在一段时间后没有正确答复或连接的主机没有反应，连接尝试失败。 |
| P0 | [智谱 AI](https://www.zhipuai.cn/news) | f477010f51074736f0428fc6 | 1/0 | success | 2026-11-03 12:25:08.486585+08:00 | 入口读取成功（entry_only） |
| P0 | [Hugging Face](https://huggingface.co/blog) | f4885c6514d1b081eda87797 | 0/19 | failed | 2026-11-03 22:55:26.787586+08:00 | network_error [WinError 10054] 远程主机强迫关闭了一个现有的连接。 |
| P1 | [Alexander Rush](https://arxiv.org/search/?query=Alexander+Rush&searchtype=all&source=header&order=-announced_date_first&size=50) | 0f2ab926c117bbfd02994fbc | 1/0 | success | 2026-11-03 12:28:58.957777+08:00 | 入口读取成功（entry_only） |
| P1 | [腾讯 AI Lab](https://ailab.tencent.com/) | 13552379a1e96de3d07f21bb | 0/19 | failed | 2026-11-03 23:04:28.571653+08:00 | dns_failed 公开域名解析失败: [Errno 11004] getaddrinfo failed |
| P1 | [朱军 Jun Zhu](https://arxiv.org/search/?query=Jun+Zhu&searchtype=all&source=header&order=-announced_date_first&size=50) | 1b4a0ae7b0f259f777f90358 | 1/0 | success | 2026-11-03 12:29:17.513230+08:00 | 入口读取成功（entry_only） |
| P1 | [Harvard Kempner Institute](https://kempnerinstitute.harvard.edu/research/our-research/) | 3900eae327c8ee91fb6643a1 | 1/0 | success | 2026-11-03 12:28:52.074718+08:00 | 入口读取成功（entry_only） |
| P1 | [黄民烈 Minlie Huang](https://arxiv.org/search/?query=Minlie+Huang&searchtype=all&source=header&order=-announced_date_first&size=50) | 5aa19d969c75730d92ca55f0 | 1/0 | success | 2026-11-03 12:29:26.330658+08:00 | 入口读取成功（entry_only） |
| P1 | [阶跃星辰](https://www.stepfun.com/) | 691e144177faa6825bf6d798 | 0/19 | failed | 2026-11-03 23:04:38.662443+08:00 | body_unavailable 正文过短或入口仅有导航 |
| P1 | [刘群 Qun Liu](https://arxiv.org/search/?query=Qun+Liu&searchtype=all&source=header&order=-announced_date_first&size=50) | 9bdd1896b6024e66d3c9c816 | 1/0 | success | 2026-11-03 12:29:08.196975+08:00 | 入口读取成功（entry_only） |
| P1 | [Apple Machine Learning Research](https://machinelearning.apple.com/) | 9dc03ebbefe9bcb2db01c7fa | 1/0 | success | 2026-11-03 12:28:33.781972+08:00 | 入口读取成功（entry_only） |
| P1 | [Cohere](https://cohere.com/research) | b2286b96bd39dbc3ab4536c4 | 0/19 | failed | 2026-11-03 23:04:17.390479+08:00 | body_unavailable 正文过短或入口仅有导航 |
| P1 | [NUS NLP](https://nlp.comp.nus.edu.sg/) | b91bc60f7db55f77a38093b6 | 0/19 | failed | 2026-11-03 23:04:32.756642+08:00 | dns_failed 公开域名解析失败: [Errno 11001] getaddrinfo failed |
| P1 | [ModelScope 魔搭社区](https://modelscope.cn/headlines) | e119a696bf5998688b647b14 | 0/19 | failed | 2026-11-03 23:04:20.569266+08:00 | body_unavailable 正文过短或入口仅有导航 |
| P1 | [百度 AI 开放平台](https://ai.baidu.com/support/news) | eddbe1fed738458a945910a6 | 0/19 | failed | 2026-11-03 23:04:23.927688+08:00 | body_unavailable 正文过短或入口仅有导航 |

每行完整 check_id/job_id、原始正文资产路径/SHA、链接或错误均在 supplement.whitelist_latest_checks；累计状态在 source_check_grouped。清华 THUNLP 最近入口 check 因共享限流失败，但其原生 GitHub 组织枚举已成功取得 279 仓库，且后续仓库检查最近 23:03 成功，两者属于不同层次，不能互相抹去。机构网页未读取成功不表示其 arXiv 论文一定没入库；分类全量可能取得论文，但机构身份、别名、作者消歧与完整机构成果归属仍需单独证明。

18 位个人来源已配置 au: 姓名查询并保留“身份待核验”。入口原 URL 是 searchtype=all 的网页，不是唯一 ORCID/作者身份，不能仅凭同名或全站命中声称已持续完整跟踪特定研究者。33 个 official_publications 订阅已启用，12 次完成（8 次有实际元数据）、22 个 retry_wait；未取得两年机构全量 inventory 分母或跨日持续运行证明。

## 扩展连接、ACL/PMLR 分页与历史 inventory

| 来源 ID | 官方入口 | 实际连接状态 | 现有证据 | 未完成范围 |
| --- | --- | --- | --- | --- |
| extension:acl-anthology | [ACL Anthology official metadata](https://aclanthology.org/) | 已实际连接官方 BibTeX/清单 | 原 ACL venue 20 批/4,616 匹配记录；扩展事件/卷任务继续 | 原冻结 ACL venue 不是全部 Anthology；其他会议/卷与出版日期、解析/去重/分母仍需独立核验 |
| extension:crossref | [Crossref scholarly metadata](https://api.crossref.org/) | 仅登记能力；未见成功原生连接记录 | capabilities注册+last_success_at=null；本次无可用原始分页/实际入库证明 | 本来源近两年完整历史无法验证；不能据注册状态宣称连接成功 |
| extension:github-api | [GitHub official API (existing connector capability registration)](https://api.github.com/) | 已实际接入原生 API | 组织/仓库/搜索 monitor_runs 与 source-delivery followup 快照；能力登记 last_success_at 为空不代表未接入 | 两年全历史 inventory 未验证；失败仓库和搜索窗口需核对 |
| extension:huggingface-hub | [Hugging Face Hub model/dataset metadata](https://huggingface.co/) | 仅登记能力；未见成功原生连接记录 | capabilities注册+last_success_at=null；本次无可用原始分页/实际入库证明 | 本来源近两年完整历史无法验证；不能据注册状态宣称连接成功 |
| extension:icml-official-papers | [ICML official paper pages (venue inventory example)](https://icml.cc/virtual/2026/papers.html) | 仅登记能力；未见成功原生连接记录 | capabilities注册+last_success_at=null；本次无可用原始分页/实际入库证明 | 部分 ICML v267 已由 PMLR 获取，不等于 icml.cc 官网清单已接入 |
| extension:modelscope-hub | [ModelScope Hub model/dataset metadata](https://www.modelscope.cn/) | 仅登记能力；未见成功原生连接记录 | capabilities注册+last_success_at=null；本次无可用原始分页/实际入库证明 | 本来源近两年完整历史无法验证；不能据注册状态宣称连接成功 |
| extension:openalex | [OpenAlex scholarly metadata](https://api.openalex.org/) | 仅登记能力；未见成功原生连接记录 | capabilities注册+last_success_at=null；本次无可用原始分页/实际入库证明 | 本来源近两年完整历史无法验证；不能据注册状态宣称连接成功 |
| extension:openreview | [OpenReview API V2](https://api2.openreview.net/) | 仅登记能力；未见成功原生连接记录 | capabilities注册+last_success_at=null；本次无可用原始分页/实际入库证明 | 本来源近两年完整历史无法验证；不能据注册状态宣称连接成功 |
| extension:pmlr | [PMLR official proceedings](https://proceedings.mlr.press/) | 已实际连接官方卷清单 | 冻结133卷；运行累计144批/15,560匹配观察；固定7,350日期组另审通过 | 不是全部会议/所有迟延出版卷；source_total仍null；全源历史完整性未通过 |
| extension:semantic-scholar | [Semantic Scholar Academic Graph](https://api.semanticscholar.org/) | 仅登记能力；未见成功原生连接记录 | capabilities注册+last_success_at=null；本次无可用原始分页/实际入库证明 | 本来源近两年完整历史无法验证；不能据注册状态宣称连接成功 |

ACL/PMLR 以成熟解析器 bibtexparser/1.4.4、PyYAML/6.0.3 解析官方全文档元数据，保存每页请求/next_cursor、未匹配/未解析、raw_sha256/path；不会按模型挑选几篇。当前 proceedings_pages 与 harvest 计数属于不同年代的账本：PMLR 总运行 144 批，现存新页账本 130 页，早期独立 v267 运行 4 批但无该新账本页；不能为凑数伪造 144 个新页证明。ACL 原 venue 总运行 20 批/新账本20页。终端 cursor 并非必须空字典，需检查 exhausted/卷游标，而不是以 next_cursor={} 数量作为完整判据。

| 当前读取的已完成 proceedings 任务 | 来源/卷 | 运行批数 | records_seen（匹配观察，非全源分母） |
| --- | --- | --- | --- |
| 26596b7c9c324f20a53a3ae17c941331 | pmlr:https://proceedings.mlr.press/v267/ | 4 | 3330 |
| 75bbbb48bb1d4583a73265a8fd35e796 | pmlr:冻结官方清单 | 144 | 15560 |
| 8d65c3948b584cddbf54f23f49e87b28 | acl_anthology:https://aclanthology.org/venues/acl/ | 20 | 4616 |
| 8f180149ad4c43e89bacfd9227a3f815 | acl_anthology:https://aclanthology.org/volumes/2024.insights-1/ | 1 | 0 |
| 5c1ae022f7bd4b6580e377640fe77b89 | acl_anthology:https://aclanthology.org/volumes/2024.isa-1/ | 1 | 0 |
| 17409764cff6406ba96cb641f4aa42ac | acl_anthology:https://aclanthology.org/volumes/2025.insights-1/ | 1 | 16 |
| ad951a8395cb42298c98ac14d21c36a6 | acl_anthology:https://aclanthology.org/volumes/2026.insights-1/ | 1 | 18 |
| 1f8c06e31ce44fb4afc77bca2b4a79eb | acl_anthology:https://aclanthology.org/volumes/2024.iscls-1/ | 1 | 0 |
| 525c64eba2f447cdb9058dcc89fd1b76 | acl_anthology:https://aclanthology.org/volumes/2026.iscls-1/ | 1 | 17 |
| 8d20ee2ab5ea46d3bae5a9ace3d03ede | acl_anthology:https://aclanthology.org/volumes/2024.iwclul-1/ | 1 | 18 |
| e727491badb6439ca15cb2b6603c09d1 | acl_anthology:https://aclanthology.org/volumes/2025.iwclul-1/ | 1 | 17 |
| 7d81bc9953f14247a604d3dd423cbc54 | acl_anthology:https://aclanthology.org/volumes/2025.iwcs-main/ | 1 | 28 |
| 8af201333afd4dbbb509794372058ea1 | acl_anthology:https://aclanthology.org/volumes/2025.isa-1/ | 1 | 10 |
| c4b6312e1f254647bcf0fff002b2256b | acl_anthology:https://aclanthology.org/volumes/2025.brigap-1/ | 1 | 9 |
| fd48ded18e71476fac8bb73e2edcd934 | acl_anthology:https://aclanthology.org/volumes/2025.cxgsnlp-1/ | 1 | 21 |
| 27df67223e214d6c8580db3e9c5cbd09 | acl_anthology:https://aclanthology.org/volumes/2025.iwpt-1/ | 1 | 5 |
| ebd8591dce0a4a2d8f0bb63257cc749f | acl_anthology:https://aclanthology.org/volumes/2025.iwsds-1/ | 1 | 37 |
| 74882d840662407f98f1bfa367e13ec2 | acl_anthology:https://aclanthology.org/volumes/2026.iwsds-1/ | 1 | 42 |
| b5b15742e89b404a96fd2d2158eae494 | acl_anthology:https://aclanthology.org/volumes/2026.iwslt-1/ | 1 | 39 |
| 5f6b5f6ff9ee4d038af63f351d9886c8 | acl_anthology:https://aclanthology.org/volumes/2025.jclib-1/ | 1 | 5 |
| 2dfe4564e2f24a06bd135910c72d0c23 | acl_anthology:https://aclanthology.org/volumes/2024.jeptalnrecital-deft/ | 1 | 0 |
| 11e67adfd8db4f63a9a4f9983e65c685 | acl_anthology:https://aclanthology.org/volumes/2024.jeptalnrecital-jep/ | 1 | 0 |
| dd6dd8853d1b4095b505e60c4f71a9b8 | acl_anthology:https://aclanthology.org/volumes/2024.jeptalnrecital-recital/ | 1 | 0 |
| 0fbe31af433149218633144d3eb3f0a7 | acl_anthology:https://aclanthology.org/volumes/2024.jeptalnrecital-taln/ | 1 | 0 |
| a1902bb1f37941e4b11a5b564d9e23c6 | acl_anthology:https://aclanthology.org/volumes/2024.jeptalnrecital-trad/ | 1 | 0 |

以上逐任务 current_proceedings 于 15:11:35Z 读取；后续新卷任务仍会增加。15:07 检查点已有 acl_manifest_event 完成524、acl_manifest_expand完成1；proceedings_page 仍queued624、retry_wait1，其后部分卷已继续完成。这些数量反映分阶段队列，不代表还未覆盖的唯一论文数。**ACL 除上述已走完卷之外的 2024—2026 官方事件/卷扩展，以及 PMLR 冻结卷外的迟延/新卷、全量 ID 去重、准确出版边界，均不能在此报告宣称完整覆盖。**

固定 PMLR 日期组的独立精确验收 [pmlr-fixed-plan-exact-audit-20261103T145544835654Z-174668de.json](C:/Users/23597/Documents/ChatGPT/投研agent/research-technology/data/acceptance/pmlr-fixed-plan-exact-audit-20261103T145544835654Z-174668de.json)：计划 ID 7,350=返回7,350，0失败，84 个官方卷原始页/逐篇成员链接验证，date_status 全部 verified_official_publication，7350 旧版本回执仍在，0 新网络/0 本次写库。它证明这组固定 ID 的官方整卷在线出版日，不伪装 arXiv 首次提交日。7,050 条严格全字段未变检查与 7,350 条当前主来源日期有效性是不同指标；后续增加元数据回执或 null→精确日的日期上下界变更均已披露。不是全部 PMLR 论文覆盖 PASS。

## GitHub、论文代码、模型/数据集与企业身份

官方 API 运行证据：1 次 thunlp 组织枚举取得279仓库；281个仓库订阅（279来源于该官方组织、2个已有显式仓库）已配置；仓库完成76次，207个运行处于retry_wait。2个候选搜索订阅每6小时调度，分别 LLM inference in:description 与 agent evaluation in:description，配置 discovery_days=3；不能扩称两年全网项目清单。4个 github_search_partition 任务完成。搜索根返回各1,000条、报告12,373/24,105总量并标needs_partition，必须结合分区树精确核对才可宣称这些查询穷尽，不能把根1,000当全量。

| 当前实际 GitHub 证据 | 数量 | 含义 |
| --- | --- | --- |
| repository 候选（15:07） | 2294 | 含白名单/官方组织/搜索发现，不按 Stars 单独判重要性 |
| research_discovered 事件主体（15:11） | 2219 | 进入候选库的真实发现事件；与候选数口径不同 |
| 原生监控仓库主体 / 快照 | 75 / 76 | 固定repo ID/版本及原始API证据 |
| initial_observation 事件 | 74 | 首次读取，不证明已观测跨日版本变化 |
| historical_release_replay / imported_real_baseline | 1 / 1 | 真实历史 release 与基线对比回放；不冒充自然发生的新版本连续监测 |
| paper_code_links官方实现 / 未核实 | 1 / 18 | 全部时期；目标期严格已确认关联API仍为0 |
| paper_code_assessments官方 / 未核实 | 2 / 21 | 历史评估版本保留，不等同不同作品数 |

GitHub 已实现 release/tag、commit SHA、技术文档/代码文件变更和维护状态数据路径，但本报告实际事件没有新增自然发生 release/tag/benchmark 更新的连续多日样本。仍须核对失败仓库、搜索分区的独立分母、完整文档/关键代码/Benchmark 变更覆盖及维护状态解释；不从心跳、初次快照、Stars 或历史回放推断所有目标已持续覆盖。

当前模型/数据集只保留2个 metadata_only 线索：huggingface.co/mlx-community 和 huggingface.co/KempnerInstituteAI，均为组织页、无artifact。它们不是逐模型版本/权重/许可/数据集来源的完整清单；Hugging Face Hub、ModelScope深层API未见成功连接。当前没有可核验的“已覆盖全部公开模型/数据集”或完整企业科研成果库。

research_entities 中 person 名称实体429,036条仍为 unverified；listed_author 454,176条为来源姓名证据待身份核验，不等于已消歧的独立研究人员。organization 仅1个source_reported、2个unverified；official_research_listing与paper_affiliation均有显式来源证据但并不覆盖所有公司。路线/subject分类标签不替代完整研究路线档案。跨源无共享 DOI/arXiv ID 的同一作品仍可能作为多个候选，不能将原始候选计数写成全球唯一论文数。

## GIM AI 已知样本的可查询交付

新的真实 API+数据库验收 [gim-coverage-acceptance-20261103T151230061693Z.json](C:/Users/23597/Documents/ChatGPT/投研agent/research-technology/data/acceptance/gim-coverage-acceptance-20261103T151230061693Z.json) 于15:12:30Z通过48/48项，result=PASS_KNOWN_SAMPLES；覆盖 GIM AI、Grace Investment Machine、GIM、GIM INTELLIGENCE PTE. LTD. 证据别名，以及 CogAlpha/XALPHA/X-Alpha/HASE/MicroTSM 项目检索。org_expected_total=null、all_GIM_papers_coverage_verified=false、global_AI_coverage_verified=false。四条已知阳性样本不是GIM全部成果分母。

| 成果 | 原始 v1/有证据出版区间 | 当前版本 / 处理层 | 边界 |
| --- | --- | --- | --- |
| CogAlpha / 2511.18850 | 2025-11-24 | v4 / L2_content_acquired | 原始v1与后续v4日期分离；ACL/DOI关联有独立官方来源 |
| HASE / 2607.03935 | 2026-07-04 | v1 / L2_content_acquired | 作者机构原文支持归属；公司研究首页未列出，不据此排除 |
| X-Alpha / 2607.08332 | 2026-07-09 | v3 / L2_content_acquired | 旧XALPHA完整标题别名保留，不能拆成两篇 |
| MicroTSM | 2026-07-01—2026-07-31（月精度） | L1 research_output / research_preview | 无已核实arXiv/DOI/PDF；不是完整论文或已发布模型 |

GIM三篇已有完整同版本HTML资产及章节/表格locators；CogAlpha当前artifact_version=2133669824bf473cb70580c14d327972，原v4 rawSHA=d9cd3e60b8b4cc523e1790a8abb9d98726943a01fafc3ffa9686c94608605188。[gim-reviewed-experiments-20261103T120541445994Z.json](C:/Users/23597/Documents/ChatGPT/投研agent/research-technology/data/acceptance/gim-reviewed-experiments-20261103T120541445994Z.json) 用原始Table1逐行/列/数值和上下文复核后入库22方法×6指标=132个可查询数值；15:11只读DB再次确认132/132 result_origin=author_reported、reproduced=false。旧提取版本、141条原findings和原文均保留，deep_analysis_complete=false，experiment_tables_verified=false（仅已审核Table1单独注明source_table_cell_and_context_verified）。

独立语义审查 [gim-independent-fulltext-review-20261103T115425209260Z.json](C:/Users/23597/Documents/ChatGPT/投研agent/research-technology/data/acceptance/gim-independent-fulltext-review-20261103T115425209260Z.json) 表明：主实验为CSI300、10交易日预测，训练2011—2019、验证2020、测试2021-01-01—2024-12-01；指标与baseline/费用等各有原文证据。CogAlpha的IC=.0591、RankIC=.0814、ICIR=.3410、RankICIR=.4350、AER=.1639、IR=1.8999；6指标仅5项最优，RandomForest的RankICIR=.4385更高。AER不是CAGR，HASE复用baseline数值不是重新复现，XAlpha换了协议不能直接当同设定重跑。无跨运行CI/SE/p、数据时点/退市样本完整性与所有代码运行可重复性仍未知。

CogAlpha论文附录链接的CogAlpha_Prompt经作者/仓库证据核实为prompt模板，不是完整训练/数据/运行实现；当前原生artifact relation仍pending_review，没有冒填目标期官方完整代码关联。XAlpha源码/模型、MicroTSM同名仓库/模型不凭名称归属；未核实项继续保留为未知。

## 全文、分析、后台任务及最近日志

当时全部时期只有16篇paper artifact取得全文，其中目标期15篇，deep技术分析0。当前全部版本数值候选包含Attention69、CUA-Master84、ComplianceAtlas8与已审核CogAlpha132，但前三者未经本次逐表语义复核；不把其候选数叠加为已验证实验。XAlpha/HASE当前结构化experiment_results仍0，原文摘录不等于实验协议已完整结构化。

全文日预算实际 used=100/daily_limit=100，next_reset_at=2026-11-04 00:00:00+08:00；acquire_candidate budget_wait=32,187、queued=25,390、retry_wait=83、completed=8（队列任务数，非唯一论文数）。预算等待下一日自动恢复，不是完成，不将整个目标库333k记录均承诺已有全文。受限原文、PDF/OCR/图表视觉复核、附录/补充材料、完整技术方法/局限中文分析和独立实验复现仍未全部完成。

| 角色 | PID | 数据库心跳（UTC+8） | 快照时心跳年龄秒 |
| --- | --- | --- | --- |
| fulltext | 11092 | 2026-11-03 23:07:03.720932+08:00 | 9.172531 |
| github | 43052 | 2026-11-03 23:07:11.503822+08:00 | 1.389641 |
| historical | 40660 | 2026-11-03 23:07:02.524625+08:00 | 10.368838 |
| incremental | 42976 | 2026-11-03 23:07:03.036152+08:00 | 9.857311 |
| linking | 34248 | 2026-11-03 23:07:03.715774+08:00 | 9.177689 |
| normalization | 7000 | 2026-11-03 23:07:06.756022+08:00 | 6.137441 |

宿主runtime.json记录 host_pid=37656、API pid=36644、六类worker均running=true，宿主心跳15:07:14Z；当前用户计划任务ResearchTechnologyIntelligenceAgent在登录时启动，宿主对子进程重启，PostgreSQL持久队列独立于Codex对话运行。该部署仍依赖用户登录、电脑唤醒、网络与数据库；Docker配置没有实际运行验收。心跳证明进程状态，不能证明来源完整或已持续运行多个自然日。

| 15:07 检查点关键剩余队列 | 状态/数量 | 实际未完成含义 |
| --- | --- | --- |
| 元数据批次 | metadata_page queued520 / retry_wait1 / running2 | 持续回填仍产出，不能用先前静态计数宣称全部标准化已终止 |
| bulk taxonomy | queued67 / completed17 | 部分AI相关性分类继续运行 |
| 来源级精确核对 | independent_census queued289 / retry_wait7（旧存储观察） | 随后按v2重新提交；不当作新口径最终任务量/通过数 |
| 逐记录修复 | arxiv_record_repair queued280 / retry_wait35 | 原始日期/元数据验证未全清空 |
| 解析隔离 | needs_review17 / recovered34 | 17需人工/后续解析核查，不能丢弃或算成功 |
| proceedings_page | queued624 / retry_wait1 | 新卷回填和源级完整性未完成 |
| 定期验收 | coverage_acceptance running1 | 最近持久完整结果仍failed_gaps，等待新策略严格证明 |

最近真实pipeline事件：23:07:12 metadata_normalized入后续队列；23:07:11 census_gap_repair_already_satisfied完成；并非只看空心跳。最近失败记录包含provider_busy共享上游正在请求、daily_budget_wait全文日预算等待；入口失败见52行逐项表。完整30条pipeline_events与各日志tail在checkpoint。

| 日志文件 | 最后修改UTC | 快照中的末尾状态/解释 |
| --- | --- | --- |
| api.log | 2026-11-03T13:10:06.198940+00:00 | INFO:     Application startup complete.；INFO:     Uvicorn running on http://127.0.0.1:18790 (Press CTRL+C to quit) |
| worker.log | 2026-11-03T07:13:42.501899+00:00 |     raise last_ex.with_traceback(None)；psycopg.errors.ConnectionTimeout: connection timeout expired |
| worker_fulltext.log | 2026-11-03T10:47:44.567457+00:00 |     raise last_ex.with_traceback(None)；psycopg.errors.ConnectionTimeout: connection timeout expired |
| worker_github.log | 2026-11-03T10:47:44.566454+00:00 |     raise last_ex.with_traceback(None)；psycopg.errors.ConnectionTimeout: connection timeout expired |
| worker_historical.log | 2026-11-03T12:05:56.667194+00:00 |     raise last_ex.with_traceback(None)；psycopg.errors.ConnectionTimeout: connection timeout expired |
| worker_incremental.log | 2026-11-03T14:41:29.835228+00:00 | 2026-11-03 22:41:28,823 WARNING research job 2acb4fa2d2b34b70bc1a6ad324c972b2 stage failed: body_unavailable；2026-11-03 22:41:29,835 WARNING research job 4e1f2a6fd9ae434195ec5ecd327af77b stage failed: dns_failed |
| worker_linking.log | 2026-11-03T10:16:18.622597+00:00 |     raise last_ex.with_traceback(None)；psycopg.errors.ConnectionTimeout: connection timeout expired |
| worker_normalization.log | 2026-11-03T10:47:44.415526+00:00 |     raise last_ex.with_traceback(None)；psycopg.errors.ConnectionTimeout: connection timeout expired |

worker_historical等旧日志末尾的ConnectionTimeout早于当前角色重启和新鲜心跳，必须按日志修改时间解读；不能只因旧tail含异常就声称当前worker已死亡。旧worker_health.main heartbeat停在16:20，last_progress_at23:04，但角色级service_runtime与宿主心跳为当前运维依据；该旧字段不冒充新心跳。

pg_database_size在1.5秒statement_timeout内超时，数据库总大小本次**未知**；其余事务查询成功不被该错误中止。生产public schema的54个表/索引/TOAST合计12,223,184,896字节，不含270个保留测试schema，不能替代数据库总大小。磁盘实际C可用约5.72GiB、D约477.91GiB；未删除或清理任何用户记录。补充诊断中两个LIKE占位符错误已在新followup只读查询修正，GIM旧列名查询错误已用新gim_current只读结果补齐；原失败文件不覆盖，不当作来源连接失败。

## 不能在本报告宣称完整的来源与交付剩余项

- arXiv 22分类×25月的550个独立来源范围与66个抽样：全部必须匹配utc-calendar-half-open-v2、来源版本、精确ID集合、v1日期与新鲜性；当前没有完整新口径回执/唯一分母。跨22分类之外的AI相关论文仍有遗漏风险。
- 52个白名单近两年机构/公司/作者全历史：全部尚无完整独立inventory与身份消歧验收；最新23个入口check失败及29个入口成功均不能替代该证明。
- ACL全Anthology、PMLR全提供方及迟延/新增卷：只证明已冻结/已完成卷与固定7350日期组；新事件/卷队列、出版边界和全源ID去重仍需完成。
- OpenReview、OpenAlex、Crossref、Semantic Scholar、Hugging Face Hub、ModelScope、ICML官网：本次没有成功原生连接/完整历史分页证据；不将能力登记当实际连接。
- GitHub除已配置白名单、thunlp官方组织及两个发现主题以外的机构/新项目：尚无全网分母；281订阅并不代表全研究机构覆盖，失败重试/搜索窗口/自然发生的版本与Benchmark持续变化验收未全部完成。
- 论文与官方代码、模型、数据集、企业/人员/机构归属：需逐项保留多信号原文，未核实关系不得升级官方实现；同名仓库和姓名仍有错并/漏并风险。
- 全文/实验/方法/技术路线：目标期全文15、深度分析0，绝大多数停L1或排队；仅CogAlpha Table1已逐值复核，全部数值都属于作者报告，无平台独立复现。
- 跨日连续发现/失败恢复：持久队列、检查点、原始页和宿主已实际运行与重启，多个已完成原生任务有证据；单天运行及历史回放不能证明未来每天无遗漏，继续由后台任务和新日期策略验收守护。

## 固定证据清单（本报告生成时全部重算 SHA-256）

| 证据 | 路径 | SHA-256 |
| --- | --- | --- |
| checkpoint | [coverage-checkpoint-20261103T150718147909Z-be8472a1.json](C:/Users/23597/Documents/ChatGPT/投研agent/research-technology/data/acceptance/coverage-checkpoint-20261103T150718147909Z-be8472a1.json) | 694a33213d742caf6cae1a33ca1a4ef0f812317e3e05fab2981ddeec40354193 |
| supplement | [source-delivery-readonly-20261103T151015905453Z-53245354.json](C:/Users/23597/Documents/ChatGPT/投研agent/research-technology/data/acceptance/source-delivery-readonly-20261103T151015905453Z-53245354.json) | 6c7f8416ad88a9425da4a132991b3659d1d3951930b8902f8c2430d07bf4cecc |
| followup | [source-delivery-evidence-followup-20261103T151135854414Z-33d0dcdf.json](C:/Users/23597/Documents/ChatGPT/投研agent/research-technology/data/acceptance/source-delivery-evidence-followup-20261103T151135854414Z-33d0dcdf.json) | 2a44b6bf98d688e323e2c6310927aecf471adfc0fc905887ba33fa878c0d6fc2 |
| gim_current | [gim-current-source-delivery-20261103T151238178905Z-b8629403.json](C:/Users/23597/Documents/ChatGPT/投研agent/research-technology/data/acceptance/gim-current-source-delivery-20261103T151238178905Z-b8629403.json) | 5344e80499c832a2c6c1fb78b767bbd2d3fc123cc129f9f069de2beacb680ab6 |
| gim_api | [gim-coverage-acceptance-20261103T151230061693Z.json](C:/Users/23597/Documents/ChatGPT/投研agent/research-technology/data/acceptance/gim-coverage-acceptance-20261103T151230061693Z.json) | a0c044242fffc3fe4c9e4422a54f8f11ebf40dd5448a24ffefa01cdfcfbe2f42 |
| gim_review | [gim-independent-fulltext-review-20261103T115425209260Z.json](C:/Users/23597/Documents/ChatGPT/投研agent/research-technology/data/acceptance/gim-independent-fulltext-review-20261103T115425209260Z.json) | dcbbc48cefa7df572eb19de8306e545be7dd05250c600c5e176a0a2700da3a63 |
| gim_cells | [gim-reviewed-experiments-20261103T120541445994Z.json](C:/Users/23597/Documents/ChatGPT/投研agent/research-technology/data/acceptance/gim-reviewed-experiments-20261103T120541445994Z.json) | a1ef2a4b3102ad33e162ea6e16a301708f1a0fcf3e2ca87e55e7290d3fb2b540 |
| fixed_pmlr | [pmlr-fixed-plan-exact-audit-20261103T145544835654Z-174668de.json](C:/Users/23597/Documents/ChatGPT/投研agent/research-technology/data/acceptance/pmlr-fixed-plan-exact-audit-20261103T145544835654Z-174668de.json) | 343ef00b771c0e53d0fbd6dbd20cd9e33f947372ca9474ef74a68bdedb5dce6e |
| calendar_fix | [arxiv-calendar-half-open-fix-20261103T145930195170Z.json](C:/Users/23597/Documents/ChatGPT/投研agent/research-technology/data/acceptance/arxiv-calendar-half-open-fix-20261103T145930195170Z.json) | a2b1ea4332248c5c98c30c2644f01f2b7cdbd16618c798baa2b14c41f386d0d7 |
| calendar_apply | [calendar-revalidation-applied-20261103T150741551669Z-2e72b4cd.json](C:/Users/23597/Documents/ChatGPT/投研agent/research-technology/data/acceptance/calendar-revalidation-applied-20261103T150741551669Z-2e72b4cd.json) | bd87d919baeee3d3138c0f5314ed76f67cc8b53f40bd5ce8fc22d9bee69e563f |
| calendar_progress | [census-progress-20261103T150828147291Z-7030794c.json](C:/Users/23597/Documents/ChatGPT/投研agent/research-technology/data/acceptance/census-progress-20261103T150828147291Z-7030794c.json) | 47ba0068d0f798f4e3e0e6cf7613929e2e16e6e266cbb5b38b737b4ca2ad8324 |
| snapshot_id_proof | [snapshot-index-verification-20261103T133100224827Z.json](C:/Users/23597/Documents/ChatGPT/投研agent/research-technology/data/acceptance/snapshot-index-verification-20261103T133100224827Z.json) | bbb2e7b6cd0c4577fcc6fd8da98e01bac8a251f560527e3ea465fb46c74de01b |
| datefix | [existing-date-repair-status-20261103T143627018301Z.json](C:/Users/23597/Documents/ChatGPT/投研agent/research-technology/data/acceptance/existing-date-repair-status-20261103T143627018301Z.json) | b10a03c1cdf3d4d79eb671954ec4cebf80f46cf5cc2dbd32230f19daa670299b |
| edge_ui | [result.json](C:/Users/23597/Documents/ChatGPT/投研agent/research-technology/data/acceptance/gim-ui-2026-11-03T13-11-58-396Z/result.json) | 5ed3c15f9bd2b6e206600d8ed851b2bd9fab6f71b68a18d1af2fd8c729db086a |

该清单仅绑定本报告使用的不可变证据。新的background进度/完整验收应另存新文件并在交付中链接；不得把旧proof更新日期伪装为重新验证。
