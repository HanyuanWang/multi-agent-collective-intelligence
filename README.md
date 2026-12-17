# Multi-Agent Collective Intelligence

A local-first collection of four research agents for AI venture intelligence, technology scouting, and private-market research. Every agent runs on your own machine against your own PostgreSQL database — nothing leaves your infrastructure unless you configure a provider yourself.

## Agents

| Agent | Folder | Description |
|---|---|---|
| Research Agent | `agents/research` | Local-first research intelligence agent: tracks AI papers and venues, builds a traceable PostgreSQL evidence base, and serves a Chinese-language workspace for search, monitoring and weekly digests. |
| VC Studio (Tianyancha) | `agents/tianyancha` | Local-first VC monitoring workspace: tracks a whitelist of VC firms, captures publicly disclosed investments, and builds a structured AI-startup database where every field traces back to its source record. |
| WeChat Agent | `agents/wechat` | Local-first WeChat public-account intelligence workspace: collects investment articles, extracts financing events and company profiles, and ties every fact to its source article. |
| Xiaohongshu Agent | `agents/xiaohongshu` | Local-first Xiaohongshu (RED) intelligence collector for AI and VC deal sourcing: browser-based note capture, OCR and entity extraction, plus a review-gated outreach workspace. |

## Repository layout

```
agents/
  research/       AI research & technology intelligence agent
  tianyancha/     VC Studio — venture monitoring workspace
  wechat/         WeChat public-account intelligence workspace
  xiaohongshu/    Xiaohongshu (RED) intelligence collector
```

Each agent keeps its own README, migrations, configuration examples and tests. Start from the agent's own `README.md` for setup and run instructions.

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
