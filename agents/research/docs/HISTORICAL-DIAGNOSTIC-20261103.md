# 两年科研索引整改：升级前真实诊断

本记录是本轮历史回填重构之前的只读基线，不是两年覆盖验收报告。采样时间为2026-11-03 15:42（北京时间）。所有现有论文、任务、版本、证据和对话均保留；本脚本没有生产写入。

原始快照：[historical-baseline-20261103T074245823247Z.json](../data/acceptance/historical-baseline-20261103T074245823247Z.json)。重跑命令：`python research-technology/scripts/historical_diagnostic.py`；每次生成独立新文件，不覆盖先前快照。

## 为什么界面只有6项研究

旧页面使用research_artifacts作为研究库，其含义是已取得/导入正文或文档的对象，不是全部已索引论文。基线有6项artifact、15个历史版本、921条跨版本证据，但research_candidates已有4859条候选，其中论文2519、仓库950、官方页面1388、模型或数据链接2条。

这6项也不等于6篇完成深度分析的论文：其中包含仓库和研究网页。当前analysis_status均没有达到完成深度分析的状态，**完成深度技术分析为0**。原文摘录、表格数值候选及README分析不能冒充语义技术研究或独立复现。921条证据不能作为921项作品计算。

整改界面必须分别显示已索引论文、已取得论文全文、完成技术分析、代码关联、待处理、受限/失败；证据与版本数量另列。metadata-only论文仍应可检索，不能只在旧全文对象表查找。

## “333项待执行”的实际内容

队列不断变化，本轮快照实际为425项历史任务，其中358项处于等待、暂停或失败状态；不是333个正在抓论文的worker，也不是333篇待全文处理论文。

| 状态与提供方 | 数量 | 实际含义 |
|---|---:|---|
| retry_wait / github_repository | 279 | 组织发现后建立的仓库动态检查，主要在匿名配额/共享冷却后重试 |
| retry_wait / github_search | 2 | 关键词仓库发现任务，不能把失败搜索当作范围已完成 |
| retry_wait / official_publications | 22 | 官网/机构页面正文、权限、网络等错误，保留游标和失败原因 |
| scheduled / official | 31 | 旧入口巡检等待下次到期，不是正在处理论文 |
| dead_letter / official | 22 | 原入口/按需任务多次失败，不是已经成功接入的来源 |
| paused / arxiv、official | 2 | 旧按需任务在预算等边界保留待续，不是检索完成 |

快照时queued/running并非主要积压类别。后台确实存在，但大量任务等待上游配额或下次计划时间。任务详细ID、scope、next_run_at、error、游标和精简检查点均保存在原始JSON。不得为了让队列好看而删除失败任务。

## 两年时间分布不支持“系统覆盖”结论

目标首投日期为2024-11-03至2026-11-02，按来源明确给出的首次提交字段判断。现有2519篇候选中，2231篇首投日在目标窗内，197篇明确在窗外，91篇缺少可信首投字段；RSS的发布时间/公告时间不被直接当作首投日。

| 首投月份 | 现有目标窗作品数 | 首投月份 | 现有目标窗作品数 |
|---|---:|---|---:|
| 2024-11（3日起） | 9 | 2025-12 | 30 |
| 2024-12 | 14 | 2026-01 | 30 |
| 2025-01 | 7 | 2026-02 | 58 |
| 2025-02 | 20 | 2026-03 | 63 |
| 2025-03 | 12 | 2026-04 | 47 |
| 2025-04 | 9 | 2026-05 | 114 |
| 2025-05 | 30 | 2026-06 | 119 |
| 2025-06 | 26 | 2026-07 | 71 |
| 2025-07 | 14 | 2026-08 | 77 |
| 2025-08 | 19 | 2026-09 | 117 |
| 2025-09 | 30 | 2026-10 | 582 |
| 2025-10 | 38 | 2026-11（至2日） | 674 |
| 2025-11 | 21 | | |

这是一份本地已发现数量分布，**不是应收论文分母**。分布明显偏向近期更新和作者检索的跨窗页；基线没有源端可审计的两年历史分区穷尽台账，因此不能从2231或2519反推出覆盖率。

## 旧采集范围与限制

- 基线没有OAI-PMH监控订阅，也没有已完成的全历史分区配置；因此此前没有证明完整历史回填。
- 旧分类监控配置缺本次新增核心cs.RO与cs.MA。此前机器人排除边界是旧范围，不能自动继续用于本轮已明确纳入的机器人研究。
- arXiv每页50是批量大小，不是任务总数上限；监控每四页/时间预算后会自动续跑。然而默认是近72小时更新窗口，不能替代两年回填。
- 普通arXiv搜索有窗口/分区边界，旧模块显式标记约30000结果窗口；GitHub搜索1000结果窗口也不是全体仓库总量。遇到边界应拆分范围或标记未完成。
- 官方Publications爬取默认只走配置的4页有限frontier。这是机构网站探索预算，不是该机构历史成果目录完整性。
- 旧AI主题全文策略每周期只选1项，许多分类订阅关闭全文处理。元数据未被删除，但L2处理规模小且不能以此表示全库只有6篇。

