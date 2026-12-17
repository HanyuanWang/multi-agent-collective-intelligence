# 研序双公众号 Agent：启动、接口与恢复

本机拆分验收已于2026-11-19通过。共享原文、分别处理业务；逐项证据见ACCEPTANCE.md与acceptance/completion-audit.json。微信访问限制和原文披露未独立核验的边界保持不变。

## 目录与运行入口

- 行业研究：`D:\YanXu\investment-agent\wechat-research-agent`，`http://127.0.0.1:18781/`
- 创投融资：`D:\YanXu\investment-agent\wechat-investment-agent`，`http://127.0.0.1:18782/`
- 共享模块：`D:\YanXu\investment-agent\wechat-collector-core`
- 原始程序和数据连接配置：`D:\YanXu\investment-agent\wechat-intelligence`
- PostgreSQL原文表：`wechat_intelligence.articles`；业务层：`wechat_agent_business`。

两个业务服务均保留复制的完整工作台，并新增 `/static/business.html`。采集入口为 `/static/collection.html`。默认文章库已按各自业务范围隔离，历史全库在 #legacy-articles 显式入口保留。其他历史路由已明确标注共享历史范围，并完成两个工作台的浏览器回归。

## 启动与状态

PowerShell执行：

```powershell
& 'D:\YanXu\investment-agent\wechat-collector-core\wechat_service_control.ps1' -Action start
& 'D:\YanXu\investment-agent\wechat-collector-core\wechat_service_control.ps1' -Action status
& 'D:\YanXu\investment-agent\wechat-collector-core\wechat_service_control.ps1' -Action restart -Agent research
```

默认Python为 `D:\Program Files\python\python.exe`；其他机器用 `-Python` 指定环境。需安装原项目依赖或保留 `.local-deps`。启动前数据库必须可用，业务迁移必须已经应用；启动脚本不重启数据库、不管理独立科研项目。

启动幂等；端口被其他服务占用或已有进程无响应时明确报错，不强行杀进程。重启遇到QUEUED/RUNNING任务会拒绝。日志每次写入对应Agent的 `logs` 新文件，不覆盖旧日志。手动启动的服务独立于Codex会话运行，但目前未安装开机/登录自启任务。

## 采集与恢复

在采集页选择本Agent的启用公众号、日期、关键词与调用预算。底层按公众号、日期、分页和当日缓存键协调请求；同一缓存页供两Agent复用，原文URL去重。

目录先写入 `batch_items`，每页最多20条。保存合法正文后，根据业务规则关联原文。纯标题或摘要不作为正文入库。Alpha派正文完整性未确认时仍为部分正文/待确认，不等于微信原文整篇核验。

`BUDGET_PAUSED`可在页面续跑，使用持久化 account/page/item 检查点。`AUTH_REQUIRED`、`QUOTA_EXHAUSTED`、`RATE_LIMITED`不会随服务重启自动恢复。普通失败有重试上限。费用若服务商未返回，则显示未知，不能按0计费。

共享调度器由数据库锁保证单实例，两个服务任意一方存活时可争取接管。已测试空闲服务重启保留检查点，并真实续采到第4页/第5页；当天增量第二Agent复用了第一Agent的响应。执行中进程故障仍需专项验收。

## HTTP查询

两个端口各自提供：

- `GET /api/split/state`：账号、任务、共享worker状态。
- `GET /api/split/articles?q=&topic=&direction=&source=&start_date=&end_date=&limit=20&offset=0`：当前Agent文章，来源为精确名称，主题和技术路线为文本匹配，日期包含边界。
- `GET /api/split/articles/{article_id}`：保存正文及来源元数据。
- `GET /api/split/evidence/{article_id}`：业务证据。
- `GET /api/split/runs/{plan_id}/view`：目录、已存原文与处理原因分开统计。
- `POST /api/split/runs`：创建采集计划，受全局及每次调用预算限制。
- `POST /api/split/runs/{plan_id}/resume`：恢复允许恢复的本Agent任务。

投资端额外提供 `/api/split/companies?q=&scope=china|pending|foreign|all` 和 `/api/split/companies/{company_id}`。默认只展示有原文中国地域表述的公司。详情区分有效融资候选、保留的待复核旧事件和企业原文提及。

