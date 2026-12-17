> 最新状态：已接通专用登录浏览器后台纯文字采集，真实验收与限制见 docs/BACKGROUND-COLLECTION-DELIVERY.md；覆盖看板 http://127.0.0.1:18777/coverage 。以下早期记录保留作为历史。

> 最新状态：已接通专用登录浏览器后台纯文字采集，真实验收与限制见 docs/BACKGROUND-COLLECTION-DELIVERY.md；覆盖看板 http://127.0.0.1:18777/coverage 。以下早期记录保留作为历史。

# 小红书 AI 创投情报 — 接入基础版（未通过 MVP）

独立目录，未修改既有研序、investment-os、公众号或科研平台。标准库 Python；运行 `python xiaohongshu-intelligence/agent.py`，浏览器访问 http://127.0.0.1:18776 。仅监听本机，无系统自启动安装。

## 当前实际状态

账号候选21个；两个用户提供的云汉账号保留 ID 和官网线索，但本轮官网请求超时，未升级已核实身份。全部账号历史覆盖未知，真实笔记0条。历史区间为北京时间 [2024-11-03,2026-11-03)，增量起点2026-11-03。runtime/coverage-report.json 是逐账号初始覆盖台账，不能视作采集成功报告。

已实现：独立持久化库、候选账号、证据引句定位校验、笔记去重与拒绝覆盖、未核实声明分类、JSON交换接口、四个本地页面、进程内配置检查及暂停恢复。没有自动企业抽取、图片 OCR、真实平台详情适配器、融资实体归并、跨平台 ID 对齐、任务分页续跑、系统后台部署。这些功能不得标记为已完成。

## API

GET /api/export 导出账号、覆盖、原始笔记、声明、日志；GET /api/health 返回真实阻塞；GET /api/docs 接口目录。POST /api/pause 与 /api/resume 暂停或恢复配置检查（不代表已经具备平台监控能力）。

POST /api/import 接收 JSON：note_id、original_url、source、rights（固定 authorized_local_storage）、author_id、body、images（可包含 ocr_text）、materials_complete、claims。claims 每项包含 kind、subject、quote、locator。kind 为 company_candidate/funding_claim/investor_opinion/industry_claim/company_update。locator 为 body 或 image:0 等零起始图片序号。引句必须逐字位于对应正文/OCR，所有声明保存为 unverified。OCR文本必须由合法来源提供，目前不执行 OCR。body 缺失明确标记 missing；素材状态只记录提供方声明，不独立证明完整。没有融资金额/估值自动推断。

## 接入调研与阻塞（2026-11-03）

已访问两个 GitHub 项目及 Qovia、Bamboo 页面。Bamboo 页面列有笔记详情、用户笔记列表、用户资料和搜索能力；SocialDataX 项目描述包含类似能力。功能宣传不证明授权、保存权或完整历史。当前费用、许可证约束、数据再分发及图片使用条款未完成逐项核验，未安装或调用其接口。云汉官网访问超时。

需要的真实接入条件：供应商确认可用于该投研用途的数据授权与本地保存权限、API文档、密钥、费用额度、分页和历史范围说明、正文及图片/字幕返回权限。也可直接提供本人有权保存的合法导出。不要把任意声明授权当作上游授权证明。不得使用其他平台会话、绕过登录/验证码或风控。

## 验收

当前10项业务验收均未完成端到端实测；账号身份、真实正文/图片、自动提取、新企业/追加动态、观点区别、跨平台去重、分页回填、每日检查和真实访问错误还需授权通道。已有本地证据校验与分类能力不替代业务验收。

数据库使用本目录 SQLite，仅用于独立接入基础版；未连接或更改既有 PostgreSQL，不宣称满足生产部署。原始导入保存在数据库 payload；导出前需自行确认再分发权限。

本次推进见 CHANNEL-AUDIT.md：已有Qovia详情适配器、原始响应/图片哈希存证、可选本地OCR和保守规则声明提取。真实接口无Key返回401。尚无真实笔记，尚未端到端验收；旧文中相关未实现状态以该核验记录为准。

## PostgreSQL版本推进（2026-11-03）

最新范围2025-01-01至今。独立PG版本：python xiaohongshu-intelligence/api.py（18777），python xiaohongshu-intelligence/worker.py。已有旧SQLite台账不变。详见docs/DELIVERY-20261103.md；当前真实采集仍未通过，阶段限制、Schema、API及测试结果均在该记录内。

最新纯文字模式与Agent UI：docs/TEXT-AGENT-UI.md。打开 http://127.0.0.1:18777 ，已保存4条真实笔记（本轮新增3条文字）；后续不下载图片/OCR，历史证据保留。


## 2026-11-04 严格事件入库（当前规则）

以 [docs/STRICT-ADMISSION-20261104.md](docs/STRICT-ADMISSION-20261104.md) 和 runtime/rounds/strict-admission 报告为准。旧版章节保留历史，不能把暂存正文、模型评分或未核实融资声明当作正式高价值情报。
