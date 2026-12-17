"""All quality metrics derive from PostgreSQL; unknown coverage remains unknown."""
import pg_store as s

def quality():
 with s.db() as c:
  c.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
  counts={t:c.execute('SELECT count(*) AS n FROM '+t).fetchone()['n'] for t in ['raw_notes','discovery_records','search_keywords','source_accounts','collection_jobs','evidence_records']}
  years=c.execute("SELECT extract(year FROM published_at AT TIME ZONE 'Asia/Shanghai')::int AS year,count(*) AS notes FROM raw_notes WHERE published_at IS NOT NULL GROUP BY 1 ORDER BY 1").fetchall()
  months=c.execute("SELECT to_char(published_at AT TIME ZONE 'Asia/Shanghai','YYYY-MM') AS month,count(*) AS notes FROM raw_notes WHERE published_at IS NOT NULL GROUP BY 1 ORDER BY 1").fetchall()
  sectors=c.execute("SELECT tag AS sector,count(*) AS notes FROM note_analysis CROSS JOIN LATERAL jsonb_array_elements_text(sector_tags) tag GROUP BY 1 ORDER BY 2 DESC").fetchall()
  jobs=c.execute('SELECT kind,status,coverage_status,count(*) AS n,sum(returned_count) AS observed_rows,sum(unique_count) AS unique_per_job FROM collection_jobs GROUP BY 1,2,3 ORDER BY 1,2').fetchall()
  failures=c.execute('SELECT blocked_reason AS reason,status,count(*) AS n FROM collection_jobs WHERE blocked_reason IS NOT NULL GROUP BY 1,2 ORDER BY 3 DESC').fetchall()
  executed=c.execute('SELECT id,kind,target,range_start,range_end,status,coverage_status,started_at,finished_at,returned_count,unique_count,relevant_count,structured_count,cursor,blocked_reason FROM collection_jobs WHERE started_at IS NOT NULL ORDER BY started_at DESC LIMIT 500').fetchall()
  pending=c.execute("SELECT status,count(*) AS n FROM collection_jobs WHERE started_at IS NULL GROUP BY status").fetchall()
  unique_discovered=c.execute('SELECT count(DISTINCT note_id) AS n FROM discovery_records').fetchone()['n']
  stable_sources=c.execute("SELECT count(*) AS n FROM source_accounts WHERE profile_url IS NOT NULL AND id ~ '^[a-f0-9]{24}$'").fetchone()['n']
  verified=c.execute("SELECT count(*) AS n FROM source_accounts WHERE identity_status IN ('verified','identity_verified')").fetchone()['n']
  companies=c.execute("SELECT count(*) AS n FROM companies WHERE merged_into IS NULL AND status<>'extraction_rejected'").fetchone()['n']
  funding=c.execute("SELECT count(*) AS total,count(*) FILTER(WHERE verification_status='verified') AS verified FROM investment_events WHERE announcement_status NOT LIKE 'duplicate_of:%' AND verification_status<>'excluded_nonventure'").fetchone()
  attempts=c.execute("SELECT count(*) AS attempted,count(*) FILTER(WHERE status IN ('completed','partial')) AS successful,count(DISTINCT target) FILTER(WHERE kind='keyword') AS executed_keywords FROM collection_jobs WHERE started_at IS NOT NULL").fetchone()
  unknown=c.execute('SELECT count(*) AS n FROM raw_notes WHERE published_at IS NULL').fetchone()['n']
  shards=c.execute('SELECT start_at,status,count(*) AS n FROM coverage_shards GROUP BY 1,2 ORDER BY 1').fetchall()
  alerts=c.execute('SELECT * FROM agent_alerts WHERE resolved_at IS NULL ORDER BY created_at DESC').fetchall()
  browser=c.execute('SELECT * FROM browser_state WHERE id=1').fetchone()
  relevance=c.execute('SELECT category,count(*) AS n FROM note_analysis GROUP BY category ORDER BY 2 DESC').fetchall()
  high=c.execute("SELECT count(*) AS n FROM note_analysis a LEFT JOIN note_scope sc USING(note_id) WHERE EXISTS(SELECT 1 FROM note_admission na WHERE na.note_id=a.note_id AND na.status='admitted') AND coalesce(sc.status,'date_unknown')<>'outside_scope'").fetchone()['n']
  admission=c.execute('SELECT status,count(*) AS n FROM note_admission GROUP BY 1').fetchall()
  source_selection=c.execute('SELECT research_status,count(*) AS n FROM source_accounts GROUP BY 1').fetchall()
  calls=c.execute('SELECT status,count(*) AS n FROM model_calls GROUP BY 1').fetchall()
  date_proofs=c.execute('SELECT precision,count(*) AS n FROM publication_evidence GROUP BY 1').fetchall()
  model_review=c.execute('SELECT relevance,model_status,count(*) AS n FROM note_analysis GROUP BY 1,2').fetchall()
  samples=c.execute("SELECT note_id,original_url,payload->>'title' AS title,published_at,collected_at FROM raw_notes WHERE body_status='obtained' ORDER BY collected_at DESC LIMIT 20").fetchall()
  return {'counts':counts,'unique_discovered':unique_discovered,'duplicate_discovery_rows':counts['discovery_records']-unique_discovered,'raw_observations':sum(int(j['observed_rows'] or 0) for j in jobs if j['kind'] in ['keyword','account']),'years':years,'months':months,'unknown_publication_date':unknown,'sectors':sectors,'model_review':model_review,'high_value_notes':high,'admission':admission,'relevance_categories':relevance,'source_selection':source_selection,'model_calls':calls,'date_proofs':date_proofs,'stable_profile_sources':stable_sources,'identity_verified_sources':verified,'companies':companies,'funding':funding,'attempts':attempts,'success_rate':attempts['successful']/attempts['attempted'] if attempts['attempted'] else None,'jobs':jobs,'failures':failures,'executed_tasks':executed,'unexecuted_tasks':pending,'monthly_coverage_shards':shards,'alerts':alerts,'browser':browser,'samples':samples,'scope_start':'2025-01-01T00:00:00+08:00','historical_total':None,'coverage':'partial_search_index_or_uncovered','model_relevance_status':'active_account_review'}
if __name__=='__main__':
 import json
 from fastapi.encoders import jsonable_encoder
 d=quality();(s.ROOT/'runtime'/'coverage-live.json').write_text(json.dumps(jsonable_encoder(d),ensure_ascii=False,indent=2),encoding='utf-8');print(json.dumps({'counts':d['counts'],'sources':d['stable_profile_sources'],'samples':len(d['samples']),'browser':d['browser']},default=str,ensure_ascii=False))
