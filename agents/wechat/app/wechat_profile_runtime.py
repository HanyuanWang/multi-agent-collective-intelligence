"""Investment-only admission and bounded extraction loop."""
import logging
import json
from pathlib import Path
import os
import threading

from wechat_profile_queue import enqueue_company
from wechat_profile_settings import ProviderSettings
from wechat_llm_provider import create_provider
from wechat_profile_worker import process_batch

LOG = logging.getLogger(__name__)

# 自动模式：文章入库后持续补做结构化提取，用每日额度而不是一次性人工触发。
# 额度按订阅调用次数计（codex-exec 走订阅），默认保守值可被环境变量覆盖。
DAILY_CALLS = max(1, int(os.getenv("WECHAT_PROFILE_DAILY_CALLS", "120")))
DAILY_TOKENS = max(1000, int(os.getenv("WECHAT_PROFILE_DAILY_TOKENS", "3000000")))
AUTO_BATCH = min(20, max(1, int(os.getenv("WECHAT_PROFILE_AUTO_BATCH", "3"))))


class ProfileRuntime:
    def __init__(self, database, settings_directory, interval=300):
        self.database = database
        self.settings = ProviderSettings(settings_directory)
        self.execution_file = Path(settings_directory) / "profile-runtime.json"
        self.request_file = Path(settings_directory) / "profile-run-once.json"
        self.interval = max(30, interval)
        self.stop_event = threading.Event()
        self.thread = None

    def admit(self, config):
        cursor = ""
        while not self.stop_event.is_set():
            with self.database.connection() as connection:
                rows = connection.execute(
                    """SELECT company_id,standard_name FROM wechat_agent_business.companies
                       WHERE company_id>%s ORDER BY company_id LIMIT 20""", (cursor,)
                ).fetchall()
                for company in rows:
                    enqueue_company(connection, company, config)
            if not rows:
                return
            cursor = rows[-1]["company_id"]

    def cycle(self):
        config = self.settings.load()
        config.validate()
        self.admit(config)
        # Persistent opt-in allows the website worker to survive a normal restart.
        if not self.request_file.exists() or self.stop_event.is_set():
            if self.stop_event.is_set():
                return
            self.auto_cycle(config)
            return
        execution = json.loads(self.request_file.read_text(encoding="utf-8"))
        # Consume the one-shot request before execution; restarts cannot repeat it.
        consumed = self.request_file.with_suffix(".running")
        self.request_file.replace(consumed)
        if self.stop_event.is_set():
            consumed.replace(self.request_file)
            return
        allowed = execution.get("allowed_protocols", [config.protocol])
        if config.protocol not in allowed:
            LOG.error("Company profile protocol is not enabled for automatic execution")
            return
        token_limit = int(execution.get("token_limit", os.getenv("WECHAT_PROFILE_TOKEN_LIMIT", "0")))
        call_limit = int(execution.get("call_limit", os.getenv("WECHAT_PROFILE_CALL_LIMIT", "0")))
        if min(token_limit, call_limit) <= 0:
            raise ValueError("INVALID_PROFILE_EXECUTION_BUDGET")
        try:
            process_batch(self.database, create_provider(config), token_limit, call_limit,
                          execution.get("batch_size", 20))
        except Exception:
            consumed.replace(self.request_file)
            raise
        consumed.unlink(missing_ok=True)

    def usage_window(self, provider):
        """Cumulative and same-day usage, using the same token semantics as the budget guard."""
        tokens = ("CASE WHEN status='LOCAL_VALIDATION' THEN 0 "
                  "WHEN input_tokens IS NOT NULL AND output_tokens IS NOT NULL THEN input_tokens+output_tokens "
                  "ELSE reserved_tokens END")
        with self.database.connection() as connection:
            return connection.execute(
                f"""SELECT count(*) FILTER(WHERE status<>'LOCAL_VALIDATION') calls,
                       COALESCE(sum({tokens}),0) tokens,
                       count(*) FILTER(WHERE status<>'LOCAL_VALIDATION'
                           AND started_at>=date_trunc('day',now())) today_calls,
                       COALESCE(sum({tokens}) FILTER(WHERE started_at>=date_trunc('day',now())),0) today_tokens,
                       count(*) FILTER(WHERE status='RECEIVED'
                           AND started_at>=now()-interval '1 hour') hour_ok,
                       count(*) FILTER(WHERE status='FAILED'
                           AND started_at>=now()-interval '1 hour') hour_failed
                    FROM wechat_agent_business.llm_profile_calls WHERE provider=%s""",
                (provider,),
            ).fetchone()

    def auto_cycle(self, config):
        """Unattended top-up: the daily budget is the only brake, no manual request file needed."""
        window = self.usage_window(config.provider)
        # 熔断：最近一小时连续失败且没有任何成功，说明套餐额度或网络不通。
        # 继续跑只会把排队作业一条条刷成失败态，停一小时再探。
        if int(window["hour_failed"] or 0) >= 3 and int(window["hour_ok"] or 0) == 0:
            LOG.warning("Company profile auto cycle paused: provider failing (%s failures in 1h)",
                        window["hour_failed"])
            return
        calls_left = DAILY_CALLS - int(window["today_calls"] or 0)
        tokens_left = DAILY_TOKENS - int(window["today_tokens"] or 0)
        if calls_left <= 0 or tokens_left <= 0:
            return
        # The guard compares against lifetime totals, so shift the ceiling by today's remainder.
        call_limit = int(window["calls"] or 0) + calls_left
        token_limit = int(window["tokens"] or 0) + tokens_left
        results = process_batch(self.database, create_provider(config), token_limit,
                               call_limit, min(AUTO_BATCH, calls_left))
        published = sum(1 for item in results if item.get("status") == "COMPLETED")
        if published:
            LOG.info("Company profile auto cycle published %s profiles", published)

    def run(self):
        while not self.stop_event.is_set():
            try:
                self.cycle()
            except Exception as exc:
                # Never log provider payloads, credentials, or source bodies.
                LOG.error("Company profile cycle failed (%s)", type(exc).__name__)
            self.stop_event.wait(self.interval)

    def start(self):
        if self.thread and self.thread.is_alive():
            return
        self.stop_event.clear()
        self.thread = threading.Thread(target=self.run, name="investment-company-profiles", daemon=True)
        self.thread.start()

    def stop(self):
        self.stop_event.set()
        if self.thread:
            self.thread.join(timeout=5)
