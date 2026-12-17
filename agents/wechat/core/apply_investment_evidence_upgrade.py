"""Snapshot before an additive, idempotent investment business migration."""
import hashlib,json,shutil,sys,zipfile
from pathlib import Path
from datetime import datetime
BASE=Path(r'D:\YanXu\investment-agent')
CORE=BASE/'wechat-collector-core'
sys.path[:0]=[str(CORE),str(BASE/'wechat-intelligence'),str(BASE/'.local-deps')]
import wi_db as db
from psycopg import sql
from psycopg.types.json import Jsonb

P0=['高瓴创投','中科创星','明势创投','险峰长青','联想之星','祥峰投资中国基金','元禾原点','君联资本']
P1=['水木创投','中关村发展集团相关投资平台','英诺天使基金','梅花创投','创世伙伴CCV','钟鼎资本','华映资本','国科嘉和']
def uid(*parts):return hashlib.sha256('|'.join(parts).encode()).hexdigest()[:32]
def digest(c,query):
 rows=c.execute(query).fetchall()
 return {'count':len(rows),'sha256':hashlib.sha256(json.dumps(rows,ensure_ascii=False,sort_keys=True,default=str).encode()).hexdigest()}
def main():
 stamp=datetime.now().strftime('%Y%m%d-%H%M%S')
 backup=CORE/'backups'/('investment-evidence-upgrade-'+stamp);backup.mkdir(parents=True)
 with zipfile.ZipFile(backup/'source.zip','w',zipfile.ZIP_DEFLATED) as z:
  for root in (CORE,BASE/'wechat-investment-agent'):
   for p in root.rglob('*'):
    if any(x in p.parts for x in ('backups','runtime','test-deps','logs','acceptance','__pycache__')):continue
    if p.is_file() and p.suffix in ('.py','.sql','.html','.js','.css','.ps1'):
     z.write(p,str(p.relative_to(BASE)))
 with db.connection() as c:
  c.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ')
  tables=c.execute("SELECT tablename FROM pg_tables WHERE schemaname='wechat_agent_business' ORDER BY tablename").fetchall()
  for t in tables:
   rows=c.execute(sql.SQL('SELECT * FROM wechat_agent_business.{}').format(sql.Identifier(t['tablename']))).fetchall()
   (backup/(t['tablename']+'.json')).write_text(json.dumps(rows,ensure_ascii=False,default=str),encoding='utf-8')
  accounts=c.execute('SELECT * FROM alpha_whitelist_accounts ORDER BY whitelist_id').fetchall()
  (backup/'alpha_whitelist_accounts.json').write_text(json.dumps(accounts,ensure_ascii=False,default=str),encoding='utf-8')
  raw_query='SELECT id,content_hash,version FROM articles ORDER BY id'
  whitelist_query='SELECT * FROM wechat_agent_business.whitelist ORDER BY agent_id,whitelist_id'
  before={'raw':digest(c,raw_query),'whitelist':digest(c,whitelist_query)}
  (backup/'baseline.json').write_text(json.dumps(before),encoding='utf-8')
  c.execute((Path(__file__).parent/'investment_evidence_schema.sql').read_text('utf-8'))
  existing=c.execute("SELECT a.*,w.priority agent_priority FROM alpha_whitelist_accounts a JOIN wechat_agent_business.whitelist w USING(whitelist_id) WHERE w.agent_id='investment' AND a.account_type='B'").fetchall()
  for a in existing:
   iid=uid('investor',a['account_name'].casefold())
   c.execute('INSERT INTO wechat_agent_business.investors(investor_id,name) VALUES(%s,%s) ON CONFLICT(name) DO NOTHING',(iid,a['account_name']))
   iid=c.execute('SELECT investor_id FROM wechat_agent_business.investors WHERE name=%s',(a['account_name'],)).fetchone()['investor_id']
   # Retain all old source settings; MATCHED name alone is not upgraded to official ownership.
   c.execute('''INSERT INTO wechat_agent_business.investment_sources(source_id,investor_id,origin,candidate_account_name,whitelist_id,priority,account_status,identity_evidence)
    VALUES(%s,%s,'EXISTING_WHITELIST',%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING''',
    (uid('source',a['whitelist_id']),iid,a['matched_name'],a['whitelist_id'],a['agent_priority'],a['identity_status'],Jsonb(a['identity_evidence'] or {})))
  for priority,names in [('P0',P0),('P1',P1)]:
   for name in names:
    iid=uid('investor',name.casefold())
    c.execute('INSERT INTO wechat_agent_business.investors(investor_id,name) VALUES(%s,%s) ON CONFLICT(name) DO NOTHING',(iid,name))
    iid=c.execute('SELECT investor_id FROM wechat_agent_business.investors WHERE name=%s',(name,)).fetchone()['investor_id']
    if c.execute('SELECT 1 FROM wechat_agent_business.investment_sources WHERE investor_id=%s',(iid,)).fetchone():continue
    c.execute("INSERT INTO wechat_agent_business.investment_sources(source_id,investor_id,origin,priority,candidate_account_name) VALUES(%s,%s,'USER_CANDIDATE_20261119',%s,%s)", (uid('source-candidate',iid),iid,priority,name))
  after={'raw':digest(c,raw_query),'whitelist':digest(c,whitelist_query)}
  assert before==after,'Existing article or whitelist data changed'
  counts=c.execute('SELECT origin,count(*) n FROM wechat_agent_business.investment_sources GROUP BY origin ORDER BY origin').fetchall()
 report={'backup':str(backup),'original_data_unchanged':True,'baseline':before,'source_counts':counts,'candidate_accounts_verified':0,'candidate_accounts_enabled':0}
 (backup/'result.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
 shutil.copy2(Path(__file__).parent/'investment_evidence_schema.sql',CORE/'investment_evidence_schema.sql')
 print(json.dumps(report,ensure_ascii=False))
if __name__=='__main__':main()
