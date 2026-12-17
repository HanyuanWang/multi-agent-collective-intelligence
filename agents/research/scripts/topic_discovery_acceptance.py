"""Explicit small anonymous metadata probe. Does not enqueue PDFs or call models."""
import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / '.vendor'), str(ROOT.parent / '.local-deps'), str(ROOT)]
from dotenv import load_dotenv
load_dotenv(ROOT / '.env')
from rt_agent import acquisition, store, topic_discovery as d


def probe(query):
    probe_id = 'metadata-probe-' + store.identifier()
    results = []
    for provider, url in d.search_urls(query, 1, False).items():
        receipt = d.fetch_public(probe_id, provider, url)
        data = receipt['response']
        result = d._receipt_summary(receipt)
        key = 'candidates' if provider == 'arxiv' else 'results' if provider == 'openalex' else 'data'
        result['metadata_items'] = len(data.get(key, []))
        result['source_total'] = data.get('meta', {}).get('count') if provider == 'openalex' else data.get('total')
        results.append(result)
    report = {'probe_id': probe_id, 'query': query, 'checked_at': store.timestamp(), 'sources': results,
              'max_requests': 3, 'max_results_per_source': 1, 'papers_imported': 0,
              'pdf_requests': 0, 'model_requests': 0, 'credentials_used': False, 'boundary': d.BOUNDARY}
    folder = acquisition.data_dir() / 'acceptance' / ('topic-discovery-' + datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ'))
    folder.mkdir(parents=True, exist_ok=False)
    (folder / 'public-metadata-probe.json').write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str), 'utf-8')
    print(json.dumps(dict(report, report_path=str(folder / 'public-metadata-probe.json')), ensure_ascii=False, default=str))
    return report


def ingest_cached(probe_id):
    """Verify previously fetched sources with no extra network requests."""
    receipts = store.rows("SELECT * FROM topic_external_requests WHERE job_id=%s AND status='ok' ORDER BY checked_at", (probe_id,))
    if not receipts:
        raise ValueError('Successful public probe not found')
    job_id = store.identifier(); payload = {'provider': 'topic_public_metadata_acceptance', 'metadata_only': True,
                                          'probe_id': probe_id, 'no_network': True, 'no_fulltext': True}
    store.one("""INSERT INTO research_jobs(id,mode,status,stage,scope,budget,processing_role)
        VALUES(%s,'on_demand','pipeline_managed','metadata',%s,%s,%s) RETURNING id""",
        (job_id, d.Jsonb(payload), d.Jsonb({'metadata_only': True}), d.ROLE))
    task = {'id': job_id, 'payload': payload}; items = []
    for receipt in receipts:
        provider = receipt['provider']; data = receipt['response']
        key = 'candidates' if provider == 'arxiv' else 'results' if provider == 'openalex' else 'data'
        for raw in data.get(key, [])[:1]:
            candidate = raw if provider == 'arxiv' else d.normalize_work(provider, raw)
            item = d.save_work(task, provider, candidate, receipt); items.append(item)
            if provider == 'openalex':
                for index, target in enumerate(raw.get('referenced_works') or []):
                    d.save_relation(job_id, item['candidate_id'], provider, 'reference', {'id': target}, receipt,
                                    {'field': 'referenced_works', 'index': index, 'work_id': raw['id']})
    store.one("UPDATE research_jobs SET status='completed',stage='done',updated_at=now() WHERE id=%s RETURNING id", (job_id,))
    report = {'job_id': job_id, 'probe_id': probe_id, 'items': items, 'network_requests': 0, 'pdf_requests': 0, 'model_requests': 0}
    print(json.dumps(report, ensure_ascii=False, default=str)); return report


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--query')
    parser.add_argument('--ingest-cached-probe')
    args = parser.parse_args()
    if args.ingest_cached_probe:
        ingest_cached(args.ingest_cached_probe)
    elif args.query:
        probe(args.query)
    else:
        parser.error('--query or --ingest-cached-probe required')
