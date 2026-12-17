# YanXu VC Studio

### 面向一级市场投研的本地 AI 创投监控工作台

### A local-first AI venture monitoring workspace for private-market research

盯住一批你指定的创投机构，把它们公开披露的投资事件按日期区间抓下来，把被投的 AI 初创企业结构化入库，每个字段都能追回天眼查原始记录。

Track a whitelist of VC firms, pull their publicly disclosed investment events by date range, and turn the funded AI startups into a structured local database where every field traces back to its Tianyancha source record.

![Platform](https://img.shields.io/badge/Platform-Windows%2010%2F11%20x64-2d6485)
![Runtime](https://img.shields.io/badge/Python-3.11%2B%20%C2%B7%20Node%2022%2B-3d7a5c)
![Database](https://img.shields.io/badge/Database-PostgreSQL%2016%2B-336791)
![License](https://img.shields.io/badge/License-MIT-2b4160)
![Mode](https://img.shields.io/badge/Mode-Local--first-b07b32)

> English README: [README.en.md](README.en.md)

---

## 为什么会有这个项目

一级市场的信息是碎的。一家机构投了什么，散落在新闻稿、公众号、天眼查的投资事件页里；等你把 29 家机构在某个季度投过的公司整理成一张表，通常已经过去两天了。

这个工作台把这件事压缩成三步：**选日期区间 → 跑采集 → 看企业库**。数据全部落在你自己的 PostgreSQL 里，不经过任何云端服务。

它不试图做「全市场企业数据库」。它的能力边界很明确：**只覆盖你白名单里的机构，只覆盖它们公开披露的投资事件。** 没被这 29 家机构投中的公司，它发现不了 —— 这是方法本身的覆盖缺口，不是 bug。

---

## 核心流程

```
白名单机构（29 家，A 组 15 + B 组 14）
        │  天眼查 MCP：按机构查公开投资事件
        ▼
投资事件（按发生日期落在你选的区间内）
        │  规则判定：事件描述里的 AI 相关性关键词
        ▼
AI 初创企业（去重后入库）
        │  天眼查企业画像：工商信息、主要人员、经营范围
        ▼
结构化企业档案（YX-AI-1.0 九分类 + 字段级来源可追溯）
```

| 环节 | 做什么 | 不做什么 |
|---|---|---|
| 采集 | 逐家机构翻页拉投资事件，逐家命中企业补全工商画像 | 不猜、不补、不推断缺失字段 |
| 判定 | 用事件描述与经营范围做关键词规则判定 | 不调用任何 AI 模型，不发数据给第三方 |
| 入库 | 按「企业 + 轮次 + 日期」派生主键，`ON CONFLICT DO NOTHING` | 不删除已有数据，重复采集不产生重复行 |
| 展示 | 全库视图，按最近融资日期倒序 | 不按采集轮次筛选（轮次只是运行日志） |

---

## 界面

![融资企业库](docs/screenshots/companies.png)

![采集任务](docs/screenshots/collection.png)

![白名单机构](docs/screenshots/agencies.png)

> 截图中的数据来自作者本人的本地库，仅作界面示意。仓库不附带任何企业数据。

---

## 功能

**融资企业库**
- 一库到底：历次采集到的企业全部保留，只增不减；小窗口采集不会让列表变短
- 一家企业一行，展示最近一次融资；累计多轮的企业标注「累计 N 轮」
- 按赛道 / 一级类别 / 融资轮次 / 城市 / 关键词筛选，支持导出
- YX-AI-1.0 三級分类：3 个一级类别、9 个二级主赛道，每家企业只归入一个，证据不足标「待分类」
- 每个分类判定都能回溯到命中的原文关键词

**定向采集**
- 自选开始 / 结束日期，或一键「最近 7 天 / 30 天 / 90 天」
- 同一区间重复采集幂等去重；被配额打断的区间再点一次会接着补抓没跑完的机构
- 实时进度（阶段 + 已完成机构数 + 执行日志尾部）
- 三种非法输入在后端拦截并返回中文原因：开始晚于结束、结束晚于今天、区间超过 366 天

**白名单机构**
- 29 家机构清单，A/B 两组，固定名单不做自动扩充
- 逐家显示命中状态：已命中 / 分页到上限 / 名称未匹配 / 无公开事件 / 抓取失败
- 机构名与天眼查收录名不一致时，按「名称变体」逐个试探并记录实际收录名

**工程**
- 只监听 `127.0.0.1`，前端代理拒绝非本机 Host 与跨源 Origin
- 数据库迁移随服务启动自动执行，新用户空库也能一次建全
- 不含任何遥测、远程日志或云端依赖

---

## 系统与第三方要求

**用发布包（推荐）**

- **Windows 10 / 11，64 位**
- 你自己的天眼查账号与 MCP 授权
- 不需要装 Python、Node 或 PostgreSQL —— 发布包里已经带了可搬迁的运行时

**从源码运行**

- Python 3.11+、Node.js 22+、PostgreSQL 16+（或 Docker）

**两种情况都需要的**

- **你自己的天眼查账号与 MCP 授权** —— 这是必须的，且本项目不代管、不转售、不共享任何账号
- 天眼查的功能可用性取决于你账号的会员权限、可见页面与调用配额

本项目**不会**绕过登录、验证码、会员限制、访问控制或第三方平台风控。配额耗尽时任务会如实标记为「配额不足」，不会伪造成功。

---

## 快速开始

### 方式一：下载发布包（双击即用）

在仓库右侧进入 **Releases**，下载这两个文件（版本号随 Release 变，示例为 v1.1.2）：

- `YanXu-VC-Studio-Windows-x64-v1.1.2.zip`
- `YanXu-VC-Studio-Windows-x64-v1.1.2.zip.sha256`

校验完整性：

```powershell
Get-FileHash .\YanXu-VC-Studio-Windows-x64-v1.1.2.zip -Algorithm SHA256
Get-Content .\YanXu-VC-Studio-Windows-x64-v1.1.2.zip.sha256
```

两个哈希一致再解压。**解压到纯英文路径**（例如 `D:\YanXuVCStudio`），中文路径会让 PostgreSQL 建库失败。

然后：

1. 双击 `01_start.bat`
2. 第一次启动会自动建一个只属于这个文件夹的数据库（20–40 秒），建表、导入 29 家白名单机构
3. 浏览器自动打开 `http://127.0.0.1:18770`

启动窗口不要关 —— 关掉就等于停服务。按 Ctrl+C 停止，数据库会跟着一起停。
详细说明见包内 `快速开始.txt`。

> 发布包不含任何企业数据，**也不含任何天眼查授权信息**。首次打开是空库；采集前每位使用者都要在**自己的** MCP 客户端里、用**自己的**天眼查账号完成一次 OAuth 授权（见下一节），发布包里没有任何可复用的 token 或配置文件。

### 方式二：从源码运行

```powershell
git clone https://github.com/HanyuanWang/yanxu-vc-studio.git
cd yanxu-vc-studio

# 1. 装依赖 + 构建前端 + 初始化数据库（一次跑完，约 5–10 分钟）
powershell -ExecutionPolicy Bypass -File .\scripts\setup-development.ps1

# 2. 启动
launcher\01_start.bat
```

浏览器会自动打开 `http://127.0.0.1:18770/`。

<details>
<summary>手动分步执行</summary>

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r backend\requirements.txt

cd frontend
npm install
$env:NEXT_EXPORT = '1'
npm run build            # 静态导出到 frontend/out
cd ..

.\.venv\Scripts\python.exe scripts\bootstrap_postgres.py   # 建库 + 写 .env
.\.venv\Scripts\python.exe scripts\serve.py                # API + 前端，单端口 :18770
```

开发时用 `npm run dev`（前端在 18770，通过 rewrites 把 `/api` 转发到 18773 的后端）。

</details>

---

## 配置天眼查授权（关键一步）

**发布包里没有、也不会有任何人的天眼查凭据。** 这个仓库和 Release 包只包含程序本身：谁部署、谁用自己的账号授权，凭据只写在使用者自己的电脑上。

部署方式：在你自己常用、支持 MCP 的 AI 客户端（WorkBuddy / Claude Desktop / Cursor / Trae 等）里，把天眼查开放平台 MCP（`https://mcp.tianyancha.com/mcp`）加进去，按客户端提示在弹出的天眼查页面登录并授权。客户端拿到 token 后会写在本机：

```
%USERPROFILE%\.tyc\config.json
```

**没有这个文件，采集无法开始**。页面上的「采集链路状态」会显示红点并给出原因，不会静默失败。

如果你用的客户端把凭据写到了别的位置，`TYC_CONFIG` 指过去就行（见下）。

本项目的 `tools/vc_scout/mcp.js` 会：
- 读取 `~/.tyc/config.json`
- access token 过期前自动用 refresh token 续期
- 把轮换后的新 refresh token 回写到同一文件

如果你的凭据放在别处，在 `.env` 里指定：

```
TYC_CONFIG=D:\path\to\config.json
```

> 授权失效、额度不足、字段变化都属于天眼查账号侧的问题，本项目无法代为解决。

---

## 项目结构

```text
yanxu-vc-studio/
├── backend/                 本地 API（FastAPI）
│   ├── app.py               入口，只挂创投线接口
│   ├── os_api/
│   │   ├── db.py            连接复用 + 迁移执行器
│   │   └── venture/         采集编排、读模型、分类规则
│   └── migrations/
│       ├── 001_schema.sql   19 张表，与现网一致
│       └── 002_seed.sql     29 家白名单机构 + YX-AI-1.0 分类法
├── frontend/                Next.js 16 + React 19
│   └── app/
│       ├── page.tsx         总览
│       ├── companies/       融资企业库
│       ├── agencies/        白名单机构
│       ├── research/        采集任务
│       └── api/[...path]/   到后端的本机代理
├── tools/vc_scout/          采集脚本（独立 node 进程）
│   ├── mcp.js               天眼查 MCP 客户端 + token 续期
│   ├── collect.js           机构 → 事件 → 企业 → 工商补全
│   └── classify.js          AI 相关性与主赛道规则判定
├── scripts/                 环境准备、数据库、打包
├── launcher/                双击即用的启动 / 停止
└── docs/                    架构、FAQ、发布流程、截图
```

---

## 数据口径与已知限制

- **AI 相关**由投资事件描述与经营范围的关键词规则判定，**不是技术核验结论**，也不构成投资建议。
- **主赛道**按「主要对外销售的产品或服务 → 实际主营业务 → 客户购买的核心价值 → 主要技术应用场景」的顺序判定，不使用公司名或所用技术直接定类。
- **法定代表人**是天眼查工商登记的法人，**不等于创始人**；「主要负责人」取主要人员表中的董事长或经理，同样不等于创始人。
- 融资金额与轮次按天眼查返回原样展示，未披露就留空，不做换算与推断。
- 天眼查接口不返回计费字段与剩余额度，页面不展示费用估算。
- 覆盖范围限定在 29 家白名单机构的公开投资事件；未被投中的企业发现不了。
- 部分机构全称在天眼查机构库中可能查不到对应主体（如「绿洲资本」），状态会显示「名称未匹配」——这是数据源缺失，不是采集失败。红杉中国因长期查无主体已从名单中移除。

---

## 隐私

- 所有数据写进**你自己的** PostgreSQL，默认数据目录 `./data/pg`
- 不调用任何 AI 模型，前端不发任何埋点
- `.env`、`~/.tyc/config.json`、`data/` 都在 `.gitignore` 里
- 发现安全问题请走 Private vulnerability report，见 [SECURITY.md](SECURITY.md)

---

## 开发与发布

```powershell
cd frontend
npm run dev          # 热更新开发（仍监听 127.0.0.1:18770）
npm run typecheck    # tsc --noEmit
```

打发布包（需要先构建过前端）：

```powershell
# 1. 静态导出
cd frontend; $env:NEXT_EXPORT='1'; npm run build; cd ..

# 2. 拼包 + 压缩 + 出 sha256
powershell -ExecutionPolicy Bypass -File .\scripts\build_windows_release.ps1 -Version 1.1.2
# 产出 release/YanXu-VC-Studio-Windows-x64.zip 与同名 .sha256
```

便携版内嵌了本机运行时（Python / PostgreSQL / Node），CI 上装不下，**只能本地打包后手动上传 Release**。推 `v*` tag 触发的 GitHub Actions 只做源码包与前端构建校验，不产出便携包。步骤见 [docs/RELEASE.md](docs/RELEASE.md)。

更多细节见 [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)、[docs/FAQ.md](docs/FAQ.md)、[docs/RELEASE.md](docs/RELEASE.md)、[CHANGELOG.md](CHANGELOG.md)、[docs/ACCEPTANCE-TEST.md](docs/ACCEPTANCE-TEST.md)。

---

## License

源代码 [MIT](LICENSE)。通过本软件获取的企业与投资数据来自天眼查，其使用受天眼查服务条款约束，与 MIT 许可无关。第三方组件见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。
