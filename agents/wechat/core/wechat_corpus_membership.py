"""Link acquired bodies to the existing article library, independent of extraction."""
from psycopg.types.json import Jsonb
from wi_collection_ui import body_admission_reason

def attach(conn,article_id,agent='investment'):
 if agent!='investment' or not article_id:return False
 row=conn.execute("SELECT id,title,source_kind,content_hash,document,integrity_status FROM articles WHERE id=%s",(article_id,)).fetchone()
 if not row or row['source_kind']!='wechat':return False
 if row['integrity_status'] in ('TITLE_ONLY','ACCESS_RESTRICTED','PARSE_FAILED'):return False
 if body_admission_reason(row['title'],(row['document'] or {}).get('markdown','')):return False
 result=conn.execute("INSERT INTO wechat_agent_business.article_memberships(agent_id,article_id,classification) VALUES('investment',%s,%s) ON CONFLICT(agent_id,article_id) DO NOTHING RETURNING article_id",(article_id,Jsonb({'method':'acquired-wechat-body','content_hash':row['content_hash'],'basis':'正文已采集；完整性沿用原文记录，不代表融资核验完成'}))).fetchone()
 # Queue each admitted body, including existing library members missing extraction.
 # Identical versions already processed or queued are left untouched.
 conn.execute("""INSERT INTO wechat_agent_business.business_extraction_jobs(article_id,content_hash,batch_key,status)
 VALUES(%s,%s,%s,'MANUAL_EXTRACT_QUEUED') ON CONFLICT(article_id) DO UPDATE SET
 content_hash=excluded.content_hash,batch_key=excluded.batch_key,status=excluded.status,
 attempts=0,error=NULL,checkpoint='{}',updated_at=now()
 WHERE wechat_agent_business.business_extraction_jobs.content_hash IS DISTINCT FROM excluded.content_hash""",
 (article_id,row['content_hash'],'body-library:'+article_id))
 return bool(result)
