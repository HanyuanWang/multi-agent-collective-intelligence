# ACL 官方网站分发与 OpenReview 公开访问核验

本次补充不改写原始148条白名单，不删除原GitHub XML采集任务。目标日期仍为2024-11-03至2026-11-02；以下是来源分发及任务执行证据，不是整体覆盖验收通过声明。

## ACL 官方网站分发

官方首页静态HTML在本机安全采集器中真实返回，大小750,426字节，包含524个去重的2024—2026事件链接。官方ACL venue页面包含17个目标年份卷链接。对应原始响应SHA-256、完整URL清单和获取时间保存在 [原生探测记录](../data/acceptance/public-sources-probe-20261103T103330187939Z.json)。

2026年8月官方说明确认新版首页可以检索全部venue并按年份筛选，不能仅凭页面默认可见的最新venue判定全目录。来源：[ACL官方新版首页说明](https://aclanthology.org/posts/2026-08-07-new-landing-page/)。本适配器读取整个已获取HTML的所有目标年份事件href，没有前N个截断。

已新增两条持久任务：

- `8d65c3948b584cddbf54f23f49e87b28`：官方 `/venues/acl/` 的17卷清单，复用既有 `proceedings.discover` 与 `bibtexparser`，逐页保存元数据。
- `ae355dba4d1b4139b13f790f5066528f`：冻结整个首页事件目录，再为每个事件创建独立检查任务；事件逐项发现全部卷，交给同一成熟proceedings连接器处理。单个失败事件保留错误和检查点，不阻止其他事件。

登记记录：[public-sources-config-20261103T103908412942Z.json](../data/acceptance/public-sources-config-20261103T103908412942Z.json)。

北京时间18:41原生后台已有ACL卷采集记录：3个分页、2,222条元数据，任务尚未完成。该数量是任务采集记录，包含后续需要去重、分类和日期核验的项目，不等于2,222项唯一AI研究成果。[实际执行状态](../data/acceptance/public-sources-status-20261103T104100763654Z.json)。

网站卷目录标注的“papers”数量可能包含front matter，不能直接作为唯一科研作品分母。事件年份也不是arXiv首次提交时间。适配器明确保留目录来源、事件原始响应、卷href、目录条目数量依据和目标日期；不会把某一个venue完成写成整个ACL Anthology或全部NLP/AI历史完成。

`public_sources.summary(manifest_task_id)`分别返回目录预期事件、已枚举事件、已发现卷、已处理卷和真实失败项。源端唯一作品分母仍未知时保持NULL。

## OpenReview

匿名请求官方API2的 `groups?id=ICLR.cc/2025/Conference` 成功，返回一个组。真实组配置提供 `submission_id=ICLR.cc/2025/Conference/-/Submission`，并声明 `public_submissions=true`。因此不能把“必须提供账号”写成所有OpenReview公开资源的通用限制。

本机尝试两种明确的公开notes查询：accepted venueid过滤，以及上述实际submission invitation。两次都返回HTTP403；共享冷却已遵守，没有借用其他平台凭据，也没有尝试访问非公开评审。第二次记录：[openreview-public-notes-20261103T104307650068Z.json](../data/acceptance/openreview-public-notes-20261103T104307650068Z.json)。403原因尚未确认，不能据此宣称已完成论文索引或断言一定是账号缺失。

[官方Python客户端文档](https://openreview-py.readthedocs.io/en/latest/api.html)将客户端凭据参数列为可选，并提供Notes过滤和自动分页方法。当前工作环境未安装 `openreview-py`；本轮没有盲装后声称已验证SDK。真正的public Notes访问、逐页分母及版本核验仍是接入缺口，公开Group可读不能替代Notes可读。

## 代码及验证

- `rt_agent/public_sources.py`：官方ACL网站目录展开器；不重复开发论文解析器。
- `scripts/configure_public_sources.py`：幂等追加上述两个后台任务。
- `scripts/public_sources_status.py`：只读运行快照。
- `tests/test_public_sources.py`：8项通过，覆盖全量href保留、主机/年份边界、异常页面、事务回滚、幂等重放及禁止新网页替换已冻结目录。

最新测试使用隔离PostgreSQL schema `rt_test_0b153760ba16436ea5210fe0ef9d09d2`，与真实来源执行证据分别保留。
