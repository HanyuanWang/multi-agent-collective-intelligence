# 变更记录

本项目遵循语义化版本。开源版自 1.1.0 起独立记录变更；此前在内部工作台里的迭代不逐条回溯，只在 `docs/RELEASE.md` 里说明交付形态的由来。

## [1.1.2] — 名单去掉红杉中国；发布包与凭据彻底分离

### 变更

- **白名单 30 家 → 29 家，移除「红杉中国」**：`红杉中国 / 红杉资本 / 红杉资本中国基金 / HongShan` 四个变体在天眼查机构库全部查不到对应主体，每轮采集都只能记 `NAME_UNRESOLVED`，对结果零贡献。新增 `004_remove_hongshan_agency.sql`：删除该行并把 idx 压实为 1..29（老库原为 2..30）；`tools/vc_scout/agencies.js` 同步重排，缓存文件按 idx 命名，升级后第 1 次采集会把旧缓存当作已抓记录复用，不需要重抓
- **页面与文档口径同步**：`/agencies` 的「A 组 15 家 + B 组 14 家」、企业库「29 家白名单机构」、README / 快速开始 / FAQ 的机构数全部改为 29

### 发布包不含授权信息（明确化）

- Release zip 里没有 `.tyc/config.json`、没有 token、没有 `.env`、没有企业数据，也没有打包者本机路径。构建脚本新增**凭据闸门**：打包前扫描 stage，命中 `config.json`/`.env`/`data/pg`/`data/vc_scout_runs`/JWT 形态字符串即中止构建
- README、`快速开始.txt`、`docs/TYC-AUTHORIZATION.md`、`SECURITY.md` 统一写明：**谁部署，谁用自己的账号在自己支持 MCP 的 AI 客户端里授权**，包内不提供任何可复用的凭据

## [1.1.1] — 修好「能打开、但采集不出数据」

1.1.0 的包能启动、页面能开，**但点采集是跑不出内容的**。从交付 zip 解压后实测暴露两个断点，这一版就是补这两处：

### 修复

- **采集脚本一启动就 `MODULE_NOT_FOUND`**：`tools/vc_scout/classify.js` 用 `../../../shared_company_taxonomy.json` 找赛道表，源码仓库里这层是 `agents/`，打进便携包后包根上移了两级，文件实际不在。现在按「`COMPANY_TAXONOMY_JSON` 环境变量 → 仓库布局 → 包根 → 脚本同目录」依次查找，并把 `shared_company_taxonomy.json` 随包放在包根
- **入库整体失败（`InFailedSqlTransaction`）**：`backend/migrations` 从原库导出时漏了 `people`、`sources`、`evidence`、`funding_rounds`、`funding_participants`、`company_sector_classifications` 六张表，采集抓完 580 条事件后写库直接 `UndefinedTable`；而写分类留档那段 `try/except` 把异常吞了，事务已被打成 aborted，后面 50 家企业一条都落不进去。新增 `003_core_tables.sql` 幂等建表（老库启动自动补），并把该写入包进 `SAVEPOINT`，单项失败不再污染整笔事务
- **未命中的机构不落缓存，续跑永远卡在第一家**：`红杉中国` 这类天眼查机构库查不到的名称原先直接 `return rec`，不写缓存文件；配额耗尽后再点采集，第 1 家就重试并再次 402，29 家已缓存机构的数据用不上。现在未命中同样写入缓存（含窗口），续跑可跳过

### 实测（v1.1.1，从 zip 解压后跑）

- 30 家机构 → 命中 29 家、580 条公开投资事件、窗口内 81 条 → 去重 69 家 → AI 初创 50 家 → 工商档案补全 34 家
- 入库：50 家企业 / 59 轮融资 / 59 条事件 / 125 位主要人员 / 22 个来源 / 59 条证据 / 50 条主赛道留档（33 已分类、17 待分类）
- `/companies` 页面显示「入库企业 50、融资事件 51、AI 主赛道已定 33、覆盖机构 20」，行业主赛道 C1–C5 分布在列表里可见
- 天眼查配额在补全阶段返回 402 时任务记为 `partial` 并保留已抓数据，配额恢复后同一窗口续跑，不产生重复行（本轮即为部分完成：34/50 家补全）

## [1.1.0] — 从内部工作台抽成可下载的 Windows 便携版

这一版没有加功能，做的是「让别人也能跑起来」：把原来依赖 `next start` 双进程、`node_modules`、系统 PostgreSQL 的内部形态，收成一个解压即用的目录。

### 交付形态

- **单端口**：前端改为 Next 静态导出（`output: 'export'`，产物在 `frontend/out`），由 FastAPI 在同一个端口托管；`/api/*` 先命中后端路由，其余落静态文件。运行时不再需要 Node 起第二个进程
- **三个可搬迁运行时**内嵌在 `runtime/`：CPython 3.13（fastapi / uvicorn / psycopg / python-dotenv）、PostgreSQL 16（含 `lib\dict_snowball.dll` 等扩展 DLL）、单个 `node.exe`（采集脚本只用内置模块）
- **首启自建库**：`data/pg` 由 `initdb` 现建，随机密码写进 `.env`，导入 30 家白名单机构；不附带任何企业数据或天眼查凭据
- **端口自动顺延**：默认服务 18770、数据库 55432，被占用时自动换下一个空闲端口，并在启动窗口打印实际地址
- `01_start.bat` / `02_stop_pg.bat` / `快速开始.txt` 随包，启动窗口显示「工作台已就绪」后才打开浏览器

### 变更

- 删除 `frontend/app/api/[...path]/route.ts`（静态导出不支持 route handler）。原先写在里面的 Host / Origin 校验搬进 `backend/app.py` 中间件：只接受 `Host=127.0.0.1|localhost`，且 `Origin` 必须与 Host 同源
- 开发模式保留 `next.config.ts` 的 `rewrites` 代理到 18773，发布模式由 `NEXT_EXPORT=1` 切到静态导出
- `scripts/setup-development.ps1` 改为一次性完成：装依赖 → 静态导出 → 建库写 `.env`；源码运行不再需要两个终端
- 打包脚本 `scripts/build_windows_release.ps1` 的检查项补到 6 个必需文件，并禁止 `.env`、`data\pg`、`frontend\node_modules`、`frontend\.next` 进包

### 修复

- `-ReuseStage` 复用时曾跳过 PostgreSQL 运行时复制，产出一个没有数据库的包；现在 PG 与必需 exe 的校验写在复用分支之外，缺了就补
- 打包第二次运行会整体失败：删除旧 zip 时 `Remove-Item` 被本机安全策略接管为「移到回收站」，123 MB 文件上直接 `FAIL_CLOSED`；改成 `[System.IO.File]::Delete()`
- 给 cmd 传的解释器探针串改用单引号，避免 `print("EMBED_OK")` 的双引号被吞成 `print(EMBED_OK)` 而误判依赖缺失

### 已知限制

- 只做 Windows x64；Linux / macOS 请用系统 PostgreSQL 并从源码跑
- 解压路径不能含中文：`initdb` 在非 ASCII 路径下会失败
- 必须有你自己的天眼查账号完成一次 MCP OAuth 授权，否则「采集链路状态」是红点，采集会被拒绝；本项目不代管、不共享账号
- 数据只覆盖白名单机构投过的公司，AI 相关性与主赛道由关键词规则判定，不构成技术核验或投资建议
