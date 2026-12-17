"""Shared AI extraction contract: rules, preview, test, run, status, auto loop.

Agents provide a delegate implementing:
  - fetch_pending(limit) -> list[dict] with keys id, title, body
  - persist(item, result) -> dict with at least status / companies_written / names
  - count_pending() -> int
  - covered_companies() -> int
  - recent(limit) -> list[dict]
  - daily_state() -> dict(calls, limit) and consume() -> bool
"""
import json
import threading
import time
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request

from .provider import create_provider, ProviderError
from .settings import public_config

RULES_VERSION = "YANXU_AGENT_EXTRACT_V1"
MAX_BODY_CHARS = 12000
DEFAULT_DAILY_LIMIT = 400

SCHEMA = {
    "type": "object",
    "properties": {
        "companies": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "sector": {"type": "string"},
                    "main_business": {"type": "string"},
                    "core_products": {"type": "string"},
                    "financing_round": {"type": "string"},
                    "financing_amount": {"type": "string"},
                    "investors": {"type": "array", "items": {"type": "string"}},
                    "evidence": {"type": "string"},
                },
                "required": ["name", "main_business", "evidence"],
            },
        }
    },
    "required": ["companies"],
}

RULES_TEXT = """内嵌提取规则（服务端直接使用）：
1. 只抽取正文中有明确原文依据的创业企业；标题碎片、叙述句、泛指词不得作为企业名。
2. 每家企业必须给出 evidence：正文中逐字存在的一句原文；找不到就不输出该企业。
3. sector 用一句话写清主赛道；main_business 写清实际业务；没有依据的字段留空，不要编造。
4. 融资轮次/金额/投资方只在正文明确披露时填写，不得从注册资本或推测补齐。
5. 输出 JSON 必须与给定 schema 一致；不确定时宁可返回空 companies。
"""


class DailyBudget:
    def __init__(self, directory, limit=DEFAULT_DAILY_LIMIT):
        self.path = Path(directory) / "ai-extract-daily.json"
        self.limit = limit
        self.lock = threading.Lock()

    def _state(self):
        day = time.strftime("%Y-%m-%d")
        try:
            data = json.loads(self.path.read_text("utf-8"))
            if data.get("day") == day:
                return data
        except (OSError, ValueError):
            pass
        return {"day": day, "calls": 0}

    def state(self):
        with self.lock:
            s = self._state()
            return {"calls": s["calls"], "limit": self.limit}

    def consume(self):
        with self.lock:
            s = self._state()
            if s["calls"] >= self.limit:
                return False
            s["calls"] += 1
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps(s), "utf-8")
            return True


