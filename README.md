# Multi-Agent Collective Intelligence

**Four local-first research agents for AI venture intelligence — technology scouting, VC deal monitoring, and private-market research, all running on your own machine and your own PostgreSQL.**

**四个本地优先的投研 Agent：科研技术追踪、创投机构监控、公众号投研情报、小红书创投情报 —— 全部运行在你自己的电脑和 PostgreSQL 上，数据不出本地。**

[![License](https://img.shields.io/badge/License-MIT-2d6485)](LICENSE)
[![Python](https://img.shields.io/badge/Python-3.11%2B-3d7a5c)](https://www.python.org/)
[![PostgreSQL](https://img.shields.io/badge/PostgreSQL-16%2B-336791)](https://www.postgresql.org/)
[![Local-first](https://img.shields.io/badge/Mode-Local--first-b07b32)](#design-principles)

[English](#english) · [简体中文](#简体中文) · [Quick start](#quick-start) · [快速开始](#快速开始) · [Authorization](#account-authorization-and-credentials)

---

## English

### Why this project

Venture intelligence on AI is scattered across four disconnected surfaces: academic papers and open-source repositories, public investment-event records, WeChat public-account articles, and Xiaohongshu (RED) notes. Collecting them by hand is slow, and once collected, the evidence is usually lost — a number in a spreadsheet with no way back to the sentence or page it came from.

**Multi-Agent Collective Intelligence** packages four independent agents that each own one of those surfaces. Every agent:

- runs **locally** against your own PostgreSQL database — no cloud service in the loop;
- keeps **source-level provenance** — every extracted claim links back to the article, note, record or paper it came from;
- treats **extraction as a proposal, not a fact** — raw leads, candidates, verified facts and review states are stored separately;
- **ships no credentials or data** — external sources require your own authorization and fail gracefully when not configured.

The agents are independent services with their own database schema, API, migrations and web UI. You can run one, or all four.

### The four agents

| Agent | Directory | What it does |
|---|---|---|
| **Research Agent** | `agents/research` | Tracks AI papers, venues, open-source repositories and official research pages; builds a traceable evidence base with full-text analysis, authors & teams, and a research-startup library. |
| **VC Studio (Tianyancha)** | `agents/tianyancha` | Monitors a whitelist of VC firms; pulls their publicly disclosed investment events by date range, enriches funded AI startups, and builds a structured company database. |
| **WeChat Agent** | `agents/wechat` | Turns WeChat public-account articles into structured investment intelligence: article collection, financing-event extraction, company profiles and investment evidence. |
| **Xiaohongshu Agent** | `agents/xiaohongshu` | Collects Xiaohongshu notes through a dedicated logged-in browser session, extracts leads and entities, and manages a review-gated outreach center. |

---

### 1. Research Agent — AI research & technology intelligence

**Directory:** `agents/research` · **UI:** `http://127.0.0.1:18790`

**What you can do with it**

- **Research workbench** — run on-demand searches, date-range retrieval and continuous monitoring over arXiv, GitHub and official research pages, with per-batch item and time budgets. Only public pages are read; third-party code is never executed.
- **Evidence library** — search papers, authors, institutions, repositories and datasets across L1 (all indexed results) and L2 (full text acquired). Filters cover topic, sub-direction, venue, publication year, citation count, date range, processing status and code-link status.
- **Traceable analysis** — excerpts and section locations are stored before analysis; deep method judgement, experimental numbers and independent reproduction are recorded in separate layers, with unknowns left unknown. Paper version history and evidence positions are preserved.
- **Authors & teams** — author profiles, publications, collaboration evidence and an author radar view.
- **Research startup library** — discovers research-driven startup candidates, sector classification, snapshots and review items.
- **Topic discovery & weekly digests** — topic index, topic search, monitoring jobs and a weekly digest pipeline, plus optional read-only sharing with login.

**Key screens:** research workbench, research technology library, authors & teams, research startup library, model settings.

**Notes:** the UI and documentation are Chinese-first. The agent is an evidence-chain implementation — it records what was actually acquired and what remains unverified, rather than claiming full coverage.

---

### 2. VC Studio (Tianyancha) — venture monitoring workspace

**Directory:** `agents/tianyancha` · **UI:** Next.js workbench served by the backend

**What you can do with it**

- **Whitelist-driven collection** — define the VC firms you care about, pick a date range, and pull their publicly disclosed investment events through the Tianyancha MCP service.
- **AI relevance screening** — rule-based keyword screening over event descriptions and business scope. No AI model is called and no data is sent to third parties during classification.
- **Company enrichment** — for each matched company, fetch registration details, key people and business scope, then store them under the **YX-AI-1.0 nine-sector taxonomy** with field-level provenance back to the Tianyancha record.
- **Idempotent ingestion** — primary key derived from company + round + date; re-running collection never duplicates or deletes existing rows.
- **Workbench views** — company database sorted by latest financing date, collection tasks, whitelist agencies, research views, VC weekly panel and venture timeline.

**Boundary:** it is not a whole-market company database. It only covers the firms on your whitelist and the events they publicly disclose. Missing coverage is a method limitation, not a bug.

**Authorization:** uses your own Tianyancha account via OAuth against `https://mcp.tianyancha.com/mcp`; see `agents/tianyancha/docs/TYC-AUTHORIZATION.md`.

---

### 3. WeChat Agent — public-account investment intelligence

**Directory:** `agents/wechat` · **UI:** `http://127.0.0.1:18782`

**What you can do with it**

- **Collection workspace** — keyword collection, "today's updates" collection and historical backfill from whitelisted public-account sources; only articles whose body text was actually acquired are ingested (title/link/abstract-only leads are skipped).
- **Financing intelligence** — structured extraction of financing events, company profiles and investment evidence; company sectors, event identity, investor discovery and investment relationships are modeled in the database.
- **Separation of certainty** — public disclosures, rule-based candidates and unverified leads are stored separately; source disclosure is not treated as independently verified fact.
- **Quality control** — quality overview, entity/funding/account/month reviews, corrections, exceptions, coverage and checkpoints; collected articles keep version history and can be exported.
- **Optional AI extraction** — users may plug in their own LLM API key (model settings page) for automated structured extraction; otherwise the deterministic rule layer still works.
- **Provider plugins** — 讯兔 AlphaPai can be enabled with your own personal MCP subscription; other providers are disabled by default.

**Docs:** `core/OPERATIONS.md` (start-up, APIs, recovery), `core/DEPLOYMENT.md`, `core/ACCEPTANCE.md`.

---

### 4. Xiaohongshu Agent — RED venture intelligence collector

**Directory:** `agents/xiaohongshu` · **UI:** `http://127.0.0.1:18777`

**What you can do with it**

- **Authorized browser capture** — captures notes through a dedicated logged-in browser session that you authorize yourself; it does not bypass login, captcha or risk controls.
- **Layered pipeline** — retrieve → stage → full text → extract → verify → ingest, with raw leads, candidates and verified facts stored in separate layers.
- **Coverage & quality dashboard** — real-time PostgreSQL statistics for collection coverage, pipeline backlogs, text coverage status, publication-year and sector coverage, and data-quality checks.
- **Whitelist accounts** — manage monitored accounts and budget/priority settings for daily collection.
- **People & company profiles** — entity directory and profiles built from source statements, with evidence links back to the original notes.
- **Outreach center** — review-gated outreach built on stored entities and evidence: target filtering, source-account matching, message drafting and review, sending through the dedicated browser, and reply/follow-up records.
- **Optional AI extraction** — user-supplied model key on the model-settings page.

**Notes:** collection requires your own Xiaohongshu session; the repository carries no cookies, browser profile or account data.

---

### How the four fit together

```
                 ┌─────────────────────────────────────────────┐
                 │        Multi-Agent Collective Intelligence   │
                 └─────────────────────────────────────────────┘

  Research Agent       VC Studio (Tianyancha)   WeChat Agent        Xiaohongshu Agent
  papers · repos       public investment        public-account     notes · images
  authors · startups   events · company data    articles · events   entities · outreach
        │                     │                      │                   │
        └─────────────────────┴──────────┬───────────┴───────────────────┘
                                         ▼
                         Your local PostgreSQL databases
                    (one schema per agent, source-level provenance)
```

Each agent is standalone: its own dependencies, migrations, API, UI, and database. Run them side by side for a full view of the AI venture landscape: **technology signals** (Research + Xiaohongshu) × **capital signals** (VC Studio) × **disclosure signals** (WeChat).

### Which agent should I use?

| If you want to… | Use |
|---|---|
| Track new AI papers, code releases, authors and research-driven startups | Research Agent |
| Know which VC firms invested in which AI startups in a date window | VC Studio |
| Turn investment-related public-account articles into financing events and company profiles | WeChat Agent |
| Collect Xiaohongshu notes for deal sourcing and run review-gated outreach | Xiaohongshu Agent |
| Cross-check technology signals against funding and disclosure signals | All four, side by side |

### Design principles

1. **Local-first** — data lives in your own PostgreSQL; no cloud dependency.
2. **Provenance first** — every extracted fact points back to its source record or quote.
3. **No silent inference** — missing fields stay missing; candidates stay marked as candidates.
4. **Fail closed on access** — unconfigured providers report "authorization required" instead of scraping around restrictions.
5. **Credential-free repository** — no tokens, cookies, keys, browser profiles or collected data are committed.

### Repository layout

```
agents/
  research/       AI research & technology intelligence agent
  tianyancha/     VC Studio — venture monitoring workspace
  wechat/         WeChat public-account intelligence workspace
  xiaohongshu/    Xiaohongshu (RED) intelligence collector
```

Each agent keeps its own README, migrations, configuration examples and tests.

---

## Quick start

### Option A — Windows portable bundles (double-click to run)

Prebuilt bundles with embedded Python / PostgreSQL / Node runtimes and seed databases are published as GitHub **Releases** attachments. Extract to a path without Chinese characters or spaces and run the included start script. They contain no account credentials; you authorize each external source yourself.

If a release has no bundles yet, use Option B.

### Option B — Run from source

This repository contains **source code only**: no Python / PostgreSQL / Node runtimes, no `node_modules`, no built frontend, no database dumps and no credentials. Install the prerequisites first: **Python 3.11+, PostgreSQL 16+, Node.js 22+** (Node is only needed to build the VC Studio frontend).

| Agent | Install dependencies | Database | Entry point |
|---|---|---|---|
| Research (`agents/research`) | `pip install -r requirements.txt` | Create an empty PostgreSQL database, apply `migrations/`, set `RT_DATABASE_URL` / `PG*` in `.env` (copy `.env.example`) | `python run.py` or `Start-Research-Agent.cmd` |
| VC Studio (`agents/tianyancha`) | `pip install -r backend/requirements.txt`; `cd frontend && npm install && npm run build` (the backend mounts `frontend/out`, so build it first) | Create an empty PostgreSQL database, apply `backend/migrations/`, fill `.env` from `.env.example` | `python backend/app.py`. The `launcher/` scripts expect a prebuilt portable bundle and refuse to start from a plain source checkout. |
| WeChat (`agents/wechat`) | `pip install -r core/requirements.txt -r legacy/requirements.txt` | Create an empty PostgreSQL database, apply schema in `core/*.sql` / `legacy/migrations/`, fill `.env` from `.env.example` | `python app/run.py` |
| Xiaohongshu (`agents/xiaohongshu`) | `pip install -r requirements.txt -r requirements-profile.txt` | Run `python bootstrap_pg.py`, fill `.env` from `.env.example` | `python api.py` |

Expected on a fresh machine:

- The database starts **empty** — no reports, companies, articles or notes until you run a collection yourself.
- External data sources require **your own authorization** (see below); unconfigured providers fail gracefully with an "authorization required" message rather than crashing.
- A few legacy helper scripts under `legacy/` and `scripts/` still contain Windows paths from the original authoring machine (e.g. `legacy/configure_alpha_secret.ps1`, `app/scripts/mark_entity_quality.py`, `core/wechat_yuanbao_browser.py`). They are not on the core startup path, but edit those paths before using those helpers.

---

## Account authorization and credentials

**This repository ships source code only. It contains no account credentials, OAuth tokens, cookies, API keys, browser profiles or collected data.** Every `.env.example` file contains placeholders only.

| Platform | What you must authorize yourself | Where your credentials stay (never committed) |
|---|---|---|
| Tianyancha (天眼查) | Your own account, via the remote MCP service at `https://mcp.tianyancha.com/mcp` (OAuth in an MCP-capable client) | `%USERPROFILE%\.tyc\config.json` or the path in `TYC_CONFIG`. See `agents/tianyancha/docs/TYC-AUTHORIZATION.md`. |
| 讯兔 AlphaPai | Your own AlphaPai personal MCP subscription; the `client_secret` is entered interactively by the user | Windows user environment variable `ALPHA_MCP_CLIENT_SECRET`; provider selection lives in `agents/wechat/legacy/alpha_provider_selection.json`. |
| Xiaohongshu (RED) | Your own logged-in browser session; collect only notes you are authorized to access | A dedicated browser profile plus local `runtime/` and `.env` — all git-ignored. |
| WeChat / other data sources | Only sources you are lawfully authorized to use; provider flags default to off (`WI_PROVIDER_AUTHORIZED=0`, `paid_requests_authorized=false`) | Local `.env` (git-ignored). |

Rules:

- Never commit `.env`, `data/`, `runtime/`, `backups/`, `release/`, browser profiles, cookies, tokens or `*secret*` files.
- Account authorization is per-user and non-transferable. This project does not provide shared credentials, proxy authorization or quota-bypass methods.
- If a credential is ever exposed, revoke and rotate it with the provider immediately.

## Tech stack

Python 3.11+, FastAPI, PostgreSQL 16+, Node.js 22+ (Next.js frontend for VC Studio), plus vanilla HTML/JS front-ends for the other agents.

## License

MIT — see [LICENSE](LICENSE).

---

## 简体中文

### 为什么有这个项目

AI 创投情报散落在四类互不相通的信息面里：学术论文与开源仓库、公开投资事件记录、公众号文章、小红书笔记。手工收集既慢，收完之后证据通常也丢了 —— 表格里的一个数字，找不到它出自哪句话、哪一页。

**Multi-Agent Collective Intelligence** 把四个独立的 Agent 打包在一起，每个 Agent 负责其中一类信息面。它们共同遵循四条原则：

- **本地优先**：数据落在你自己的 PostgreSQL 里，不经过任何云端服务；
- **来源可追溯**：每条抽取出来的事实都能回指到原文、笔记、记录或论文的具体位置；
- **抽取只是候选，不是结论**：原始线索、候选、已核验事实与复核状态分层保存；
- **仓库不含凭据与数据**：外部数据源需要你自己授权，未配置时优雅提示「需要授权」而不是崩溃。

四个 Agent 各自是独立服务，有各自的数据库 schema、API、迁移脚本和网页界面。可以只跑一个，也可以四个一起跑。

### 四个 Agent 一览

| Agent | 目录 | 它做什么 |
|---|---|---|
| **科研技术 Agent** | `agents/research` | 追踪 AI 论文、会议期刊、开源仓库与官方研究页面；建立可追溯证据库，含全文分析、作者与团队、科研创业公司库。 |
| **VC Studio（天眼查）** | `agents/tianyancha` | 盯住白名单里的创投机构；按日期区间抓取公开披露的投资事件，补全被投 AI 初创企业，形成结构化企业库。 |
| **公众号 Agent** | `agents/wechat` | 把公众号文章变成结构化投研情报：文章采集、融资事件提取、企业档案与投资证据。 |
| **小红书 Agent** | `agents/xiaohongshu` | 通过本人授权的专用浏览器采集小红书笔记，抽取线索与人物/企业实体，并管理带审核环节的项目触达中心。 |

---

### 1. 科研技术 Agent —— AI 科研与技术情报

**目录：** `agents/research` · **界面：** `http://127.0.0.1:18790`

**能做什么**

- **研究工作台**：面向 arXiv、GitHub 与官方研究页面，执行按需研究、区间检索（非系统回填）和持续检查，支持每批条目预算与时间预算。只读取公开页面，不运行第三方代码。
- **科研技术库**：在 L1（全部已索引成果）与 L2（已取得全文与资料）两个资料层检索论文、作者、机构、代码仓库、模型与数据集；可按主题、子方向、成果类型、研究日期、处理状态、代码关联状态、引用次数等筛选。
- **可追溯分析**：先保存原文摘录与章节定位，再做分析；深度方法判断、实验数值核验与独立复现分图层记录，未知项不填造；保留论文版本历史与证据位置。
- **科研作者与团队**：作者档案、论文列表、合作证据与作者雷达视图。
- **科研创业公司库**：发现科研驱动的创业候选，做赛道归类、快照与复核项管理。
- **主题发现与周报**：主题索引、主题检索、监控任务与周报管线，支持带登录的异地只读分享。

**主要页面**：研究工作台、科研技术库、科研作者与团队、科研创业公司库、AI 模型设置。

**说明**：界面与文档以中文为主；本 Agent 是证据链实现 —— 如实记录已取得什么、哪些仍待核实，不宣称全量覆盖。

---

### 2. VC Studio（天眼查）—— 创投监控工作台

**目录：** `agents/tianyancha` · **界面：** 后端托管的 Next.js 工作台

**能做什么**

- **白名单驱动采集**：设定你关心的创投机构，选择日期区间，通过天眼查 MCP 服务拉取它们公开披露的投资事件。
- **AI 相关性判定**：基于事件描述与经营范围做关键词规则判定；判定过程不调用任何 AI 模型，不向第三方发送数据。
- **企业画像补全**：对命中的企业补全工商信息、主要人员、经营范围，按 **YX-AI-1.0 九分类**入库，每个字段可追回天眼查原始记录。
- **幂等入库**：主键由「企业 + 轮次 + 日期」派生；重复采集不产生重复行，也不删除已有数据。
- **工作台视图**：按最近融资日期倒序的全库企业视图、采集任务、白名单机构、研究视图、VC 周报面板与融资时间线。

**能力边界**：它不是全市场企业数据库，只覆盖白名单里的机构及其公开披露的投资事件 —— 没被这些机构投中的公司发现不了，这是方法的覆盖缺口，不是 bug。

**授权方式**：使用你自己的天眼查账号，通过 OAuth 连接 `https://mcp.tianyancha.com/mcp`；详见 `agents/tianyancha/docs/TYC-AUTHORIZATION.md`。

---

### 3. 公众号 Agent —— 公众号投研情报

**目录：** `agents/wechat` · **界面：** `http://127.0.0.1:18782`

**能做什么**

- **采集工作台**：从白名单公众号做关键词采集、采集今日更新与历史补采；只有实际取得正文文本的文章才入库，仅标题、链接或摘要的线索自动跳过。
- **融资情报**：结构化提取融资事件、企业档案与投资证据；数据库建模覆盖企业赛道、事件身份、投资方发现与投资关系。
- **确定性分层**：原文披露、规则候选与待核实线索分开保存；来源披露不等于已独立核验的事实。
- **质量控制**：质量总览、实体/融资/账号/月度复核、更正记录、异常清单、覆盖与检查点；采集到的文章保留版本历史并可导出。
- **可选 AI 提取**：用户可在模型设置页填入自己的 LLM API Key 做自动结构化提取；不配置时规则层仍可工作。
- **服务商插件**：接入你自己的讯兔 AlphaPai 个人 MCP 订阅；其他数据源默认关闭。

**文档**：`core/OPERATIONS.md`（启动、接口、恢复）、`core/DEPLOYMENT.md`、`core/ACCEPTANCE.md`。

---

### 4. 小红书 Agent —— 小红书创投情报采集

**目录：** `agents/xiaohongshu` · **界面：** `http://127.0.0.1:18777`

**能做什么**

- **本人授权的浏览器采集**：通过你自己扫码登录的专用浏览器会话采集笔记；不绕过登录、验证码或风控。
- **分层流水线**：检索 → 暂存 → 正文 → 抽取 → 核验 → 入库；原始线索、候选与已核验事实分层保留。
- **采集覆盖与数据质量看板**：用 PostgreSQL 实时统计采集覆盖、各阶段积压、正文覆盖状态、发布年份与细分赛道覆盖，并做数据质量检查。
- **账号白名单**：管理监控账号、预算与重点博主设置，参与下一轮每日任务选取。
- **人物与企业档案**：按来源陈述构建人物/企业档案，证据链回指原始笔记；公开身份与关系以来源为准。
- **项目触达中心**：基于已入库企业、人物、来源笔记与证据，管理带审核的主动触达 —— 对象筛选、来源账号自动定位、消息生成与审核、专用浏览器发送、回复与跟进记录。
- **可选 AI 提取**：模型设置页支持用户自配模型 Key。

**说明**：采集需要你本人的小红书登录态；仓库不包含任何 cookie、浏览器 profile 或账号数据。

---

### 四个 Agent 怎么配合

```
                 ┌─────────────────────────────────────────────┐
                 │        Multi-Agent Collective Intelligence   │
                 └─────────────────────────────────────────────┘

   科研技术 Agent         VC Studio（天眼查）      公众号 Agent          小红书 Agent
   论文 · 代码仓库        公开投资事件              公众号文章            笔记 · 图片
   作者 · 科研创业        企业档案                  融资事件 · 证据       实体 · 触达
        │                     │                      │                   │
        └─────────────────────┴──────────┬───────────┴───────────────────┘
                                         ▼
                            本地 PostgreSQL 数据库
                      （每个 Agent 独立 schema，字段级来源可追溯）
```

四个 Agent 各自独立运行：各自的依赖、迁移脚本、API、界面与数据库。并排运行时可以得到 AI 创投的全景视图：**技术信号**（科研 + 小红书）× **资本信号**（VC Studio）× **披露信号**（公众号）。

### 该用哪个 Agent？

| 你想做的事 | 用哪个 |
|---|---|
| 追踪新论文、代码发布、作者与科研驱动型创业公司 | 科研技术 Agent |
| 看某段时间哪些创投机构投了哪些 AI 初创企业 | VC Studio |
| 把投资相关公众号文章整理成融资事件与企业档案 | 公众号 Agent |
| 采集小红书笔记做项目发现，并做带审核的触达 | 小红书 Agent |
| 把技术信号与融资、披露信号交叉核对 | 四个一起跑 |

### 设计原则

1. **本地优先** —— 数据在你自己 PostgreSQL 里，不依赖云服务。
2. **来源优先** —— 每条抽取事实都回指来源记录或引句。
3. **不静默推断** —— 缺失字段保持缺失，候选保持候选标记。
4. **访问失败即关闭** —— 未配置的服务商明确提示「需要授权」，不绕过限制抓取。
5. **仓库零凭据** —— 不提交 token、cookie、密钥、浏览器 profile 或采集数据。

### 仓库结构

```
agents/
  research/       科研技术 Agent
  tianyancha/     VC Studio —— 创投监控工作台
  wechat/         公众号投研情报
  xiaohongshu/    小红书创投情报采集
```

每个 Agent 自带 README、数据库迁移、配置样例与测试。

---

## 快速开始

### 方式一 —— Windows 便携包（双击即用）

内嵌 Python / PostgreSQL / Node 运行时与种子库的便携包发布在 GitHub **Releases** 附件中。解压到不含中文与空格的路径，双击包内启动脚本即可。包内不含任何账号凭据，天眼查 / 讯兔 / 小红书需要自行授权。

如果当前 Release 还没有附件，请用方式二。

### 方式二 —— 从源码运行

本仓库**只含源码**：不含 Python / PostgreSQL / Node 运行时，不含 `node_modules`，不含已构建前端，不含数据库 dump，不含任何凭据。请先在本机安装：**Python 3.11+、PostgreSQL 16+、Node.js 22+**（Node 仅用于构建 VC Studio 前端）。

| Agent | 安装依赖 | 数据库 | 入口 |
|---|---|---|---|
| 科研 (`agents/research`) | `pip install -r requirements.txt` | 建空 PostgreSQL 库，执行 `migrations/`，在 `.env`（复制 `.env.example`）配置 `RT_DATABASE_URL` / `PG*` | `python run.py` 或 `Start-Research-Agent.cmd` |
| VC Studio (`agents/tianyancha`) | `pip install -r backend/requirements.txt`；`cd frontend && npm install && npm run build`（后端挂载 `frontend/out`，必须先构建） | 建空 PostgreSQL 库，执行 `backend/migrations/`，按 `.env.example` 填 `.env` | `python backend/app.py`。`launcher/` 脚本面向预构建便携包，纯源码检出会拒绝启动。 |
| 公众号 (`agents/wechat`) | `pip install -r core/requirements.txt -r legacy/requirements.txt` | 建空 PostgreSQL 库，执行 `core/*.sql` / `legacy/migrations/`，按 `.env.example` 填 `.env` | `python app/run.py` |
| 小红书 (`agents/xiaohongshu`) | `pip install -r requirements.txt -r requirements-profile.txt` | 执行 `python bootstrap_pg.py`，按 `.env.example` 填 `.env` | `python api.py` |

在全新机器上属于正常的情况：

- 数据库一开始是**空的** —— 没有报告、企业、文章或笔记，直到你自己跑一次采集。
- 外部数据源需要**你自己授权**（见下一节）；未配置的服务商会给出「需要授权」提示，而不是崩溃。
- `legacy/` 与 `scripts/` 下少数历史辅助脚本仍带原作者机器的 Windows 路径（如 `legacy/configure_alpha_secret.ps1`、`app/scripts/mark_entity_quality.py`、`core/wechat_yuanbao_browser.py`）。它们不在核心启动路径上，用到前请自行改路径。

---

## 账号授权与凭据

**本仓库只含源码，不包含任何账号凭据、OAuth token、cookie、API Key、浏览器 profile 或采集数据。** 所有 `.env.example` 都只有占位符。

| 平台 | 你要自己授权什么 | 凭据放在哪（绝不提交） |
|---|---|---|
| 天眼查 | 你自己的账号，通过远程 MCP 服务 `https://mcp.tianyancha.com/mcp`（在支持 MCP 的客户端里完成 OAuth） | `%USERPROFILE%\.tyc\config.json` 或 `TYC_CONFIG` 指定路径；见 `agents/tianyancha/docs/TYC-AUTHORIZATION.md` |
| 讯兔 AlphaPai | 你自己的 AlphaPai 个人 MCP 订阅；`client_secret` 由用户交互输入 | Windows 用户环境变量 `ALPHA_MCP_CLIENT_SECRET`；服务商选择见 `agents/wechat/legacy/alpha_provider_selection.json` |
| 小红书 | 你自己的登录态浏览器会话；只采集你有权访问的笔记 | 专用浏览器 profile + 本地 `runtime/` 与 `.env`，均已 gitignore |
| 微信 / 其他数据源 | 仅限你有合法授权使用的来源；服务商开关默认关闭（`WI_PROVIDER_AUTHORIZED=0`、`paid_requests_authorized=false`） | 本地 `.env`（已 gitignore） |

规则：

- 绝不提交 `.env`、`data/`、`runtime/`、`backups/`、`release/`、浏览器 profile、cookie、token 或 `*secret*` 文件。
- 账号授权按人绑定、不可转让。本项目不提供共享凭据、代理授权或绕过配额的方法。
- 一旦凭据泄露，立即在对应平台吊销并轮换。

## 技术栈

Python 3.11+、FastAPI、PostgreSQL 16+、Node.js 22+（VC Studio 的 Next.js 前端），其余 Agent 使用原生 HTML/JS 前端。

## 许可证

MIT —— 见 [LICENSE](LICENSE)。