## 后台是否真正部署

快照中的Windows计划任务为ResearchTechnologyIntelligenceAgent，原生宿主PID34964仍有实际心跳，API和worker子进程均在运行。API与采集不依赖Codex对话继续在线。当前版本的worker依然是一个主要调度/执行进程，尚不能把其存在自动描述为已经分别部署了本次要求的六类专职worker。

此部署依赖当前Windows用户登录、机器唤醒、网络和独立PostgreSQL可用。后台存在与历史范围已完成是两件事。OAI历史、归一化、全文、发现、关联与增量角色应在新队列中分别可观测；同一上游的总限流必须继续共享。

已核对根目录原版README、investment-os完整README和2026-11-02保留/恢复验收记录；这些原产品和历史记录确实存在，不能用新页面替代或声称此前进度不存在。

## OAI-PMH的关键日期语义

当前官方入口为oaipmh.arxiv.org。官方明确datestamp是记录修改时间，不是首投时间，arXivRaw包含历史版本信息。要索引目标首投窗，必须采集相应更新范围到冻结的当前harvest cutoff，并按created/v1日期过滤；仅用until=2026-11-02会漏掉目标期内首投、但11月3日或更晚更新的论文。以后增量还须带重叠窗口继续校正。[arXiv OAI说明](https://info.arxiv.org/help/oa/index.html)

官方2025重写后resumptionToken每日过期，且不再提供总量/cursor；ListSets应动态读取，不能从记忆编造category set。需要短且可重放的分区、持久化opaque token、过期重播去重及分页链收据。源端分母缺失时明确“完整覆盖无法验证”，不能把本地数量代入。OAI是官方推荐的大规模元数据同步通道；全文批量下载与版权/再分发边界另管。[官方Bulk Access](https://info.arxiv.org/help/bulk_data.html)

## 明确新增来源的登记建议

配置见 [sources_extensions.json](../config/sources_extensions.json)。10条来源带单独user_requested_extensions provenance，不冒充原148条白名单，也不冒充已接通。registered=false表示等待本轮数据库登记；完成登记后只能更新登记状态，不能同时把全文或历史覆盖置成功。

| 来源 | 已核实入口/条件 | 本轮基线真实能力 |
|---|---|---|
| OpenReview | API2为当前版本；官方起步文档要求账户，且按对象权限读取；发表状态应核对decision/venue | 专用API未接通，无独立账户配置。[官方文档](https://docs.openreview.net/getting-started/using-the-api) |
| ACL Anthology | 官方推荐Python API，authoritative XML可按卷枚举；目标年份材料一般按站点说明适用CC BY 4.0，保留逐项条件 | 未运行历史导入。[官方数据API说明](https://aclanthology.org/info/development/) |
| PMLR | 官方卷目录、paper YAML元数据及PDF/BibTeX入口；作者保有版权 | 未建立卷覆盖台账。[官方FAQ](https://proceedings.mlr.press/faq.html) |
| OpenAlex | 当前API key/每日预算与付费sync/fulltext产品分开，不是免费无限同步 | 无独立API key或预算配置，不借用原投研平台凭证。[官方定价与访问](https://help.openalex.org/access/pricing/) |
| Crossref | 公开REST无需注册；支持DOI/出版元数据，部分摘要另有版权，公共接口与Metadata Plus不同 | 专用连接器未在独立服务验收。[官方REST文档](https://www.crossref.org/documentation/retrieve-metadata/rest-api/) |
| Semantic Scholar | 文档访问实测429、产品页403；默认API许可有研究/教育非商业用途边界，扩展用途需核验 | license_review_required，无独立key/扩展授权，不自动作为商业投研数据源。[官方API许可](https://api.semanticscholar.org/license/) |
| 官方会议页 | ICML2026官方论文列表需要JS；可用对应PMLR卷做可审计目录，逐会逐年核验 | 静态页面不等于已取得论文目录。[ICML官方页](https://icml.cc/virtual/2026/papers.html) |
| Hugging Face | Hub有正式OpenAPI/SDK；API、resolver与页面限额不同，访问/许可按资产和计划区分 | 当前仅部分显式链接，不是模型卡和数据集版本库。[官方API](https://huggingface.co/docs/hub/api)、[限额](https://huggingface.co/docs/hub/rate-limits) |
| ModelScope | 动态文档本轮无可读正文；官方SDK确有Hub实体查找/版本交互，不代表可执行任意模型或有再分发权 | 尚未接深度Hub API/卡片，不下载大权重。[官方SDK](https://github.com/modelscope/modelscope) |
| GitHub | 已有PyGithub实际采集与分页，匿名配额在运行中限制吞吐 | 元数据/快照能力存在，不能称全组织均按时成功或两年历史穷尽。[官方最佳实践](https://docs.github.com/en/rest/using-the-rest-api/best-practices-for-using-the-rest-api) |

这些登记的URL数量不参与论文数量或历史覆盖率分母。新增源端没有可信完整目录或总量时，覆盖状态应保持未验证，并记录实际枚举范围、未完成区间、访问/许可和解析失败。
