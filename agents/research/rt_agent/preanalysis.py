"""Durable, source-pinned preliminary reading without any inference provider.

Records, manifests, eligibility and events are immutable. Only dispatch leases
are updated. This module never writes artifacts, technical findings or the old
technical-analysis queue, and never calls a model or executes research code.
"""
from __future__ import annotations

import hashlib
from collections import defaultdict
from contextlib import contextmanager
from concurrent.futures import ThreadPoolExecutor, wait
import json
import os
from pathlib import Path
import re
import time
from urllib.parse import urlsplit

from psycopg.types.json import Jsonb

from . import store
from .storage_paths import stored_path

VERSION = "source-sentence-preanalysis-1.1"
FIELDS = {
    "research_problem": ("研究问题与背景", r"\b(?:challenge|problem|gap|difficult|limitation|limited|struggle|bottleneck|unclear|lack|need|aim|investigat|understand|question|explor)\w*\b|研究问题|挑战|难以|不足|缺乏"),
    "method": ("方法与研究设计", r"\b(?:we|this (?:paper|work|study))\s+(?:(?:here|also|further|first)\s+)?(?:propos|introduc|present|develop|design|analy[sz]|evaluat|construct|train|investigat|formulat|build|use|study|examin|conduct|collect|demonstrat|explor)\w*\b|\b(?:our (?:method|approach|framework)|framework (?:that|for)|method (?:that|for))\b|我们提出|本文提出|方法|框架"),
    "author_reported_results": ("作者报告结果", r"\b(?:results? (?:show|demonstrat|indicat|suggest|reveal)|we (?:find|show|demonstrat)|outperform|achiev|improv|reduc|surpass|experiments? (?:show|demonstrat)|evaluation (?:show|demonstrat)|analysis (?:show|reveal)|attain|yield|accuracy|success rate|state.of.the.art)\w*\b|结果表明|实验表明|优于|提升|降低|达到"),
    "limitation_clues": ("局限线索（作用对象待核对）", r"\b(?:limitation|limited to|cannot|unable to|fails? to|failure case|future work|we acknowledge|not yet|remains? (?:unclear|challenging|open)|underexplored)\b|局限|尚未|未来工作|不能"),
}


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, default=str,
                                    separators=(",", ":")).encode("utf-8")).hexdigest()


@contextmanager
def transaction(existing=None):
    if existing is None:
        with store.connection() as conn:
            yield conn
    else:
        with existing.transaction():
            yield existing


def advisory_identity(base):
    # A retained synthetic schema must never compete with a production runner.
    schema = os.getenv("RT_TEST_SCHEMA", "")
    return base if not schema else base + 1000000000 + int(hashlib.sha256(schema.encode()).hexdigest()[:7], 16)


def sentence_spans(text):
    """Return untouched sentence spans; decimals and common abbreviations survive."""
    start = 0
    for match in re.finditer(r"[.!?。！？](?:[\"'’”)]*)\s+|\n\s*\n", text):
        before = text[start:match.end()].strip()
        if re.search(r"\b(?:e\.g|i\.e|et al|vs|Dr|Mr|Fig|Eq|Sec)\.$", before, re.I):
            continue
        end = match.start() + len(match.group(0).rstrip())
        while start < end and text[start].isspace():
            start += 1
        if end > start:
            yield start, end, text[start:end]
        start = match.end()
    while start < len(text) and text[start].isspace():
        start += 1
    end = len(text.rstrip())
    if end > start:
        yield start, end, text[start:end]


