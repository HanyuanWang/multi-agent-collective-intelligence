# 五个候选仓库的代码与运行评估（2026-11-03）

评估针对独立 Research & Technology Intelligence Agent 的数据采集层。检查方法是 GitHub 只读元数据、固定 commit 的源码与许可证、最近 Actions 运行摘要；没有安装或执行这些仓库的脚本，没有开启上游推送或模型收费调用。本报告不把 README 声明、仓库活跃度或上游 CI 成功等同于本项目真实采集验收。

本轮读取快照：[repositories.json](../data/oss-audit/20261103-0555Z/repositories.json)。时间为 2026-11-03 13:54（北京时间）。“最新提交”是读取时默认分支的 commit 时间，不是最近有效代码变更时间；自动生成数据提交单独注明。插件精简仓库元数据没有返回 pushed_at，因此不伪造该字段。

## 结论与复用决定

| 仓库 | 固定 commit / 最新提交 UTC | 许可证与维护证据 | 本项目决定 |
|---|---|---|---|
| duanyytop/agents-radar | d6b3d5dab0bcf8b3409952809b8cecb96727f2be；11-03 03:45，自动更新 manifest | MIT；非归档；当日 schedule 运行成功 | 已评估 release 小函数；实际监控选用未修改的 PyGithub 2.10.0，不复制 radar 实现，不启动其日报或推送 |
| ustiniansy/paper_push | f7abf801b08a89502fe049365a1537406a14c229；09-11 08:36，文档更新 | Apache-2.0；非归档；最近 CI 成功；pyproject 自标 Alpha | 改造复用 RSS 文本清洗小组件与 feedparser；不照搬版本剥离、模型筛选流水线或旧代码查询 |
| Xplore-LAB/llm-tracker | 641b07b5fcade716dfe61ede31a2bc5d9175ed37；11-02 09:45，自动发现数据 | All rights reserved；非归档；11-02 schedule 成功 | 不复制其实现或站点原创内容。原始 arXiv 元数据直接向原始来源获取，不以该站为代理数据源 |
| utomoreza/ArXivAgent | f31578d56f1d825b4973d41fd8078f3486858427；05-22 17:19，文档更新 | 完整 Git tree 未发现 LICENSE/COPYING；LICENSE 路径返回 404；未见 Actions 运行 | 不直接复制代码。参考其模块边界不能代替授权；采用许可证明确的成熟底层库 |
| huggingface/paperswithcode | 1617d2b0ed123695c043c311272f76bbc4ab773e；11-03 03:48，数据库约束修正 | Apache-2.0；非归档；有当日成功调度，也有当日 hourly smoke 失败 | 保留作为论文—仓库—作者—机构关联与数据模型的重点参考；整体不是可直接替换的小采集插件，不在本轮部署其整站与自治执行器 |

本轮已复用的 paper_push 组件及候选组件的原始授权文本与来源已保存：third_party/paper_push/LICENSE、NOTICE、UPSTREAM.json，及 third_party/agents-radar/LICENSE、UPSTREAM.json。实际适配函数以本项目模块内 attribution 为准；原项目网络、通知与执行代码没有因此自动获得执行权限。

## agents-radar：真实 GitHub 数据采集可用，全文与全量覆盖不足

