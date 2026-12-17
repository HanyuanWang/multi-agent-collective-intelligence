"""Operator-configured AI extraction over Xiaohongshu raw notes.

Writes only to the dedicated xhs_agent_ai_extraction table; existing hub data untouched.
"""
import json
import uuid
from pathlib import Path

import pg_store as store

ROOT = Path(__file__).resolve().parent
DDL = """
CREATE TABLE IF NOT EXISTS xhs_agent_ai_extraction(
  id uuid PRIMARY KEY,
  note_id text NOT NULL REFERENCES raw_notes(note_id),
  input_hash text NOT NULL,
  companies jsonb NOT NULL,
  model text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE(note_id,input_hash)
)
"""


def _hash(body):
    import hashlib
    return hashlib.sha256((body or "").encode("utf-8")).hexdigest()


def _ensure():
    with store.db() as c:
        c.execute(DDL)


class XhsDelegate:
    def fetch_pending(self, limit):
        _ensure()
        with store.db() as c:
            rows = c.execute("""
                SELECT n.note_id AS id, coalesce(n.payload->>'title','') AS title, n.body
                FROM raw_notes n
                WHERE coalesce(n.body,'') <> ''
                  AND NOT EXISTS (
                    SELECT 1 FROM xhs_agent_ai_extraction e
                    WHERE e.note_id=n.note_id AND e.input_hash=md5(coalesce(n.body,''))
                  )
                ORDER BY n.collected_at DESC NULLS LAST, n.note_id
                LIMIT %s
            """, (limit,)).fetchall()
        return [dict(r) for r in rows]

    def persist(self, item, companies):
        _ensure()
        with store.db() as c:
            c.execute("""
                INSERT INTO xhs_agent_ai_extraction(id,note_id,input_hash,companies,model)
                VALUES(%s,%s,%s,%s,%s) ON CONFLICT(note_id,input_hash) DO NOTHING
            """, (str(uuid.uuid4()), item["id"], _hash(item.get("body")),
                  json.dumps(companies, ensure_ascii=False), "operator-llm"))
        return {"status": "OK", "companies_written": len(companies)}

    def count_pending(self):
        _ensure()
        with store.db() as c:
            return c.execute("""
                SELECT count(*) n FROM raw_notes n
                WHERE coalesce(n.body,'') <> ''
                  AND NOT EXISTS (
                    SELECT 1 FROM xhs_agent_ai_extraction e
                    WHERE e.note_id=n.note_id AND e.input_hash=md5(coalesce(n.body,''))
                  )
            """).fetchone()["n"]

    def covered_companies(self):
        _ensure()
        with store.db() as c:
            return c.execute("""
                SELECT count(DISTINCT lower(trim(c->>'name'))) n
                FROM xhs_agent_ai_extraction e
                CROSS JOIN LATERAL jsonb_array_elements(e.companies) c
                WHERE coalesce(c->>'name','') <> ''
            """).fetchone()["n"]

    def recent(self, limit):
        _ensure()
        with store.db() as c:
            rows = c.execute("""
                SELECT id,note_id,model,created_at,
                       coalesce(jsonb_array_length(companies),0) companies_written
                FROM xhs_agent_ai_extraction ORDER BY created_at DESC LIMIT %s
            """, (limit,)).fetchall()
        return [{"article_id": r["note_id"], "status": "OK",
                 "companies_written": r["companies_written"], "model_name": r["model"],
                 "created_at": r["created_at"].isoformat() if r["created_at"] else ""}
                for r in rows]


def install(app):
    """Attach settings + extraction routers to the Xiaohongshu Agent API."""
    import sys
    parent = str(ROOT.parent)
    if parent not in sys.path:
        sys.path.append(parent)
    from yanxu_llm_kit import ProviderSettings, settings_router, build_router
    directory = ROOT / "data" / "settings"
    settings = ProviderSettings(directory, vault_name="xhs-agent-llm", env_prefix="XHS_LLM_")
    app.include_router(settings_router(settings, prefix="/api/xhs/model-settings"))
    router = build_router(settings, XhsDelegate(), directory, prefix="/api/xhs/ai-extract", label="小红书AI提取")
    app.include_router(router)
    return router