## MCP

两个入口均是本机stdio服务，启动业务HTTP服务后才能查询。分别运行对应目录的 `mcp_server.py`；本机只读查询不消耗Alpha派检索调用。

研究工具：`wechat_research_search`、`wechat_research_get_article`、`wechat_research_get_evidence`。搜索支持query、limit、offset、topic、direction、source、start_date、end_date。

创投工具：`wechat_investment_search`、`wechat_investment_get_company`、`wechat_investment_get_article`、`wechat_investment_get_evidence`。

配置示例：

```json
{"mcpServers":{
 "yanxu-wechat-research":{"command":"D:\\Program Files\\python\\python.exe","args":["-B","D:\\YanXu\\investment-agent\\wechat-research-agent\\mcp_server.py"]},
 "yanxu-wechat-investment":{"command":"D:\\Program Files\\python\\python.exe","args":["-B","D:\\YanXu\\investment-agent\\wechat-investment-agent\\mcp_server.py"]}
}}
```

Alpha派授权仍由原有Rabyte OAuth模块管理，不把密钥复制到新Agent。浏览器登录不自动等于后台授权；本机加密凭证也不能直接交给另一位用户使用。新机器需要使用自己的合法授权。禁止配置 seek-alpha 同名产品冒充Rabyte。

## 备份、迁移与回滚边界

初始有效备份：`D:\YanXu\investment-agent\backups\wechat-agent-split-20261119-100523`，包含源码配置ZIP、PostgreSQL自定义格式dump、表基线和manifest。备份含私有配置，仅限本机管理，不直接打入公开交接包。此前094731目录的中断备份不作为恢复依据。

增量业务DDL：共享目录 `wechat_split_schema.sql`。原文保持一套，业务表通过article_id引用。运行迁移必须使用项目现有连接配置，禁止另建长期独立原文数据库。

局部代码回滚优先使用共享目录 `backups` 中对应变更前文件；先确认无运行任务，再用专用控制脚本重启目标Agent。不得覆盖或删除原文、任务及核验历史。整个数据库恢复必须先做隔离恢复验证，并备份恢复前新增数据，不能直接用旧dump覆盖生产库。当前dump已做目录和哈希验证。完整隔离恢复已通过：108张表记录数匹配，44张历史表内容哈希一致，10578篇原文章保留；58篇空正文记录补充后旧版本仍在，新增19篇。临时恢复库已移除，详见 acceptance/backup-restore-report.json。

## 实测证据与未完成项

共享目录 `acceptance` 保存真实分页、MCP、浏览器、筛选、融资纠错、企业资料及重启报告。报告中的原文披露不等于独立核验；分类证据数也不等于唯一文章数。

阶段历史说明：下列后续记录保留了各阶段当时的未完成项。最终已完成本机拆分、事件归并、字段提取、合法正文回退集成、故障接管、历史页面回归、备份恢复和源码隔离加载验收；以ACCEPTANCE.md为当前结论，不将受限微信HTTP说成成功抓取。

### 恢复依赖修正

隔离实测发现Schema备份没有包含public中的pg_trgm扩展。新目标库须先执行 `CREATE EXTENSION IF NOT EXISTS pg_trgm WITH SCHEMA public;`，再运行pg_restore。否则会在GIN检索索引阶段失败。首次失败日志保留在 acceptance/backup-restore.log；补齐依赖后的索引和约束恢复日志为 acceptance/backup-restore-post-data.log。是否最终通过以 backup-restore-report.json 的状态和逐表结果为准。

### 普通网页正文回退

Alpha派未提供可用正文时，共享模块现在复用原有 acquire_url HTTP采集器。已有正文优先复用；公开微信通道与域名暂停、额度、限流均生效。普通失败最多尝试3次，失败原因写入batch_items；公众号或标题不匹配时标为MATCH_UNCERTAIN。当前mp.weixin.qq.com域名仍AUTH_REQUIRED，真实拦截测试HTTP请求为0；成功网页抓取路径尚未做线上成功验收，不视为已解除限制。

### 融资事件归并实测