def snapshot(candidate, metadata_version=None, artifact_version=None, prefer_acquired_sections=True, supplement=None):
    """Prefer complete hash-verified acquired text; otherwise a real abstract.

    Material and metadata versions stay separate. Findings use only one selected
    material, never combine a newer metadata abstract with an older paper body.
    """
    version = metadata_version or {}
    metadata = version.get("metadata") or candidate.get("metadata") or {}
    abstract = metadata.get("abstract")
    if not isinstance(abstract, str):
        abstract = None
    base = {"candidate_id": candidate["id"], "candidate_key": candidate["candidate_key"],
            "title": candidate["title"], "canonical_url": candidate["canonical_url"],
            "metadata_version_id": version.get("id") or candidate.get("current_metadata_version"),
            "metadata_hash": version.get("metadata_hash") or digest(metadata),
            "version": metadata.get("version") or metadata.get("source_version") or version.get("version_label"),
            "metadata_source_version": metadata.get("version") or metadata.get("source_version") or version.get("version_label"),
            "source_url": metadata.get("source_url") or version.get("source_url") or candidate["canonical_url"],
            "source_locator": metadata.get("abstract_source_locator") or metadata.get("metadata_locator") or {"type": "candidate_metadata", "field": "abstract"},
            "raw_sha256": metadata.get("raw_sha256") or metadata.get("raw_record_sha256"),
            "raw_path": metadata.get("raw_path"),
            "artifact_version_id": None, "sections": [],
            "links": metadata.get("links") or [], "source_mode": None, "source_selection_notes": []}
    document = (artifact_version or {}).get("document") or {}
    coverage = document.get("coverage") or {}
    eligible_body = bool(prefer_acquired_sections and document.get("content_status") == "fulltext_acquired"
                         and document.get("sections") and not coverage.get("truncated")
                         and not coverage.get("empty_or_unreadable_pages")
                         and not coverage.get("unreadable_code_listings"))
    if eligible_body:
        raw = document.get("raw_path")
        try:
            from . import acquisition
            path = stored_path(raw or "")
            verified = bool(raw and acquisition.allowed_raw_path(path) and path.is_file()
                and hashlib.sha256(path.read_bytes()).hexdigest() == artifact_version["raw_sha256"])
        except (OSError, ValueError):
            verified = False
        if verified:
            base.update(source_mode="acquired_sections", sections=document["sections"],
                artifact_version_id=artifact_version["id"], source_url=document["source_url"],
                source_locator={"type": "acquired_document", "artifact_version_id": artifact_version["id"]},
                raw_sha256=artifact_version["raw_sha256"], raw_path=raw,
                version=document.get("version"), links=document.get("links") or [])
        else:
            base["source_selection_notes"].append("acquired_body_raw_path_or_sha_not_verified_fell_back_to_abstract")
    elif artifact_version:
        base["source_selection_notes"].append("acquired_body_incomplete_or_not_fulltext_fell_back_to_abstract")
    if not base["sections"] and abstract and len(abstract.strip()) >= 80:
        base["source_mode"] = "abstract"
        base["sections"] = [{"heading": "Abstract", "text": abstract,
            "locator": dict(base["source_locator"], metadata_field="abstract")}]
        locator = metadata.get("abstract_source_locator") or {}
        if locator.get("source_url"):
            base["source_url"] = locator["source_url"]
        if locator.get("raw_sha256"):
            base["raw_sha256"] = locator["raw_sha256"]
    if not base["sections"] and supplement:
        if supplement["candidate_id"] != candidate["id"] or supplement["metadata_version_id"] != base["metadata_version_id"]:
            raise ValueError("material_supplement_identity_mismatch")
        from . import acquisition
        path = stored_path(supplement["raw_path"])
        if not acquisition.allowed_raw_path(path) or not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != supplement["raw_sha256"]:
            raise ValueError("material_supplement_integrity_failed")
        supplement_mode = "official_paper_description" if supplement["locator"].get("type") == "official_paper_description" else "abstract"
        base.update(source_mode=supplement_mode, source_url=supplement["source_url"],
            version=supplement["source_version"], raw_path=supplement["raw_path"], raw_sha256=supplement["raw_sha256"],
            material_supplement_id=supplement["id"], source_locator=supplement["locator"], links=[],
            sections=[{"heading": "Official research page description" if supplement_mode == "official_paper_description" else "Abstract", "text": supplement["abstract"],
                "locator": dict(supplement["locator"], material_supplement_id=supplement["id"])}])
        base["source_selection_notes"].append("missing_metadata_abstract_repaired_by_append_only_verified_material")
    if not base["sections"]:
        raise ValueError("real_abstract_or_acquired_text_missing")
    # Full source text, not a truncated generated paraphrase, stays in the record.
    base["material_scope"] = {"acquired_sections": "complete_acquired_text_sentence_scan",
        "official_paper_description": "official_paper_description", "abstract": "abstract_only"}[base["source_mode"]]
    base["material_version"] = base["version"]
    base["text_sha256"] = digest(base["sections"])
    return base


def evidence(source, section_index, start, end, quote):
    section = source["sections"][section_index]
    if section["text"][start:end] != quote:
        raise ValueError("evidence_span_mismatch")
    return {"source_url": source["source_url"], "canonical_url": source["canonical_url"],
            "version": source["version"], "metadata_version_id": source["metadata_version_id"],
            "artifact_version_id": source["artifact_version_id"], "source_sha256": source["text_sha256"],
            "raw_sha256": source["raw_sha256"], "quote": quote,
            "locator": dict(section.get("locator") or {}, section=section.get("heading"),
                            section_index=section_index, char_start=start, char_end=end),
            "verification_status": "exact_pinned_source_substring"}


