"""Operator entry point; importing this module never starts collection or model calls."""
import argparse
import json
import sys
from pathlib import Path


def main(argv=None):
    parser = argparse.ArgumentParser(description="WeChat company profile backfill")
    parser.add_argument("command", choices=("enqueue", "enqueue-excerpt-reviews", "run-batch", "run-excerpt-batch", "status", "resume-budget", "enable-runtime", "disable-runtime", "review-classifications"))
    parser.add_argument("--settings-dir", type=Path, required=True)
    parser.add_argument("--batch-size", type=int, default=20, choices=range(1, 21))
    parser.add_argument("--token-limit", type=int)
    parser.add_argument("--call-limit", type=int)
    parser.add_argument("--company-id", action="append", default=[],
                        help="Limit classification/excerpt review to these company IDs; repeat as needed")
    args = parser.parse_args(argv)
    if args.command in {"run-batch", "run-excerpt-batch", "resume-budget"} and (
            args.token_limit is None or args.call_limit is None
            or args.token_limit <= 0 or args.call_limit <= 0):
        parser.error("positive --token-limit and --call-limit are required")
    if args.command == "run-excerpt-batch" and not args.company_id:
        parser.error("--company-id is required for run-excerpt-batch")

    project = Path(__file__).resolve().parent.parent
    for dependency in (project / ".local-deps", project / "wechat-intelligence", project):
        if dependency.is_dir() and str(dependency) not in sys.path:
            sys.path.append(str(dependency))
    import wi_db as database
    if args.command == "status":
        with database.connection() as connection:
            jobs = connection.execute(
                "SELECT status,count(*) AS count FROM wechat_agent_business.llm_profile_jobs GROUP BY status"
            ).fetchall()
            calls = connection.execute(
                """SELECT count(*) AS calls,sum(input_tokens) AS input_tokens,
                   sum(output_tokens) AS output_tokens,
                   count(*) FILTER (WHERE input_tokens IS NULL OR output_tokens IS NULL) AS unknown_usage_calls,
                   count(*) FILTER (WHERE actual_cost IS NULL) AS unknown_cost_calls
                   FROM wechat_agent_business.llm_profile_calls"""
            ).fetchone()
            costs = connection.execute(
                """SELECT cost_currency,sum(actual_cost) AS reported_cost
                   FROM wechat_agent_business.llm_profile_calls
                   WHERE actual_cost IS NOT NULL GROUP BY cost_currency"""
            ).fetchall()
        result = {"jobs": jobs, "usage": calls, "reported_costs_by_currency": costs}
    else:
        from wechat_profile_settings import ProviderSettings
        from wechat_profile_queue import enqueue_company, config_fingerprint
        config = ProviderSettings(args.settings_dir).load()
        config.validate()
        if args.command in {"enable-runtime", "disable-runtime"}:
            import os, tempfile
            target = args.settings_dir / "profile-run-once.json"
            args.settings_dir.mkdir(parents=True, exist_ok=True)
            payload = ({"allowed_protocols": [config.protocol], "batch_size": args.batch_size,
                        "token_limit": args.token_limit, "call_limit": args.call_limit}
                       if args.command == "enable-runtime" else {})
            if args.command == "enable-runtime" and (not args.token_limit or not args.call_limit):
                parser.error("positive budgets required to enable runtime")
            fd, temporary = tempfile.mkstemp(dir=args.settings_dir, prefix=".profile-runtime-")
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                json.dump(payload, stream)
            Path(temporary).replace(target)
            result = {"runtime_enabled": args.command == "enable-runtime", "protocol": config.protocol}
        elif args.command == "review-classifications":
            from wechat_profile_review import enqueue_classification_reviews
            with database.connection() as connection:
                count = enqueue_classification_reviews(connection, config, args.company_id or None)
            result = {"review_jobs_enqueued": count}
        elif args.command == "enqueue-excerpt-reviews":
            from wechat_profile_excerpt import enqueue_excerpt_reviews
            with database.connection() as connection:
                result = enqueue_excerpt_reviews(connection, config,
                    company_ids=args.company_id or None, limit=args.batch_size)
        elif args.command == "enqueue":
            # Keyset batches keep transaction size bounded; dedupe makes restarts safe.
            cursor = ""
            counts = {}
            while True:
                with database.connection() as connection:
                    companies = connection.execute(
                        """SELECT company_id,standard_name FROM wechat_agent_business.companies
                           WHERE company_id>%s ORDER BY company_id LIMIT %s""",
                        (cursor, args.batch_size),
                    ).fetchall()
                    for company in companies:
                        status = enqueue_company(connection, company, config)["status"]
                        counts[status] = counts.get(status, 0) + 1
                if not companies:
                    break
                cursor = companies[-1]["company_id"]
            result = {"admission": counts}
        elif args.command == "run-excerpt-batch":
            from wechat_llm_provider import create_provider
            from wechat_profile_batch import run_excerpt_batch
            result = run_excerpt_batch(database, create_provider(config),
                                       args.token_limit, args.call_limit,
                                       args.batch_size, args.company_id)
        elif args.command == "resume-budget":
            with database.connection() as connection:
                rows = connection.execute(
                    """UPDATE wechat_agent_business.llm_profile_jobs
                       SET status='QUEUED',error_code=NULL,next_attempt_at=now(),updated_at=now()
                       WHERE status='BUDGET_PAUSED' AND model_config_hash=%s RETURNING job_id""",
                    (config_fingerprint(config),),
                ).fetchall()
            result = {"resumed": len(rows), "note": "Run a batch with the new cumulative limits; no model call made."}
        else:
            from wechat_llm_provider import create_provider
            from wechat_profile_worker import process_batch
            result = process_batch(database, create_provider(config),
                                   args.token_limit, args.call_limit, args.batch_size)
    print(json.dumps(result, ensure_ascii=False, default=str))
    return result


if __name__ == "__main__":
    main()
