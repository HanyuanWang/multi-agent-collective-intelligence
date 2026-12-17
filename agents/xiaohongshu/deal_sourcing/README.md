# 研序项目发现服务：增量交付说明

本模块运行于 D:\YanXu\investment-agent\xiaohongshu-intelligence\deal_sourcing，复用 xhs_venture 数据库、原 18777 工作台和 research_evidence 的 stdio MCP。未替换根目录工作台或 investment-os，未重建数据库，也未解除既有正式发布保护。

## 改造前后

| 改造前 | 本轮实现 |
|---|---|
| 以笔记、企业名称和事件分散查询 | project_id 关联公司、事件、原始笔记和字段证据 |
| 投资Agent获得笔记列表后自行整理 | HTTP/MCP返回项目档案、A/B/C初筛、缺口和尽调问题 |
| 已完成复核结果与对外查询分离 | 只复用最新复核版本，复查外部引用原文与字符范围 |
| 名称相似可能被误理解为同一企业 | 以原有公司ID及原文主体定位归并；同名进入复核队列 |
| 图片OCR与项目分离 | 支持逐图逐文字块的位置关联；只在单块明确且唯一提及项目时建立关联 |
| 复核任务易被重复触发 | 项目+正文及复核版本哈希保证任务幂等；已有终态不盲目重跑 |

## 入库与证据语义

新增表：venture_projects、venture_project_links、venture_project_evidence、venture_project_reviews、venture_project_jobs、venture_project_runs、venture_project_merge_audit。迁移文件为 migrations/035_venture_projects.sql。

项目索引属于候选层；不把回填项目数量当成新增发现或已核实企业数量。不存在明确证明的法律主体类型、地域、阶段、官网、GitHub及Demo保持未知。公开主体证据与工商注册证明不同，默认类型为 unconfirmed_technical_project。

同一 company_id 下的多事件、多笔记复用 project_id。没有可靠公司关联的事件保留独立临时项目；同名、别名近似和机构角色可疑项进入复核队列。merge_registered_projects 仅接受两个项目已经有原文证明的同一18位登记身份；保存旧值、证据及合并记录，保留原始数据。仅名称或域名相同不能触发此合并。

每个字段保存原始笔记、quote、定位、外部source_id/URL/quote/字符范围、复核版本。历史版本保留；查询时使用当前 corpus_review_jobs.result_id。SUPPORTED仅在PRIMARY_SOURCE_SUPPORTED及原文引用复验通过时投影为VERIFIED。REPORT_SUPPORTED继续单列。VERIFIED仅表示该公开来源支持指定字段，不表示资金到账、独立财务审计或技术性能复现。存在冲突时不输出优先尽调。

## 初筛与主题检索

本地词典展开RSI、具身智能、AI for Science、AI芯片/基础设施、AI Coding/企业级Agent。以项目自身证据匹配，不使用点赞、粉丝数和融资金额排序。

- A 优先尽调：有主体证据，有通过核验的产品/技术字段直接匹配研究方向，无字段冲突。
- B 继续观察：有主体证据，项目自身技术或产品候选字段匹配，但成果核验仍不足。
- C 证据不足：主体未确认、冲突未解，或仅上下文提到主题。

主题命中数是本地候选召回数量，不是已确认该赛道的初创公司数量。地域和阶段过滤严格执行，未知记录不冒充满足条件。当前主要为词典+SQL匹配，未实现Embedding/BM25重排或任意自然语言意图理解。

## HTTP（原工作台 http://127.0.0.1:18777）

POST /api/investment/xhs/discover

```json
{"investment_theme":"具身智能","technology_subtopics":["机器人数据"],"min_evidence_level":"C","max_results":15,"search_mode":"local"}
```

可选 geography、project_stage；max_results=1..50；min_evidence_level=A/B/C。search_mode为local或local_then_verify，后者增加持久化核验请求。当前未接通实时平台搜索模式，非法模式返回422，不能将本地查询说成执行了小红书搜索。

- GET /api/investment/xhs/projects/{project_id}
- GET /api/investment/xhs/projects/{project_id}/evidence
- POST /api/investment/xhs/projects/{project_id}/verify
- GET /api/investment/xhs/watchlist?investment_theme=具身智能
- GET /api/investment/xhs/jobs/{job_id}
- GET /api/investment/xhs/metrics

