# 源码审查与归一化/调度推进（2026-11-03）

## 本轮源码核对

文件副本见本目录source-*.txt；未运行或复制其反检测实现。
- MediaCrawler media_platform/xhs/core.py：search按page递增，固定每页20项并受CRAWLER_MAX_NOTES_COUNT截断；SORT_TYPE映射SearchSortType；有creator路径和访问/风控异常类型；浏览器路径存在stealth注入。分页循环达到配置上限不能计全历史结束。非商业许可证仍不满足当前生产用途。
- haoyu xhs/handlers.py：sort/page透传，搜索按关键词局部捕获异常；详情逐笔异常、评论失败单独标记，仅完整成功详情缓存。作者note_count仍是数量限制；这不证明全历史。许可未明确，README的stealth实现不采用。
- lightaddark src/tools/search.ts：页面query传sort、等待.feeds-page、DOM按maxItems读取；登录/error页面返回失败。未看到搜索分页游标循环；不能将limit当全量。MIT声称与独立许可证缺失待解决。
- Algovate src/index.ts为入口，未能由入口证明任意作者历史与搜索分页；CLI文档的cursor为当前用户列表。需要更深调用链审查，不能写成已全部核对。
- SocialDataX server-card.json：确认35工具目录、publish_time_range/page_token，原URL含query须保持完整；公共目录不披露私有采集实现，因此不能审计其上游授权或运行稳定性。目录中要求充值的服务建议不覆盖用户“不充值”的明确约束。

## 新增实现

002_identity_schedule.sql：身份审计、非破坏性企业关联、每日计划、活动任务唯一索引。
identity.py：公司名NFKC规范化函数；自动候选匹配仅限单一已审核alias，歧义不自动合并；登记号/官方域名必须在引用证据中出现，由人工审核接口提交。相同稳定身份归入统一ID，旧公司行标记merged_into保留。官方域名共享及注册信息仍须人工核实，引用匹配本身不是事实认证。

融资归并需企业身份已解决，完成融资声明且轮次/日期/金额/币种齐备；关键值与投资方必须出现在证据引句。完整事件指纹一致才关联，多来源证据写event_evidence。旧重复记录保留duplicate_of标记，不删原始事件；列表调用方应按该标记过滤展示。金额单位/轮次别名目前不做语义等价换算，可能漏合并，避免过度归并；日期取披露的融资日期而非采集日。相互转载不因为多证据而升级verified；source_lineage预留但尚无自动转载识别。

API增加 POST /api/companies/{id}/identity 和 /api/events/{id}/reconcile，参数见/docs。人工提交审核需自行核对原始证据，本机单用户服务。

scheduler.py：每日默认86400秒、数据库持久next_run、锁/活动任务去重、14天重叠增量窗口、paused/blocked不会被计划器重新放行。47条计划已入库。手动建任务保留2025起历史范围。首次历史回溯和增量分别保留任务窗口；真实平台分页执行器仍未实现。

当前用户Windows任务XHS-Venture-Intelligence已安装且启动，登录时恢复，进程退出最多重启3次；service_pg.py守护API和worker，命名mutex防重复。需要电脑开机、用户登录及本地PostgreSQL可用；不是全天候云服务。API http://127.0.0.1:18777 ，文档 /docs。不读取小红书Cookie，不发Qovia请求。已打开本人默认浏览器官方入口；工具浏览器被跳转rednote官方验证页，等待用户本人操作，不会绕过。

## 测试

check_identity.py真实PG事务内创建隔离fixture，结束全部rollback，不提交模拟笔记/公司/融资；验证主体ID关联、同事件跨来源合并及2条证据关联、融资中与关键字段缺失不自动归并。调度首次处理47条、紧接再调为0，验证幂等。测试后正式raw_notes/companies/investment_events均0。详情链路仍待本人登录验证后执行，不宣称全文/图片成功。
