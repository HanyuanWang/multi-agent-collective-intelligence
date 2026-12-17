# 科研服务迁移与近两年范围复核：2026-11-04T16:39:08.216037+08:00

**运行目录迁入 D 盘、后台恢复及本轮 550 个指定 arXiv 分类月份对账已完成。整个平台尚未全部验收通过：机构完整分母、未接通扩展源、后台推理配置及大批全文/代码待核工作仍有实质缺口。**

本报告新增保存，不覆盖之前 03:04 UTC 的阶段报告。旧阶段通过后来被真实 OAI 新记录正确失效，本轮重新取得受影响来源清单后再独立复核。证据总清单：[SHA-256 和源码文件指纹](../data/acceptance/delivery-evidence-manifest-20261104T083908216037Z.json)。

## 交付与运行

- 源码：`D:/YanXu/investment-agent/research-technology`；C 盘原科研入口继续通过目录连接可用。原版研序和 investment-os 保留。
- 运行数据、证据、日志：`D:/ResearchTechnologyIntelligenceAgent-runtime/data`；原始档案：`source-archives`；临时文件、Python 缓存、中间结果：`work`。物理 RAM 仍由 Windows 管理，未修改系统页面文件。
- 服务：[科研工作台](http://127.0.0.1:18790)，数据库 `research_technology` 保留在原 D 盘共享 PostgreSQL 实例；没有重建或停止其他应用数据库。
- 数据入口：[数据库阶段计数](http://127.0.0.1:18790/api/database-summary)、[历史覆盖](http://127.0.0.1:18790/api/history/coverage)、[正式分层验收](http://127.0.0.1:18790/api/history/acceptance)、[GIM AI检索](http://127.0.0.1:18790/api/research-results?q=GIM%20AI&start_date=2024-11-03&end_date=2026-11-02)、[API文档](http://127.0.0.1:18790/docs)。
- 这次快照健康接口 HTTP 200，数据库可用；7 个子进程，自有宿主及 D 盘运行路径全部核验为 `True`，工作集合计约 328.6 MB。
- 指定范围的正式通过时点：`2026-11-04T08:35:04.910470+00:00`。运行快照中实时覆盖新鲜度为 `False`，原因 `["candidate_last_seen_after_evaluation", "paper_last_normalized_after_evaluation"]`；原生验收报告、真实HTTP响应和采集写入各自保留时点。
- Windows 计划任务 `ResearchTechnologyIntelligenceAgent` 独立运行，持久队列无需继续发送聊天指令；需要用户登录、电脑唤醒及网络/数据库可用。
- 最近日志位于 `data/service/worker_*.log`，结构化任务日志位于数据库 `pipeline_events`、`job_events`、`harvest_pages`；运行快照包括最新任务及源页时间。

## 2024-11-03 至 2026-11-02 的指定来源元数据

- 独立全量核验：**550/550 分类月份、66/66 时间分层样本**；本轮重新解析 857 份真实官方 API 原页。
- 22 类跨类去重、由原始来源 ID 重建的分母为 **319,137 个 arXiv ID**，不是本地条数或重叠类别加总。
- 全部550范围的来源原页SHA、精确query、分页游标、每条原published UTC日期在范围内、source IDs和分母逐项核验；索引日期须有官方v1证据。550范围双向本地对账在同一 `REPEATABLE READ READ ONLY` 快照完成，该快照同时检查66样本的当前状态/政策/代际证据；66样本逐原页重放另有独立回执，未混称为本次857原页的一部分。每个来源保留自己的generation、as-of和证据；后续来源变动会再次使旧结论失效。另有29个刷新旧月的34条API–Raw v1见证精确到秒交叉一致，不把这一见证数量说成全库逐秒交叉。
- 相对先前来源清单，新增202个唯一arXiv ID；另一执行者从21份原始官方Raw XML独立核验其显式v1完整日期、ID、版本时序、原始位置及入库对应关系，202/202通过。当前完整ID集与本轮550范围整体指纹一致。
- 指定 arXiv 范围通过不等同于“全世界全部 AI 论文/成果”。交叉/科学分类中的相关性待定论文仍保存元数据，不全部认定为 AI。会议/企业页面使用有证据的出版日期，OAI 修改日期不当作首次提交日期。
- 本轮22类首选Raw增量检查实际全部完成；官方RSS/API、作者和研究主题监控独立调度。PMLR133卷范围和ACL网站524活动/624唯一卷分别按自己的真实manifest验收，不与受GitHub限流的另一套XML版本混算。
- 实时新鲜度守卫对arxiv命名空间内全部日期的重见/重新规范化写入保持保守：新写入会暂时停止复用上一结论，等待下一次原生验收。固定快照通过、实时可复用状态、实际新发现的缺口分别解释；没有停采来制造恒定通过状态。纯官方网页metadata须经真实来源账本/原文SHA/完整URL集合与身份关联核验，才不影响arxiv-only状态，790条Apple未知出版日期仍保留在机构层。

## 白名单和全文、代码

- 52 个 P0/P1 原科研来源全部有历史任务；当前 55 个 scope 对应原34机构/公司与18作者，新增同源备用入口不算新白名单来源。
- 18 位作者的原始姓名查询覆盖目标期，共1506跨查询匹配/1408唯一ID；所有18位均有启用中的精确作者持续查询并在当日真实执行成功。这验证查询，不冒充身份消歧或完整个人著作集。
- Apple官方目录1184项逐ID核对，目标出版期551项已规范化。DeepMind官方所选目录出现267条/266唯一ID，导致目录完整性无法确认；重复项在目标期之外，不能据此声称目标期正好漏一篇，也不把源端总数改成266或把机构整体标为完整覆盖。Harvard Kempner保存123个成功页，另有一条原站404死链保留在失败账本。其他机构未获完整分母或存在真实访问失败，具体来源状态见回执。
- 本地目标期元数据 368,200 条；API所报已获取全文文件/正文 732 篇（含解析不完整 1 篇，不等同已完整解析或分析）；完成技术分析 3 篇；已核实代码对应 4 篇（该API计数可含官方实现与第三方复现）。这些是本地阶段计数，不能代替来源分母；未共享标识符的跨源身份尚未全消歧。
- GIM AI（Grace Investment Machine）：CogAlpha 2511.18850v4、X-Alpha 2607.08332v3、HASE 2607.03935v1均可查询，MicroTSM保留为官方研究预览，未伪造论文ID或日精度日期。
- 三篇全文的442个解析文本块（覆盖正文、附录、算法及提示词）已完整阅读、逐项独立审查并实际新增分析版本：184条技术结论、317条作者报告实验结果/数值记录、24条类型化关系；317包含CogAlpha四表298个经逐格核验数值，不代表317次独立实验。平台未独立复现，没有图片视觉/OCR完成声明。
- HTML提取补齐遗漏的代码listing及普通可读DOM，原61任务与后149任务全部完成离线重解析，原始章节保持前缀、旧版本和原文SHA不变。新增文本必须补读和重审后才能恢复“分析完成”。
- DARAIL、SpaT、Retention、RWML有固定commit/tree及真实核心代码文件支持的官方实现关系；CogAlpha仓库保持prompts-only，代码未发布、第三方和未核实仓库各自保留状态。引用文献中的仓库不当作当前论文实现。

## 持续执行、保存和限制

- 修复源端等待误计失败及固定15秒争锁：真实未启动等待不提高失败重试，尊重源cooldown；只对provider_busy增加正向小幅抖动。真实HTTP429和网络失败仍留真实失败。
- 本轮让新的全文领取短时让出给指定元数据任务；单次最多600秒，清单内已无租期内可运行的活跃相关任务，或租期到期，即自动恢复领取。不改变任务内容、预算、源端锁或限速。
- 17张原表、原不可变证据、61/149全文源版本及29旧范围150张原页均核验保存；本轮旧原页310MB流式重算SHA，单块1MB。未删除任何对话、旧报告、来源记录或用户数据。
- 旧167327全文任务已完成有证据的同版本归并维护，44426个未知版本任务保留待核；没有靠猜测版本消除待办。旧1.5GB身份全扫继续受保护，新的有界全局身份执行器尚未上线。

**仍阻止整体验收通过的缺口：**

1. 多个机构没有可验证的完整成果分母；部分来源真实403、DNS、断连、动态正文不足、原入口404，以及DeepMind真实重复项。
2. 独立后台推理服务未配置。当前三篇使用会话完整阅读和独立复核，不能代替长期自动模型服务；其余全文、图表视觉与实验审查仍待处理。配置见 [全文与D盘运行说明](FULLTEXT-AND-D-RUNTIME-20261104.md)。
3. GitHub匿名API限流、尚未核实的官方实现及完整模型/数据集/Benchmark历史清单仍未全部完成；任务自动在真实重置时间继续，未借用其他项目授权。
4. OpenReview notes实际访问受限；OpenAlex、Crossref、Semantic Scholar、Hugging Face、ModelScope的完整连接/历史清单仍有未实现的软件和数据缺口，不能全部归咎于凭据。
5. 作者/机构/企业归属与跨源完整身份消歧仍有限制。两天实际来源事件不能证明长期可靠性，未来发现/变更仍需继续观察。

## 原始证据

- [D盘迁移与原文件保留](D:/ResearchTechnologyIntelligenceAgent-runtime/migration-verified.json)：`1b0e9a4018d915ca78b43f008f382c644b84ae05b6860f865df9cadbb60337d6`。
- [原17表和不可变原文证据](../data/acceptance/preservation-20261104T052803687812Z.json)：`79f4dfdc93cb93cae9914be0d27c3cec28768a2a7b3dda208276fc3739b6e18c`。
- [三篇GIM最终数据库独立审计](../data/acceptance/three-gim-dom16-final-independent-production-db-audit-20261104T055117724903Z.json)：`cb8740966ca278a25be821784811fa0233727a7f04afc8240552da33dbf4245c`。
- [GIM真实API和检索](../data/acceptance/three-gim-dom16-final-independent-api-and-search-proof-20261104T055444713787Z.json)：`e0628e9acd10a0ac52c5ab958da00f4228ba14c97fb8667af7fe0e73917e85da`。
- [两批61及149原HTML任务保存与升级](../data/acceptance/offline-html-cohorts-final-independent-audit-20261104T062710008412Z.json)：`a2db8414b44bbe89abbf99f93ba9629989f6fb6a0ee46b870e5ddbfd7cf2502d`。
- [旧29范围150张原页和310MB原文保存](../data/acceptance/older29-original150-page-history-and-raw-preservation-independent-audit-20261104T065159823555Z.json)：`c81c50589743d8447fa4ab3b610731f1dad3043a099018ffd11f48abb41b57b6`。
- [18作者原始完整历史查询](../data/acceptance/author-query-verification-applied-20261104T035751368498Z.json)：`779eb2158853ec01d4a79555ffbd5fca8d14069f48e42a2ff03a9b5ce17f4eaf`。
- [Apple官方来源目录](../data/acceptance/apple-catalog-verification-applied-20261104T032955555709Z.json)：`ba1e02ca3ba9bc8d05fd67670495f0cbd7394d0a8c95ab305e02817e86f562d7`。
- [DeepMind实际重复项与未完成分母](../data/acceptance/deepmind-cached-atomic-manifest-audit-20261104T060825724021Z.json)：`c4d36be1223136fff450aa435b4e296e061f52c1e7cb9f209f830a7c0eec0793`。
- [ACL网站524活动624唯一卷清单](../data/acceptance/acl-website-catalog-verified-20261104T042325454312Z-535e8205.json)：`7279c5182c813e78210670e3f1f7eb368fedd1d74eab3ff603d16a7aad9796bb`。
- [PMLR缺失14卷的1020项入库核对](../data/acceptance/pmlr-ledger-recovery-verified-20261104T041641649189Z-37d55d0e.json)：`21d58001fec573b30f2bdde0e31518d4c5c34a5e90faff18105f47554ea0fb4a`。
- [持续监控作者查询及真实变化事件](../data/acceptance/monitoring-continuity-read-only-audit-20261104T064308589631Z.json)：`8ecbc60edf4f6b7948e41dd5f1bd3168b43d4b08c37f61ed8d5358a5ce7345d4`。
- [202个新增来源ID独立Raw v1日期原文审计](../data/acceptance/new-source-primary-v1-date-audit-20261104T070822698181Z.json)：`10fc4eb3c2c5eb7cd26d6c7b25231503e0dd8ef654d00cba7acbbb4444da5dec`。
- [29旧月当前94页完整原文链独立验收](../data/acceptance/older-scope-gen3-completed-chain-independent-incremental-audit-20261104T070659947348Z.json)：`265c71bc355f8af2a3ac4f7d286c167b29f6ab3c3d3d92fc4879d5ff46eb8d44`。
- [66样本当前代际原页独立重放](../data/acceptance/strata-current-replay-primary-verification-20261104T064059291646Z-5dd184f0.json)：`69c90f4247f06c42ee01598736cf9c6ae6a05ebd697ab93acaf643077c83ceec`。
- [550范围代际和857原页绑定](../data/acceptance/current550-independent-primary-proof-bound-20261104T071502750949Z-91df401e.json)：`c0e058923c13e943aa9cd3698a7c15f2121c9a9adc1c93dc7a1deb095774eaa5`。
- [调度优先期真实自动解除和全文续跑](../data/acceptance/metadata-priority-automatic-release-20261104T071835129902Z.json)：`29e27dee572cb1acd2de7877a8ef8325054adeb7c08098b17d86d6e4d7410c3d`。
- [Harvard官方死链原父DOM及失败账本](../data/acceptance/harvard-official-frontier-readonly-diagnosis-20261104T073226092845Z.json)：`550d445d3b6ce1cdade5a4d3aab548b030104a886882484044aeae38ee6ed035`。
- [C/D同文件兼容21项隔离PG回归](../data/acceptance/junction-review-reference-pg-test-20261104T072848793076Z.log)：`55061d44487c9580df7e7f459556f0dda1a4d69011781cc107abc1c06ae23449`。
- [Arxiv写入及官方网页范围28项隔离PG回归](../data/acceptance/arxiv-write-and-official-pending-scope-pg-test-20261104T081339692045Z.log)：`2f38b5e41f8132c472ab8e5c6089091dc8265d9bc06c37f82db9030365f8d315`。
- [Apple1341非Arxiv来源链与身份独立核验](../data/acceptance/apple-metadata-freshness-scope-readonly-diagnosis-20261104T075546930913Z.json)：`1578272870374a791540da0d15648f666b289bda624c522f32106b34d07b3ca5`。
- [最终范围状态/部署/39旧修复原生结算交接](../data/acceptance/final-readmodel-scope-fix-and-live-native-handoff-20261104T082739817286Z.json)：`9cf3a8401d1d3be145827a6eb84c40bd4814c3ee7d765bc13ebf7010d5e91572`。
- [134项相关回归基线](../data/acceptance/focused-final-regression-20261104T054138535741Z.json)：`f69c327ec96eec9be4f808c4c74336e69637671e91dce806a9f581479477047b`。
- [等待策略38项回归](../data/acceptance/provider-wait-phase-regression-20261104T063210381279Z.json)：`111de40c3c2799a7e8badaca81bea435fab8611f4a007917d8ae0858ca52bb40`。
- [OAI及日期证据47项回归](../data/acceptance/oai-verb-locator-regression-20261104T064027626284Z.json)：`ec857ac0747df6c02709c17c3be0e8bd1647e5d2e516ee8eef7c8ab811bef8a8`。
- [旧worker等待及控制32项回归](../data/acceptance/legacy-worker-provider-wait-isolated-pg-and-ownership-regression-20261104T064451337365Z.json)：`b698e65e500b7943c0d27dc51c3d1ba6048cfd51d0820c1ae423c5e6a2f15882`。
- [有界调度优先4项回归](../data/acceptance/metadata-priority-policy-regression-20261104T065918975327Z.json)：`c3f77250e14a2cfd61abade9160b048caaaecbaa2a37860cd0ea89158c7f1077`。
- [monthly](D:/ResearchTechnologyIntelligenceAgent-runtime/data/acceptance/monthly-census-fresh-verification-20261104T071147731154Z-00bc3726.json)：`e0e86c776f7e8d8dde3e7d50c15b9311871c6f8e3cbe427a080d098d6b84adaa`。
- [native](D:/ResearchTechnologyIntelligenceAgent-runtime/data/acceptance/coverage-acceptance-20261104T083505032039Z-c1f8c459e34248ee8890f502ce00969c.json)：`c4aa97af72e70bb2196f27827ba484af35504a23d6b3f90b2d8484d0b7c6defc`。
- [runtime](D:/ResearchTechnologyIntelligenceAgent-runtime/data/acceptance/research-D-live-snapshot-20261104T083820531457Z.json)：`5992f1609e2bf48fa8c8c3b53c076103db1e665145f0b5bfa2acf248d55791a5`。
- [sources](D:/ResearchTechnologyIntelligenceAgent-runtime/data/acceptance/source-history-status-20261104T083819653278Z.json)：`d29f27e44e983d859b7d3a9ef3bbcd4edb57c707b663aec3b17746a21a804a2a`。
- [live](D:/ResearchTechnologyIntelligenceAgent-runtime/data/acceptance/final-current-row-identity-guard-live-api-verification-20261104T083548177199Z.json)：`59e239da78a7ebca61de837c5a27147300f9cb01f6676ea072373d08b97a77ce`。
- [最终当前行身份守卫29项PG回归](D:/ResearchTechnologyIntelligenceAgent-runtime/data/acceptance/current-row-arxiv-pending-guard-pg-test-20261104T083345645421Z.log)：`493b54717886ec7f546e38fd7e5b75c61e858c86bbfdc64094d30cea234bcf50`。