def analyze(source):
    sentences = [(i, *part) for i, section in enumerate(source["sections"])
                 for part in sentence_spans(section.get("text", ""))]
    if not sentences:
        raise ValueError("source_has_no_readable_sentences")
    fields = {}
    for kind, (label, pattern) in FIELDS.items():
        selected = [part for part in sentences if re.search(pattern, part[3], re.I)]
        # Prefer problem statements before the proposed solution. A generic
        # opening is explicitly labelled background rather than a claimed gap.
        status = "source_sentence_candidates"
        if not selected and kind == "research_problem":
            selected = sentences[:1]
            status = "background_only_problem_not_explicit"
        # Preserve all result sentences in abstracts, including every number,
        # denominator, baseline and condition; acquired bodies are bounded with
        # an explicit coverage note, never silently declared fully read.
        cap = len(selected) if source["source_mode"] in ("abstract", "official_paper_description") else 12
        findings = []
        for index, start, end, quote in selected[:cap]:
            e = evidence(source, index, start, end, quote)
            findings.append({"statement": quote, "evidence": e,
                "claim_type": "author_reported" if kind == "author_reported_results" else "source_sentence_candidate",
                "independently_reproduced": False})
        fields[kind] = {"label": label, "status": status if findings else "not_located_in_available_text",
                        "findings": findings, "matched_sentences": len(selected),
                        "retained_sentences": len(findings)}
    # Keep context once, with each result pointing to the complete pinned
    # abstract/section. This prevents numeric snippets losing their conditions.
    for result in fields["author_reported_results"]["findings"]:
        result["conditions_status"] = "preserved_verbatim_in_sentence_and_pinned_source_not_independently_checked"
        result["context_section_index"] = result["evidence"]["locator"]["section_index"]
    links = []
    seen = set()
    for index, section in enumerate(source["sections"]):
        for match in re.finditer(r"https?://(?:www\.)?(?:github\.com|gitlab\.com|huggingface\.co|modelscope\.cn)/[^\s<>\"{}\\]+", section["text"], re.I):
            url = match.group(0).rstrip(".,;:)]")
            if url in seen:
                continue
            seen.add(url)
            links.append({"url": url, "relationship": "explicit_source_link_not_officiality_verification",
                "evidence": evidence(source, index, match.start(), match.start()+len(url), url)})
    for index, link in enumerate(source.get("links", [])):
        if not isinstance(link, dict):
            continue
        url = link.get("url", "")
        if (urlsplit(url).hostname or "").lower() in {"github.com", "gitlab.com", "huggingface.co", "modelscope.cn"} and url not in seen:
            seen.add(url)
            links.append({"url": url, "relationship": "explicit_metadata_link_not_officiality_verification",
                "evidence": {"source_url": source["source_url"], "version": source["version"],
                    "metadata_version_id": source["metadata_version_id"], "quote": url,
                    "locator": {"type": "pinned_source_snapshot", "field": "links", "index": index},
                    "source_sha256": source["text_sha256"], "verification_status": "exact_pinned_link_value"}})
    gaps = ["规则抽取初读：原文证据句按研究问题、方法、作者报告结果与局限线索整理，尚未完成人工语义审查。",
            "未独立复现实验；结果保留作者原句和数值，实验条件、统计显著性、基线公平性与图表尚待全文核验。",
            "局限线索可能描述领域背景或基线；未将其自动断言为本文方法的固有局限。"]
    gaps.extend(source.get("source_selection_notes") or [])
    if source["source_mode"] == "abstract":
        gaps.append("摘要层初读：仅使用已取得真实摘要，未宣称阅读全文、附录或代码。")
    elif source["source_mode"] == "official_paper_description":
        gaps.append("官方研究页说明初读：材料来自机构官方网站的研究说明，未将其宣称为论文摘要或论文全文；尚未核对论文摘要、全文、附录和代码。")
    else:
        gaps.append("已取得正文的证据句初读：未宣称逐段语义解释或完整方法复核；每字段最多保留12个匹配句。")
    for kind, field in fields.items():
        if not field["findings"]:
            gaps.append(field["label"] + "：可用文本中未可靠定位，需继续阅读原文。")
    if not links:
        gaps.append("可用文本未见明确代码或模型仓库链接；不推断无代码或无开源。")
    return {"analysis_status": "preliminary_complete", "analysis_level": {"abstract": "rule_extractive_abstract", "acquired_sections": "rule_extractive_acquired_text", "official_paper_description": "rule_extractive_official_description"}[source["source_mode"]],
            "display_label": {"abstract": "规则抽取初读 · 摘要层", "acquired_sections": "规则抽取初读 · 已取得正文", "official_paper_description": "规则初读 · 官方研究页说明"}[source["source_mode"]],
            "analyzer_version": VERSION, "fields": fields, "code_links": links,
            "unverified_gaps": gaps, "deep_analysis_complete": False,
            "external_model_calls": 0, "independently_reproduced": False,
            "coverage": {"source_mode": source["source_mode"], "source_sections": len(source["sections"]),
                "source_characters": sum(len(s.get("text", "")) for s in source["sections"]),
                "sentence_spans_scanned": len(sentences), "source_text_retained": True,
                "semantic_review_complete": False, "fulltext_all_chunks_read": False}}


