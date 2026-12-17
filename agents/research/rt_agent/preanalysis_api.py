"""Read-only public projection of immutable preliminary readings.

Full pinned source snapshots and host storage paths stay server-side. This
router does not create batches, dispatch work, retry records or call a model.
"""
from __future__ import annotations

import re
from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException, Query

from . import preanalysis

router = APIRouter(prefix="/api/preanalysis", tags=["preliminary-reading"])
_PRIVATE_KEYS = {
    "source_snapshot", "sections", "raw_path", "local_evidence_file",
    "local_path", "storage_path", "cache_path", "private_path", "manifest",
    "api_key", "apikey", "access_token", "refresh_token", "authorization",
    "password", "secret", "credentials", "credential_path", "key_path",
    "env_file", "token_file", "key_file",
}
_ID = r"^[A-Za-z0-9_-]{1,128}$"
_ACCEPTED_LEGACY_BATCH = "218d6b458f524b7387d598da6a8d2a13"
_ACCEPTED_LEGACY_LABEL = "IF≥10及AI顶会 · 2024-11-03～2026-11-02"
_SCOPE_KEYS = (
    "label", "start_date", "end_date", "target_start", "target_end", "jif_threshold",
    "impact_factor_threshold", "jif_min", "jif_max", "jif_max_exclusive", "metric_year",
    "include_conferences", "no_paid_models",
)
_PRIVATE_HOST_PREFIX = re.compile(
    r"^(?:[A-Za-z]:[\\/](?:Users|YanXu|Research[^\\/]*|AIInvestmentResearchOS-runtime|ProgramData|private)"
    r"(?:[\\/]|$)|file://)", re.I)


def public_value(value, key=""):
    """Remove named private fields; scientific locators are not host paths."""
    if isinstance(value, dict):
        return {name: public_value(item, name) for name, item in value.items()
                if name.lower() not in _PRIVATE_KEYS
                and not re.search(r"(?:api[_-]?key|password|credential|secret|(?:access|refresh)[_-]?token)", name, re.I)
                and not (name.lower() == "path" and isinstance(item, str)
                         and (_PRIVATE_HOST_PREFIX.match(item)
                              or ".." in item.replace("\\", "/").split("/")))}
    if isinstance(value, (list, tuple)):
        return [public_value(item, key) for item in value]
    # A mathematical sentence can begin with f:\mathbb; a drive-shaped prefix
    # alone is not evidence that a value is a private host filename.
    if isinstance(value, str) and _PRIVATE_HOST_PREFIX.match(value):
        return None
    if isinstance(value, str) and (key.endswith("url") or key == "url"):
        try:
            parts = urlsplit(value)
            if parts.scheme not in ("http", "https") or not parts.hostname or parts.username or parts.password:
                return None
        except ValueError:
            return None
    return value


def public_status(data):
    if data is None:
        raise HTTPException(404, "初步分析批次不存在")
    keys = ("available", "batches", "records", "total", "states", "pending", "terminal", "status",
            "qualification_counts", "material_counts", "confirmed_completed", "qualification_pending_completed",
            "external_model_calls", "deep_analysis_complete")
    result = {key: data[key] for key in keys if key in data}
    batch = data.get("batch") or {}
    if batch:
        result["batch"] = {key: batch[key] for key in ("id", "analyzer_version", "created_at") if key in batch}
        scope = batch.get("scope") or {}
        result["batch"]["scope"] = {key: scope[key] for key in _SCOPE_KEYS if key in scope}
    result["display_note"] = "规则抽取初读；摘要、官方研究页说明或已取得正文的证据句整理，不计入已完成深度技术分析。"
    return public_value(result)


def public_record(row, detail=False):
    keys = ("id", "candidate_id", "metadata_version_id", "artifact_version_id", "analyzer_version",
            "created_at", "title", "canonical_url", "analysis_level", "display_label", "eligibility", "batch_id")
    result = {key: row[key] for key in keys if key in row}
    if detail:
        source = row.get("source_snapshot") or {}
        source_keys = ("candidate_id", "candidate_key", "title", "canonical_url", "source_url", "version",
                       "metadata_source_version", "material_version", "metadata_version_id", "artifact_version_id",
                       "metadata_hash", "text_sha256", "raw_sha256", "source_mode", "material_scope",
                       "source_locator", "source_selection_notes")
        result["source"] = {key: source[key] for key in source_keys if key in source}
        result["title"] = source.get("title") or result.get("title")
        result["canonical_url"] = source.get("canonical_url") or result.get("canonical_url")
        result["analysis"] = row.get("analysis") or {}
    return public_value(result)


@router.get("")
def summary(batch_id: str | None = Query(default=None, pattern=_ID)):
    return public_status(preanalysis.status(batch_id))


@router.get("/batches")
def batches(limit: int = Query(default=50, ge=1, le=100),
            offset: int = Query(default=0, ge=0, le=1000000)):
    rows = preanalysis.list_batches(limit=limit + 1, offset=offset)
    items = []
    for row in rows[:limit]:
        scope = row.get("scope") or {}
        labelled = isinstance(scope.get("label"), str) and bool(scope["label"].strip())
        accepted_legacy = row["id"] == _ACCEPTED_LEGACY_BATCH
        item = {key: row[key] for key in (
            "id", "analyzer_version", "created_at", "total", "records", "pending", "source_missing", "failed", "status") if key in row}
        item["scope"] = {key: scope[key] for key in _SCOPE_KEYS if key in scope}
        item["label"] = scope["label"] if labelled else _ACCEPTED_LEGACY_LABEL if accepted_legacy else "历史未验收批次"
        # A label identifies an explicit cohort, not evidence that its tasks
        # have finished. Old drafts stay in this audit directory, outside the
        # normal UI choices; no historical data is changed or deleted.
        item["selectable"] = labelled or accepted_legacy
        item["directory_status"] = "labelled_cohort" if labelled else "accepted_legacy" if accepted_legacy else "legacy_unreviewed"
        items.append(public_value(item))
    return {"items": items, "limit": limit, "offset": offset, "has_more": len(rows) > limit}


@router.get("/records")
def records(batch_id: str | None = Query(default=None, pattern=_ID),
            limit: int = Query(default=50, ge=1, le=100), offset: int = Query(default=0, ge=0, le=1000000),
            q: str | None = Query(default=None, max_length=500),
            lane: str | None = Query(default=None, max_length=100),
            qualification: str | None = Query(default=None, max_length=100)):
    current = public_status(preanalysis.status(batch_id))
    chosen = (current.get("batch") or {}).get("id")
    rows = preanalysis.list_records(batch_id=chosen, limit=limit + 1, offset=offset,
                                   q=q, lane=lane, qualification=qualification) if chosen else []
    return {"items": [public_record(row) for row in rows[:limit]], "batch_id": chosen,
            "limit": limit, "offset": offset, "has_more": len(rows) > limit,
            "batch_status": current}


@router.get("/candidates/{candidate_id}")
def candidate(candidate_id: str, batch_id: str | None = Query(default=None, pattern=_ID)):
    if not re.fullmatch(_ID, candidate_id):
        raise HTTPException(422, "研究记录标识不合法")
    current = public_status(preanalysis.status(batch_id))
    chosen = (current.get("batch") or {}).get("id")
    if not chosen:
        raise HTTPException(404, "尚无当前初读批次")
    rows = preanalysis.detail(candidate_id, batch_id=chosen)
    if not rows:
        raise HTTPException(404, "该论文在本批尚无已保存初读记录")
    return {"candidate_id": candidate_id, "batch_id": chosen,
            "items": [public_record(row, detail=True) for row in rows]}
