"""Workbench routes for article-level AI extraction.

All routes are local-only, matching the model settings surface: the operator
supplies their own key, so nothing here is exposed to the internet.

Besides the manual /run entry point, an opt-in background loop consumes newly
ingested articles automatically once a usable API key has been configured.
"""

import json
import logging
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException, Request

import wechat_ai_extract as extract
import wi_db as db
from wechat_llm_provider import ProviderError, create_provider

LOG = logging.getLogger(__name__)


class AutoExtractRunner:
    """Consume newly ingested articles automatically once an API key is configured.

    The operator's key is the only credential. No model call happens while the
    switch is off, the key is missing/in Codex mode, the daily budget is spent,
    or the provider has been failing repeatedly (circuit breaker).
    """

    def __init__(self, settings, root, state, lock, interval=60):
        self.settings = settings
        self.file = Path(root) / "data" / "settings" / "ai-extract-auto.json"
        self.state = state          # shared with the manual /run job
        self.lock = lock
        self.interval = max(30, int(interval))
        self.stop_event = threading.Event()
        self.thread = None
        self.meta = {"enabled": False, "batch": 5, "cycles": 0,
                     "last_at": None, "last_report": None, "last_error": None}

    # -- persisted opt-in -------------------------------------------------
    def read_config(self):
        payload = {}
        try:
            if self.file.exists():
                payload = json.loads(self.file.read_text(encoding="utf-8")) or {}
        except Exception:
            LOG.warning("AI auto config unreadable, falling back to defaults")
            payload = {}
        enabled = bool(payload.get("enabled"))
        try:
            batch = min(20, max(1, int(payload.get("batch", 5))))
        except (TypeError, ValueError):
            batch = 5
        self.meta["enabled"], self.meta["batch"] = enabled, batch
        return {"enabled": enabled, "batch": batch}

    def write_config(self, enabled, batch=None):
        current = self.read_config()
        try:
            resolved = min(20, max(1, int(batch))) if batch is not None else current["batch"]
        except (TypeError, ValueError):
            raise ValueError("INVALID_AUTO_BATCH") from None
        values = {"enabled": bool(enabled), "batch": resolved}
        self.file.parent.mkdir(parents=True, exist_ok=True)
        self.file.write_text(json.dumps(values, ensure_ascii=False), encoding="utf-8")
        self.meta.update(values)
        return values

    # -- guards -----------------------------------------------------------
    def provider_ready(self):
        try:
            config = self.settings.load()
            config.validate()
        except Exception:
            return None
        if config.protocol == "codex-exec" or not config.api_key or not config.model:
            return None
        return config

    def breaker_open(self):
        """Pause for an hour after repeated failures with no recent success."""
        try:
            row = db.one("""SELECT
                    count(*) FILTER (WHERE status='FAILED') failed,
                    count(*) FILTER (WHERE status IN ('OK','REJECTED')) ok
                  FROM wechat_agent_business.ai_article_extractions
                  WHERE updated_at >= now() - interval '1 hour'""")
            return int(row["failed"] or 0) >= 3 and int(row["ok"] or 0) == 0
        except Exception:
            return False

    # -- loop -------------------------------------------------------------
    def cycle(self):
        conf = self.read_config()
        if not conf["enabled"]:
            return False
        with self.lock:
            if self.state["running"]:
                return False
        config = self.provider_ready()
        if config is None:
            return False
        try:
            used = extract.usage_today(db)
        except Exception:
            return False
        remaining = extract.DAILY_CALL_LIMIT - int(used["calls"] or 0)
        if remaining <= 0 or self.breaker_open():
            return False
        try:
            if not extract.pending_articles(db, 1):
                return False
        except Exception:
            return False
        with self.lock:
            if self.state["running"]:
                return False
            self.state.update(running=True, started_at=time.time(), error=None)
        try:
            report = extract.run_batch(db, create_provider(config), self.settings,
                                       limit=min(conf["batch"], remaining))
            with self.lock:
                self.state.update(running=False, last=report)
            self.meta.update(cycles=self.meta["cycles"] + 1,
                             last_at=time.time(), last_report=report, last_error=None)
            return True
        except Exception as exc:
            message = f"{type(exc).__name__}: {str(exc)[:200]}"
            with self.lock:
                self.state.update(running=False, error=message)
            self.meta.update(last_at=time.time(), last_error=message)
            LOG.error("AI auto extract cycle failed (%s)", type(exc).__name__)
            return False

    def run(self):
        while not self.stop_event.is_set():
            try:
                self.cycle()
            except Exception as exc:
                LOG.error("AI auto extract loop error (%s)", type(exc).__name__)
            self.stop_event.wait(self.interval)

    def start(self):
        if self.thread and self.thread.is_alive():
            return
        self.stop_event.clear()
        self.thread = threading.Thread(target=self.run, name="ai-article-auto-extract",
                                       daemon=True)
        self.thread.start()

    def stop(self):
        self.stop_event.set()
        if self.thread:
            self.thread.join(timeout=5)

    def snapshot(self):
        conf = self.read_config()
        last = self.meta.get("last_report") or {}
        return {
            **conf,
            "cycles": self.meta["cycles"],
            "last_at": self.meta["last_at"],
            "last_error": self.meta["last_error"],
            "last_processed": len(last.get("processed") or []),
            "provider_ready": self.provider_ready() is not None,
            "running": bool(self.state["running"]),
            "alive": bool(self.thread and self.thread.is_alive()),
            "interval_seconds": self.interval,
            "daily_call_limit": extract.DAILY_CALL_LIMIT,
        }