def create_batch(items, scope, manifest):
    """Idempotent immutable plan. items = [{candidate_id, eligibility}]."""
    keyed = {item["candidate_id"]: item for item in items}
    identity = digest([VERSION, scope, manifest, [keyed[key] for key in sorted(keyed)]])
    with store.connection() as conn:
        conn.execute("SELECT pg_advisory_xact_lock(%s)", (advisory_identity(18780301),))
        prior = conn.execute("SELECT id FROM preanalysis_batches WHERE identity_key=%s", (identity,)).fetchone()
        if prior:
            return status(prior["id"])
        batch_id = store.identifier()
        conn.execute("INSERT INTO preanalysis_batches(id,identity_key,analyzer_version,scope,manifest) VALUES(%s,%s,%s,%s,%s)",
                     (batch_id, identity, VERSION, Jsonb(scope), Jsonb(manifest)))
        candidates = {row["id"]: row for row in conn.execute("SELECT id,current_metadata_version FROM research_candidates WHERE id=ANY(%s) AND kind='paper'", (list(keyed),)).fetchall()}
        if set(candidates) != set(keyed):
            raise ValueError("manifest_candidate_missing:" + next(iter(set(keyed)-set(candidates))))
        planned = [(store.identifier(), batch_id, candidate_id,
                    item.get("metadata_version_id") or item.get("current_metadata_version") or candidates[candidate_id]["current_metadata_version"],
                    Jsonb(item.get("eligibility") or {})) for candidate_id, item in keyed.items()]
        with conn.cursor() as cursor:
            with cursor.copy("COPY preanalysis_batch_items(id,batch_id,candidate_id,metadata_version_id,eligibility) FROM STDIN") as stream:
                for row in planned:
                    stream.write_row(row)
            with cursor.copy("COPY preanalysis_task_state(item_id,batch_id) FROM STDIN") as stream:
                for row in planned:
                    stream.write_row((row[0], batch_id))
        conn.execute("INSERT INTO preanalysis_events(batch_id,event_type,details) VALUES(%s,'batch_created',%s)",
                     (batch_id, Jsonb({"items": len(keyed), "scope": scope, "manifest": manifest})))
    return status(batch_id)


def claim(batch_id, owner, existing=None):
    with transaction(existing) as conn:
        row = conn.execute("""WITH selected AS MATERIALIZED (
            SELECT s.item_id,s.attempts FROM preanalysis_task_state s WHERE s.batch_id=%s
            AND s.state IN ('queued','retry_wait') AND s.next_run_at<=now()
            ORDER BY s.item_id FOR UPDATE OF s SKIP LOCKED LIMIT 1)
            SELECT i.*,selected.attempts FROM selected JOIN preanalysis_batch_items i ON i.id=selected.item_id""", (batch_id,)).fetchone()
        if row:
            conn.execute("UPDATE preanalysis_task_state SET state='running',claimed_by=%s,heartbeat=now(),attempts=attempts+1,updated_at=now() WHERE item_id=%s", (owner, row["id"]))
            conn.execute("INSERT INTO preanalysis_events(batch_id,item_id,event_type,details) VALUES(%s,%s,'claimed',%s)",
                         (batch_id, row["id"], Jsonb({"owner": owner, "attempt": row["attempts"] + 1})))
        return row