[LICENSE](https://github.com/duanyytop/agents-radar/blob/d6b3d5dab0bcf8b3409952809b8cecb96727f2be/LICENSE) 为 MIT。[src/github.ts#L142](https://github.com/duanyytop/agents-radar/blob/d6b3d5dab0bcf8b3409952809b8cecb96727f2be/src/github.ts#L142) 实际访问 GitHub REST issues/pulls，普通仓库单页50条，启用分页后最多5页；[L174](https://github.com/duanyytop/agents-radar/blob/d6b3d5dab0bcf8b3409952809b8cecb96727f2be/src/github.ts#L174) 实际访问 releases、每页10条并按 published_at 过滤。另有 GraphQL Discussions。它不是只读客户端：同文件也包含发 Issue、关旧 Issue 的方法，本项目不复用这些变更动作。

[src/arxiv.ts#L33](https://github.com/duanyytop/agents-radar/blob/d6b3d5dab0bcf8b3409952809b8cecb96727f2be/src/arxiv.ts#L33) 配置 cs.AI/cs.CL/cs.LG，每类 API 最多50条，最后合并再截取50条，读 Atom 摘要，不是论文全文分析。因此不能用原始日报输出代表全部匹配论文已保存，亦未覆盖本任务所需全部 AI 分类。

部署是 Node 22、pnpm/tsx、LLM 提供方及 GITHUB_TOKEN；当前 workflow 还包含仓库写入及消息推送。cron 配置22:37 UTC，而实际[当日调度运行](https://github.com/duanyytop/agents-radar/actions/runs/41573594420)直到03:40 UTC启动，证明 GitHub Actions 的计划时间不是精确定时保证。本项目保留独立持久调度。

## paper_push：适合复用 RSS 清洗，不能继承摘要与代码归属结论

[pyproject.toml](https://github.com/ustiniansy/paper_push/blob/f7abf801b08a89502fe049365a1537406a14c229/pyproject.toml) 要求 Python>=3.10、feedparser/requests/PyYAML；[LICENSE](https://github.com/ustiniansy/paper_push/blob/f7abf801b08a89502fe049365a1537406a14c229/LICENSE) 为 Apache-2.0。[sources/arxiv_source.py](https://github.com/ustiniansy/paper_push/blob/f7abf801b08a89502fe049365a1537406a14c229/sources/arxiv_source.py) 实际读取官方组合分类 RSS，使用 feedparser、HTML 清理及时间窗口。可复用清理函数；原代码会剥去 vN 并按论文 ID 覆盖，不能直接承担版本历史，需要适配保留 ID 与版本。

[main.py#L224](https://github.com/ustiniansy/paper_push/blob/f7abf801b08a89502fe049365a1537406a14c229/main.py#L224) 先合并 arXiv 与 HF Daily 元数据，再关键词及 LLM 评分，后续选阈值以上论文生成摘要。SQLite 的 processed/sent 去重不是完整研究证据库，也不是阶段队列。本项目将所有源端匹配元数据先入库，再独立决定全文优先级，不接入模型筛选删除流程。

[main.py#L148](https://github.com/ustiniansy/paper_push/blob/f7abf801b08a89502fe049365a1537406a14c229/main.py#L148) 的代码链接查询使用旧 arxiv.paperswithcode.com API，并关闭 TLS verify；该段不采用。summarizer 的输入是 title/abstract，不应称为全文研究。仓库提供单次 daily/conference CLI 与 Windows 运行脚本；读取到的 Actions 是 CI，不能证明已为用户运行长期调度。[最近 CI](https://github.com/ustiniansy/paper_push/actions/runs/34580126717)成功仅作为上游维护线索。

## llm-tracker：持续更新，但当前许可证不允许直接当开源依赖

[LICENSE](https://github.com/Xplore-LAB/llm-tracker/blob/641b07b5fcade716dfe61ede31a2bc5d9175ed37/LICENSE) 明确保留原创内容与实现权利；论文元数据仍归原始权利人，不表示可复制其代码。故本项目不导入该仓库原创页面、图文、整理数据库或实现源码。

静态读取 scripts/fetch_papers.py 可见真实 arXiv API、有限窗口与截短摘要；企业关联包含品牌/标题模式，不能作为本项目“已确认机构归属”的证据。scripts/discover_agent_news.py 读取官方博客 RSS、Google News、HN Algolia，再预筛与模型整理；没有模型时进入候选模式。update-papers.yml 每日01:00 UTC、update-agents.yml 每日02:30 UTC，部署依赖 GitHub Actions、静态 JSON、可选模型密钥与 PDF 工具。[11-02 的实际 schedule](https://github.com/Xplore-LAB/llm-tracker/actions/runs/41423138228)成功，不能反推其候选穷尽或企业关联准确。

## ArXivAgent：有模块代码，许可证与限额不能忽略

固定 tree 中没有项目 LICENSE/COPYING，API 读取 LICENSE 返回404，不采用其源码。src/pipeline/fetcher.py 实际调用 arxiv.Client，页大小100、3秒间隔、最多500条；以发布时间/工作日逻辑筛选，异常写 failure_skip。src/scheduler/jobs.py 使用 APScheduler、America/New_York cron，并按日回填及生成摘要。它具有恢复部分步骤的设计，但500条上限及 failure_skip 处理仍需核查，不能宣称全范围持续覆盖。

pyproject 要求 Python>=3.12，SQLAlchemy/asyncpg/PostgreSQL+pgvector、APScheduler、arxiv、sentence-transformers、Anthropic；会涉及向量模型与 LLM。compose 只定义 pgvector 数据库，不等于采集应用已经部署。Actions API 当前无运行记录，本轮未运行其测试，不能宣称已验证成熟可用。

## Hugging Face paperswithcode：完整平台，不等于旧 PWC API 服务

[LICENSE](https://github.com/huggingface/paperswithcode/blob/1617d2b0ed123695c043c311272f76bbc4ab773e/LICENSE) 和 pyproject 为 Apache-2.0，Python>=3.12。backend/services/arxiv_service.py 有真实 Atom/PDF 获取、共享进程级 API 冷却及429处理；repository_service.py 有论文—仓库多对多关系和 is_official 字段。这些字段的存在不代表所有关系都已由原文证明。

[HF Daily 导入程序](https://github.com/huggingface/paperswithcode/blob/1617d2b0ed123695c043c311272f76bbc4ab773e/.github/workflows/scripts/daily/import_hf_daily_papers.py)真实导入 HF 每日论文，带7日重扫、重复合并、作者/机构和仓库处理。它是 HF cohort，不是整个 arXiv 分类的全量入口。GitHub URL 归一化工具可独立评估复用；其大型数据库服务、关键词关联、模型裁判和自治执行器依赖较多，不能直接并入本项目启动链。

[cron-import-hf-daily-papers.yml](https://github.com/huggingface/paperswithcode/blob/1617d2b0ed123695c043c311272f76bbc4ab773e/.github/workflows/cron-import-hf-daily-papers.yml)本身是 workflow_dispatch，通过 Tailscale/SSH 调用 VPS 管理命令，不能仅看文件名就称 GitHub 已每日定时跑采集。[当前 hourly smoke](https://github.com/huggingface/paperswithcode/actions/runs/41585032454)失败；只读到了运行结论，未诊断失败根因。未配置其 VPS、数据库或密钥，不能复用该仓库线上权限。

## 成熟底层库与本项目验证边界

本机实际已安装 feedparser 6.0.12，发行包元数据标记 BSD-2-Clause；将其用于已安全获取字节的 RSS/Atom 解析，避免再造 XML/RSS 兼容层。当前[官方最新文档](https://feedparser.readthedocs.io/en/latest/)描述6.0.14，不能把文档版本与当前运行版本混为一谈。arxiv.py 可作为 MIT 的官方 API wrapper 候选，[原项目](https://github.com/lukasschwab/arxiv.py)可查；[PyGithub](https://pygithub.readthedocs.io/en/stable/)可作为 GitHub API 客户端候选。它们均不能替代持久队列、跨 worker 总限流、覆盖证明和证据校验。

实际实现已选择 feedparser、paper_push 清洗组件和未修改的 PyGithub 2.10.0；agents-radar 源码仅作审查参考，未复制。PyGithub 运行验证由 GitHub 连接器验收记录提供，不能由本静态报告代替。本项目最终是否“已接通”以本地实际任务、数据库记录和连接器验收为准。静态评估、授权可复用、适配后的单元测试、真实网络成功、连续多周期运行是不同状态；本报告只证明前两者及上游可查运行摘要，不替代后续部署验收。