机器之心与智东西的两篇Noeri报道已关联到同一候选事件，分别保留两份原始金额、投资机构角色和链接；重复处理没有新增事件。特定轮次优先按企业、规范轮次和披露月份匹配，金额写法不参与此键。未披露具体轮次时，仅在明确金额、币种和同日披露都一致时归并；证据不明确时保持独立，已有重复候选出现歧义会报错留待复核。归并不代表独立事实核验通过。

### 创投首页与结构化企业字段

创投首页增加近期融资、早期轮次、投资机构披露、按原文章首次采集日统计的每日来源文章，以及结构化字段缺口。历史企业候选保持在管理与历史入口，独立业务企业表从本Agent接口读取。

企业团队、产品及赛道仅将明确公司主语句式转换为SOURCE_REPORTED字段，每个字段在profile.structured_field_evidence中保留原文片段、evidence_id和article_id。未满足明确归属规则的文本仍作为原文提及保存，不自动填入字段。当前两家有中国地域证据的候选已通过字段证据与赛道筛选UI验收，详见company-track-ui-report.json。

## 2026-11-19 历史研究证据兼容接口

研究Agent新增只读接口 `GET /api/split/articles/{article_id}/research-history?limit=20&offset=0`，MCP新增 `wechat_research_get_history(article_id, limit=20, offset=0)`。原有 `wechat_research_get_evidence` 返回 `historical_evidence_url`，新抽取结果与历史核验链分开，不覆盖旧记录。

接口首先检查研究Agent文章关联，再读取原库的有效声明、定量记录、核验案例及外部证据。保留原状态、原文证据位置、来源URL、文章版本；`matches_current_article_version=false` 的历史记录不能自动应用于当前正文。已移除或隔离的文档、观察、声明、案例、证据、来源通过现有质量视图排除。读取操作不是重新核验，也不会提升正文完整性或事实核验状态。

声明分页上限100；每页返回最多100个案例及200条外部证据，超过时明确提供截断标识，不能将一页当作完整核验历史。原有完整质量工作台继续保留。

真实测试：`acceptance/research-history-report.json`，一篇真实文章分页返回61条声明和32条外部证据关系；校验原状态不变、有效来源、无重复分页、跨Agent拒绝、非法分页拒绝，并实际调用stdio MCP。无付费采集、无历史数据写入。复验脚本：`acceptance/test_wechat_research_history.py`。

健康接口 `/api/health` 已改为报告共享调度器和本地调度线程，旧独立采集器明确标为未启用，避免误报采集离线。验证证据：`acceptance/financing-fields-http-health.json`。

## 已付费响应的崩溃窗口恢复

共享分页在调用前优先读取并校验已有响应文件，即使账本仍处于RUNNING或FAILED，也会恢复为SUCCEEDED并复用内容，不增加调用次数。授权、配额和限流状态仍保持暂停。成功账本对应的文件缺失，或缓存文件不完整时，返回CACHE_REPAIR_REQUIRED；先从备份恢复或检查文件，不自动重复付费。

验收 `acceptance/cache-recovery-report.json` 使用真实保存分页、受控账本状态注入，验证RUNNING/FAILED恢复、缺失/损坏文件阻止付费重试、AUTH_REQUIRED继续暂停；原账本与缓存恢复不变，新增付费调用0。此测试不等同于正在采集时的真实进程故障切换验收，后者仍须单独验证。

## 运行中进程故障接管（已实测）

`acceptance/live-failover-report.json` 记录真实验收：创建仅复用缓存的研究采集任务，将其暂停在首批20篇的正文锁等待处，精确识别持有共享调度锁的创投Agent进程并中断。另一研究Agent取得调度锁，恢复RUNNING任务并处理4页共80条已有文章，最终在第5页缺少缓存处进入CACHE_ONLY_PAUSED。新付费调用0、原文表摘要和记录数不变、已有计划内容与检查点不变。被中断服务已经重新启动，两个服务均恢复。

这是实际服务进程中断和接管测试，区别于前一份仅注入账本状态的缓存恢复测试。独立科研服务和PostgreSQL宿主未被停止。验收任务 `c406269d1bb64353a46efe8fedd3b47f` 保留用于审计；80条为复用原文，不是新增文章，也不是新增80篇完整正文。