def process(item, owner, existing=None):
    try:
        with transaction(existing) as conn:
            candidate = conn.execute("SELECT * FROM research_candidates WHERE id=%s", (item["candidate_id"],)).fetchone()
            version = conn.execute("SELECT * FROM candidate_versions WHERE id=%s AND candidate_id=%s", (item["metadata_version_id"], item["candidate_id"])).fetchone() if item["metadata_version_id"] else None
            if item["metadata_version_id"] and not version:
                raise ValueError("pinned_metadata_version_missing")
            artifact = conn.execute("SELECT v.* FROM artifact_versions v JOIN research_artifacts a ON v.id=a.current_version WHERE a.id=%s", (candidate["artifact_id"],)).fetchone() if candidate.get("artifact_id") else None
            supplement = conn.execute("SELECT * FROM preanalysis_material_supplements WHERE candidate_id=%s AND metadata_version_id=%s ORDER BY acquired_at DESC LIMIT 1", (candidate["id"], item["metadata_version_id"])).fetchone()
        source = snapshot(candidate, version, artifact, supplement=supplement)
        source_fingerprint = digest(source)
        with transaction(existing) as conn:
            lock = conn.execute("SELECT state,claimed_by FROM preanalysis_task_state WHERE item_id=%s FOR UPDATE", (item["id"],)).fetchone()
            if lock["state"] != "running" or lock["claimed_by"] != owner:
                raise ValueError("preanalysis_lease_lost")
            record = conn.execute("SELECT id,analysis->>'analysis_level' analysis_level FROM preanalysis_records WHERE candidate_id=%s AND source_fingerprint=%s AND analyzer_version=%s", (candidate["id"], source_fingerprint, VERSION)).fetchone()
            reused = bool(record)
            if not record:
                analysis = analyze(source)
                record = conn.execute("""INSERT INTO preanalysis_records(id,candidate_id,metadata_version_id,artifact_version_id,
                    analyzer_version,source_fingerprint,source_snapshot,analysis) VALUES(%s,%s,%s,%s,%s,%s,%s,%s)
                    ON CONFLICT(candidate_id,source_fingerprint,analyzer_version) DO NOTHING
                    RETURNING id,analysis->>'analysis_level' analysis_level""",
                    (store.identifier(), candidate["id"], source["metadata_version_id"], source["artifact_version_id"], VERSION, source_fingerprint, Jsonb(source), Jsonb(analysis))).fetchone()
                if not record:
                    record = conn.execute("SELECT id,analysis->>'analysis_level' analysis_level FROM preanalysis_records WHERE candidate_id=%s AND source_fingerprint=%s AND analyzer_version=%s", (candidate["id"], source_fingerprint, VERSION)).fetchone()
            conn.execute("UPDATE preanalysis_task_state SET state='completed',record_id=%s,error=NULL,claimed_by=NULL,heartbeat=now(),updated_at=now() WHERE item_id=%s", (record["id"], item["id"]))
            conn.execute("INSERT INTO preanalysis_events(batch_id,item_id,event_type,details) VALUES(%s,%s,'preliminary_persisted',%s)",
                (item["batch_id"], item["id"], Jsonb({"record_id": record["id"], "source_fingerprint": source_fingerprint,
                "checkpoint": "record_and_item_committed_atomically", "analysis_level": record["analysis_level"],
                "reused_existing_pinned_record": reused, "external_model_calls": 0})))
        return "completed"
    except Exception as exc:
        missing = str(exc) == "real_abstract_or_acquired_text_missing"
        attempts = item["attempts"] + 1
        terminal = missing or attempts >= 4 or isinstance(exc, ValueError)
        state = "source_missing" if missing else "failed" if terminal else "retry_wait"
        error = {"code": str(exc)[:180] if isinstance(exc, ValueError) else type(exc).__name__,
                 "attempt": attempts, "source_not_invented": True}
        with transaction(existing) as conn:
            conn.execute("UPDATE preanalysis_task_state SET state=%s,error=%s,claimed_by=NULL,heartbeat=now(),next_run_at=now()+(%s*interval '1 second'),updated_at=now() WHERE item_id=%s AND claimed_by=%s",
                (state, Jsonb(error), min(300, 5*2**attempts), item["id"], owner))
            conn.execute("INSERT INTO preanalysis_events(batch_id,item_id,event_type,details) VALUES(%s,%s,%s,%s)",
                (item["batch_id"], item["id"], state, Jsonb(error)))
        return state


def list_batches(limit=50, offset=0):
    """Bounded directory; never decompress source snapshots or analysis JSON.

    Historical batches remain addressable. Counts describe each batch's own
    task pointers, so one reused evidence record may appear in two cohorts.
    """
    limit = max(1, min(101, int(limit)))
    offset = max(0, int(offset))
    with store.connection() as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        rows = conn.execute("""WITH selected AS MATERIALIZED (
            SELECT id,analyzer_version,scope,created_at FROM preanalysis_batches
            ORDER BY created_at DESC,id DESC LIMIT %s OFFSET %s)
            SELECT b.id,b.analyzer_version,b.scope,b.created_at,count(s.item_id) total,
                count(s.item_id) FILTER (WHERE s.state='completed') records,
                count(s.item_id) FILTER (WHERE s.state IN ('queued','running','retry_wait')) pending,
                count(s.item_id) FILTER (WHERE s.state='source_missing') source_missing,
                count(s.item_id) FILTER (WHERE s.state='failed') failed
            FROM selected b LEFT JOIN preanalysis_task_state s ON s.batch_id=b.id
            GROUP BY b.id,b.analyzer_version,b.scope,b.created_at
            ORDER BY b.created_at DESC,b.id DESC""", (limit, offset)).fetchall()
    for row in rows:
        row["status"] = ("running" if row["pending"] else "completed"
                         if row["records"] == row["total"] else "completed_with_gaps")
    return rows


