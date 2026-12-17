"""Read-only target-window date-quality inventory; ID months are diagnostic only."""
from collections import Counter
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / '.vendor'), str(ROOT.parent / '.local-deps'), str(ROOT)]
from dotenv import load_dotenv
load_dotenv(ROOT / '.env')
from rt_agent import store

VERIFIED = ['verified_v1_history', 'verified_submission_history', 'verified_snapshot_v1_history',
            'verified_official_publication', 'verified_official_publication_interval']
BASE = """WITH base AS (
 SELECT c.id,c.candidate_key,c.current_metadata_version,c.kind,c.canonical_url,c.title,
  s.submission_date_status,s.date_basis,s.date_precision,s.target_membership,
  s.first_submitted_at,s.index_date,s.publication_date,s.date_lower_bound,s.date_upper_bound,
  s.candidate_id AS normalized_id,
  CASE WHEN s.candidate_id IS NOT NULL THEN COALESCE(s.index_date,s.first_submitted_at)
    WHEN pg_input_is_valid(substring(COALESCE(c.metadata->>'first_submitted_at',c.metadata->>'first_submission_date') FROM1 FOR10),'date')
    THEN substring(COALESCE(c.metadata->>'first_submitted_at',c.metadata->>'first_submission_date') FROM1 FOR10)::date END AS effective_date
 FROM research_candidates c LEFT JOIN paper_index_state s ON s.candidate_id=c.id
 WHERE c.kind='paper'
 AND NOT EXISTS(SELECT1 FROM candidate_aliases a WHERE a.alias_candidate_id=c.id AND a.status='resolved')
 AND NOT EXISTS(SELECT1 FROM paper_work_aliases a WHERE a.alias_candidate_id=c.id AND a.status='resolved')
),target AS (
 SELECT * FROM base WHERE COALESCE(daterange(COALESCE(date_lower_bound,effective_date),COALESCE(date_upper_bound,effective_date),'[]')
   <@ daterange('2024-11-03'::date,'2026-11-02'::date,'[]'),false)
 AND (normalized_id IS NULL OR target_membership='in_target')
) """.replace('FROM1', 'FROM 1').replace('FOR10', 'FOR 10').replace('SELECT1', 'SELECT 1')


def id_month(key):
    modern = re.fullmatch(r'arxiv:(\d{2})(\d{2})\.\d{4,5}', key)
    legacy = re.fullmatch(r'arxiv:[a-zA-Z.-]+/(\d{2})(\d{2})\d{3}', key)
    found = modern or legacy
    if not found or not 1 <= int(found[2]) <= 12:
        return None
    year = int(found[1]) + (1900 if legacy and int(found[1]) >= 91 else 2000)
    return f'{year:04d}-{int(found[2]):02d}'