`POST /api/split/runs` 可选 `cache_only: true`，只允许读取当次缓存周期内保存的Alpha派分页。无缓存时停止为CACHE_ONLY_PAUSED，不请求付费API；此模式不会自动扩大日期或更换缓存周期。默认false保持正常显式预算采集。

当前收尾范围：旧历史路由范围与完整工作台回归、独立部署与交付文件核对、逐项最终验收。融资事件归并、投资机构角色、企业字段、普通HTTP回退（受限路径已验）、完整备份隔离恢复与运行中故障接管均已有对应证据；成功微信网页全文抓取仍受官方验证限制，不能宣称解除。

## 完整工作台与来源隔离回归

默认公众号来源页现在读取本Agent白名单，开关仅更新wechat_agent_business.whitelist的当前agent_id；不能启用共享层已停用或身份未匹配的账号。原全局来源仍在#legacy-sources保留。历史研究、企业候选、行业事实、交付、质量和运行页面均明确标注历史共享范围，不混算为本Agent新增业务成果。

默认文章库改为服务器端搜索，支持标题、正文、公众号、链接和完整性过滤，100篇分页，不再仅搜索首200篇。旧全库仍在#legacy-articles保留。

浏览器实测报告acceptance/full-workbench-report.json：两个Agent分别检查10个主工作台/历史页面、采集页面、业务详情；45/26个各自白名单对象，与数据库一致。真实切换一个启用账号验证另一Agent不受影响，随后恢复原值。研究Agent使用第211篇真实文章验证全库搜索；创投当前不足211篇，按真实范围验证。两端均无JavaScript错误，搜索截图已保存。测试发现的非async处理器await和请求二次JSON编码已修正并完成复测。

## 源码包隔离加载验证

源码交付包位于D:\YanXu\investment-agent\deliveries\wechat-split-source-20261119-120832\wechat-split-source.zip。按显式清单包含227个文件，不含私有.env、credentials.dpapi、数据库dump和运行日志。全部归档条目已逐个验证SHA-256，Python源码语法检查通过。

acceptance/delivery-import-report.json记录独立解压验证：两个服务各自从包内源码导入23个项目模块，生成107条路由，并通过TestClient读取5个主要静态页面。没有运行lifespan、没有启动队列、没有复制凭证。此验证复用本机已安装依赖，不等同于全新Windows机器的系统级安装测试。

共享资料分流口径：各Agent白名单约束其发起的采集计划。已保存的白名单公众号原文可按业务相关性同时被另一Agent引用，不要求重复采集；因此创投资料中可引用研究白名单科技媒体已经取得的融资原文。当前所有研究业务文章均对应既有白名单公众号，未扩充外部来源。

## 2026-11-19 用户选择：仅研究工作台删除非公众号线索

用户明确选择仅从行业研究工作台删除，保留其他工作台共享记录。已在wechat_research_scope.removals持久化移除范围：ARTICLE 6985、LEAD 17421、DOCUMENT 66855（各类互相关联，不相加作为唯一文章数）。研究历史版本对应18951个非公众号identity_key；研究列表按原有归并规则最终保留41个公众号历史来源。

研究Agent的HTTP读取通过请求局部search_path进入专属数据库视图，覆盖文章、目录、研究文档、观点、定量数据、案例、事实及关联旧企业线索。新业务312篇公众号文章全部保留。后台worker不使用该请求局部范围，共享原文、创投60篇业务文章及独立科研服务不受影响。研究质量统计不再复用全局缓存，而是在相同公众号范围执行实际统计。

共享实体表没有执行DELETE，也未移除官网、论文等对保留公众号声明提供核验的外部证据来源。研究端对移除的文章/文档ID返回404，创投端仍返回200。实际验证报告：acceptance/research-source-removal-report.json；截图research-source-removal.png。全库仍为articles 10597、article_leads 17449、research_documents 67021，与清理前一致。

代码备份与删除范围记录：backups/research-only-source-removal-20261119-132442，以及此前non-wechat-removal-review-*候选清单。恢复研究端旧范围应在用户明确要求时回滚该研究run.py及web备份；不要删除共享数据。范围DDL保存在wechat_research_scope.sql，未来部署研究端需要先应用此DDL再启用wechat_research_scope.py。此前源码交付ZIP未自动改写，不能把旧ZIP当成本次清理后的新版。