def status(batch_id=None):
    # One snapshot keeps totals, qualification lanes and material counts coherent
    # while independent dispatchers commit hundreds of papers between requests.
    with store.connection() as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        if batch_id is None:
            latest = conn.execute("SELECT id FROM preanalysis_batches ORDER BY created_at DESC LIMIT 1").fetchone()
            if not latest:
                return {"available": False, "batches": 0, "records": 0}
            batch_id = latest["id"]
        batch = conn.execute("SELECT * FROM preanalysis_batches WHERE id=%s", (batch_id,)).fetchone()
        if not batch:
            return None
        summaries = conn.execute("""SELECT state,qualification,lane,analysis_level,count(*) n
            FROM preanalysis_task_state WHERE batch_id=%s GROUP BY 1,2,3,4
            ORDER BY 1,2,3,4""", (batch_id,)).fetchall()
    states = defaultdict(int)
    grouped_qualification = defaultdict(int)
    grouped_material = defaultdict(int)
    for row in summaries:
        states[row["state"]] += row["n"]
        grouped_qualification[(row["qualification"], row["lane"], row["state"])] += row["n"]
        if row["state"] == "completed" and row["analysis_level"]:
            grouped_material[row["analysis_level"]] += row["n"]
    states = dict(states)
    qualification = [{"qualification": key[0], "lane": key[1], "state": key[2], "n": value}
                     for key, value in sorted(grouped_qualification.items())]
    material_counts = [{"analysis_level": key, "n": value} for key, value in sorted(grouped_material.items())]
    total = sum(states.values())
    pending = sum(states.get(key, 0) for key in ("queued", "running", "retry_wait"))
    return {"available": True, "batch": batch, "total": total, "states": states,
            "pending": pending, "terminal": pending == 0,
            "status": "completed" if pending == 0 and states.get("completed", 0) == total else "completed_with_gaps" if pending == 0 else "running",
            "records": states.get("completed", 0), "qualification_counts": qualification,
            "material_counts": material_counts,
            "confirmed_completed": sum(r["n"] for r in qualification if r["qualification"] == "confirmed" and r["state"] == "completed"),
            "qualification_pending_completed": sum(r["n"] for r in qualification if r["qualification"] != "confirmed" and r["state"] == "completed"),
            "external_model_calls": 0, "deep_analysis_complete": False}


def detail(candidate_id, batch_id=None, include_history=False):
    if include_history:
        return store.rows("SELECT * FROM preanalysis_records WHERE candidate_id=%s ORDER BY created_at DESC", (candidate_id,))
    if batch_id is None:
        latest = store.one("SELECT id FROM preanalysis_batches ORDER BY created_at DESC LIMIT 1")
        if not latest:
            return []
        batch_id = latest["id"]
    return store.rows("""WITH selected AS MATERIALIZED (
        SELECT i.id,i.batch_id,s.record_id FROM preanalysis_batch_items i
        JOIN preanalysis_task_state s ON s.item_id=i.id
        WHERE i.batch_id=%s AND i.candidate_id=%s AND s.state='completed')
        SELECT r.*,selected.batch_id,i.eligibility FROM selected
        JOIN preanalysis_records r ON r.id=selected.record_id
        JOIN preanalysis_batch_items i ON i.id=selected.id""", (batch_id, candidate_id))


def source_missing_items(batch_id):
    return store.rows("""SELECT i.id item_id,i.candidate_id,i.metadata_version_id,c.title,c.canonical_url,
        v.source_url,v.version_label,v.metadata->>'doi' doi,v.metadata->>'arxiv_id' arxiv_id,
        v.metadata->>'html_url' html_url,v.metadata->>'abstract' existing_abstract,
        v.metadata->'links' source_links,i.eligibility,s.error FROM preanalysis_batch_items i
        JOIN preanalysis_task_state s ON s.item_id=i.id JOIN research_candidates c ON c.id=i.candidate_id
        LEFT JOIN candidate_versions v ON v.id=i.metadata_version_id
        WHERE i.batch_id=%s AND s.state='source_missing' ORDER BY c.title""", (batch_id,))


