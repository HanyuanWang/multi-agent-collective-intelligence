"""Independent persistent preliminary-reading CLI; no model/provider calls."""
import argparse
from datetime import date
import gzip
import hashlib
import json
import math
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
PROJECT = Path(os.environ.get("RT_PROJECT_ROOT", str(ROOT)))
sys.path[:0] = [str(PROJECT / ".vendor"), str(PROJECT.parent / ".local-deps"), str(PROJECT)]
from dotenv import dotenv_values
# Only the explicitly identified project's private configuration is consulted.
settings = dotenv_values(PROJECT / ".env")
for key in ("RT_DATABASE_URL", "RT_DATA_DIR", "RT_RAW_DIR", "RT_WORK_DIR"):
    if settings.get(key):
        os.environ[key] = settings[key]
import rt_agent
rt_agent.__path__.insert(0, str(ROOT / "rt_agent"))
from rt_agent import store, preanalysis


def emit(value):
    print(json.dumps(value, ensure_ascii=False, default=str), flush=True)


def load_manifest(path):
    def select(item):
        eligibility = item.get("eligibility") or {}
        pending = eligibility.get("status") == "qualification_pending" and eligibility.get("lane") in ("author_reported_journal", "author_reported_conference", "journal_metric_pending")
        if not item.get("candidate_id") or not (item.get("eligible") is True or eligibility.get("status") == "confirmed" or pending):
            raise ValueError("manifest_requires_explicitly_confirmed_candidates")
        eligibility = dict(eligibility)
        for name in ("eligibility_reasons", "publication_assessment", "ai_evidence", "date_evidence", "source_evidence", "scope_status", "date_lower_bound", "date_upper_bound"):
            if item.get(name) is not None:
                eligibility[name] = item[name]
        return {"candidate_id": item["candidate_id"], "metadata_version_id": item.get("metadata_version_id") or item.get("current_metadata_version"), "eligibility": eligibility}
    opener = gzip.open if path.suffix == ".gz" else open
    if ".jsonl" in path.suffixes:
        with opener(path, "rt", encoding="utf-8-sig") as stream:
            items = [select(json.loads(line)) for line in stream if line.strip()]
    else:
        with opener(path, "rt", encoding="utf-8-sig") as stream:
            value = json.load(stream)
        values = value["items"] if isinstance(value, dict) else value
        if not isinstance(values, list):
            raise ValueError("manifest_items_must_be_list")
        items = [select(item) for item in values]
    with path.open("rb") as stream:
        checksum = hashlib.file_digest(stream, "sha256").hexdigest()
    confirmed = sum((i.get("eligibility") or {}).get("status") == "confirmed" for i in items)
    return items, {"path": str(path.resolve()), "sha256": checksum,
                   "items": len(items), "confirmed_items": confirmed, "qualification_pending_items": len(items)-confirmed}


