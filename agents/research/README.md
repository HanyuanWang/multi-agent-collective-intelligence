2026-11-07：[IF 8–10期刊补充初读验收](data/acceptance/if8-preanalysis-20261106T160848019188Z/delivery.json)。目标期2024-11-03至2026-11-02，闭区间8≤JIF≤10；本批952条全部初读入库，资格确认499条、待核453条分列。原35,120条验收记录可通过批次选择切回；不计作全文语义分析，无付费模型API调用。

2026-11-06：[高影响论文规则初读验收](data/acceptance/preanalysis-delivery-20261106T053335Z/delivery.json)。目标期2024-11-03至2026-11-02，共35,120条真实证据初读已入库；确认IF期刊273篇、正式主会14,163篇，另20,684条资格待核单列。科研技术库的本批初步分析可查；不计入全文深度分析，无额外付费模型API调用。

# 科研技术 Agent（独立服务）

2026-11-05：[普通关键词超时与旧结果误显示修复](docs/SEARCH-TIMEOUT-FIX-20261105T112352615005Z.md)。cognitive真实检索8123条；动态库继续运行，静态HTML尚未发布。

2026-11-05：[独立服务器迁移准备与待采购事项](docs/SERVER-MIGRATION-READINESS-20261105T091342399646Z.md)。部署包及兼容验证已完成；服务器未购买、固定域名尚未上线，本机服务继续运行。

2026-11-05：已上线[搜索优化与需要登录的异地只读分享](docs/SEARCH-SHARING-20261105T044147554704Z.md)。登录信息保存在本机受保护文件；当前临时分享网址见交付记录。


这是新的科研相关 Agent，使用独立 PostgreSQL 数据库、独立账号、自己的持久队列和中文界面。它不会覆盖原版研序、investment-os 或公众号平台，也不要求这些应用先启动。当前版本是可运行的科研证据基础链路，**不是全部需求已验收的完整产品**。

2024-11-03 至 2026-11-02 的本轮最新证据见 [2026-11-04 16:39 验收与 D 盘运行记录](docs/ACCEPTANCE-STATUS-20261104T083908.md)。本轮550/550指定分类月份及66/66样本重新对账通过，GIM三篇已完成全文分析及独立审查；机构、扩展源与其余分析等整体验收缺口如实列明。运行数据、原始档案、临时文件与缓存已迁入 `D:/ResearchTechnologyIntelligenceAgent-runtime` 并恢复独立服务。所有旧报告、源版本与证据保留。

## 使用

本机页面：http://127.0.0.1:18790 ，API 文档：http://127.0.0.1:18790/docs 。18780 是已有公众号平台，保留不动。

双击本目录 `Start-Research-Agent.cmd`，或执行 `python research-technology/scripts/ensure_service.py`。程序读取本目录 `.env`；不读取原平台授权、不执行论文仓库代码；模型只在本项目明确配置后调用，当前尚未配置。当前已配置独立数据库 `research_technology`。前台开发启动仍可使用 run.py，但已部署后台服务时不要重复占用端口。

独立搬迁部署：安装 Python 3.11+ 与 requirements.txt，准备可用 PostgreSQL，在本目录 `.env` 配置 RT_DATABASE_URL 并设置 RT_WORKER=0。运行 `python service.py` 同时启动 API 与六类 worker；`run.py` 只用于单独启动 API。白名单原 HTML 和配置已保存在 config/original-20260826，运行不依赖原平台目录。初次本机创建数据库可以执行 `python research-technology/scripts/bootstrap.py`；这个一次性工具只借用已有 PostgreSQL 管理连接创建新角色/新数据库，不读取原平台业务表，不重置已有密码。

已注册 Windows 当前用户计划任务 `ResearchTechnologyIntelligenceAgent`，登录时启动。原生宿主管理 API 和六个独立 worker：历史回填、元数据归一化、全文、GitHub、成果关联、增量监控。采集不依赖 Codex 对话；子进程退出由宿主重启，队列从 PostgreSQL 检查点继续。此部署需要当前用户登录、电脑唤醒且数据库可用。compose.yaml 同样配置六类 worker，但 **Docker 配置未运行验收**。

## 近两年历史索引（2026-11-03 更新）

指定研究日期为 2024-11-03 至 2026-11-02；arXiv 以有证据的 v1 首次提交日期为准，官方会议论文以明确的出版日期或日期区间为准。核心八分类、五个交叉分类及九个科学分类进入持久队列；交叉分类论文保留待判定状态，不全部算作 AI。OAI datestamp 是记录修改日期；`created` 单独出现也不足以证明首次提交日期。原有所有历史任务、旧日期和原文证据保留。

