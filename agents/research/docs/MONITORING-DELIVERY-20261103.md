# AI 前沿科研与开源技术动态监控：实际交付

这是独立项目的采集与持续更新层升级。原版研序、investment-os、公众号服务未替换。未开发新前端或报告系统。以下区分代码能力、真实采集、历史回放与仍未通过的验收，不宣称全部需求完成。

## 复用与授权

先实际读取五个指定仓库的固定 commit、源码、许可证、Actions 及部署文件；结论见 [五仓库评估](OSS-ASSESSMENT-20261103.md)。不是根据 README 批量复制或执行项目。

- 实际复用 paper_push 的 Apache-2.0 RSS 文本清理组件，保留 LICENSE/NOTICE/UPSTREAM.json；保留原始版本号，拒绝其摘要精选及旧 PWC/TLS 逻辑。
- 实际复用 feedparser 6.0.12 解析 RSS/Atom，复用 PyGithub 2.10.0 的仓库对象、官方方法与分页。独立 `.vendor` 保存 PyGithub 及许可，requirements 可重建依赖。
- 安全传输复用已有公开地址校验、条件缓存和跨进程共享限流；没有再造另一个 GitHub HTTP 抓取器。
- agents-radar 是审查参考，未复制其有数量上限的日报流水线；llm-tracker 当前权利限制、ArXivAgent 无许可证及 HF 完整平台部署依赖均有明确记录。
- 继续复用原独立 PostgreSQL 队列与检查点；原生 Windows Task Scheduler 管理后台进程。没有开启上游通知、仓库写入、科研代码执行或 LLM 计费调用。

## 运行中的服务

