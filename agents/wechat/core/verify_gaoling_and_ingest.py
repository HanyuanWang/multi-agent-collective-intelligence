"""One bounded real-provider test. Reuses saved responses, no network calls."""
import sys,json,hashlib
from pathlib import Path
from urllib.parse import urlsplit,parse_qs
B=Path(r'D:\YanXu\investment-agent');C=B/'wechat-collector-core';OUT=C/'runtime/investment-upgrade'
sys.path[:0]=[str(C),str(B/'wechat-intelligence'),str(B/'.local-deps')]
import wi_db as db
from psycopg.types.json import Jsonb
from wechat_investment_evidence import uid
import wechat_collector_shared as shared
from wi_collection_ui import body_admission_reason

def main():
 official={'url':'https://www.hillhouseinvestment.cn/','retrieval_method':'web.open','retrieved_on':'2026-11-19',
  'heading':'关于谨防假冒高瓴“发放基金”的风险提示及严正声明','document_date':'2025年6月',
  'quote':'微信公众号为“高瓴时间”（微信号Hillhouse_Time）及“高瓴创投”（微信号GL_Ventures）',
  'location':'官方声明第一条，网页抽取第37行','local_http_error':'独立Python抓取SSL握手失败；证据为web.open实际返回片段，不冒充原始HTML快照。'}
 p=OUT/'gaoling-official-evidence.json';p.write_text(json.dumps(official,ensure_ascii=False,indent=2),encoding='utf-8')
 account=json.loads((OUT/'account-search/高瓴创投.json').read_text('utf-8'))['records'][0]
 response=json.loads((OUT/'gaoling-article-check.json').read_text('utf-8'))['text'];items,counts=shared.parse_page(response)
 assert len(items)==5 and all(parse_qs(urlsplit(x['original_url']).query).get('__biz')==[account['supplier_id']] for x in items)
 evidence={'official':official,'provider_account':account,'article_identifier_check':'5/5 original URL biz equal supplier_id','verification_basis':'官方明确账号名称及微信号声明、唯一Alpha派同名记录、实际文章账号与biz一致。','evidence_path':str(p)}
 with db.connection() as c:
  s=c.execute("SELECT s.* FROM wechat_agent_business.investment_sources s JOIN wechat_agent_business.investors i USING(investor_id) WHERE i.name='高瓴创投' FOR UPDATE").fetchone()
  wid='alpha-'+uid('高瓴创投')[:16]
  existing=c.execute('SELECT whitelist_id FROM alpha_whitelist_accounts WHERE biz=%s',(account['supplier_id'],)).fetchone()
  if existing:wid=existing['whitelist_id']
  else:c.execute("INSERT INTO alpha_whitelist_accounts(whitelist_id,account_name,account_type,priority,stage,matched_name,biz,identity_status,enabled,last_checked_at,identity_evidence) VALUES(%s,'高瓴创投','B','P0',2,'高瓴创投',%s,'MATCHED',true,now(),%s)",(wid,account['supplier_id'],Jsonb(evidence)))
  c.execute("INSERT INTO wechat_agent_business.whitelist(agent_id,whitelist_id,enabled,priority) VALUES('investment',%s,true,'P0') ON CONFLICT DO NOTHING",(wid,))
  c.execute("UPDATE wechat_agent_business.investment_sources SET whitelist_id=%s,official_website=%s,account_status='MATCHED',official_identity_status='VERIFIED',identity_evidence=%s,enabled=true,is_active=true,last_article_at=%s,last_checked_at=now() WHERE source_id=%s",(wid,official['url'],Jsonb(evidence),items[0]['published_at'],s['source_id']))
  log_id=uid('official-gaoling-20261119',s['source_id'])
  c.execute("INSERT INTO wechat_agent_business.source_verification_logs(log_id,source_id,action,evidence,result) VALUES(%s,%s,'OFFICIAL_DECLARATION_AND_PROVIDER_CHECK',%s,'VERIFIED') ON CONFLICT DO NOTHING",(log_id,s['source_id'],Jsonb(evidence)))
 ac=db.one('SELECT * FROM alpha_whitelist_accounts WHERE whitelist_id=%s',(wid,));results=[]
 for item in items:
  reason=body_admission_reason(item['title'],item.get('body',''))
  if reason:results.append({'title':item['title'],'status':'NO_ADMISSIBLE_BODY','reason':reason});continue
  result=shared.save_body(ac,item,'2025-01-01','2026-11-19',str(OUT/'gaoling-article-check.json'));results.append({'title':item['title'],**result})
 # Persist all body outcomes before business extraction; short final batches count.
 (OUT/'gaoling-first-five-body-checkpoint.json').write_text(json.dumps(results,ensure_ascii=False,indent=2),encoding='utf-8')
 from wechat_business_extract import analyze,persist
 for r in results:
  if r.get('article_id'):
   row=db.one('SELECT * FROM articles WHERE id=%s',(r['article_id'],));persist(row,analyze(row))
 states=db.rows('SELECT id,integrity_status,length(document->>\'markdown\') chars FROM articles WHERE id=ANY(%s)',([r['article_id'] for r in results if r.get('article_id')],))
 report={'account':account,'coverage':{'returned':5,'total_reported':counts[0],'page':1,'pages_reported':counts[2],'status':'PARTIAL_HISTORY'},'results':results,'database_body_states':states}
 (OUT/'gaoling-first-five-results.json').write_text(json.dumps(report,ensure_ascii=False,indent=2,default=str),encoding='utf-8');print(json.dumps(report,ensure_ascii=False,default=str))
if __name__=='__main__':main()