已接入 arXiv 官方文档列出的 Cornell/Kaggle 全量元数据公开分发：固定第 310 版、来源 MD5、全文件 SHA-256 和 ZIP 成员 CRC 均实际验证。原始压缩包与逐来源 ID 审计存于 D 盘，流式读取，不展开 5.67 GB JSON。快照之外以 2026-10-24 至 2026-11-03 的 22 分类 OAI Raw 分页补采；批量 L1、尾段入库、精确 ID 集合、550 个分类月份独立核对及 66 个时间分层检查分别验收，均通过后才能声称对应范围覆盖通过。详见 [官方快照部署与证据说明](docs/ARXIV-OFFICIAL-SNAPSHOT-20261103.md)。

已启动 arXiv 官方 OAI 历史回填与 2026-11-03 起的增量回填、PMLR 整卷及动态卷清单采集、ACL 官方 XML 清单采集。每批大小只限制单次处理，不是任务总量上限。全文有每日尝试预算，次日自动恢复，预算等待不会标为完成。所有 worker 共享上游限流、缓存和数据库检查点。

当前真实覆盖、未完成时间分区、来源限制及验收边界见 [HISTORY-COVERAGE-20261103.md](docs/HISTORY-COVERAGE-20261103.md)。没有可信分母时显示“完整覆盖无法验证”；原文摘录不算完成技术分析。当前 GIM 的 CogAlpha、X-Alpha、HASE 已经完整正文阅读及独立会话复核，实际分析完成计数为 3；后台推理服务尚未配置，其他分析任务等待独立配置。具身智能与机器人属于本次范围。

查询入口：`GET /api/database-summary`、`/api/research-results?q=GIM%20AI&start_date=2024-11-03&end_date=2026-11-02`、`/api/papers`、`/api/history/coverage`、`/api/history/acceptance`、`/api/history/partitions`、`/api/history/audits`、`/api/pipeline/status`、`/api/source-capabilities`。统一成果检索包含论文与有证据的研究预览；UI 区分元数据、全文、技术分析、代码关联、待处理和受限失败。

初次配置在本目录依次运行 `python scripts/configure_history.py` 与 `python scripts/configure_proceedings.py`，均保留已有任务。当前机器已配置并运行，无需重复初始化。`python scripts/historical_runtime.py` 保存只读运行快照；原始页、执行事件和所有旧历史均保留。

本轮连续监控升级的完整交付、验收边界和数据入口见 [MONITORING-DELIVERY-20261103.md](docs/MONITORING-DELIVERY-20261103.md)，五仓库实际审查见 [OSS-ASSESSMENT-20261103.md](docs/OSS-ASSESSMENT-20261103.md)。以下原始 MVP 记录保留，当前新增能力以该交付文件为准。

## 原始 MVP 记录（保留历史，当前状态以上述历史索引与覆盖报告为准）

- 静态解析原 HTML 的 categories，校验 SHA256，完整登记148条，科研负责第07/08/09类52条；其他来源保留归属，P0/P1均进入检查范围。飞书推送关闭。
- arXiv 元数据分页、更新日期排序、主题/作者查询语法与日期范围；指定同版本 HTML 优先、PDF 全页文本备用。旧版本遇到新版本元数据时标出不匹配，不混合日期/作者。
- GitHub 真实搜索、分页/截断披露、稳定仓库 ID、commit SHA、文档/最多3个代码文件及行号，release 和许可；不镜像权重，不运行代码，不宣称复现。
- 机构/官方研究网页正文与直接链接提取；入口巡检单独保存，不把导航页当科研成果。默认具身/机器人排除，可在 scope.include_robotics 配置。
- 原文完整章节与原始资产本地保存；按章节摘录研究问题、方法、实验及局限等原文证据。支持 HTML 表格结构及数字候选，实验条件未知保持 null，暂不可比较。
- 论文/仓库/网页稳定作品去重、版本历史、提取器升级重算、原文短引与位置、待核验链接关系、变化事件。旧版或失败刷新不会替换已有可读当前全文。
- 持久队列、每阶段检查点、批次预算暂停/恢复/取消、退避重试/死信、单数据库单 worker、跨进程上游限流、条件缓存、服务心跳与实际入库时间分开。
- 三个中文视图：研究工作台、科研技术库、来源与运行。真实空状态，不使用演示成果。
- 52个科研来源的每日入口巡检任务已提交。成功入口次日再检查；失败来源退避重试，连续失败进入死信待检查。不代表52个来源全部可用或已经完成首轮。

## 接口与任务

- GET /api/overview、/api/sources、/api/jobs、/api/artifacts?q=...、/api/coverage、/api/changes
- GET /api/jobs/{id}、/api/artifacts/{id}、/api/evidence/{id}、/api/artifacts/{id}/versions/{version_id}
- POST /api/jobs；POST /api/jobs/{id}/pause、resume、cancel
- POST /api/integrations/leads：接收 arxiv_id 或原始研究 URL。external_entity_id 仅作待核验线索，不直接升级公司归属。仅 DOI 的解析连接器尚未接通，返回明确错误。

