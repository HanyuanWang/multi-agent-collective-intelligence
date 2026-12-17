# 架构说明

## 一句话

一个**单机两段式**系统：FastAPI（:18770，同时托管前端静态产物）→ PostgreSQL（:55432）→ 独立 node 子进程调天眼查 MCP。

发布包里前端是 **Next 静态导出**（`frontend/out`），由 FastAPI 以 `StaticFiles` 挂在同一个端口上，所以运行时只有一个 Python 进程在听端口。开发时前端由 `next dev` 跑在 18770，并用 `rewrites` 把 `/api` 转发到后端。

没有消息队列、没有缓存层、没有容器编排 —— 因为目标用户是在自己笔记本上做投研的人，不是运维团队。

```
┌──────────────────────────────────────────────────────────────┐
│ 浏览器  http://127.0.0.1:18770                                │
└───────────────────────┬──────────────────────────────────────┘
                        │ /api/* 与静态资源，同一个端口
┌───────────────────────▼──────────────────────────────────────┐
│ FastAPI  backend/app.py                                      │
│  · 中间件：只接受 Host=127.0.0.1/localhost（挡 DNS rebinding） │
│  · 写操作还要求 Origin 是本机                                   │
│  · 路由顺序：/api/* 先命中，其余落到 StaticFiles               │
│  os_api/venture/api.py     8 个只读接口 + 2 个采集接口          │
│  os_api/venture/collection.py  采集编排（线程 + 子进程）        │
│  os_api/db.py              线程内连接复用 + 迁移执行器          │
└───────┬───────────────────────────────────┬──────────────────┘
        │                                   │ subprocess
┌───────▼──────────┐              ┌─────────▼───────────────────┐
│ PostgreSQL       │              │ node tools/vc_scout/collect.js│
│ 19 张表           │              │  mcp.js → mcp.tianyancha.com │
└──────────────────┘              └─────────────────────────────┘
```

开发时（`npm run dev`）仍是两段式：Next 18770 → rewrites → FastAPI 18773。发布包里没有第二个进程。

## 关键设计决策

### 1. 为什么采集跑在独立 node 子进程里

天眼查走的是 **远程 MCP（JSON-RPC over HTTPS + SSE）**，需要一个长生命周期会话和 token 续期。放进 Python 进程会带来两个问题：MCP 会话状态与 FastAPI 的工作线程绑定；一次采集要跑十几分钟，会占住服务线程。

现在的做法：`collection.py` 用 `subprocess.Popen` 起 `collect.js`，逐行读 stdout，形如 `@@{"stage":"fetch","done":3,"total":30}` 的进度行直接写进 `venture_collection_jobs.progress`。前端轮询任务接口就能看到实时进度。

好处是采集进程崩了不会带走 API 服务；坏处是需要 Node 运行时 —— 这一点写进了系统要求。

### 2. 为什么页面不按采集轮次筛选

早期版本默认展示「最近一轮采集」的企业集合。问题是：跑一次 7 天窗口的小采集，会产生一条只有 10 家企业的轮次记录，把之前 30 天窗口的 59 家挤掉；用户看到的现象是「数据没了」，但实际上一条没丢。

现在的读模型（`portfolio.py`）直接读 `companies` 全表，`LEFT JOIN` 每家最近一条融资事件，按 `financing_date DESC` 排序。`venture_vc_weekly_runs` 降级为纯运行日志，只在「采集任务」页作为历史记录出现。

**结论：采集是追加，不是快照。列表长度只增不减。**

### 3. 幂等怎么保证

三层：

| 层 | 机制 |
|---|---|
| 主键 | 企业按信用代码（无则按名称哈希）、事件按 `企业 + 轮次 + 日期`、证据按 `事件 + 来源` 派生 |
| 写入 | `INSERT ... ON CONFLICT DO NOTHING`，全程没有 `DELETE` / `TRUNCATE` |
| 任务 | 同一区间已有 `queued/running` 任务时直接返回该任务，不重复起进程 |

所以同一个区间点十次采集，库里还是那些行；被打断（配额耗尽）后，再点同一区间会复用缓存目录，只补没跑完的机构。

### 4. 为什么完全不调用 AI 模型

三个理由：
- **可复现**：规则判定同样的输入永远给同样的输出，模型不会。
- **可追溯**：每条分类结论都能指出命中的原文关键词，模型给不出这种证据链。
- **不泄数据**：企业信息不离开本机。

代价是判定能力有上限 —— 这也是为什么有「待分类」这个状态，而不是硬塞进 9 个类别里。

### 5. 数据库迁移怎么组织

`db.py::migrate()` 按文件名顺序执行 `backend/migrations/*.sql`，已执行的记录在 `schema_migrations` 里跳过。

`001_schema.sql` 是从生产库用 `pg_dump --schema-only` 导出的，不是手写的。这保证新用户建出来的表结构与作者环境**逐字段一致**，避免「我这里字段有 / 你那里没有」这类问题。

导出后做了三处后处理（`001_schema.sql` 头部有说明）：
- 删掉 `pg_dump 18` 才有的 `\restrict` 元命令（psycopg 不认）
- 把 `search_path` 置空改回 `public`（否则迁移器后续写 `schema_migrations` 找不到表）
- 删掉指向未收录表（`sources`/`evidence`/`people`/`funding_rounds`）的外键

## 数据模型（核心表）

| 表 | 角色 | 关键字段 |
|---|---|---|
| `companies` | 企业主档 | `id`, `name`, `registry_id`, 26 列工商与分类字段 |
| `venture_financing_events` | 融资事件 | 企业、日期、轮次、金额、币种、投资机构（jsonb） |
| `venture_event_sources` | 事件到来源的映射 | 每次观测到的原始记录引用 |
| `venture_vc_agencies` | 白名单机构 | 30 行，`grp` 分 A/B，`aliases` 存名称变体 |
| `venture_vc_weekly_runs` | 采集轮次日志 | 窗口、命中机构数、事件 id 数组 |
| `venture_collection_jobs` | 采集任务 | 状态、阶段、进度、统计、日志尾部 |
| `sector_taxonomy_versions` | 分类法版本 | `YX-AI-1.0` 的 9 个二级类别定义 |

## 接口清单

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/health` | 数据库连通性 + 两张核心表行数 |
| GET | `/api/health/collector` | 天眼查授权 + Node 运行时 |
| GET | `/api/venture/status` | 采集就绪状态 |
| GET | `/api/venture/portfolio` | **全库企业清单**（页面主数据源） |
| GET | `/api/venture/agencies` | 白名单机构与覆盖情况 |
| GET | `/api/venture/vc-weekly` | 指定轮次快照（历史对照用） |
| GET | `/api/venture/collection/status` | 最近任务 + 凭据状态 |
| POST | `/api/venture/collection/run` | 按 `start_date`/`end_date` 发起采集 |
| GET | `/api/venture/collection/jobs/{id}` | 轮询采集进度 |
| GET | `/api/venture/companies/{id}/timeline` | 单企业融资时间线 |

所有接口在事务里执行 `SET TRANSACTION READ ONLY`（除采集写入），避免读接口意外落写操作。
