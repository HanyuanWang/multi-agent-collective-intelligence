"""Rebuild typed links from real acquired text; preserve all historical evidence."""
import copy
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / '.vendor'), str(ROOT.parent / '.local-deps'), str(ROOT)]
from dotenv import load_dotenv
load_dotenv(ROOT / '.env')
from psycopg.types.json import Jsonb
from rt_agent import acquisition, store


def main():
    jobs = []
    for artifact in store.rows('''SELECT a.id,v.document FROM research_artifacts a
              JOIN artifact_versions v ON v.id=a.current_version ORDER BY a.created_at'''):
        doc = copy.deepcopy(artifact['document'])
        if doc['kind'] in ('paper','official_page'):
            raw_path = Path(doc.get('raw_path', '')).resolve()
            if raw_path.is_relative_to((ROOT / 'data/raw').resolve()) and raw_path.is_file():
                raw = raw_path.read_bytes()
                if not raw.lstrip().startswith(b'%PDF'):
                    parsed = acquisition.parse_html(raw, doc['source_url'], paper=doc['kind']=='paper')
                    doc.update({key: parsed[key] for key in ('sections','links','coverage')})
                    doc['extractor_version'] = acquisition.EXTRACTOR_VERSION
        job_id = store.identifier()
        scope = {'provider': 'arxiv' if doc['kind']=='paper' else 'github' if doc['kind']=='repository' else 'official',
                 'url': doc['source_url'], 'follow_code': False, 'local_cached_reparse': True}
        store.one("INSERT INTO research_jobs(id,mode,status,scope,budget) VALUES(%s,'on_demand','paused',%s,%s) RETURNING id",
                  (job_id, Jsonb(scope), Jsonb({'max_items': 1, 'max_seconds': 180})))
        store.checkpoint(job_id, 'extraction', {'pending': [{'url': doc['source_url'], 'kind': doc['kind']}],
               'processed': 0, 'failures': [], 'exhausted': True, 'document': doc,
               'coverage': {'boundary': 'Previously acquired real original; no new network or freshness claim'}}, {'direct_done': True})
        store.control(job_id, 'resume')
        jobs.append({'job_id': job_id, 'artifact_id': artifact['id'], 'source_url': doc['source_url']})
    print(json.dumps(jobs), flush=True)


if __name__ == '__main__':
    main()