def add_material_supplement(candidate_id, metadata_version_id, abstract, source_url, source_version,
                            locator, raw_path, raw_sha256):
    """Pin a verified public abstract repair. No acquisition/provider call here.

    The raw HTML/XML asset must already exist within this project's raw store;
    the abstract must match its normalized rendered text. An exact provenance
    locator and declared source version are required. Older CVs remain intact.
    """
    from . import acquisition
    parsed = urlsplit(source_url)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
        raise ValueError("supplement_requires_public_https_source")
    if not isinstance(abstract, str) or len(abstract.strip()) < 80 or not source_version or not isinstance(locator, dict) or not locator:
        raise ValueError("supplement_requires_real_abstract_version_locator")
    path = stored_path(raw_path)
    if not acquisition.allowed_raw_path(path) or not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != raw_sha256:
        raise ValueError("supplement_raw_integrity_failed")
    raw_text = path.read_bytes().decode("utf-8", errors="replace")
    locator = verify_material_text(raw_text, abstract, locator)
    identity = digest([candidate_id, metadata_version_id, abstract, source_url, source_version, locator, raw_sha256])
    with store.connection() as conn:
        if not conn.execute("SELECT 1 FROM candidate_versions WHERE id=%s AND candidate_id=%s", (metadata_version_id, candidate_id)).fetchone():
            raise ValueError("supplement_pinned_candidate_version_mismatch")
        row = conn.execute("""INSERT INTO preanalysis_material_supplements(id,identity_key,candidate_id,metadata_version_id,
            source_url,source_version,abstract,locator,raw_path,raw_sha256) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
            ON CONFLICT(identity_key) DO NOTHING RETURNING *""", (store.identifier(), identity, candidate_id, metadata_version_id,
            source_url, source_version, abstract, Jsonb(locator), str(path), raw_sha256)).fetchone()
        if not row:
            row = conn.execute("SELECT * FROM preanalysis_material_supplements WHERE identity_key=%s", (identity,)).fetchone()
    return {"id": row["id"], "candidate_id": candidate_id, "metadata_version_id": metadata_version_id,
            "source_url": source_url, "raw_sha256": raw_sha256, "original_metadata_unchanged": True}


def verify_material_text(raw_text, abstract, locator):
    """Verify visible text or one explicitly selected public description meta."""
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(raw_text, "html.parser")
    for excluded in soup(["script", "style"]):
        excluded.decompose()
    normalize = lambda text: re.sub(r"\s+", " ", text).strip()
    rendered = normalize(soup.get_text(" ", strip=True))
    verification = "normalized_whitespace_rendered_source_match"
    if normalize(abstract) not in rendered:
        selector = locator.get("selector") or locator.get("css_selector")
        allowed = {'meta[name="description"]', "meta[name='description']",
                   'meta[property="og:description"]', "meta[property='og:description']",
                   'meta[name="twitter:description"]', "meta[name='twitter:description']"}
        if selector not in allowed or locator.get("attribute") != "content":
            raise ValueError("supplement_abstract_not_in_normalized_source_text")
        values = [normalize(node.get("content", "")) for node in soup.select(selector)]
        if normalize(abstract) not in values:
            raise ValueError("supplement_abstract_not_equal_to_explicit_meta_content")
        rendered = normalize(abstract)
        verification = "explicit_description_meta_content_exact_after_whitespace_normalization"
    return dict(locator, text_verification=verification,
                rendered_text_sha256=hashlib.sha256(rendered.encode("utf-8")).hexdigest())


def list_records(batch_id=None, limit=50, offset=0, q=None, lane=None, qualification=None):
    if batch_id is None:
        latest = store.one("SELECT id FROM preanalysis_batches ORDER BY created_at DESC LIMIT 1")
        if not latest:
            return []
        batch_id = latest["id"]
    limit = max(1, min(200, int(limit)))
    offset = max(0, int(offset))
    return store.rows("""WITH selected AS MATERIALIZED (
        SELECT item_id,record_id,title,canonical_url,analysis_level,display_label,record_created_at
        FROM preanalysis_task_state WHERE batch_id=%s AND state='completed'
        AND (%s::text IS NULL OR title ILIKE %s)
        AND (%s::text IS NULL OR lane=%s) AND (%s::text IS NULL OR qualification=%s)
        ORDER BY record_created_at DESC,record_id DESC LIMIT %s OFFSET %s)
        SELECT r.id,r.candidate_id,r.metadata_version_id,r.analyzer_version,r.created_at,
        selected.title,selected.canonical_url,selected.analysis_level,selected.display_label,i.eligibility
        FROM selected JOIN preanalysis_records r ON r.id=selected.record_id
        JOIN preanalysis_batch_items i ON i.id=selected.item_id
        ORDER BY selected.record_created_at DESC,selected.record_id DESC""",
        (batch_id, q or None, "%"+str(q)+"%" if q else None,
         lane or None, lane or None, qualification or None, qualification or None, limit, offset))


