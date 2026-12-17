# 发布流程

## 交付形态

发布包是**自包含的 Windows 便携版**：解压 → 双击 `01_start.bat` → 浏览器打开。
用户不需要装 Python、Node 或 PostgreSQL。

包内四个运行时都是可搬迁的（不写注册表、不装系统目录）：

| 目录 | 内容 | 用途 |
|---|---|---|
| `runtime/python` | CPython 3.13 + fastapi / uvicorn / psycopg / python-dotenv | 跑 API |
| `runtime/pgsql` | PostgreSQL 16（bin / lib / share） | 本地数据库 |
| `runtime/node` | node.exe（仅单文件，采集脚本只用内置模块） | 跑采集 |
| `frontend/out` | Next 静态导出产物 | 页面，由 API 同端口托管 |

## 版本号约定

`vMAJOR.MINOR.PATCH`，跟着 `frontend/package.json` 的 `version` 一起动。

- MAJOR：数据库 schema 不兼容变更（需要用户手工迁移）
- MINOR：新增功能，向后兼容
- PATCH：修 bug、改文案、调样式

## 本地打包

前置两步，缺一不可：

```powershell
# 1. 前端静态导出（产物在 frontend/out，构建脚本会检查这个文件）
cd frontend
npm install
$env:NEXT_EXPORT = '1'
npm run build
cd ..

# 2. 拼包 + 压缩 + 出 sha256
powershell -ExecutionPolicy Bypass -File .\scripts\build_windows_release.ps1 -Version 1.1.2
```

如果执行策略是 Restricted，先在当前进程放开：

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass -Force
```

**这一句不是可选项**：策略没放开时 `& .\scripts\build_windows_release.ps1` 会静默不执行——没有报错、没有输出，`$LASTEXITCODE` 还是空，容易误以为「跑完了」。

压缩这一步在 342 MB / 7600 个文件上要 **2–3 分钟**。在带命令超时的托管终端里跑会在中途被杀，留下一个几十 MB 的半成品 zip（大小对不上就是没压完）。打包请在本机普通 PowerShell 窗口里执行，或分步：先 `-SkipArchive` 拼目录，再手动 `tar -a -c -f`。半成品 zip 必须删掉重压，不要复用。

脚本默认从本机取运行时，可用参数覆盖：

| 参数 | 默认 | 说明 |
|---|---|---|
| `-PythonHome` | `D:\ResearchAgent\Research-Agent-Windows-x64\runtime\python` | 含 `python.exe` 的基础安装 |
| `-SitePackages` | `$PythonHome\Lib\site-packages` | 要嵌入的依赖 |
| `-PostgresRoot` | 自动探测 | 含 `bin\postgres.exe` |
| `-NodeRoot` | 自动探测 | 含 `node.exe` |
| `-SkipArchive` | — | 只拼目录不压缩，便于排查 |
| `-ReuseStage` | — | 复用已有 stage（缺运行时仍会自动补） |

产出：

```
release/YanXu-VC-Studio-Windows-x64/
release/YanXu-VC-Studio-Windows-x64.zip
release/YanXu-VC-Studio-Windows-x64.zip.sha256
```

脚本产出的是不带版本号的文件名。挂 Release 时改成带版本号的资产名，并重算校验文件（哈希内容里的文件名要跟着改）：

```
YanXu-VC-Studio-Windows-x64-v1.1.2.zip
YanXu-VC-Studio-Windows-x64-v1.1.2.zip.sha256
```

```powershell
$v = '1.1.2'
$base = 'YanXu-VC-Studio-Windows-x64'
Copy-Item "$base.zip" "$base-v$v.zip" -Force
$h = (Get-FileHash "$base-v$v.zip" -Algorithm SHA256).Hash.ToLower()
"$h  $base-v$v.zip" | Set-Content "$base-v$v.zip.sha256" -Encoding ASCII
```

## 打包时的六个坑（都踩过）

1. **PostgreSQL 的 `lib\` 不能排除**。它不只是 `.lib`/`.a`，还有扩展 DLL；缺 `dict_snowball.dll` 时 `initdb` 直接失败。
2. **`-ReuseStage` 不能跳过"必须存在"的步骤**。PG 运行时与必需 exe 的校验写在复用分支之外，缺失就补，补不上就报错。
3. **给 cmd 传的探针串内部只能用单引号**。`print("EMBED_OK")` 的双引号会被吃掉，变成 `print(EMBED_OK)` → NameError → 整批误判依赖缺失。
4. **`frontend/node_modules` 在本机是目录联接**，robocopy 必须带 `/XJD`，否则会拖进 300MB 甚至成环。
5. **执行策略没放开时脚本静默不跑**。`Set-ExecutionPolicy -Scope Process Bypass` 失败不会有显眼报错，`& script.ps1` 直接返回，日志里只有一行空的 `LASTEXITCODE`。看到"跑完了但什么都没产出"先查这一条。
6. **压缩超过两分钟会被托管终端杀掉**，留下半成品 zip。压完必须核对大小（本版约 123 MB）与条目数（8286），对不上就删掉重压。

压缩用系统自带 `tar.exe`（`tar -a -c -f`），不用 `Add-Type`，也不先 `Remove-Item`。

## 校验

```powershell
Get-FileHash .\YanXu-VC-Studio-Windows-x64.zip -Algorithm SHA256
Get-Content .\YanXu-VC-Studio-Windows-x64.zip.sha256
```

两者必须一致。

## 发布前检查清单

- [ ] `cd frontend && npm run typecheck` 无错误
- [ ] `NEXT_EXPORT=1 npm run build` 成功，`frontend/out/index.html` 存在
- [ ] 打包脚本通过「完整性检查」（必需的 6 个文件都在）
- [ ] **从 zip 解压到与源码无关的干净路径**（不是复制 stage），双击 `01_start.bat` 能起来
- [ ] 空库统计为 0：`/api/health` 返回 `companies: 0, events: 0`
- [ ] `/`、`/companies/`、`/agencies/`、`/research/` 均返回 200
- [ ] 伪造 `Host` 头请求 `/api/health` 返回 403
- [ ] 停止后 `data/pg/postmaster.pid` 不残留、端口已释放
- [ ] 结果写进 `docs/ACCEPTANCE-TEST.md`（日期、环境、条目数、逐项结果）
- [ ] 采集一次真实区间，任务能从 `queued` 走到成功
- [ ] `.env`、`~/.tyc/config.json`、`data/` 没有出现在 `git status` 里
- [ ] README 的截图与当前界面一致

## GitHub Actions

`.github/workflows/release.yml` 只在 `windows-latest` 上做**源码包 + 前端构建校验**。
便携版需要嵌入本机运行时（PG / Python / Node），CI 上的路径与体积都不适合，
所以**便携版目前只能本地打包后手动 `gh release upload`**：

```bash
gh release create v1.1.2 release/YanXu-VC-Studio-Windows-x64-v1.1.2.zip release/YanXu-VC-Studio-Windows-x64-v1.1.2.zip.sha256
```

## 数据库 schema 变更

1. 不要改 `001_schema.sql`（已发布的历史）
2. 新增 `backend/migrations/00N_描述.sql`，必须可重复执行（`IF NOT EXISTS` / `ADD COLUMN IF NOT EXISTS`）
3. 迁移器按文件名排序执行，已应用过的跳过
4. 在 README「数据口径」里补一句变更说明