class ExtractionRunner:
    def __init__(self, settings, delegate, directory, *, label="AI 提取"):
        self.settings = settings
        self.delegate = delegate
        self.budget = DailyBudget(directory)
        self.label = label
        self.job = {"running": False, "last": None, "error": None}
        self.auto = {"enabled": False, "batch": 5, "interval": 60}
        self.auto_path = Path(directory) / "ai-extract-auto.json"
        self.lock = threading.Lock()
        self.stop_flag = threading.Event()
        self.thread = None
        self.cycles = 0
        self.last_error = None
        self._load_auto()

    def _load_auto(self):
        try:
            data = json.loads(self.auto_path.read_text("utf-8"))
            self.auto.update({k: data[k] for k in ("enabled", "batch", "interval") if k in data})
        except (OSError, ValueError):
            pass

    def _save_auto(self):
        self.auto_path.parent.mkdir(parents=True, exist_ok=True)
        self.auto_path.write_text(json.dumps(self.auto), "utf-8")

    def set_auto(self, values):
        for k in ("enabled", "batch", "interval"):
            if k in values:
                v = values[k]
                if k == "enabled":
                    v = bool(v)
                else:
                    v = int(v)
                    if not 1 <= v <= 100:
                        raise ValueError("INVALID_AUTO_SETTING")
                self.auto[k] = v
        self._save_auto()
        if self.auto["enabled"] and not (self.thread and self.thread.is_alive()):
            self.start_auto()
        return dict(self.auto)

    def start_auto(self):
        if self.thread and self.thread.is_alive():
            return
        self.stop_flag.clear()
        self.thread = threading.Thread(target=self._loop, name=self.label + "-auto", daemon=True)
        self.thread.start()

    def stop_auto(self):
        self.stop_flag.set()

    def _loop(self):
        while not self.stop_flag.wait(self.auto["interval"]):
            if not self.auto["enabled"]:
                continue
            if self.job["running"]:
                continue
            try:
                config = self.settings.load()
                if not config.api_key:
                    continue
                self.run(self.auto["batch"])
                self.cycles += 1
                self.last_error = None
            except Exception as exc:
                self.last_error = str(exc)[:200]

    def _messages(self, item):
        body = (item.get("body") or "")[:MAX_BODY_CHARS]
        return [{"role": "user", "content":
                 "标题：" + (item.get("title") or "") + "\n正文：\n" + body}]

    def run(self, limit, dry_run=False):
        with self.lock:
            if self.job["running"]:
                raise HTTPException(409, "已有提取任务在运行")
            self.job.update(running=True, last=None, error=None)
        processed = []
        try:
            config = self.settings.load()
            config.validate()
            provider = create_provider(config)
            items = self.delegate.fetch_pending(limit)
            for item in items:
                if not self.budget.consume():
                    break
                if dry_run:
                    out = provider.generate_structured(self._messages(item), SCHEMA)
                    companies = out["result"].get("companies", [])
                    record = {"article_id": item.get("id"), "title": item.get("title"),
                              "status": "PREVIEW", "names": [c.get("name", "") for c in companies],
                              "companies": companies, "seconds": 0}
                else:
                    out = provider.generate_structured(self._messages(item), SCHEMA)
                    companies = out["result"].get("companies", [])
                    record = self.delegate.persist(item, companies)
                    record.setdefault("article_id", item.get("id"))
                    record.setdefault("title", item.get("title"))
                    record.setdefault("names", [c.get("name", "") for c in companies])
                processed.append(record)
            report = {"processed": processed, "remaining_today":
                      self.budget.state()["limit"] - self.budget.state()["calls"]}
            self.job["last"] = {**report, "finished_recently": True}
            return report
        except ProviderError as exc:
            self.job["error"] = str(exc)
            raise HTTPException(502, "模型调用失败：" + str(exc)) from None
        except HTTPException:
            raise
        except Exception as exc:
            self.job["error"] = str(exc)[:200]
            raise HTTPException(500, "提取失败：" + str(exc)[:200]) from None
        finally:
            self.job["running"] = False

    def status(self):
        config = None
        try:
            config = self.settings.load()
        except ValueError:
            pass
        ready = bool(config and config.api_key)
        return {
            "ready": ready,
            "provider": config.provider if config else "",
            "model": config.model if config else "",
            "protocol": config.protocol if config else "",
            "daily_call_limit": self.budget.limit,
            "today": self.budget.state(),
            "pending_articles": self.delegate.count_pending(),
            "ai_covered_companies": self.delegate.covered_companies(),
            "recent": self.delegate.recent(20),
            "job": self.job,
            "auto": {"enabled": self.auto["enabled"], "alive": bool(self.thread and self.thread.is_alive()),
                     "batch": self.auto["batch"], "interval_seconds": self.auto["interval"],
                     "cycles": self.cycles, "last_error": self.last_error,
                     "provider_ready": ready},
        }


def build_router(settings, delegate, directory, *, prefix="/api/ai-extract", label="AI 提取"):
    runner = ExtractionRunner(settings, delegate, directory, label=label)
    router = APIRouter(prefix=prefix)

    def local_request(request):
        if not request.client or request.client.host not in {"127.0.0.1", "::1"}:
            raise HTTPException(403, "仅供本机访问")

    @router.get("/status")
    def status(request: Request):
        local_request(request)
        return runner.status()

    @router.get("/rules")
    def rules(request: Request):
        local_request(request)
        return {"version": RULES_VERSION, "rules": RULES_TEXT,
                "schema": SCHEMA, "max_body_chars": MAX_BODY_CHARS,
                "daily_call_limit": runner.budget.limit}

    @router.post("/test")
    def test(request: Request):
        local_request(request)
        try:
            config = settings.load()
            config.validate()
            provider = create_provider(config)
            out = provider.generate_structured(
                [{"role": "user", "content": "请返回 companies 为空数组的 JSON。"}], SCHEMA)
            return {"ok": True, "model_info": out["model_info"], "result": out["result"]}
        except Exception as exc:
            raise HTTPException(502, str(exc)[:200]) from None

    @router.post("/preview")
    def preview(request: Request, limit: int = 3):
        local_request(request)
        return runner.run(max(1, min(limit, 5)), dry_run=True)

    @router.post("/run")
    async def run(request: Request):
        local_request(request)
        try:
            data = await request.json()
            limit = int(data.get("limit", 10))
        except Exception:
            limit = 10
        runner.run(max(1, min(limit, 50)))
        return {"ok": True}

    @router.get("/auto")
    def auto_status(request: Request):
        local_request(request)
        return {**runner.status()["auto"], "enabled_setting": runner.auto["enabled"]}

    @router.post("/auto")
    async def auto_set(request: Request):
        local_request(request)
        config = settings.load()
        data = await request.json()
        if data.get("enabled") and not config.api_key:
            raise HTTPException(409, "请先配置 API Key 再开启自动提取")
        return runner.set_auto(data)

    router.auto_runner = runner
    return router
