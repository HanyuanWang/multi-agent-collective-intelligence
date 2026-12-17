"""Reparse acquired HTML locally; append versions, no network or file overwrite."""
import copy
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT.parent / '.local-deps'), str(ROOT)]
from dotenv import load_dotenv
load_dotenv(ROOT / '.env')
from psycopg.types.json import Jsonb
from rt_agent import acquisition, store


def main():
    for row in store.rows('''SELECT a.*,v.document FROM research_artifacts a
            JOIN artifact_versions v ON a.current_version=v.id WHERE a.kind IN ('paper','official_page')'''):
        doc = copy.deepcopy(row['document'])
        raw_path = Path(doc.get('raw_path', '')).resolve()
        if not raw_path.is_relative_to((ROOT / 'data/raw').resolve()) or not raw_path.is_file():
            continue
        raw = raw_path.read_bytes()
        if raw.lstrip().startswith(b'%PDF'):
            continue
        parsed = acquisition.parse_html(raw, doc.get('metadata', {}).get('final_url') or doc['source_url'], paper=doc['kind'] == 'paper')
        doc.update({key: parsed[key] for key in ('sections', 'links', 'coverage')})
        if doc['kind'] == 'official_page':
            doc['title'] = parsed['title']
        doc['extractor_version'] = acquisition.EXTRACTOR_VERSION
        job_id = store.identifier()
        scope = {'provider': 'official' if doc['kind'] == 'official_page' else 'arxiv',
                 'url': doc['source_url'], 'follow_code': False, 'local_cached_reparse': True}
        store.one('''INSERT INTO research_jobs(id,mode,status,scope,budget) VALUES(%s,'on_demand','paused',%s,%s) RETURNING id''',
                  (job_id, Jsonb(scope), Jsonb({'max_items': 1, 'max_seconds': 180})))
        store.checkpoint(job_id, 'extraction', {'pending': [{'url': doc['source_url'], 'kind': doc['kind']}],
                         'processed': 0, 'failures': [], 'exhausted': True, 'document': doc,
                         'coverage': {'boundary': 'previously acquired exact-version HTML; no network'}}, {'direct_done': True})
        store.control(job_id, 'resume')
        print(job_id, doc['title'], row['id'], flush=True)


if __name__ == '__main__':
    main()
