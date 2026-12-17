from fastapi import Query
import pg_store as s
def install(app):
 @app.get('/api/research/facts')
 def facts(q:str='',period:str='',limit:int=100):
  with s.db() as c:return c.execute("""SELECT f.*,v.url source_url,rc.note_id,n.original_url original_note FROM research_facts f JOIN verification_sources v ON v.id=f.source_id JOIN research_claims rc ON rc.id=f.claim_id JOIN raw_notes n ON n.note_id=rc.note_id WHERE f.metric ILIKE %s AND (%s='' OR f.period=%s) ORDER BY f.created_at DESC,f.metric LIMIT %s""",('%'+q+'%',period,period,max(1,min(limit,500)))).fetchall()
 @app.get('/api/research/quality')
 def quality():
  with s.db() as c:
   return {'classification':c.execute('SELECT classification,method,model_status,count(*) n FROM research_articles GROUP BY 1,2,3').fetchall(),'jobs':c.execute('SELECT status,error,count(*) n FROM research_jobs GROUP BY 1,2').fetchall(),'records':{t:c.execute('SELECT count(*) n FROM '+t).fetchone()['n'] for t in ('research_articles','research_claims','technology_routes','market_data_points','research_evidence')},'sectors':c.execute("SELECT topic,count(*) articles,count(*) FILTER(WHERE classification='valuable_research' AND model_status='completed') valuable_model_reviewed FROM research_articles,jsonb_array_elements_text(topics) topic GROUP BY 1").fetchall(),'financing':c.execute('SELECT existence_status,all_fields_verified,count(*) n FROM financing_assessments GROUP BY 1,2').fetchall(),'quantitative':c.execute('SELECT r.kind,r.status,r.epistemic_type,count(*) n FROM market_data_points m JOIN research_claims r ON r.id=m.claim_id GROUP BY 1,2,3').fetchall()}
 @app.get('/api/research/articles')
 def articles(q:str='',topic:str='',classification:str='',author:str='',start:str='',end:str='',limit:int=100):
  with s.db() as c:return c.execute("""SELECT a.*,n.payload->>'title' title,n.payload->>'author_nickname' author,n.published_at,n.original_url FROM research_articles a JOIN raw_notes n USING(note_id) WHERE (n.body ILIKE %s) AND (%s='' OR a.topics ? %s OR EXISTS(SELECT 1 FROM research_article_topics at JOIN research_topics rt ON rt.id=at.topic_id WHERE at.note_id=a.note_id AND rt.name ILIKE %s)) AND (%s='' OR classification=%s) AND (%s='' OR n.payload->>'author_nickname' ILIKE %s) AND (%s='' OR n.published_at>=NULLIF(%s,'')::timestamptz) AND (%s='' OR n.published_at<NULLIF(%s,'')::timestamptz) ORDER BY CASE WHEN model_status='completed' THEN 0 ELSE 1 END,a.updated_at DESC LIMIT %s""",('%'+q+'%',topic,topic,'%'+topic+'%',classification,classification,author,'%'+author+'%',start,start,end,end,max(1,min(limit,500)))).fetchall()
 @app.get('/api/research/claims')
 def claims(note_id:str='',kind:str='',q:str='',limit:int=100):
  with s.db() as c:return c.execute("""SELECT r.*,e.quote,e.char_start,e.char_end,e.source_url,m.raw_value,m.period,m.population,m.geography,m.methodology,
   (SELECT jsonb_agg(v) FROM research_field_checks v WHERE v.claim_id=r.id) field_checks FROM research_claims r JOIN research_evidence e ON e.id=r.evidence_id LEFT JOIN market_data_points m ON m.claim_id=r.id WHERE (%s='' OR r.note_id=%s) AND (%s='' OR r.kind=%s) AND r.statement ILIKE %s ORDER BY r.created_at DESC LIMIT %s""",(note_id,note_id,kind,kind,'%'+q+'%',max(1,min(limit,500)))).fetchall()
 @app.get('/api/research/routes')
 def routes(q:str=''):
  with s.db() as c:return c.execute("SELECT t.*,r.note_id,r.status,e.quote,e.source_url FROM technology_routes t JOIN research_claims r ON r.id=t.claim_id JOIN research_evidence e ON e.id=r.evidence_id WHERE t.name ILIKE %s OR r.statement ILIKE %s ORDER BY t.name LIMIT 300",('%'+q+'%','%'+q+'%')).fetchall()
 @app.get('/api/research/financing')
 def financing():
  with s.db() as c:return c.execute("SELECT a.*,co.name company,i.round,i.amount_text,i.currency FROM financing_assessments a JOIN investment_events i ON i.id=a.event_id LEFT JOIN companies co ON co.id=i.company_id WHERE a.existence_status='CONFIRMED' ORDER BY co.name").fetchall()