def run():
    with store.connection() as conn:
        conn.execute('SET TRANSACTION READ ONLY')
        conn.execute("SET LOCAL statement_timeout='30000ms'")
        groups = conn.execute(BASE + """SELECT CASE WHEN candidate_key LIKE 'arxiv:%' THEN 'arxiv' ELSE 'non_arxiv' END AS provider,
          submission_date_status,date_basis,count(*) AS n FROM target
          GROUP BY provider,submission_date_status,date_basis ORDER BY provider,submission_date_status,date_basis""").fetchall()
        weak = conn.execute(BASE + """SELECT t.*,c.metadata->>'metadata_source' AS metadata_source,
          c.metadata->>'oai_metadata_prefix' AS oai_metadata_prefix,
          c.metadata->>'first_submitted_at' AS source_claimed_first,
          c.metadata->>'source_created_at' AS source_created_at,c.metadata->>'version_at' AS source_version_at,
          c.metadata->>'source_url' AS metadata_source_url,
          EXISTS(SELECT1 FROM bulk_snapshot_record_ids b WHERE b.arxiv_id=substring(t.candidate_key FROM7)) AS in_original_selected_snapshot_ledger
          FROM target t JOIN research_candidates c ON c.id=t.id
          WHERE COALESCE(t.submission_date_status,'unknown_date')<>ALL(%s) ORDER BY t.candidate_key""".replace('SELECT1', 'SELECT 1').replace('FROM7', 'FROM 7'), (VERIFIED,)).fetchall()
        assets = conn.execute('SELECT id,state,archive_path,archive_sha256,archive_bytes,member_name,verified_at FROM bulk_snapshot_assets ORDER BY verified_at DESC NULLS LAST').fetchall()
        examples = []
        likely_old = [row for row in weak if (id_month(row['candidate_key']) or '9999') < '2024-11']
        for row in likely_old[:5]:
            detail = conn.execute('SELECT metadata,source_url,version_label FROM candidate_versions WHERE id=%s', (row['current_metadata_version'],)).fetchone()
            metadata = detail['metadata']
            examples.append({**row, 'current_version_label': detail['version_label'], 'current_version_source_url': detail['source_url'],
                'raw_metadata_xml': metadata.get('raw_metadata_xml'), 'version_history': metadata.get('version_history'),
                'raw_sha256': metadata.get('raw_sha256'), 'raw_path': metadata.get('raw_path'),
                'evidence_boundary': 'Old identifier month is a diagnostic signal, not an independently verified first-submission date.'})
    counts = Counter()
    for row in weak:
        provider = 'arxiv' if row['candidate_key'].startswith('arxiv:') else 'non_arxiv'
        counts[provider] += 1
        counts['status:' + str(row['submission_date_status'])] += 1
        counts['source:' + str(row['metadata_source']) + '/' + str(row['oai_metadata_prefix'])] += 1
        month = id_month(row['candidate_key']); row['identifier_month_diagnostic'] = month
        claimed = str(row['effective_date'])[:7]
        if provider == 'arxiv':
            counts['arxiv_in_original_selected_ledger' if row['in_original_selected_snapshot_ledger'] else 'arxiv_not_in_original_selected_ledger'] += 1
            if month is None: counts['arxiv_identifier_month_unparsed'] += 1
            else:
                counts['arxiv_id_month_matches_claimed_first_month' if month == claimed else 'arxiv_id_month_differs_from_claimed_first_month'] += 1
                if month < '2024-11': counts['arxiv_identifier_month_before_target_month'] += 1
                if month[:4] < '2024': counts['arxiv_identifier_year_before2024'] += 1
    return {'checked_at': store.timestamp(), 'target_start': '2024-11-03', 'target_end': '2026-11-02',
        'target_total': sum(row['n'] for row in groups), 'target_verified_dates': sum(row['n'] for row in groups if row['submission_date_status'] in VERIFIED),
        'target_weak_dates': len(weak), 'grouped_statuses': groups, 'weak_date_counts': dict(counts),
        'weak_records': weak, 'five_old_identifier_examples': examples, 'verified_snapshot_assets': assets,
        'production_database_mutations': 0, 'network_requests': 0,
        'boundary': 'Exact current index state audit; identifier month mismatch is a triage signal only. Archive v1 evidence is still required before changing dates or membership.'}


if __name__ == '__main__':
    report = run()
    path = ROOT / 'data/acceptance' / ('target-date-quality-' + datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ') + '.json')
    with path.open('x', encoding='utf-8') as output:
        json.dump(report, output, ensure_ascii=False, indent=2, default=str)
    print(json.dumps({key: value for key, value in report.items() if key not in ('weak_records', 'five_old_identifier_examples')} |
        {'record': str(path), 'record_sha256': hashlib.sha256(path.read_bytes()).hexdigest(),
         'examples': [{key: row[key] for key in ('candidate_key','title','first_submitted_at','source_claimed_first','oai_metadata_prefix','in_original_selected_snapshot_ledger')} for row in report['five_old_identifier_examples']]}, ensure_ascii=False, default=str))
