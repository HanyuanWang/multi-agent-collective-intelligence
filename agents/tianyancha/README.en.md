# YanXu VC Studio

### A local-first AI venture monitoring workspace for private-market research

Track a whitelist of VC firms, pull their publicly disclosed investment events by date range, and turn the funded AI startups into a structured local database where every field traces back to its Tianyancha source record.

> 中文说明：[README.md](README.md)

![Platform](https://img.shields.io/badge/Platform-Windows%2010%2F11%20x64-2d6485)
![Runtime](https://img.shields.io/badge/Python-3.11%2B%20%C2%B7%20Node%2022%2B-3d7a5c)
![Database](https://img.shields.io/badge/Database-PostgreSQL%2016%2B-336791)
![License](https://img.shields.io/badge/License-MIT-2b4160)

---

## Why this exists

Private-market information is scattered. What a fund invested in lives somewhere between press releases, WeChat articles, and a Tianyancha investment-event page. Rebuilding that into a table across 29 funds usually costs two days.

This workspace compresses it into three steps: **pick a date range → run collection → read the database.** Everything lands in your own PostgreSQL. Nothing goes through a cloud service.

It does not try to be a whole-market company database. The boundary is explicit: **only the funds on your whitelist, only the investment events they publicly disclose.** Startups not funded by these 29 firms cannot be found — that is a coverage limitation of the method, not a bug.

---

## Pipeline

```
Whitelist funds (30: group A ×16, group B ×14)
        │  Tianyancha MCP: query public investment events per fund
        ▼
Investment events (filtered by event date inside your window)
        │  Rule-based AI relevance screening on event descriptions
        ▼
AI startups (deduplicated on ingest)
        │  Tianyancha company profile: registration, key people, business scope
        ▼
Structured company records (YX-AI-1.0 nine-sector taxonomy, field-level provenance)
```

| Stage | Does | Does not |
|---|---|---|
| Collect | Page through each fund's events, enrich each matched company | Guess, fill, or infer missing fields |
| Classify | Keyword rules over event descriptions and business scope | Call any AI model; send data to third parties |
| Ingest | Primary key derived from company + round + date, `ON CONFLICT DO NOTHING` | Delete existing rows; duplicate on re-run |
| Display | Full-database view, sorted by latest financing date | Filter by collection run (runs are just logs) |

---

## Screens

![Company database](docs/screenshots/companies.png)

![Collection tasks](docs/screenshots/collection.png)

![Whitelist agencies](docs/screenshots/agencies.png)

> Screenshots show the author's local database for illustration only. No company data ships with this repository.

---

## Features

**Company database**
- One database, no run-based filtering: every company ever collected stays
- One row per company showing its latest round; multi-round companies are marked
- Filter by sector, top-level category, round, city, keyword; export to CSV
- YX-AI-1.0 taxonomy: 3 top categories, 9 sub-sectors, one label per company; insufficient evidence stays "unclassified"
- Every classification traces back to the matched source keywords

**Targeted collection**
- Custom start / end date, plus 7 / 30 / 90-day presets
- Idempotent re-runs; a run interrupted by quota resumes the unfinished funds
- Live progress: phase, completed funds, log tail
- Three invalid inputs rejected server-side with reasons: start after end, end in the future, window over 366 days

**Whitelist funds**
- 29 firms in groups A/B, fixed list, no auto-expansion
- Per-fund status: matched / paged to limit / name unresolved / no public events / failed
- Name variants are probed one by one; the actually matched name is recorded

**Engineering**
- Binds to `127.0.0.1` only; the frontend proxy rejects non-local Hosts and cross-origin requests
- Migrations run automatically on startup, so a fresh empty database works on first launch
- No telemetry, no remote logging, no cloud dependency

---

## Requirements

**With the release package (recommended)**

- **Windows 10 / 11, 64-bit**
- Your own Tianyancha account with MCP authorization
- No Python, Node, or PostgreSQL install needed — relocatable runtimes ship inside the package

**From source**

- Python 3.11+, Node.js 22+, PostgreSQL 16+ (or Docker)

**Both**

- **Your own Tianyancha account with MCP authorization** — required, and this project never resells or shares accounts
- Tianyancha availability depends on your subscription tier, visible pages, and call quota

This project does **not** bypass authentication, CAPTCHA, subscription limits, access controls, or platform risk controls. When quota runs out, the job is honestly marked "quota exhausted" instead of faking success.

---

## Quick start

### Option 1: release package (double-click)

Download from **Releases** (version suffix changes per release; v1.1.2 shown):

- `YanXu-VC-Studio-Windows-x64-v1.1.2.zip`
- `YanXu-VC-Studio-Windows-x64-v1.1.2.zip.sha256`

Verify before extracting:

```powershell
Get-FileHash .\YanXu-VC-Studio-Windows-x64-v1.1.2.zip -Algorithm SHA256
Get-Content .\YanXu-VC-Studio-Windows-x64-v1.1.2.zip.sha256
```

Extract to an **ASCII-only path** (e.g. `D:\YanXuVCStudio`) — a non-ASCII path breaks `initdb`. Then double-click `01_start.bat`. The first run creates a private database under `data\pg`, applies migrations, seeds the 29 whitelisted funds, and opens `http://127.0.0.1:18770`.

Keep the console window open — closing it stops the service. Ctrl+C stops both the API and PostgreSQL. See `快速开始.txt` inside the package (Chinese).

> The package ships with **no company data**. You start with an empty database: authorize Tianyancha, then run one collection.

### Option 2: from source

```powershell
git clone https://github.com/HanyuanWang/yanxu-vc-studio.git
cd yanxu-vc-studio

# 1. deps + frontend build + local database (5–10 minutes, one shot)
powershell -ExecutionPolicy Bypass -File .\scripts\setup-development.ps1

# 2. launch
launcher\01_start.bat
```

Then open `http://127.0.0.1:18770/`.

---

## Tianyancha authorization (required)

Collection depends on Tianyancha's remote MCP service. Credentials live in:

```
%USERPROFILE%\.tyc\config.json
```

**Without this file, collection cannot start.** The status panel shows a red dot with the reason — it never fails silently.

To obtain it: connect a Tianyancha MCP client that supports OAuth to `https://mcp.tianyancha.com/mcp` and complete authorization once. The client writes the access and refresh tokens to that path.

`tools/vc_scout/mcp.js` reads that file, refreshes the access token before expiry, and writes the rotated refresh token back.

Point elsewhere if needed:

```
TYC_CONFIG=D:\path\to\config.json
```

> Expired authorization, quota exhaustion, and field changes are account-side issues this project cannot resolve for you.

---

## Project structure

```text
yanxu-vc-studio/
├── backend/                 Local API (FastAPI)
│   ├── app.py               entry, venture routes only
│   ├── os_api/
│   │   ├── db.py            connection pooling + migration runner
│   │   └── venture/         collection orchestration, read models, rules
│   └── migrations/
│       ├── 001_schema.sql   19 tables, identical to production
│       └── 002_seed.sql     29 whitelist funds + YX-AI-1.0 taxonomy
├── frontend/                Next.js 16 + React 19
├── tools/vc_scout/          collection scripts (standalone node process)
├── scripts/                 setup, database, packaging
├── launcher/                double-click start / stop
└── docs/                    architecture, FAQ, release guide
```

---

## Data caveats

- **AI relevance** is a keyword-rule judgement, not technical verification, and not investment advice.
- **Sector** follows product → actual business → customer value → primary use case. Never from company name or tech stack.
- **Legal representative** is the registered representative, **not** the founder. "Key person" comes from the key-personnel table and is also not necessarily the founder.
- Amounts and rounds are shown exactly as returned; undisclosed stays empty.
- Coverage is limited to the 29 whitelisted funds' public events.

---

## Privacy

- All data goes into **your own** PostgreSQL, default `./data/pg`
- No AI model calls, no analytics
- `.env`, `~/.tyc/config.json`, and `data/` are gitignored
- Report vulnerabilities privately, see [SECURITY.md](SECURITY.md)

---

## Development and release

```powershell
cd frontend
npm run dev
npm run typecheck
```

```powershell
# 1. static export
cd frontend; $env:NEXT_EXPORT='1'; npm run build; cd ..

# 2. assemble + compress + hash
powershell -ExecutionPolicy Bypass -File .\scripts\build_windows_release.ps1 -Version 1.1.2
```

The portable build embeds local runtimes (Python / PostgreSQL / Node) and is too large for CI, so **it is built locally and uploaded to the Release by hand**. A `v*` tag only triggers the source-archive and frontend-build checks. See [docs/RELEASE.md](docs/RELEASE.md) and [CHANGELOG.md](CHANGELOG.md).

---

## License

Source code under [MIT](LICENSE). Company and investment data obtained through this software comes from Tianyancha and is governed by its terms of service. Third-party components: [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
