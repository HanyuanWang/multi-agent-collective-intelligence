"""Bounded resumable projection of existing official-publisher records."""
from collections import Counter
from psycopg.types.json import Jsonb
from .weekly_publication import official_publication
from .weekly_date_coverage import date_interval

SOURCES={'pmlr':'%proceedings.mlr.press%','acl':'%aclanthology.org%'}

def index_page(conn,source,limit=500):
    if source not in SOURCES or not 1<=limit<=1000:raise ValueError('Invalid index scope')
    scope='weekly-official-'+source
    conn.execute("INSERT INTO weekly_scholar_index_checkpoints(scope) VALUES(%s) ON CONFLICT DO NOTHING",(scope,))
    cp=conn.execute('SELECT * FROM weekly_scholar_index_checkpoints WHERE scope=%s FOR UPDATE',(scope,)).fetchone()
    if cp['state']=='completed':return {'source':source,'examined':0,'accepted':0,'completed':True}
    cursor=cp['cursor'];after=cursor.get('last_id','')
    rows=conn.execute('''SELECT id,metadata,current_metadata_version FROM research_candidates
      WHERE canonical_url ILIKE %s AND id>%s ORDER BY id LIMIT %s''',(SOURCES[source],after,limit)).fetchall()
    accepted=0;errors=Counter(cursor.get('exclusion_counts') or {})
    latest=cursor.get('latest_unresolved_interval_end');unknown=cursor.get('unknown_date_count',0)
    for row in rows:
        paper,error=official_publication(row)
        if error:
            errors[error]+=1
            interval=date_interval(row['metadata'].get('publication_date'))
            if interval:latest=max(latest or '',interval[1].isoformat())
            else:unknown+=1
            continue
        ev=paper['formal_date_evidence']
        conn.execute('''INSERT INTO weekly_scholar_publications(paper_id,source_version_id,formal_publication_date,
          date_precision,date_basis,source_url,source_fingerprint,author_names,metadata)
          VALUES(%s,%s,%s,'day',%s,%s,%s,%s,%s)
          ON CONFLICT(paper_id) DO UPDATE SET source_version_id=excluded.source_version_id,
          formal_publication_date=excluded.formal_publication_date,date_basis=excluded.date_basis,
          source_url=excluded.source_url,source_fingerprint=excluded.source_fingerprint,
          author_names=excluded.author_names,metadata=excluded.metadata,indexed_at=now()''',
          (paper['paper_id'],paper['source_version_id'],paper['formal_publication_date'],ev['basis'],ev['url'],ev['sha256'],Jsonb(paper['author_names']),Jsonb({'source':source,'publication_status':paper['publication_status']})))
        accepted+=1
    cursor={'last_id':rows[-1]['id'] if rows else after,'exclusion_counts':dict(errors),
      'latest_unresolved_interval_end':latest,'unknown_date_count':unknown}
    done=len(rows)<limit
    conn.execute('''UPDATE weekly_scholar_index_checkpoints SET cursor=%s,examined=examined+%s,
      accepted=accepted+%s,state=%s,updated_at=now() WHERE scope=%s''',
      (Jsonb(cursor),len(rows),accepted,'completed' if done else 'running',scope))
    return {'source':source,'examined':len(rows),'accepted':accepted,'completed':done,'cursor':cursor}
