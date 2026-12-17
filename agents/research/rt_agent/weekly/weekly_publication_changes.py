"""Process only changed paper IDs; invalid dates cannot remain in the order index."""
from psycopg.types.json import Jsonb
from .weekly_publication import official_publication

def project_one(conn,row):
    paper,reason=official_publication(row)
    if reason:
        conn.execute('DELETE FROM weekly_scholar_publications WHERE paper_id=%s',(row['id'],))
        return {'state':'excluded','reason':reason}
    ev=paper['formal_date_evidence']
    conn.execute('''INSERT INTO weekly_scholar_publications(paper_id,source_version_id,formal_publication_date,
      date_precision,date_basis,source_url,source_fingerprint,author_names,metadata)
      VALUES(%s,%s,%s,'day',%s,%s,%s,%s,%s)
      ON CONFLICT(paper_id) DO UPDATE SET source_version_id=excluded.source_version_id,
      formal_publication_date=excluded.formal_publication_date,date_basis=excluded.date_basis,source_url=excluded.source_url,
      source_fingerprint=excluded.source_fingerprint,author_names=excluded.author_names,metadata=excluded.metadata,indexed_at=now()''',
      (paper['paper_id'],paper['source_version_id'],paper['formal_publication_date'],ev['basis'],ev['url'],ev['sha256'],
       Jsonb(paper['author_names']),Jsonb({'source':row['metadata']['metadata_source'],'publication_status':paper['publication_status']})))
    return {'state':'indexed','reason':None}

def drain_changes(conn,limit=100):
    if not 1<=limit<=500:raise ValueError('Projection batch must be bounded')
    changes=conn.execute('''SELECT q.paper_id,q.revision,c.id,c.metadata,c.current_metadata_version
      FROM weekly_scholar_publication_changes q JOIN research_candidates c ON c.id=q.paper_id
      WHERE q.state='pending' ORDER BY q.queued_at,q.paper_id LIMIT %s FOR UPDATE OF q SKIP LOCKED''',(limit,)).fetchall()
    report={'processed':0,'indexed':0,'excluded':0,'failed':0}
    for row in changes:
        conn.execute('SAVEPOINT weekly_projection_item')
        try:result=project_one(conn,row)
        except Exception as exc:
            conn.execute('ROLLBACK TO SAVEPOINT weekly_projection_item')
            result={'state':'failed','reason':type(exc).__name__}
        finally:conn.execute('RELEASE SAVEPOINT weekly_projection_item')
        conn.execute('''UPDATE weekly_scholar_publication_changes SET state=%s,reason=%s,attempts=attempts+1,processed_at=now()
          WHERE paper_id=%s AND revision=%s''',(result['state'],result['reason'],row['id'],row['revision']))
        report['processed']+=1;report[result['state']]+=1
    return report