verify返回job_id及状态。项目worker复用已完成字段证据、提高现有正文核验任务优先级；实际联网和模型调用仍由corpus_review_worker执行。COMPLETED仅表示项目任务已消化现有核验结论，不等于事实通过。缺少现有核验管线的记录为BLOCKED_NO_REVIEW_PIPELINE，正文任务未完成时为WAITING_DEPENDENCY。

## MCP

在原 research_evidence/mcp_stdio.py 中新增五个工具，原五个图片研究工具保留：

- xhs_discover_projects
- xhs_get_project_profile
- xhs_get_project_evidence
- xhs_verify_project
- xhs_get_watchlist

```json
{"mcpServers":{"yanxu-xhs":{"command":"D:\\Program Files\\python\\python.exe","args":["-X","utf8","-B","D:\\YanXu\\investment-agent\\xiaohongshu-intelligence\\research_evidence\\mcp_stdio.py"]}}}
```

结果默认返回项目和紧凑通过字段；完整原文定位通过get_project_evidence查询。密钥不需要传给调用方，本机服务不应直接暴露到公网。

## 后台与测试

Start-Project-Evidence.ps1 启动隐藏项目worker，18789为单实例锁。每60秒同步最新复核版本并处理项目请求，不发起模型调用、Qovia调用或平台搜索。既有正文worker保持独立运行，不中断在途模型请求。

在模块父目录运行：

```
python -B -m unittest deal_sourcing.test_rules -v
python -B -m deal_sourcing.acceptance
```

规则测试使用内存数据；真实验收只使用生产库已有笔记、公司及证据，不插入模拟公司。验收日志在runtime/deal-sourcing-acceptance-*.json。

## 尚未完成的部分

- 图片只覆盖1篇、8张；OCR虽已完成，主体不明的融资内容无法归属项目。表格结构、复杂图表、跨图语义联合和完整多类别真实验收尚未完成。
- 未将所有837篇正文核验完；未审核所有候选的法律实体/是否初创/地域与阶段。
- 项目verify复用现有真实核验管线；对不在固定正文批次中的新项目仍缺独立联网执行器。
- 当前不执行新增小红书采集。后续需在保留访问限制的前提下接入受控增量，不能用增加任务数充当执行量。
- 30项名称/主体匹配问题需要进一步原始证据；没有按名字强制归并。
- 本轮没有解除 formal_publication_hold；候选项目索引可用，不宣称全部正式事实发布已完成。

Qovia继续禁用，不充值。后续优先完成主体和项目技术证据、逐篇复核及少量真实图文补充，再恢复有节制的新增采集。


## 2026-11-12 主体问题处理补充

原32项问题逐项审查结论见 `runtime/project-resolution-20261112-1010/REPORT.md`。解决5项、27项保留明确缺口；灵猴仅合并项目引用，未覆盖原公司或融资事件。新增22项字段核验，21项一手公开披露支持、1项部分核实；其中3项复用历史AMI原文。

新增迁移036及resolutions模块，保存字段旧值/观察值、逐字引文、位置、来源和操作审计。官方披露支持不等于到账审计或技术独立复现。新增证据已在原项目接口返回，原始资料和全量发布冻结继续保留。规则与引文相关48项测试通过，22项真实引文坐标核对及幂等提交通过。原正文核验从断点恢复，最新实际进度以数据库及STATUS.json为准。


## 2026-11-12 11:17 主体续核验

本轮从27项开始，解决7项、保留20项；4次项目引用归并采用每份原文分别对应官方主体资料的上下文证明，不要求两个不同事件共享融资日期。原公司、事件、笔记及历史证据未覆盖。新接口沿用原项目查询，15项新字段检查已提交；10项本轮一手资料支持、3项历史原文复用、2项部分核实。报告及实际搜索查询见runtime/project-resolution-20261112-1102/。23项相关测试、15项实际引文坐标、4次归并幂等及3个工作台HTTP接口验证通过。正文后台未重启，继续断点复核。
