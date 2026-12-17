"""Initial source screening from real query context and note evidence, not identity claims."""
import json
import pg_store as s
from psycopg.types.json import Jsonb
from relevance_rules import discovery_priority

def run():
 with s.db() as c:
  rows=c.execute("SELECT d.author_id,d.title,j.target,k.layer FROM discovery_records d JOIN collection_jobs j ON j.id=d.job_id LEFT JOIN search_keywords k ON k.keyword=j.target WHERE d.author_id IS NOT NULL").fetchall()
  grouped={}
  for r in rows:
   entry=grouped.setdefault(r['author_id'],{'sectors':set(),'positive_titles':set(),'observed_titles':set()});entry['observed_titles'].add(r['title'] or '')
   if r['layer'] in ['基础模型','Agent与自进化','AI基础设施','具身智能','AI for Science','垂直行业AI']:entry['sectors'].add(r['layer'])
   if discovery_priority(r['title'] or '')>0:entry['positive_titles'].add(r['title'])
  positive=0
  for aid,r in grouped.items():
   if not r['sectors']:continue
   c.execute('UPDATE source_accounts SET sector_tags=%s WHERE id=%s',(Jsonb(sorted(r['sectors'])),aid))
   if r['positive_titles']:
    positive+=1
    c.execute("UPDATE source_accounts SET research_status='topic_screened_candidate',selection_reason=%s WHERE id=%s AND research_status IN ('unreviewed','topic_screened_candidate')",('真实技术×事件检索观察；'+str(len(r['positive_titles']))+'个事件标题线索；尚待正文/身份核验',aid))
  print(json.dumps({'observed_authors':len(grouped),'event_topic_candidates':positive,'identity_verification':'unchanged'},ensure_ascii=False),flush=True)
if __name__=='__main__':run()
