# 发布包验收记录

**结论：通过。** 交付 zip 在干净目录解压、首次启动、页面与接口、停止流程全部符合预期（23 项检查全过）。

被测资产：`YanXu-VC-Studio-Windows-x64-v1.1.0.zip`（12 月 13 日构建，123.4 MB，7604 个文件 / 8286 个条目）。**校验值以随包 `.sha256` 文件为准**——文档打进包里，写死哈希会自相矛盾。

## 环境

| 项 | 值 |
|---|---|
| 系统 | Windows 11 x64（10.0.26300） |
| CPU / 内存 | 16 核 / 16 GB |
| 前提 | 未安装 Python、Node、PostgreSQL 的系统级依赖，只用包内 `runtime/` |
| 已有占用 | 55432 端口被别的进程占着（刻意保留，用来验端口顺延） |

## 测试方式

按用户拿到包后的真实路径走，**不测源码目录、也不测 stage 目录**：

1. `tar -xf YanXu-VC-Studio-Windows-x64.zip -C D:\TVC-zip-test`
2. 直接执行包内 `runtime\python\python.exe launcher\launcher.py`（等价于 `01_start.bat` 的调用）
3. 从启动日志解析实际端口，再打接口与页面
4. `pg_ctl -m fast stop` 后结束进程，检查残留

## 结果

### 产物完整性

| 检查 | 结果 |
|---|---|
| `runtime/python/python.exe` | 通过 |
| `runtime/pgsql/bin/pg_ctl.exe`（含 `lib\dict_snowball.dll`） | 通过 |
| `runtime/node/node.exe` | 通过 |
| `frontend/out/index.html` 静态首页 | 通过 |
| `01_start.bat` / `02_stop_pg.bat` / `快速开始.txt` | 通过 |
| 不含 `frontend/node_modules`、`frontend/.next` | 通过 |

### 首次启动

| 检查 | 结果 |
|---|---|
| `initdb` 自动建库 | 通过，`data/pg` 生成 `PG_VERSION` |
| 数据库端口 55432 被占 → 顺延 | 通过，实际 **55433** |
| 服务端口 | 18770 |
| 首启耗时（建库 + 迁移 + 种子 + 起服务） | **26–32 秒**（同一包两次冷启：26s / 32s） |
| `.env` 随机密码 | 通过，32 位 |
| 迁移建表 | 20 张业务表 |
| 白名单机构种子 | 30 家，`total=30`、`groups=2` |

### 接口与页面

| 检查 | 结果 |
|---|---|
| `GET /api/health` | 200，`companies:0, events:0, database:true` |
| `GET /api/venture/agencies` | 200，`total=30` |
| `/` | 200（7.6 KB） |
| `/companies/` | 200（6.8 KB） |
| `/agencies/` | 200（8.3 KB） |
| `/research/` | 200（9.6 KB） |
| `/icon.svg` | 200 |
| `/_next/static/chunks/*.js` | 200（静态资源由同一端口托管） |

### 安全

| 检查 | 结果 |
|---|---|
| 伪造 `Host: evil.example.com` 请求 `/api/health` | **403**（Host/Origin 同源校验生效） |
| 包内不含 `.env`、`data/pg` | 通过 |
| 包内不含天眼查凭据 | 通过 |

### 停止

| 检查 | 结果 |
|---|---|
| `pg_ctl -m fast stop` | 退出码 0 |
| `postmaster.pid` 残留 | 无 |
| 服务端口释放 | 已释放（实测 1 秒内，最长等到 10 秒） |

## 需要说明的一点

启动后 `/api/health/collector` 显示 `authorized:true`，是因为**测试机本身**已有 `C:\Users\<用户>\.tyc\config.json`，且 `access_valid:false`（访问令牌过期，需刷新）。这一项读的是用户主目录，不是包内文件；换一台没有授权过的机器会显示未授权、采集按钮被拒。**包里不带任何凭据**，这条属于预期行为，不是验收失败项。

## 复现

```powershell
# 1. 解压到纯英文路径
tar -xf YanXu-VC-Studio-Windows-x64-v1.1.0.zip -C D:\TVC-zip-test

# 2. 启动（等价于双击 01_start.bat）
cd D:\TVC-zip-test\YanXu-VC-Studio-Windows-x64
.\runtime\python\python.exe launcher\launcher.py
```

看到「工作台已就绪：http://127.0.0.1:18770」即成功。

---

# v1.1.1 采集链路验收（2026-12-14）

v1.1.0 只验到「能启动、页面能开」，没验采集。补验后发现**采集必失败**，两处断点已修，本节是从交付 zip 解压后的实测记录。

被测资产：`YanXu-VC-Studio-Windows-x64-v1.1.1.zip`，解压到 `D:\YanXu\TVC-verify\YanXu-VC-Studio-Windows-x64`（纯英文路径，与源码目录无关联）。

## 发现并修复的两个断点

| # | 现象 | 根因 | 修复 |
|---|---|---|---|
| 1 | 点采集，任务 3 秒内 `failed`，`log_tail` 是 `Cannot find module ...\shared_company_taxonomy.json` | `classify.js` 按源码仓库层级找赛道表（`../../../`，指到 `agents/`）；包根比仓库根高两级，文件不在 | 查找顺序改为「`COMPANY_TAXONOMY_JSON` → 仓库布局 → 包根 → 脚本同目录」，并把 json 随包放包根 |
| 2 | 抓完 580 条事件后 `failed`，error 为 `InFailedSqlTransaction` | 迁移漏建 `people`/`sources`/`evidence`/`funding_rounds`/`funding_participants`/`company_sector_classifications`；写分类留档的 `try/except` 吞掉 `UndefinedTable`，事务已 aborted，后续企业全部写不进 | 新增 `003_core_tables.sql` 幂等建表（老库启动自动补），分类写入包进 `SAVEPOINT` |