def retry(batch_id, include_missing=False):
    states = ["failed", "retry_wait"] + (["source_missing"] if include_missing else [])
    with store.connection() as conn:
        rows = conn.execute("""SELECT i.id FROM preanalysis_batch_items i JOIN preanalysis_task_state s ON s.item_id=i.id
            WHERE i.batch_id=%s AND s.state=ANY(%s) FOR UPDATE OF s""", (batch_id, states)).fetchall()
        for row in rows:
            conn.execute("UPDATE preanalysis_task_state SET state='queued',next_run_at=now(),claimed_by=NULL,updated_at=now() WHERE item_id=%s", (row["id"],))
            conn.execute("INSERT INTO preanalysis_events(batch_id,item_id,event_type,details) VALUES(%s,%s,'retry_requested',%s)",
                         (batch_id, row["id"], Jsonb({"prior_failures_retained": True, "include_missing": include_missing})))
    return {"requeued": len(rows), "batch_id": batch_id}


def correct_official_material_scope(batch_id):
    """Append a correction checkpoint, retaining the old source/analysis record."""
    with store.connection() as conn:
        rows = conn.execute("""SELECT i.id,s.record_id FROM preanalysis_batch_items i
            JOIN preanalysis_task_state s ON s.item_id=i.id JOIN preanalysis_records r ON r.id=s.record_id
            WHERE i.batch_id=%s AND s.state='completed'
            AND r.source_snapshot->>'source_mode'='abstract'
            AND r.source_snapshot->'source_locator'->>'type'='official_paper_description'
            FOR UPDATE OF s""", (batch_id,)).fetchall()
        for row in rows:
            conn.execute("UPDATE preanalysis_task_state SET state='queued',record_id=NULL,next_run_at=now(),updated_at=now() WHERE item_id=%s", (row["id"],))
            conn.execute("INSERT INTO preanalysis_events(batch_id,item_id,event_type,details) VALUES(%s,%s,'material_scope_correction_requested',%s)",
                (batch_id, row["id"], Jsonb({"prior_record_id": row["record_id"], "old_record_retained": True,
                    "reason": "official_research_page_description_is_not_paper_abstract_or_fulltext"})))
    return {"requeued": len(rows), "batch_id": batch_id, "old_records_retained": True}


def run(batch_id, progress=None, idle_seconds=5):
    """Separate executable process, with a DB leader lock and crash recovery."""
    owner = "preanalysis:" + str(os.getpid())
    # Dedicated process lock remains alive; no interaction with six worker locks.
    with store.connection() as leader:
        leader.autocommit = True
        if not leader.execute("SELECT pg_try_advisory_lock(%s) acquired", (advisory_identity(18780302),)).fetchone()["acquired"]:
            raise RuntimeError("independent_preanalysis_runner_already_active")
        with store.connection() as conn:
            abandoned = conn.execute("""SELECT i.id FROM preanalysis_batch_items i JOIN preanalysis_task_state s ON s.item_id=i.id
                WHERE i.batch_id=%s AND s.state='running' FOR UPDATE OF s""", (batch_id,)).fetchall()
            for item in abandoned:
                conn.execute("UPDATE preanalysis_task_state SET state='queued',claimed_by=NULL,next_run_at=now() WHERE item_id=%s", (item["id"],))
                conn.execute("INSERT INTO preanalysis_events(batch_id,item_id,event_type,details) VALUES(%s,%s,'lease_recovered',%s)",
                             (batch_id, item["id"], Jsonb({"reason": "exclusive_runner_lock_reacquired", "previous_attempt_events_retained": True})))
        processed = 0
        concurrency = max(1, min(8, int(os.getenv("RT_PREANALYSIS_CONCURRENCY", "4"))))
        transaction_items = max(1, min(100, int(os.getenv("RT_PREANALYSIS_TRANSACTION_ITEMS", "25"))))
        def lane(index):
            count = 0
            lane_owner = owner + ":" + str(index)
            with store.connection() as session:
                session.autocommit = True
                while True:
                    exhausted = False
                    # Up to 25 record+state+event checkpoints commit together.
                    # A crash rolls back the entire unfinished group; it never
                    # leaves a successful state without its immutable evidence.
                    with session.transaction():
                        for _ in range(transaction_items):
                            item = claim(batch_id, lane_owner, session)
                            if not item:
                                exhausted = True
                                break
                            process(item, lane_owner, session)
                            count += 1
                    if exhausted:
                        return count
        with ThreadPoolExecutor(max_workers=concurrency, thread_name_prefix="preanalysis") as pool:
            while True:
                tasks = {pool.submit(lane, i) for i in range(concurrency)}
                while tasks:
                    finished, tasks = wait(tasks, timeout=10)
                    processed += sum(task.result() for task in finished)
                    leader.execute("SELECT 1")
                    current = status(batch_id)
                    if progress:
                        progress(dict(current, completed_lanes_processed_this_run=processed, concurrency=concurrency,
                                      atomic_checkpoint_group_max=transaction_items))
                current = status(batch_id)
                if current["terminal"]:
                    return current
                time.sleep(idle_seconds)
