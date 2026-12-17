"""Scale preparation and run accounting. No fabricated sources or notes."""
import datetime,hashlib,json,uuid,sys
import pg_store as s
from psycopg.types.json import Jsonb
from expand_scope import GROUPS
INTENTS={'seed_round':'种子轮','angel_round':'天使轮','pre_a':'Pre-A轮','series_a':'A轮融资','series_b':'B轮融资','funding_closed':'完成融资','founding_team':'离职创业 成立公司','product_launch':'新产品 开放测试','enterprise_customer':'企业客户 PoC 签约','open_release':'开源模型 Benchmark','team_expansion':'创业团队 招聘扩张','demo_day':'创业路演 Demo Day'}
ALIASES={'递归自我改进':'RSI','编程智能体':'AI Coding'}
def counts(c):
 return {t:c.execute('SELECT count(*) AS n FROM '+t).fetchone()['n'] for t in ['raw_notes','discovery_records','source_accounts','companies','investment_events','model_calls','evidence_records']}
def prepare():
 s.migrate();run=uuid.uuid4();today=datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=8))).date()
 with s.db() as c:
  c.execute("INSERT INTO batch_runs(id,baseline,targets) VALUES(%s,%s,%s)",(run,Jsonb(counts(c)),Jsonb({'distinct_searches':100,'source_candidates':300,'long_term_notes':5000,'long_term_leads':1000,'verified_companies':300})))
  for sector,terms in GROUPS.items():
   for term in terms:
    tech=ALIASES.get(term,term)
    for intent,event in INTENTS.items():
     key=hashlib.sha256((sector+'|'+tech+'|'+intent).encode()).hexdigest();kw=tech+' '+event
     c.execute('INSERT INTO query_groups VALUES(%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING',(key,sector,tech,intent,kw))
     c.execute('INSERT INTO query_group_members VALUES(%s,%s) ON CONFLICT DO NOTHING',(kw,key))
     c.execute('INSERT INTO search_keywords(keyword,layer) VALUES(%s,%s) ON CONFLICT DO NOTHING',(kw,sector))
     active=c.execute("SELECT id FROM collection_jobs WHERE kind='keyword' AND target=%s AND status IN ('queued','running','blocked','retry','paused')",(kw,)).fetchone()
     if active:jid=active['id']
     else:
      jid=uuid.uuid4();r=c.execute("INSERT INTO collection_jobs(id,scope_id,kind,target,range_start,range_end,task_key,cursor) VALUES(%s,'scope-20250101-v1','keyword',%s,'2025-01-01T00:00:00+08:00',now(),%s,%s) ON CONFLICT DO NOTHING RETURNING id",(jid,kw,'scale-history:'+key,Jsonb({'query_group':key,'batch_id':str(run),'provider':'browser'}))).fetchone()
      if not r:continue
     c.execute('INSERT INTO batch_job_links VALUES(%s,%s) ON CONFLICT DO NOTHING',(run,jid))
     month=datetime.date(2025,1,1)
     while month<=today:
      nxt=(month.replace(day=28)+datetime.timedelta(days=4)).replace(day=1)
      c.execute('INSERT INTO coverage_shards(keyword,sector,start_at,end_at) VALUES(%s,%s,%s,%s) ON CONFLICT DO NOTHING',(kw,sector,month,min(nxt,today+datetime.timedelta(days=1))))
      month=nxt
  groups=c.execute('SELECT count(*) AS n FROM query_groups').fetchone()['n']
  c.execute("UPDATE collection_jobs SET status='paused',blocked_reason='Low-signal account; retained for audit' WHERE kind='account' AND status IN ('queued','retry') AND target IN(SELECT id FROM source_accounts WHERE research_status='low_signal')")
 (s.ROOT/'runtime'/'current-scale-batch.json').write_text(json.dumps({'batch_id':str(run)}),encoding='utf-8')
 print(json.dumps({'batch_id':str(run),'semantic_query_groups':groups},ensure_ascii=False),flush=True)
def status():
 with s.db() as c:
  r=c.execute('SELECT * FROM batch_runs ORDER BY started_at DESC LIMIT 1').fetchone()
  if not r:raise ValueError('No batch')
  current=counts(c);searches=c.execute("SELECT count(DISTINCT target) AS n FROM collection_jobs WHERE kind='keyword' AND started_at>=%s",(r['started_at'],)).fetchone()['n']
  sources=c.execute("SELECT count(*) AS n FROM source_accounts WHERE profile_url IS NOT NULL AND id ~ '^[a-f0-9]{24}$'").fetchone()['n']
  browser=c.execute('SELECT status,reason FROM browser_state WHERE id=1').fetchone()
  d={'batch_id':str(r['id']),'baseline':r['baseline'],'current':current,'delta':{k:current[k]-r['baseline'].get(k,0) for k in current},'distinct_searches_this_run':searches,'stable_profile_candidates':sources,'browser':browser}
  print(json.dumps(d,default=str,ensure_ascii=False),flush=True)
  (s.ROOT/'runtime'/'scale-status.json').write_text(json.dumps(d,default=str,ensure_ascii=False,indent=2),encoding='utf-8')
if __name__=='__main__':prepare() if '--prepare' in sys.argv else status()
