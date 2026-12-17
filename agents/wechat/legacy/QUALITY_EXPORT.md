# 核验验收包导出

`wi_quality_export.py`从单个PostgreSQL `REPEATABLE READ READ ONLY`快照导出本轮A–H索引、完整企业/融资与修订对照、账号、新窗口月份、原冻结月份、字段主张、全部判定历史、真实搜索和来源、任务与日志、源码迁移和测试清单。

该命令不执行检索、外部请求、迁移、任务调度或数据修订，不读取微信登录会话。DSN、授权密钥、Cookie和类似字段在序列化时隐藏，URL中的公开文章标识保留。

在项目根目录先检查本轮工作是否结束：

```powershell
python wechat-intelligence/wi_quality_export.py --run-id 2afcd3d02bf2425185ada0088dc1d981 --preflight
```

`--preflight`只返回真实等待任务和批次状态，不写交付目录。任何未结束核验任务或RUNNING/BLOCKED批次都会阻止最终导出。

本轮负责人的最终实跑核验结束后再执行：

```powershell
python wechat-intelligence/wi_quality_export.py --run-id 2afcd3d02bf2425185ada0088dc1d981 --acceptance-dir wechat-intelligence/acceptance/quality-rebuild-20261103-173032
```

默认输出到`wechat-intelligence/deliveries/quality/<UTC时间戳>-<唯一后缀>/`。每次生成全新目录，不覆盖旧报告、原基线或以前交付包。指定某次增量run也会追溯其FULL根批次，并合并该根下的历史判定，避免只导出一条增量目标导致原验收分母缩水。

`summary.json`、`manifest.json`和每个JSON的`total`均从真实快照计算，不将111企业、12融资、179账号、4117新窗口月份、4475冻结月份、738字段等目标数预填为实际结果。字段当前值和历史值分开导出；原始表记录、可信投影、修订及证据均保留不同文件。

`manifest.json`对包内数据、标准CSV、A–H索引、明确列出的8个业务模块及其他支撑文件记录SHA256。迁移在实际导出时动态收集全部`migrations/*.sql`，因此包括最终新增的有效性迁移，不冻结为007版本。`manifest.sha256`校验manifest本身，避免递归自哈希。CSV采用标准库、UTF-8 BOM、双引号转义及公式前缀保护，嵌套证据以JSON为准。

E部分保留全部修订，包括RETRACTED/SUPERSEDED状态及其原值和拟修值；F部分完成数量只计算当前APPLIED/APPLIED_TO_TRUSTED_LAYER，撤销或被替代修订不计完成，可信字段新增单列。证据、主张和其他核验表以`SELECT *`读取全部列，保留有效性及撤销标记。

验收参考文件采用明确白名单复制，JSON重新脱敏。不会递归打包整个运行目录、环境文件、DSN、个人微信会话或Cookie库。仅执行导出不代表数据已核实或全历史已覆盖，结论须读取字段判定与原始证据。
