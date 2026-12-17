# WeChat Agent — Public-Account Investment Intelligence

Local-first workspace that turns WeChat public-account articles into structured investment intelligence: article collection, financing-event extraction, company profiles, and investment evidence — every fact tied back to its source article.

## Layout

| Path | Purpose |
|---|---|
| `app/` | FastAPI service, scoped workbench UI, AI-extraction routes, profile settings. Entry point: `python app/run.py` (default port 18782). |
| `core/` | Business layer (financing projects, investment evidence, company sectors, event identity, service control scripts). |
| `legacy/` | Collector core and legacy workbench modules (`wi_*`), including provider authorization flags and AlphaPai provider selection. |

## Authorization & credentials

No credentials of any kind are included in this repository.

- **讯兔 AlphaPai** — uses your own personal MCP subscription. Enter the `client_secret` interactively (see `legacy/configure_alpha_secret.ps1`); it is stored in the Windows user environment variable `ALPHA_MCP_CLIENT_SECRET`, never in this repo. Provider selection is in `legacy/alpha_provider_selection.json`.
- **Other data sources** — disabled by default (`WI_PROVIDER_AUTHORIZED=0`, `WI_AUTHORIZED_API_AUTHORIZED=0`). Only enable providers you have a lawful basis to access.
- **Database / models** — copy `legacy/.env.example` to your own local `.env` and fill in your values; `.env` is git-ignored.

## Docs

- `core/OPERATIONS.md` — start-up, APIs, recovery
- `core/DEPLOYMENT.md` — deployment notes
- `core/ACCEPTANCE.md` — acceptance record