def build_scope(items, start="2024-11-03", end="2026-11-02", label=None,
                jif_min=None, jif_max=None, jif_max_exclusive=False, include_conferences=None):
    """Describe the manifest's intended cohort; this does not verify a JIF.

    Eligibility and official metric evidence remain pinned per manifest item.
    Defaults preserve the prior plan command's exact scope/idempotency key.
    """
    if date.fromisoformat(start) > date.fromisoformat(end):
        raise ValueError("target_start_must_not_follow_end")
    scope = {"target_start": start, "target_end": end,
        "lanes": sorted({(item.get("eligibility") or {}).get("lane", "unclassified") for item in items}),
        "selection": "explicit_manifest_eligibility_confirmed_and_pending_separate"}
    if label is not None:
        if not label.strip() or len(label) > 240:
            raise ValueError("label_requires_1_to_240_characters")
        scope["label"] = label.strip()
    for name, value in (("jif_min", jif_min), ("jif_max", jif_max)):
        if value is not None:
            if not math.isfinite(value) or value < 0:
                raise ValueError("jif_bounds_require_finite_nonnegative_values")
            scope[name] = value
    if jif_min is not None and jif_max is not None:
        if jif_min > jif_max or (jif_min == jif_max and jif_max_exclusive):
            raise ValueError("jif_interval_must_not_be_empty")
    if jif_max_exclusive and jif_max is None:
        raise ValueError("jif_max_exclusive_requires_jif_max")
    if jif_max is not None:
        scope["jif_max_exclusive"] = bool(jif_max_exclusive)
    if jif_min is not None or jif_max is not None:
        scope["no_paid_models"] = True
        scope["include_conferences"] = bool(include_conferences)
    elif include_conferences is not None:
        scope["include_conferences"] = include_conferences
    return scope


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["migrate", "plan", "run", "status", "batches", "retry", "export", "missing"])
    parser.add_argument("--manifest", type=Path)
    parser.add_argument("--batch-id")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--include-missing", action="store_true")
    parser.add_argument("--label", help="Human-readable cohort label, not a qualification approval")
    parser.add_argument("--target-start", default="2024-11-03")
    parser.add_argument("--target-end", default="2026-11-02")
    parser.add_argument("--jif-min", type=float)
    parser.add_argument("--jif-max", type=float)
    parser.add_argument("--jif-max-exclusive", action="store_true")
    conference_flags = parser.add_mutually_exclusive_group()
    conference_flags.add_argument("--include-conferences", dest="include_conferences", action="store_true", default=None)
    conference_flags.add_argument("--no-conferences", dest="include_conferences", action="store_false")
    args = parser.parse_args()
    if args.action == "migrate":
        # Apply this additive migration alone, under the existing migration lock.
        with store.connection() as conn:
            conn.execute("SELECT pg_advisory_xact_lock(18780001)")
            for name in ("030_preanalysis.sql", "031_preanalysis_dispatch_index.sql", "032_preanalysis_material_supplements.sql", "034_preanalysis_parallel_dispatch.sql", "035_preanalysis_read_summaries.sql"):
                if not conn.execute("SELECT 1 FROM schema_migrations WHERE version=%s", (name,)).fetchone():
                    conn.execute((ROOT / "migrations" / name).read_text("utf-8-sig"))
                    conn.execute("INSERT INTO schema_migrations(version) VALUES(%s)", (name,))
        emit({"migrations": ["030_preanalysis.sql", "031_preanalysis_dispatch_index.sql", "032_preanalysis_material_supplements.sql"], "additive": True, "external_model_calls": 0})
    elif args.action == "plan":
        if not args.manifest:
            parser.error("plan requires --manifest")
        items, manifest = load_manifest(args.manifest)
        try:
            scope = build_scope(items, args.target_start, args.target_end, args.label,
                                args.jif_min, args.jif_max, args.jif_max_exclusive, args.include_conferences)
        except ValueError as exc:
            parser.error(str(exc))
        emit(preanalysis.create_batch(items, scope, manifest))
    elif args.action == "status":
        emit(preanalysis.status(args.batch_id))
    elif args.action == "batches":
        emit(preanalysis.list_batches())
    else:
        if not args.batch_id:
            parser.error(args.action + " requires --batch-id")
        if args.action == "run":
            emit(preanalysis.run(args.batch_id, progress=emit))
        elif args.action == "missing":
            rows = preanalysis.source_missing_items(args.batch_id)
            if args.output:
                with args.output.open("x", encoding="utf-8") as stream:
                    json.dump(rows, stream, ensure_ascii=False, default=str, indent=2)
                emit({"output": str(args.output), "source_missing_items": len(rows)})
            else:
                emit(rows)
        elif args.action == "retry":
            emit(preanalysis.retry(args.batch_id, include_missing=args.include_missing))
        elif args.action == "export":
            if not args.output:
                parser.error("export requires --output")
            args.output.parent.mkdir(parents=True, exist_ok=True)
            opener = gzip.open if args.output.suffix == ".gz" else open
            with opener(args.output, "xt", encoding="utf-8") as stream:
                with store.connection() as conn:
                    with conn.cursor(name="preanalysis_export") as cursor:
                        cursor.execute("""SELECT r.*,i.batch_id,i.eligibility FROM preanalysis_records r
                            JOIN preanalysis_task_state s ON s.record_id=r.id
                            JOIN preanalysis_batch_items i ON i.id=s.item_id WHERE i.batch_id=%s
                            ORDER BY r.candidate_id""", (args.batch_id,))
                        count = 0
                        for record in cursor:
                            stream.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")
                            count += 1
            emit({"export": str(args.output.resolve()), "records": count,
                  "sha256": hashlib.sha256(args.output.read_bytes()).hexdigest()})


if __name__ == "__main__":
    main()