def build_router(settings, root):
    router = APIRouter(prefix="/api/investment/ai-extract")
    state = {"running": False, "started_at": None, "last": None, "error": None}
    lock = threading.Lock()
    auto = AutoExtractRunner(settings, root, state, lock)
    router.auto_runner = auto

    def local(request):
        if not request.client or request.client.host not in {"127.0.0.1", "::1"}:
            raise HTTPException(403, "AI 提取仅供本机访问")
        host = urlsplit("//" + request.headers.get("host", "")).hostname
        if host not in {"127.0.0.1", "::1", "localhost"}:
            raise HTTPException(403, "Local hostname required")

    def provider_or_400():
        try:
            config = settings.load()
            config.validate()
        except Exception:
            raise HTTPException(409, "尚未配置可用的模型 API Key，请先在「模型设置」中填写") from None
        if config.protocol == "codex-exec":
            raise HTTPException(
                409, "当前配置为本机 Codex 登录模式。外部用户请改用 API Key 模式（OpenAI 兼容）。")
        return create_provider(config)

    def snapshot():
        with lock:
            return dict(state)

    @router.get("/rules")
    def rules(request: Request):
        local(request)
        return {"version": extract.PROMPT_VERSION, "method": extract.METHOD,
                "rules": extract.RULES_TEXT,
                "sectors": {k: v for k, v in
                            __import__("wechat_ai_taxonomy", fromlist=["LABELS"]).LABELS.items()},
                "max_body_chars": extract.MAX_BODY_CHARS,
                "daily_call_limit": extract.DAILY_CALL_LIMIT}

    @router.get("/status")
    def status(request: Request):
        local(request)
        extract.ensure_tables(db)
        usage = extract.usage_today(db)
        pending = db.one("""
          SELECT count(*) n FROM articles a
          WHERE a.url LIKE 'https://mp.weixin.qq.com/%%'
            AND length(COALESCE(a.document->>'markdown',''))>=800
            AND EXISTS (SELECT 1 FROM wechat_agent_business.article_memberships m
                        WHERE m.article_id=a.id AND m.agent_id='investment')
            AND NOT EXISTS (SELECT 1 FROM wechat_agent_business.ai_article_extractions x
                            WHERE x.article_id=a.id AND x.content_hash=a.content_hash
                              AND x.status IN ('OK','REJECTED'))""")
        covered = db.one("""SELECT count(*) n FROM wechat_agent_business.companies c
          WHERE EXISTS (SELECT 1 FROM wechat_agent_business.company_llm_profiles p
                        WHERE p.company_id=c.company_id
                          AND p.profile->>'source_scope'='AI_ARTICLE_EXTRACT')""")
        try:
            config = settings.load()
            protocol = config.protocol
            ready = protocol != "codex-exec" and bool(config.api_key) and bool(config.model)
            model = config.model
            provider = config.provider
        except Exception:
            protocol, ready, model, provider = None, False, None, None
        return {"ready": ready, "protocol": protocol, "model": model, "provider": provider,
                "daily_call_limit": extract.DAILY_CALL_LIMIT,
                "today": usage, "pending_articles": pending["n"],
                "ai_covered_companies": covered["n"],
                "job": snapshot(),
                "auto": auto.snapshot(),
                "recent": db.rows("""SELECT article_id,status,error_code,companies_written,
                    model_name,created_at FROM wechat_agent_business.ai_article_extractions
                    ORDER BY created_at DESC LIMIT 12""")}

    @router.get("/auto")
    def auto_status(request: Request):
        local(request)
        return auto.snapshot()

    @router.post("/auto")
    def auto_switch(request: Request, payload: dict | None = None):
        local(request)
        body = payload or {}
        if "enabled" not in body:
            raise HTTPException(422, "缺少 enabled 开关值")
        enabled = bool(body["enabled"])
        if enabled and auto.provider_ready() is None:
            raise HTTPException(
                409, "请先在「模型设置」保存可用的 API Key（不能是本机 Codex 登录模式）")
        values = auto.write_config(enabled, body.get("batch"))
        return {**auto.snapshot(), **values}

    @router.get("/preview")
    def preview(request: Request, limit: int = 3):
        local(request)
        if not 1 <= limit <= 10:
            raise HTTPException(422, "limit 需在 1—10 之间")
        provider = provider_or_400()
        report = extract.run_batch(db, provider, settings, limit=limit, dry_run=True)
        return report

    @router.post("/run")
    def run(request: Request, payload: dict | None = None):
        local(request)
        body = payload or {}
        try:
            limit = int(body.get("limit") or 10)
        except (TypeError, ValueError):
            raise HTTPException(422, "limit 无效") from None
        if not 1 <= limit <= 50:
            raise HTTPException(422, "单次最多处理 50 篇")
        provider = provider_or_400()
        with lock:
            if state["running"]:
                raise HTTPException(409, "已有提取任务在运行")
            state.update(running=True, started_at=time.time(), error=None)
        def worker():
            try:
                report = extract.run_batch(db, provider, settings, limit=limit)
                with lock:
                    state.update(running=False, last=report)
            except Exception as exc:
                with lock:
                    state.update(running=False, error=f"{type(exc).__name__}: {str(exc)[:300]}")
        threading.Thread(target=worker, daemon=True).start()
        return {"started": True, "limit": limit, "rules_version": extract.PROMPT_VERSION}

    @router.post("/test")
    def test(request: Request):
        local(request)
        provider = provider_or_400()
        article = db.one("""
          SELECT a.id,a.title,a.publisher,a.url,a.content_hash,a.published_at,
                 a.integrity_status,a.document->>'markdown' AS body
          FROM articles a WHERE a.url LIKE 'https://mp.weixin.qq.com/%%'
            AND length(COALESCE(a.document->>'markdown',''))>=800
          ORDER BY a.published_at DESC NULLS LAST LIMIT 1""")
        if not article:
            raise HTTPException(404, "库中没有可用于测试的文章")
        try:
            response = extract.extract_one(provider, article)
        except ProviderError as exc:
            raise HTTPException(502, f"模型调用失败：{exc}") from None
        cleaned = extract.validate(article, response["result"])
        return {"ok": True, "model_info": response["model_info"],
                "usage": response.get("usage"), "sample_article": article["title"],
                "companies": cleaned["companies"], "rejected": cleaned["rejected"]}

    return router
