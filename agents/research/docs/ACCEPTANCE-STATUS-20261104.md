# 2024-11-03 至 2026-11-02：2026-11-04 验收与 D 盘运行记录

**D 盘运行迁移与科研服务恢复已完成；22 类 arXiv 元数据范围已正式通过。整个平台的机构、扩展源、全文技术分析与关联验收仍有明确缺口，不标记全部通过。** 本文更新此前的进度，不覆盖昨天的报告、历史任务或证据。

## 运行位置与保存

- 源码当前实际位置：`D:/YanXu/investment-agent/research-technology`；原 C 盘科研项目入口通过目录连接继续可用。根目录原版研序和 investment-os 保留。
- 本次新建独立运行目录：`D:/ResearchTechnologyIntelligenceAgent-runtime`。`data` 保存任务附件、证据和日志，`source-archives` 保存原始源档案，`work/tmp`、`work/pycache`、`work/spill` 承接本项目子进程的临时文件、Python 缓存与中间结果。
- 原 data 与旧 `D:/ResearchTechnologyIntelligenceData` 证据路径通过目录连接继续有效。约 7.9 GB 文件采用同卷目录迁移；原文件身份及不可变证据统计核验，新增 raw 文件按 SHA 校验。已有日志等在停止过程的追加变化独立列明。没有声称对所有文件重新计算过 SHA。
- 原始清单及最终核验：`D:/ResearchTechnologyIntelligenceAgent-runtime/migration-before.json` 与 `migration-verified.json`。后者 SHA-256：`1b0e9a4018d915ca78b43f008f382c644b84ae05b6860f865df9cadbb60337d6`。
- 没有修改系统页面文件或其他应用环境；运行中的物理内存仍由 Windows 管理。科研数据库本已在 D 盘共享 PostgreSQL 实例中，本轮没有移动、停止或重建其他应用数据库。
- 服务入口：[科研工作台](http://127.0.0.1:18790)。独立计划任务 `ResearchTechnologyIntelligenceAgent` 管理 API 与六类 worker，持久队列脱离 Codex 对话运行。

[03:56 UTC 实际运行快照](../data/acceptance/research-D-live-snapshot-20261104T035617805478Z.json) 记录 7 个本项目宿主拥有的子进程，六个运行路径变量全部位于 D 盘；当次工作集总计约 704 MB。API 健康和数据库查询为 200。这不替代各队列产出及连续增量验证。

## arXiv 正式范围验收通过

[原生正式持久验收报告](../data/acceptance/coverage-acceptance-20261104T033358030952Z-d49946d9a4a44e739868cab5a40e02eb.json) 的 `levels.arxiv_metadata.passed=true`，包含原先未完成的月份。

[全部月份新鲜核验](../data/acceptance/monthly-census-fresh-verification-20261104T030449421602Z-d0210dab.json)：550/550 分类月份、853 份官方 API 原始分页、逐 ID 双向对账均通过；22 分类跨分类去重源端分母为 **318,935 个 arXiv ID**，不是本地记录数，也不是重叠类别数相加。66/66 预先规定时间分层检查独立通过，[原始分层核验](../data/acceptance/strata-primary-fresh-verification-20261104T024755950967Z-36d1e39f.json)。

原 Cornell 官方分发快照、22 个 OAI Raw 尾段、真实 v1 日期以及原始全局快照异常均保留。原始快照中目标期之外的重复异常仍披露；未把全局 `completed_with_gaps` 改成无条件成功。

17 个历史元数据死锁隔离页已备份并通过普通 metadata_page 任务重新处理，17 个恢复子任务真实完成；原始错误、载荷与版本保留。[原生恢复回执](../data/acceptance/scoped-deadlock-recovery-applied-20261104T034159415918Z-4d4418c6.json)。

## 白名单历史清单

原始白名单 **52 个 P0/P1 科研来源全部有实际历史任务**，含 34 个机构/公司与 18 位作者。另有同一 Apple 来源的专用完整目录 scope，总计 53 scopes，不冒充新增白名单来源。

- [18 作者完整查询验收](../data/acceptance/author-query-verification-applied-20261104T035751368498Z.json)：逐 query 重读原始 Atom、查询范围、SHA、连续分页、源端分母与所有归一化子任务。共 1,506 个跨查询匹配、1,408 个唯一 ID，零匹配缺口。`author_identity_verified=false`、`all_person_works_verified=false`；同名或名称匹配不当作完整人物著作集。
- [Apple 官方完整目录验收](../data/acceptance/apple-catalog-verification-applied-20261104T032955555709Z.json)：官方原始目录 1,184 项与页面链接逐 ID 相等，551 篇出版日期位于目标区间，全部完成规范化。仅验证这一官方目录快照，不推断未列出作品或公司知识产权。
- 其他机构已建立无整个任务页数上限的持久前沿；部分可继续分页，部分穷尽页面后仍没有可信整体分母。403、DNS、限流、动态正文不足等真实错误保留。
- MiniMax 经主源根页面验证的 HTTPS 域名跳转、百度含空格链接的 URI 编码已修复，真实 worker 已重新取得后续源页。旧 URL、失败和修正证据保留；两个任务继续执行，不记为完整机构通过。

## 全文与代码

[03:49 UTC 实际 API/数据库回执](../data/acceptance/delivery-live-service-20261104T034935304498Z-ff170fde.json)：目标期元数据记录 367,901，具有已验证日期 367,827，日期待核验 74；其中 AI/核心范围已判定 303,625，相关性待判定 64,276。它们是本地数据库阶段数量，不能取代来源分母或跨源实体消歧。

当次取得全文 **65 篇**，完成深度技术分析 **0 篇**。新增全文仍在持续采集，计数会变化。全文不是摘要；取得全文、规则摘录、逐格表格核验和完整深度分析分别计数。

[全文历史队列实际维护结果](../data/acceptance/fulltext-equivalence-native-proof-20261104T034305385957Z.json)：167,327 个旧任务扫描到 EOF，77,724 个明确 vN 的父任务、45,129 个重复子任务、44,426 个未知版本任务保留。旧任务、元数据、原始载荷和检查点均保留；未知版本不猜测归并。45,128 个重复子仍等待父任务取得合格内容，不冒充全文完成。[真实父子零网络复用](../data/acceptance/native-fulltext-equivalence-zero-network-result-20261104T034238616260Z.json) 验证同论文、同版本及原文 SHA。

全文分析后端已实现全正文/附录分块检查点、精确引文校验、第二次语义审查、模型请求凭证及独立预算。**独立项目尚未配置推理服务**；任务明确等待 `analysis_provider_not_configured`，实际模型请求预算使用为 0。[配置说明](FULLTEXT-AND-D-RUNTIME-20261104.md)。没有使用其他项目授权或用模拟输出充当实际研究。

[固定代码证据实际入库](../data/acceptance/fixed-code-link-import-applied-20261104T023329898129Z.json)：DARAIL、SpaT、Retention、RWML 四篇区间内论文具有固定 commit、Git tree 和真实核心代码文件的官方实现证据。CogAlpha 保持 prompts-only，尚未发布代码和第三方仓库保留各自状态。新全文与 GitHub 快照到达后可双向自动重审，不再只看最近 1,000 篇。[代码层验证与旧链接保存](../data/acceptance/code-link-validation-final-20261104T024206312383Z.json)。

[GIM 迁移后真实回归](../data/acceptance/gim-coverage-acceptance-20261104T035756987071Z.json) 已通过已知样本：CogAlpha、X-Alpha、HASE 及 MicroTSM 预览仍可检索。CogAlpha 的 132 个表格数值证据保留，始终标注作者报告、未独立复现。

## 持续运行与未完成范围

[恢复后当日增量调度回执](../data/acceptance/incremental-restore-applied-20261104T035109729644Z.json)：22 个首选 Raw 来源已由既有 worker 启动新检查；原始游标与上游 cooldown 没有改变。03:56 UTC 时新增检查仍在共享来源请求等待/网络重试，尚未伪称当日全部完成。原有昨日成功源页和新队列同时保留。

本轮还发现并修复旧 worker 误领新版原生重试任务的问题：按 pipeline_queue/historical_partitions 的真实 ID 归属隔离，不通过填充假预算或手工完成掩盖。进程心跳不等同于实际任务通过；生产恢复与稳定产出另留新回执。

整体验收仍未通过的实质项目：

1. 部分机构缺可信完整分母，作者身份消歧未全部核实。
2. ACL GitHub XML 主任务仍遇上游限流；网站与 PMLR 原始目录的独立完成证据须按各自 frozen manifest 验收。
3. OpenReview notes 的实际访问限制保留；OpenAlex、Crossref、Semantic Scholar、Hugging Face、ModelScope 等完整连接/历史清单仍有软件和数据缺口，不能一概归咎于凭据。
4. 高价值全文队列仍有大量父任务及未知版本任务待处理；推理服务未配置，深度分析不能完成。
5. GitHub 匿名限流、未核实实现、模型/数据集/Benchmark 结构化清单及企业/人员完整归属尚未全部通过。
6. 新增论文、修订、仓库版本和博客连续增量，需要持续观察实际来源事件；新任务已排队不算已证明连续发现。

每日预算、来源限流、失败与检查点持久保存并自动续跑；本报告没有通过删除待处理记录或缩小承诺把整体验收改成成功。后续新证明写入新文件，不覆盖本报告引用的原始回执。