任务例：

```json
{"mode":"on_demand","scope":{"provider":"arxiv","query":"cat:cs.CL AND ti:attention","follow_code":true},"budget":{"max_items":5,"max_seconds":180}}
```

历史回填使用 mode=backfill、scope.start_date/end_date；检索分页持续到上游范围穷尽或预算暂停，不把第一批当总任务完成。持续更新使用 mode=continuous 与 interval_seconds（至少3600）；未走完一轮的预算暂停需要恢复。按需任务优先于入口巡检。时间预算在阶段边界执行，单个有超时限制的网络/解析阶段可能超出剩余时间。

完整入口检查可幂等执行 `python research-technology/scripts/create_monitors.py`；仅为科研负责52条创建每日入口任务，不扫描其他类别。

## 真实验收与记录

真实任务：

- 37b4e9ddf4424930878c1494aeaaa2aa：Attention Is All You Need，https://arxiv.org/abs/1706.03762v7 。43个HTML章节、72条摘录、69个作者表格数值候选；数值尚未逐表人工核验。
- ded8a8341102460b8a57c2c6582e3417：真实关键词检索；首批1条后按预算暂停，保留游标，不宣称全范围完成。
- aff06ae7993a4d9b86677eabf1ea1605：https://github.com/karpathy/nanoGPT 。固定 SHA 3adf61e154c3fe3fca428ad6bc3818b27a3b8291，读取5个文件，未运行。
- 050f73bebad142fc851f70ea23586379：https://hai.stanford.edu/research 。正文不可用，重试失败记录保留，未作为成功正文。
- 6dcce3347a5c4251846293e989687fb5、1097dc2ca5df4f8aac1cbe74938dd31f、b38985d1514f4703af7c8f25a7680f90、b99048e8d3404e55b02d1c276c2d90f8：后续版本/代码/Apple文章实际验证任务，最终状态以API和最新e2e记录为准。

可追溯论文记录：artifact_id=f6e79b00aa41469b9a9d6f4ae8225505；原文证据示例 evidence_id=ab4a35812dc34541ba08b03bb70d3568。后续新版本新增证据，不覆盖此ID。

验收材料保存在 data/acceptance/，每次写入独立新文件：e2e-*.json 保存实际任务及入库ID；ui-*/result.json 保存真实桌面/手机验收及截图；acquisition-live-v2-20261103.json保留原始与改进解析记录。Google官方论文页连接超时也保留，未绕过。

运行：

```powershell
python -m unittest discover -s research-technology/tests -v
python research-technology/scripts/acceptance_live.py --seconds 30
node research-technology/scripts/ui_smoke.cjs
```

41项后端测试通过，数据库测试使用独立 synthetic schema，不混入生产资料；真实业务验收另用公开来源。UI实际入库详情、证据展开、来源筛选、桌面与手机验收通过，无模型调用。保留测试schema用于审查，未清理用户数据。

## 尚未完成与限制

- 已实现有证据的全文技术分析及独立审查；三篇 GIM 论文完成并实际入库，其余规则摘录、未经逐格核验的数值及尚未处理的全文均不计作完成分析。后台推理服务尚待独立配置，PDF图表视觉核验或OCR尚未接通。
- 企业/人物身份仅有外部ID映射表与待核验链接线索；尚未完成企业成果库、公司已确认成果计数、知识产权审核、路线档案和共享身份服务。不会以同名或使用模型推断原创。
- ACL 官方网站目录与 PMLR 已有独立来源清单、分页和规范化验收；ACL GitHub XML 另一路仍有匿名限流。OpenReview notes 实际访问受限；OpenAlex/Crossref/Semantic Scholar、HF/ModelScope 完整历史API、引用网络、独立代码复现、专利抓取和完整报告生成仍有缺口。
- 机构历史Publications深层递归与按作者身份消歧尚未完成；网页动态正文或访问限制会失败。搜索窗口、页移位、部分代码覆盖和未检查的附录会披露。
- 模型未配置也未授权计费调用；当前没有因模型缺失而阻止原文和证据入库。DOI-only解析仍未接通，替代路径是提交官方URL或arXiv ID。
- 首轮52个入口检查仍在队列执行；/api/coverage按过去24小时给出分子、分母和例外，不把已排队算成功。尚未完成人工抽检验收，不宣称覆盖全部科研研究历史。

已核对官方实施文档：
https://info.arxiv.org/help/api/tou.html
https://info.arxiv.org/help/api/user-manual.html
https://docs.github.com/en/rest/search/search
https://docs.github.com/en/rest/using-the-rest-api/best-practices-for-using-the-rest-api


## 2026-11-08 主题语义检索验收

已增量接入主题词典、BM25/LSA 混合检索、按需元数据补充和证据关联；保留原系统。[验收及运行说明](docs/topic-search-acceptance-20261108.md)。
