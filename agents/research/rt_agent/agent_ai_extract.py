"""Operator-configured AI extraction over research artifacts.

Writes only to the dedicated rt_agent_ai_extraction table; existing research data untouched.
"""
import json
import uuid
from pathlib import Path

from . import store

ROOT = Path(__file__).resolve().parents[1]
DDL = """
CREATE TABLE IF NOT EXISTS rt_agent_ai_extraction(
  id text PRIMARY KEY,
  artifact_id text NOT NULL REFERENCES research_artifacts(id),
  input_hash text NOT NULL,
  companies jsonb NOT NULL,
  model text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE(artifact_id,input_hash)
)
"""


def _hash(text):
    import hashlib
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()


def _ensure():
    with store.connection() as c:
        c.execute(DDL)


def _body(document):
    if isinstance(document, dict):
        for key in ("text", "body", "content", "abstract", "full_text"):
            value = document.get(key)
            if isinstance(value, str) and value.strip():
                return value
        return json.dumps(document, ensure_ascii=False)[:12000]
    return str(document or "")[:12000]


class ResearchDelegate:
    def fetch_pending(self, limit):
        _ensure()
        rows = store.rows("""
            SELECT a.id, a.title, v.document, v.raw_sha256
            FROM research_artifacts a
            JOIN artifact_versions v ON v.id=a.current_version
            WHERE NOT EXISTS (
              SELECT 1 FROM rt_agent_ai_extraction e
              WHERE e.artifact_id=a.id AND e.input_hash=md5(v.raw_sha256)
            )
            ORDER BY a.updated_at DESC NULLS LAST, a.id
            LIMIT %s
        """, (limit,))
        out = []
        for r in rows:
            out.append({"id": r["id"], "title": r["title"],
                        "body": _body(r["document"]), "_hash": r["raw_sha256"] or ""})
        return out

    def persist(self, item, companies):
        _ensure()
        with store.connection() as c:
            c.execute("""
                INSERT INTO rt_agent_ai_extraction(id,artifact_id,input_hash,companies,model)
                VALUES(%s,%s,%s,%s,%s) ON CONFLICT(artifact_id,input_hash) DO NOTHING
            """, (store.identifier(), item["id"], _hash(item.get("_hash")),
                  json.dumps(companies, ensure_ascii=False), "operator-llm"))
        return {"status": "OK", "companies_written": len(companies)}

    def count_pending(self):
        _ensure()
        rows = store.rows("""
            SELECT count(*) n FROM research_artifacts a
            JOIN artifact_versions v ON v.id=a.current_version
            WHERE NOT EXISTS (
              SELECT 1 FROM rt_agent_ai_extraction e
              WHERE e.artifact_id=a.id AND e.input_hash=md5(v.raw_sha256)
            )
        """)
        return rows[0]["n"]

    def covered_companies(self):
        _ensure()
        rows = store.rows("""
            SELECT count(DISTINCT lower(trim(c->>'name'))) n
            FROM rt_agent_ai_extraction e
            CROSS JOIN LATERAL jsonb_array_elements(e.companies) c
            WHERE coalesce(c->>'name','') <> ''
        """)
        return rows[0]["n"]

    def recent(self, limit):
        _ensure()
        rows = store.rows("""
            SELECT id,artifact_id,model,created_at,
                   coalesce(jsonb_array_length(companies),0) companies_written
            FROM rt_agent_ai_extraction ORDER BY created_at DESC LIMIT %s
        """, (limit,))
        return [{"article_id": r["artifact_id"], "status": "OK",
                 "companies_written": r["companies_written"], "model_name": r["model"],
                 "created_at": r["created_at"].isoformat() if r["created_at"] else ""}
                for r in rows]


AI_ROUTER = None


def install(app):
    """Attach settings + extraction routers to the Research Agent API."""
    global AI_ROUTER
    import sys
    parent = str(ROOT.parent)
    if parent not in sys.path:
        sys.path.append(parent)
    from yanxu_llm_kit import ProviderSettings, settings_router, build_router
    directory = ROOT / "data" / "settings"
    settings = ProviderSettings(directory, vault_name="rt-agent-llm", env_prefix="RT_LLM_")
    app.include_router(settings_router(settings, prefix="/api/rt/model-settings"))
    router = build_router(settings, ResearchDelegate(), directory, prefix="/api/rt/ai-extract", label="科研AI提取")
    app.include_router(router)
    AI_ROUTER = router
    return router
