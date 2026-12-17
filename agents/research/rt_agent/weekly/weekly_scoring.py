"""Reuse existing versioned evidence scores without replacing their formulas."""
import json
from datetime import date,datetime
from uuid import UUID
from urllib.parse import urlsplit
from .weekly_execution import DIMENSIONS

def reuse_scores(conn,author_id):
    from rt_agent.author_radar import radar_data
    base=conn.execute("SELECT document->'metrics' metrics,document->'evidence' evidence,updated_at FROM author_profile_snapshots WHERE author_id=%s",(author_id,)).fetchone() or {}
    report=conn.execute("""SELECT document->'metrics' metrics,document->'fields' fields,
      document->>'evaluated_at' evaluated_at,
      (SELECT jsonb_object_agg(key,value-'text'-'archive_file') FROM jsonb_each(COALESCE(document->'sources','{}'::jsonb))) sources
      FROM researcher_dd_reports WHERE author_id=%s ORDER BY published_at DESC LIMIT 1""",(author_id,)).fetchone() or {}
    projected=radar_data(report.get('metrics') or base.get('metrics'),report.get('sources'),report.get('fields'),
      base.get('evidence'),report.get('evaluated_at') or base.get('updated_at'))
    merged={m['dimension_key']:m for m in projected['dimensions']}
    rows=conn.execute('SELECT metric_name,document FROM author_collection_scores WHERE author_id=%s',(author_id,)).fetchall()
    for row in rows:
        if merged.get(row['metric_name'],{}).get('score') is None:merged[row['metric_name']]=row['document']
    gaps=conn.execute('SELECT metric_name,document FROM author_dimension_gap_reviews WHERE author_id=%s',(author_id,)).fetchall()
    for row in gaps:
        if merged.get(row['metric_name'],{}).get('score') is None:merged[row['metric_name']]=row['document']
    return normalize_existing(merged)

def normalize_existing(existing):
    result={}
    for key in sorted(DIMENSIONS):
        doc=existing.get(key) or {}
        score=doc.get('score');reasons=[]
        evidence=[]
        for item in doc.get('evidence_items') or []:
            try:
                parsed=urlsplit(item.get('url') or '')
                if parsed.scheme in {'https','http'} and parsed.hostname and not parsed.username:evidence.append(item)
            except (ValueError,TypeError):continue
        if isinstance(score,bool) or not isinstance(score,(int,float)) or not 0<=score<=100:reasons.append('existing_score_unavailable')
        if not evidence:reasons.append('source_links_missing')
        if not doc.get('scoring_version'):reasons.append('scoring_version_missing')
        if not doc.get('explanation'):reasons.append('scoring_method_missing')
        if not doc.get('updated_at'):reasons.append('evaluation_timestamp_missing')
        result[key]={'score':None if reasons else score,
          'score_status':'INSUFFICIENT_EVIDENCE' if reasons else 'SCORED',
          'supporting_evidence':evidence,'scoring_method':doc.get('explanation'),
          'scoring_version':doc.get('scoring_version'),'evaluated_at':doc.get('updated_at'),
          'missing_reason':'; '.join(reasons) or None,
          'missing_data_status':doc.get('missing_data_status'),
          'verification_status':doc.get('verification_status'),
          'confidence':doc.get('confidence'),'reused_existing_score':not bool(reasons)}
    def encode(value):
        if isinstance(value,(date,datetime)):return value.isoformat()
        if isinstance(value,UUID):return str(value)
        raise TypeError('Unsupported score evidence value: '+type(value).__name__)
    return json.loads(json.dumps(result,ensure_ascii=False,default=encode))
