# 天眼查授权指南

> **发布包里没有、也不会有任何人的天眼查授权信息。** 打包时会剔除本机的 `~/.tyc/config.json`、`.env` 与采集数据；你在 GitHub 下载到的 zip 里只有程序本身。每个使用者都要用自己的账号、在自己的 AI 客户端里完成下面这次授权，凭据只落在你自己的电脑上。

采集的全部数据都来自天眼查的远程 MCP 服务。**没有授权，采集一步都跑不动**，而且页面会明确告诉你原因，不会静默失败。

## 在自己的 AI 客户端里部署 MCP（首次使用）

本程序不自带账号，也不做代授权。做法是把天眼查的 MCP 服务加进你平时用的、支持 MCP 的 AI 客户端（WorkBuddy / Claude Desktop / Cursor / Trae 等）：

```json
{
  "mcpServers": {
    "tianyancha": {
      "type": "http",
      "url": "https://mcp.tianyancha.com/mcp"
    }
  }
}
```

保存后，客户端会发起 OAuth：浏览器弹出天眼查的登录/授权页，用**你自己的账号**登录并同意授权。完成后客户端会拿到 access token 与 refresh token，并把它们写在本机（多数客户端写在下文那个路径；如果你的客户端写在别处，用 `TYC_CONFIG` 指过去即可）。

授权一次就够，后续 token 由本项目的 `mcp.js` 自动续期。

## 凭据在哪

```
Windows:  %USERPROFILE%\.tyc\config.json
macOS/Linux:  ~/.tyc/config.json
```

文件结构（只列关键字段，值已脱敏）：

```json
{
  "url": "https://mcp.tianyancha.com/mcp",
  "headers": { "Authorization": "Bearer ..." },
  "oauth": {
    "tokenEndpoint": "https://...",
    "clientId": "tyc_cli_...",
    "refreshToken": "tyc_re_...",
    "resource": "https://mcp.tianyancha.com/mcp",
    "scope": "mcp:tools",
    "accessTokenExpiresAt": 1796181924261,
    "updatedAt": 1796181024262
  }
}
```

## 怎么拿到

需要一个**支持 OAuth 的 MCP 客户端**，连到：

```
https://mcp.tianyancha.com/mcp
```

在客户端里完成一次授权（浏览器会跳出天眼查登录/授权页），客户端拿到 token 后写入上面那个路径。不同客户端的写入位置可能不同，如果不在 `~/.tyc/config.json`，用环境变量指过去即可：

```
TYC_CONFIG=D:\somewhere\config.json
```

> 天眼查的 MCP 接入方式与可用工具由其官方决定，本项目不提供代授权、不提供共享凭据、不提供绕过配额的方法。

## token 是怎么续期的

`tools/vc_scout/mcp.js` 的逻辑：

1. 读 `config.json`
2. 若 `accessTokenExpiresAt` 距今不足 2 分钟 → 用 `refresh_token` 换新的 access token
3. **refresh token 会轮换**：新 token 必须回写到同一个文件，否则下次续期失败
4. 请求返回 401 → 强制刷新一次后重试

所以这个文件是「活的」，被别的程序同时改会打架。如果你同时用别的工具连着同一个账号，建议复制一份独立凭据给本项目。

## 状态自查

页面「总览 → 采集链路状态」会显示：

| 显示 | 含义 | 怎么办 |
|---|---|---|
| ● 天眼查授权可用 | access token 有效，或 refresh token 可续期 | 正常 |
| ● 天眼查未授权 | 文件不存在 / 解析失败 / 没有 Authorization | 重新走一次授权 |
| ● 未找到 Node | `node` 不在 PATH，也没配 `VC_SCOUT_NODE` | 装 Node 22+ 或配环境变量 |

也可以直接请求：

```
GET http://127.0.0.1:18773/api/health/collector
```

## 常见故障

**「授权文件无法解析」**
文件被截断或写入了非法 JSON。删掉重新授权。

**「天眼查授权缺失或已失效」但文件明明在**
`headers.Authorization` 为空，或 `accessTokenExpiresAt` 已过期且没有 `refreshToken`。只能重新授权。

**采集一开始就报 `REFRESH_FAILED 400`**
refresh token 已被别处消费（轮换过但没回写）。重新授权。

**中途任务变「配额不足」**
这是正常的配额耗尽，不是 bug。任务会记为 `partial`，同区间再点一次会接着补抓没跑完的机构。天眼查的日配额取决于你的套餐。

**「名称未匹配」**
你的白名单机构名在天眼查机构库里找不到对应主体（例如部分人民币基金与美元基金主体不一致）。这不是采集失败，是数据源缺口。可以到 `/agencies` 页查看每家的实际命中状态。
