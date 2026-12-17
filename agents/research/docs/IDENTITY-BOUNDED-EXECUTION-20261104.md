# 身份去重的有界执行方案与当前状态

当前尚未上线新的有界执行器。原全库任务已在核对原生进程、TCP 归属和精确查询后取消其只读扫描，原任务在 `budget_wait`，游标与旧错误已有完整备份。没有删除候选、版本、标识符、alias、事件或证据。

已把原 `paper_dedup.plan_papers` 的图计算内核提取为 `plan_claims`，把原 SQL 写入部分提取为 `persist_plan`。旧函数仍以相同输入调用相同逻辑；八项纯图回归通过。新的执行器必须读取完整的全局关联分量，不能把当前批次当作全局身份空间。

建议执行器如下，供继续实现。每一步都应在 PostgreSQL 中原子提交新标识符及其队列检查点：

1. 在一个短的 `REPEATABLE READ` 写事务里，将当时可见的全部 paper candidate ID 与 metadata version ID 保存到追加式运行清单，固定 source version ID、源端 URL 和当前元数据版本指针。只保存窄指针，不展开所有 JSON。避免 UUID keyset 与未提交旧时间戳导致“永远漏掉”的竞态；仅用 `discovered_at <= cutoff` 不能替代完整清单。
2. 以清单主键每批 2,000 条读原始标识符字段，复用 `collect_claims` 生成带原始 version、locator、raw value、URL 的不可变 claims。写既有 `paper_identifier_claims`，`ON CONFLICT` 去重；清单处理状态与游标同事务提交。先按 candidate_key 顺序取得相应候选的键共享锁，再写 claims，避免与常规元数据采集相反锁序。
3. 整个冻结清单完成后，按全局 `(identifier_type, identifier_value)` 索引有界遍历每批 2,000 个标识符组，包括唯一组，不能使用 `HAVING ... LIMIT` 反复扫描剩余全部尾部。只有全局多候选组进入身份分量计算。
4. 对每个多候选组，递归取全部 claims 对应的候选、这些候选的全部 version claims、与其相接的既有 alias 及 alias target，直至全局闭包稳定。任何跨批/跨版本的不同 arXiv ID 都必须参与碰撞检查。闭包遍历本身也保存 frontier；不能按内存上限截掉剩余节点后声称闭包完整。
5. 完整分量交给 `plan_claims`，保留多 arXiv ID 冲突、先前待核验绑定、循环与不安全旧绑定的原规则。只允许有精确标识符路径的 alias；名称、标题、同作者、公司或星数均不是合并依据。写入复用 `persist_plan`，原 alias target/history/evidence 不删除。
6. 整体清单处理完、所有碰撞分量处理完才完成本次 sweep。之后的增量清单用新的数据库可见性快照与既有全局 registry 比较，保留运行的 as-of 与未处理 frontier；不能仅将“读完本批”记为全库完成。

必要回归应包括：同 DOI 在两个不同批次出现；历史版本包含 arXiv 而当前版本无该字段；不同 arXiv ID 由 DOI 桥接；已存在 alias 边指向当前批次之外；中断后恢复；原始证据和 alias 事件保持；冻结清单创建与并发未提交版本提交；超大分量分多步闭包仍不漏边。

历史事件：2026-11-04 共享 PostgreSQL 曾出现 administrator shutdown，随后原实例与科研服务已恢复；原停止事件保留。`plan_claims`/`persist_plan` 的八项纯图测试及五项隔离 PostgreSQL 回归已通过。新的有界执行器尚未上线，旧全库任务继续受 `identity_legacy_scan_resource_wait` 保护，不会恢复原 1.5 GB 只读全扫描。上述方案不代表去重完整验收通过。
