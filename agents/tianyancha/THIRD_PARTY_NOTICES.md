# 第三方组件与数据来源说明 / Third-Party Notices

## 运行时依赖

| 组件 | 版本 | 许可证 | 用途 |
|---|---|---|---|
| FastAPI | ≥0.115 | MIT | 本地 API 服务 |
| Uvicorn | ≥0.30 | BSD-3-Clause | ASGI 服务器 |
| psycopg | ≥3.2 | LGPL-3.0 | PostgreSQL 驱动 |
| python-dotenv | ≥1.0 | BSD-3-Clause | 读取 .env |
| Next.js | 16.4.3 | MIT | 前端框架 |
| React | 19.3.1 | MIT | UI 运行时 |
| PostgreSQL | 18.x（可选便携版） | PostgreSQL License | 本地数据库 |

## 数据来源

| 来源 | 用途 | 说明 |
|---|---|---|
| 天眼查开放平台 MCP（`mcp.tianyancha.com`） | 机构投资事件、企业工商画像、主要人员 | 需用户自行授权；字段与配额由天眼查决定；本项目不转售、不缓存对外分发 |

## 数据口径声明

- 「AI 相关」「主赛道」均由本项目的规则判定得出，**不是天眼查的结论，也不构成投资建议**。
- 「法定代表人」是天眼查工商登记的法人，不等于创始人。
- 融资事件金额与轮次按天眼查返回原样展示，不做换算与推断；未披露就留空。

## 参考项目

界面与工程形态参考了 [LiveStream-Agent-Studio](https://github.com/HanyuanWang/LiveStream-Agent-Studio) 的本地优先工作台设计思路（中文双语 README、Windows 一键脚本、便携发布包）。
本项目未包含其任何源代码。
