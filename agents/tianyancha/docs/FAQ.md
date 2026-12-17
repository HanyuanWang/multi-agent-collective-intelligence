# 常见问题

## 安装

**Q：用的是发布包，需要装什么？**
什么都不用装。解压后双击 `01_start.bat` 即可 —— 包里自带 Python、PostgreSQL、Node 三个可搬迁运行时。
先看包内 `快速开始.txt`。

**Q：发布包解压后被安全软件删了某个文件**
最常见的是 `runtime\node\node.exe` 和 `runtime\pgsql\bin\*.dll`。
恢复即可，它们只是原生程序；采集脚本只读取公开页面，不绕过任何登录或风控。

**Q：解压到中文路径后起不来**
`initdb` 不接受非 ASCII 路径。换到 `D:\YanXuVCStudio` 这种纯英文路径再启动。

**Q：`setup-development.ps1` 报「禁止运行脚本」**
PowerShell 执行策略限制。用带 Bypass 的方式调用：

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\setup-development.ps1
```

或者直接双击 `launcher\01_start.bat`（内部已带 Bypass）。

**Q：`bootstrap_postgres.py` 卡在下载**
它从 EnterpriseDB 下载 PostgreSQL 官方 Windows 包（约 300 MB）。国内网络可能很慢或失败。
用发布包可以完全跳过这一步 —— 数据库已经在 `runtime\pgsql` 里。

两条替代路：
1. 自己装 PostgreSQL 16+，在 `.env` 写 `DATABASE_URL=postgresql://user:pass@127.0.0.1:5432/vcstudio`
2. 用 Docker：`docker run -d --name vcstudio-pg -p 55432:5432 -e POSTGRES_PASSWORD=vcstudio -e POSTGRES_DB=vcstudio postgres:16`

然后 `python scripts/serve.py` 会自动建表。

**Q：端口 18770 / 18773 / 55432 被占用**
改 `.env` 里的 `API_PORT` / `FRONTEND_PORT`。数据库端口改 `PG_PORT` 后需要重建实例，或者直接用别的库。

**Q：前端起来但页面全是「数据库未连接」**
看 `.env` 里的 `DATABASE_URL` 是否指向一个真实运行的实例，以及是否已经跑过迁移。启动后端时控制台会打印 `[ok] 数据库迁移已应用` 或 `[warn] 迁移未应用：...`。

## 采集

**Q：点采集直接报「天眼查授权不可用」**
看 [docs/TYC-AUTHORIZATION.md](TYC-AUTHORIZATION.md)。这是账号侧的授权问题，不是代码问题。

**Q：任务跑到一半变「配额不足」**
天眼查日配额用完了。任务会保留已抓到的机构，**同一区间再点一次会接着跑没完成的机构**，不会从头再来。

**Q：重复采集会不会产生重复企业？**
不会。企业、事件、证据的主键都按天眼查标识派生，写入用 `ON CONFLICT DO NOTHING`。同一区间点十次，库里还是那些行。

**Q：为什么名单是固定的 29 家？**
定向采集的范围就是你信任的那批机构。要改名单，编辑 `backend/migrations/002_seed.sql` 里的 `venture_vc_agencies` 插入语句，清空该表后重跑迁移（或直接写 SQL 增删行），然后在 `/agencies` 页核对命中情况。

**Q：某些机构一直显示「名称未匹配」**
天眼查机构库里的主体名与常用名不一致（人民币基金与美元基金主体分离是常见原因）。`aliases` 字段就是为这个准备的 —— 补上正确的收录名再采集。

## 数据

**Q：数据存在哪？怎么备份？**
默认 `./data/pg/cluster`。备份最稳的方式是 `pg_dump`：

```powershell
& "$PWD\data\pg\postgresql\pgsql\bin\pg_dump.exe" --dbname "<DATABASE_URL>" -F c -f backup.dump
```

**Q：能不能把库换到别的机器？**
可以。`pg_dump` → 新机器 `pg_restore`，再把 `.env` 指过去。企业主键都是内容派生的，不依赖自增序列。

**Q：为什么有的企业「待分类」？**
YX-AI-1.0 要求有证据才能归类。事件描述和经营范围里都找不到能支撑某个二级类别的关键词时，就留在「待分类」—— 硬塞进去会污染数据。

**Q：金额为什么是空的？**
天眼查没返回就是空。本项目不做换算、不做「约」「近」的推断。

## 其他

**Q：会不会把我的数据传到网上？**
不会。除了调用天眼查 MCP，没有任何对外请求。没有 AI 模型调用，没有埋点，没有远程日志。

**Q：能商用吗？**
源代码 MIT，随便用。但**数据不是**：通过本软件获取的企业与投资数据来自天眼查，其使用（包括再分发、商用展示）受天眼查服务条款约束。以天眼查的条款为准，不是以 MIT 为准。

**Q：为什么没有 Linux / macOS 的一键脚本？**
便携 PostgreSQL 的自动下载和 `pg_ctl` 调用是 Windows 专用的。非 Windows 用户用系统 PostgreSQL 或 Docker 更省事，`serve.py` 和前端都是跨平台的。
