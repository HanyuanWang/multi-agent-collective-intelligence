"""Literal, section-aware evidence extraction; never invent missing experiments.

This deterministic baseline makes already acquired evidence usable without buying
model calls. It is explicitly extractive and does not claim deep semantic analysis.
"""
from __future__ import annotations

import re
from urllib.parse import urlsplit

EXTRACTOR_VERSION = "literal-evidence-1.2"
PATTERNS = {
    "research_problem": r"introduction|motivation|problem|研究问题|引言|背景",
    "method": r"method|approach|architecture|framework|algorithm|方法|架构|算法|model",
    "experiment_design": r"experiment|evaluation|benchmark|setup|training|hardware|实验|评测|设置|训练",
    "result": r"result|performance|ablation|结果|性能|消融",
    "limitation": r"limitation|discussion|failure|局限|限制|讨论",
    "conclusion": r"conclusion|总结|结论",
}


def _sentences(text):
    # Preserve original substrings, including whitespace, for evidence matching.
    return [m.group(0).strip() for m in re.finditer(r"[^\n]+(?:\n(?!\n)[^\n]+)*", text) if m.group(0).strip()]


def extract(document):
    findings, relations, experiments, gaps = [], [], [], list(document.get("gaps", []))
    sections = document.get("sections", [])
    if not sections:
        return {"findings": [], "experiments": [], "relations": [],
                "gaps": gaps + ["没有可供提取的原文正文；不从元数据摘要补造全文结论"],
                "analysis_status": "not_analyzed", "extractor_version": EXTRACTOR_VERSION}
    seen = set()
    for section in sections:
        heading, text = section.get("heading", ""), section.get("text", "")
        if not text.strip():
            continue
        is_code = section.get("locator", {}).get("type") == "code" and not re.search(r"readme|citation|\.md$|\.rst$|\.txt$", heading, re.I)
        heading_context = heading + " " + " ".join(section.get("locator", {}).get("heading_path", []))
        legal_document = bool(re.search(r'(?:^|/)(?:license|copying|notice)(?:\.[a-z]+)?$', heading, re.I))
        categories = ["license"] if legal_document else ["implementation"] if is_code else [kind for kind, pattern in PATTERNS.items() if re.search(pattern, heading_context, re.I)]
        rows = section.get("locator", {}).get("rows", []) if section.get("locator", {}).get("table_kind") == "data" else []
        if rows:
            categories = list(dict.fromkeys(categories + ["result_table"]))
        if not categories:
            categories = ["source_excerpt"]
        paragraphs = _sentences(text)
        # Extract multiple separate evidentiary blocks without claiming exhaustive
        # analysis. Every omitted block remains available in stored full sections.
        chosen = paragraphs[:2]
        if len(paragraphs) > 2:
            numeric = next((p for p in paragraphs[2:] if re.search(r"\d+(?:\.\d+)?\s*(?:%|percent|accuracy|BLEU|F1|倍|百分点)", p, re.I)), None)
            if numeric:
                chosen.append(numeric)
        for kind in categories:
            for paragraph in chosen:
                # A short verbatim evidence span is not a generated abstract. Keep
                # section coverage explicit and never call this whole-paper analysis.
                quote = paragraph[:900]
                if (kind, quote) in seen:
                    continue
                seen.add((kind, quote))
                locator = dict(section.get("locator", {}))
                locator.update({"section": heading, "char_start": text.find(quote), "char_end": text.find(quote) + len(quote)})
                if locator.get("type") == "code":
                    offset = text.find(quote)
                    locator["line_start"] = text[:offset].count("\n") + 1
                    locator["line_end"] = locator["line_start"] + quote.count("\n")
                findings.append({"kind": kind, "statement": quote, "quote": quote, "locator": locator,
                                 "claim_type": "source_excerpt", "verification_status": "literal_match",
                                 "analysis_note": "原文摘录，待研究者解释与核验；不是平台独立复现结果"})
        # Only emit table candidates with an explicit numeric cell and its raw
        # header. Conditions remain unknown until separately checked; these are
        # author-reported table transcriptions, never independent replications.
        if rows:
            # Header rows precede the first row with a scalar numerical value.
            # Join grouped headings after colspan/rowspan expansion by the parser.
            header_count = next((i for i, row in enumerate(rows) if any(re.fullmatch(r"[+-]?\d+(?:\.\d+)?%?", v.strip()) for v in row[1:])), len(rows))
            width = max(map(len, rows), default=0)
            headers = [" / ".join(dict.fromkeys(row[c] for row in rows[:header_count] if c < len(row) and row[c].strip())) for c in range(width)]
            for row_number, row in enumerate(rows, 1):
                if row_number <= header_count or len(row) != len(headers) or not row:
                    continue
                for column, cell in enumerate(row[1:], 1):
                    numeric = re.fullmatch(r"([+-]?\d+(?:\.\d+)?)\s*(%)?", cell.strip())
                    if not numeric or not re.search(r"\b(?:BLEU|PPL|F1|accuracy|perplexity|loss|latency|throughput|mAP|AUROC|AUC|score|success rate)\b|准确率|成功率|延迟|吞吐", headers[column], re.I):
                        continue
                    evidence_locator = {**section["locator"], "row": row_number, "column": column + 1,
                                        "row_label": row[0], "column_label": headers[column]}
                    experiments.append({"artifact_version": document.get("version"), "task": None,
                        "dataset": None, "dataset_version": None, "split": None,
                        "metric": headers[column], "direction": None, "value": float(numeric[1]),
                        "unit": "%" if numeric[2] else None, "baseline": None, "hardware": None,
                        "compute_budget": None, "evaluation_setting": None, "row_label": row[0],
                        "evidence_locator": evidence_locator, "quote": " | ".join(row),
                        "result_origin": "author_reported", "verification_status": "table_transcription_pending_review",
                        "comparison_status": "temporarily_not_comparable",
                        "note": "原表数值候选；表头分组、实验条件和基线尚待核对，禁止直接排名"})
    for link in document.get("links", []):
        url = link.get("url", "")
        host = (urlsplit(url).hostname or "").lower()
        if host in ("github.com", "arxiv.org", "huggingface.co", "modelscope.cn"):
            relations.append({"relation_type": "source_links_to", "target_url": url, "target": url,
                              "quote": link.get("text", ""), "locator": link.get("locator", {}),
                              "status": "pending_review", "claim_type": "explicit_link",
                              "official_implementation": False,
                              "note": "链接证据不等于作者身份、企业原创成果或官方实现核验"})
    missing = [kind for kind in PATTERNS if not any(f["kind"] == kind for f in findings)]
    if missing:
        gaps.append("尚未可靠定位的结构化字段: " + "、".join(missing))
    gaps += ["当前为按章节摘录的证据初提，尚未完成中文技术解释和深度分析",
             "实验数值及数据集/硬件/预算条件尚未逐表核验；不生成可比较排名"]
    return {"findings": findings, "experiments": experiments, "relations": relations, "gaps": list(dict.fromkeys(gaps)),
            "analysis_status": "extractive_partial", "extractor_version": EXTRACTOR_VERSION,
            "coverage": {"sections_available": len(sections), "sections_with_evidence": len({str(f['locator'].get('section')) for f in findings}),
                         "deep_analysis_complete": False, "experiment_tables_verified": False}}