- 页面/API 文档：[本机18790](http://127.0.0.1:18790)、[API文档](http://127.0.0.1:18790/docs)。原公众号18780不动。
- 计划任务：`ResearchTechnologyIntelligenceAgent`；当前用户交互登录权限，非管理员运行。
- 宿主：`service.py`，独占 OS 文件锁，管理自有 `run.py` 与 `worker_main.py`。停止/重启核对父 PID 与绝对脚本路径，不触碰其他服务。
- 任务队列、元数据、游标、失败、版本和证据均在独立 PostgreSQL。每四页/时间预算后自动排队续跑，持续监控不要求人工反复恢复批次。
- `data/service/runtime.json` 记录宿主与子进程实际心跳；`api.log`、`worker.log` 追加进程日志。具体来源/任务阶段日志以 `job_events` 和 `GET /api/jobs/{id}` 为准。
- 新元数据扫描与已选全文读取进行调度轮转，避免大机构首次仓库扫描永久挤占全文任务。人工检查可以提高优先级，但保留上游冷却时间。

Windows 安装：`python scripts/install_background.py`。实际已完成注册，未更改 PowerShell 执行策略。Windows 部署依赖另见 requirements-windows.txt。可执行 `python scripts/restart_background.py` 让宿主重启其自有子进程。Docker 的独立 PostgreSQL/API/worker 配置已提供，**没有实际 Docker 部署验收**。

电脑休眠、用户注销、断网、数据库关闭都会影响生产；此部署不等于全天候托管。服务可在 Codex 关闭后继续运行，但不是对未来上游可用性的保证。

## 监控范围与元数据交付

初始配置71个订阅，科研白名单 **52/52** 全部对应第07/08/09类原始配置，P0/P1均保留。其他96条来源保留原配置及其他 Agent 归属。原 HTML 经 SHA256 核对，静态解析 categories，不执行脚本。飞书推送仍关闭。

分类为 cs.AI、cs.CL、cs.CV、cs.LG、cs.NE、cs.IR、stat.ML，每类有官方 RSS 与 API 更新扫描。另有主题、原白名单18位个人查询、机构 Publications/Research 页面及开放 GitHub 关键词发现。机构不伪装为 arXiv 机构检索字段，作者同名不自动确认身份。

组织公开仓库发现后，自动创建仓库周期检查，因此订阅数会高于初始71。例：2026-11-03 14:33的快照已有351个订阅，包含官方入口组织发现的仓库；这表示已登记队列，**不表示351个都已经检查成功**。

所有源端匹配的可识别论文先写入 research_candidates/candidate_versions/candidate_observations，再决定全文预算。模型不筛掉未精选论文。RSS 无版本时保存 version_unknown，不编造 v1；API 明确 vN 后关联同一作品。跨分类、周期、RSS/API 去重，并保留原始条目、匹配范围及原文资产哈希。

仓库未知ID的URL候选与已核实API ID候选，通过新增别名账本建立当前去重视图；不删除原候选或重写来源证据。不同已知ID即使复用同一URL也不自动合并，冲突另存。没有足够身份依据的URL仍是待解析候选，因此仓库候选数量不是全球唯一项目总量。同一组织的后续发现任务不会因为运行ID变化重复创建仓库订阅。

研究机构、作者、分类、显式模型/数据链接及企业/机构官方来源到研究的关系可查；后者标为来源链接待核验，不自动升格为作者机构、企业原创或知识产权。

## 可查询的数据接口

| 接口 | 内容 |
|---|---|
| GET /api/papers | 所有已取得论文元数据，支持 q/offset/limit，不仅是全文精选 |
| GET /api/candidates/{id} | 版本、原始元数据观察、作者/机构与来源证据 |
| GET /api/repositories | 已发现仓库候选；官方声明与未核实状态分开 |
| GET /api/repositories/{repository_id}/releases | 已存实际 Releases/Tags、源URL、SHA、覆盖边界 |
| GET /api/monitors、/api/monitors/{id} | 订阅、周期、真实状态与执行轮次 |
| POST /api/monitors/{id}/check | 同一后台队列执行检查，不丢弃已运行游标 |
| GET /api/monitor-events | 新作品、版本、发布元数据、技术变更、历史回放等明确分类事件 |
| GET /api/monitor-coverage | 配置分母、成功检查分子、时间窗、失败和覆盖限制 |
| GET /api/paper-code-links、/{id}/history | 当前论文代码关联及全部评估证据历史 |
| GET /api/technical-routes | 来源学科分类与方法证据；未核验的路线继承关系保持空 |
| GET /api/model-dataset-links | 公开资产链接候选，未冒充完成模型卡/许可/版本解析 |
| GET /api/research-entities、/api/company-research/{id} | 作者、机构及关系；未检索完成不宣称企业成果总数为零 |

原 /api/artifacts/{id}、/api/evidence/{id}、/api/jobs/{id} 和版本接口继续可用。每项研究的全文取得、解析范围、部分摘录、数值转录候选和独立复现状态分开。

## 实际验收与数据库证据

截至 2026-11-03 14:33 的 [真实运行快照](../data/acceptance/monitor-runtime-20261103T063304804044Z.json)：2519项论文元数据、755项仓库候选、2项模型/数据链接候选；其中包含已发现的历史跨窗记录，**不是当日新发表数量**。最近API论文包括2611.02114v1等；完整数量以最新查询为准，不以篇数代表质量。

| 业务情形 | 实际结果与限制 |
|---|---|
| 分类新论文与版本发现 | 官方API取得真实2611论文；分类 cs.NE 已完成第二轮。RSS当前合法空Feed如实记录，尚无非空RSS新公告正例 |
| 作者与机构追踪 | Christopher Manning 与官方AWS研究博客完成两轮；姓名身份仍待核验，不借同名推断公司 |
| 持续检查不依赖聊天 | 当前用户计划任务实际运行，API/worker分进程，重启后继续数据库游标 |
| GitHub分页与版本 | vLLM实际取得109个Releases、219个Tags，分别2页/3页；固定SHA与原始响应保存 |
| 重要版本识别 | 实际v0.33.0rc3历史回放产生正确变化，标记 actual_release_history_replay；没有假称在部署后观察到新发布 |
| 新开源候选 | 白名单组织与官方页面取得真实仓库候选；关键词发现通道也已配置，其当前失败/配额状态单独展示 |
| 全文与实验 | 现有Transformer v7 43节、69项作者表格数值候选及全文；新主题全文任务独立排队。关键图表仍未逐表人工核验 |
| 官方代码关联 | 实际论文v7作者代码声明与固定SHA Tensor2Tensor README回指1706.03762交叉支持；证明来源声明，不证明运行复现/IP |
| 中断续跑 | 实际后台子进程重启与游标继续；隔离测试覆盖已取正文不重下、页级自动续跑、重复入库与失败恢复 |

第二轮实际记录：[continuous-poll-20261103T062420925483Z.json](../data/acceptance/continuous-poll-20261103T062420925483Z.json)。仓库第二轮遇到匿名限流，没有冒充成功。作者、分类与博客对应任务ID：e766d4cf27da46e0ac89c9366d413d08、df9ba741a9cd44f0a8c06e6a1ce64265、230920207d134bd4bfccb1899a7fec41。

vLLM实际基线入库：任务7a8c89d566234bf0b691c50e2bb708f6，快照2406c1f1fa1045479669370a34d69dc6；标记复用既有真实下载，不当作新在线检查。

官方关联核验：任务6468f6a30f614ef9ab4fb756bc5b9d68，link_id=f99a7ec89497439b8d2538217301589a；仓库SHA bafdc1b67730430d38d6ab802cbd51f9d053ba2e，README原文及论文S7.p4.1定位保留。证据示例2f605a289d81472ca1f00d241ea4f5bc。该仓库读取使用已连接GitHub的只读授权，**后台未获得此授权或凭证**。[核验入库记录](../data/acceptance/official-code-import-20261103T063930388520Z.json)。

最终完整回归 **97项通过，36.899秒**，包含补充的仓库别名、默认端口URL及订阅幂等校验。[完整测试日志](../data/acceptance/test-suite-20261103T071014912999Z.log)。测试含实际PostgreSQL隔离schema、feedparser/PyGithub组件、分页、版本、字段证据、关联账本和状态真实性。模拟数据明确标注，不进入生产；真实验收材料全部追加新文件。

最终部署后的 [只读API验收](../data/acceptance/monitor-api-20261103T071430308182Z.json) 于15:14通过：2519项论文元数据、950项仓库候选，关联历史4条，vLLM109条Release/219条Tag均可查询，API/worker实际运行。仓库数仍包含未取得稳定ID的候选，不等于全网唯一项目总数。[升级前记录保留核验](../data/acceptance/preservation-20261103T064441822027Z.json)确认原任务和606条旧证据全部保留，旧原文和旧版本未改写。

运行中曾出现一次数据库连接超时，宿主已在后续心跳中重启worker并继续队列；原始异常保留于data/service/worker.log，没有从日志删去。该事实不能替代可用性长周期验收。

## 当前缺口

1. 后台未配置独立 RT_GITHUB_TOKEN，匿名官方API配额导致大量仓库排队/退避；不能宣称全部组织仓库能在一天内正常检查。可在本机.env配置合法只读公开仓库token后重启；不用把密钥发到对话。
2. 截至14:33，科研白名单30/52在24小时窗内完成本轮范围，其他来源有访问限制、动态正文、404或超时。登记52/52不等于可用52/52，部分已保存页面也不等于完整机构历史覆盖。
3. RSS无历史分页，当前空Feed没有正向新公告验收；API采用重叠更新窗与去重，大搜索窗口仍需时间分区。未宣称全arXiv/全GitHub穷尽。
4. 方法/创新/结果解释仍为原文摘录或待核验数值；没有配置语义模型分析、PDF关键图表视觉核验或独立代码复现。缺失实验条件不造数、不排名。
5. DOI/journal_ref是来源元数据线索，尚未逐条接通会议/期刊官方发表状态核验；作者身份、企业成果归属、创始人创业前成果、企业IP和技术路线关系仍需证据审核。
6. 模型/数据集卡、版本与许可的深度连接器尚未完成；当前保留真实链接和获取边界，不把链接存在当成资产已解析。

## 保留、迁移及重跑

源代码修改前已备份；升级前数据库全部旧记录备份：backups/research-database-20261103T060220475286Z.json.gz。001原迁移保留，新增002_monitoring.sql、003_link_assessments.sql、004_candidate_aliases.sql。旧任务、报告、证据与用户对话未删除或归档。

`python scripts/verify_preservation.py` 实际核验所有原ID保留、旧证据原文与旧版本文档未变。关联重新评估写入新账本，不覆盖历史证据。

从项目目录运行：

```powershell
python scripts/ensure_service.py
python scripts/configure_monitoring.py
python scripts/monitor_acceptance.py
python scripts/verify_preservation.py
python -m unittest discover -s tests -v
```

上述运行快照脚本只读并追加记录；configure_monitoring按稳定配置幂等登记。原白名单、论文原始资产、版本和证据不可用时会保留真实缺口，不能据此宣布整体验收完成。