## 实测结果

| 阶段 | 结果 |
|---|---|
| 采集任务 | `POST /api/venture/collection/run`（30 天窗口）→ 运行约 2 分钟 |
| 机构覆盖 | 30 家送检，**29 家命中**（1 家 `NAME_UNRESOLVED`） |
| 数据抓取 | **580 条**公开投资事件，窗口内 **81 条** |
| 候选企业 | 去重 **69 家** → AI 初创 **50 家** |
| 工商档案补全 | 34/50 家（第 35 家起天眼查返回 `402 quota_exhausted`，任务记 `partial` 而非伪成功） |
| 入库 | 50 家企业 / 59 轮融资 / 59 条事件 / 59 个参投方 / 125 位主要人员 / 22 个来源 / 59 条证据 / 50 条主赛道留档（33 已分类、17 待分类） |
| `/api/health` | `companies:50, events:51, database:true` |
| `/api/venture/portfolio` | 返回 50 家，字段含信用代码、法人、注册地、注册资本、主赛道、分类依据 |
| `/companies` 页面 | 「入库企业 50、融资事件 51、AI 主赛道已定 33、覆盖机构 20、采集窗口 26 天」，列表可见 C1/C2/C3 分类与 20 家机构记录 |

配额中断后的行为符合设计：任务状态 `partial`，已抓机构与已判定企业仍入库，同一窗口再点一次按目录缓存续跑，幂等键保证不重复。

## 复现

```powershell
tar -xf YanXu-VC-Studio-Windows-x64-v1.1.1.zip -C D:\TVC-verify
cd D:\TVC-verify\YanXu-VC-Studio-Windows-x64
.\runtime\python\python.exe launcher\launcher.py
# 另开终端
curl.exe --noproxy "*" -X POST http://127.0.0.1:18770/api/venture/collection/run ^
  -H "Content-Type: application/json" -d "{\"days\":30,\"trigger\":\"manual\"}"
```

前置条件：本机需有可用的 `~\.tyc\config.json`（天眼查授权），否则接口直接 `TYC_NOT_AUTHORIZED`。

---

# v1.1.2 验收（2026-12-14）

被测资产：`YanXu-VC-Studio-Windows-x64-v1.1.2.zip`（129,445,084 B，sha256 `56c11e6f…58504571`），
解压到 `D:\YanXu\TVC-112-test\YanXu-VC-Studio-Windows-x64`（纯英文路径，与源码目录无关联）。

## 变更点验收

| 检查 | 结果 |
|---|---|
| 白名单数量 | `tools/vc_scout/agencies.js` **29 条**，无「红杉中国」；首条 `IDG资本`，末条 `北极光创投` |
| 迁移 | 新库 `schema_migrations` = `001/002/003/004_remove_hongshan_agency.sql` |
| 名单接口 | `/api/venture/agencies` → `total:29, groups:2`，`name` 含「红杉」的记录 0 条 |
| 老库升级 | 带 50 家企业数据的 1.1.1 库启动后自动应用 004：`venture_vc_agencies` 29 行，`idx` 1..29，红杉行已删除，企业/融资数据不受影响（`companies:50, events:51`） |
| 缓存迁移 | 机构缓存按 idx 命名，旧 `02..30.json` 已重排为 `01..29.json` 并同步文件内 `idx`，续跑不会把 A 机构的数据算到 B 头上 |
| 页面 | `/agencies` 显示「白名单机构 29 / A 组 15 家 · B 组 14 家 / 最近一次采集 29/29」 |

## 凭据隔离验收（发布包）

| 检查 | 结果 |
|---|---|
| `config.json` / `.tyc` / `*.token` / `credentials*` | 包内 0 个（`runtime`、`node_modules`、`frontend/out` 以外全量扫描） |
| `.env` / `data/` / `data/pg` / `data/vc_scout_runs` | 不存在；首启由 launcher 现生成 |
| JWT / `tyc_re_` 形态字符串 | 源码、文档、前端产物均无（构建脚本闸门通过） |
| 构建期拦截 | `scripts/build_windows_release.ps1` 新增「凭据闸门」，命中即 `throw`，不出包 |

## 冷启动

| 项 | 结果 |
|---|---|
| 端口 | PG 55432/55433 被占 → 顺延 **55434**；服务 18771（18770 被在跑的 1.1.1 实例占用） |
| 首启 | 约 45 秒内可访问 |
| 空库 | `/api/health` → `companies:0, events:0, database:true` |
| 页面 | `/`、`/companies`、`/agencies`、`/research` 全 200 |
| 停止 | 杀 uvicorn 后 `pg_ctl -m fast stop`，端口即时释放，无 `postmaster.pid` 残留 |

## 复现

```powershell
tar -xf YanXu-VC-Studio-Windows-x64-v1.1.2.zip -C D:\TVC-112
cd D:\TVC-112\YanXu-VC-Studio-Windows-x64
.\runtime\python\python.exe launcher\launcher.py
curl.exe --noproxy "*" http://127.0.0.1:18770/api/venture/agencies
```

首次使用需先用自己的天眼查账号完成授权（见 `docs/TYC-AUTHORIZATION.md`），包里不含任何人的凭据。
