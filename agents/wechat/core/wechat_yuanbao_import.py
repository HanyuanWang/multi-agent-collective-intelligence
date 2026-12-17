"""Import visible search evidence only; snippets never become corpus bodies."""
from datetime import date
from urllib.parse import urlsplit,parse_qs,urlunsplit,urlencode
import hashlib
from psycopg.types.json import Jsonb

DDL='''CREATE TABLE IF NOT EXISTS wechat_agent_business.yuanbao_search_evidence (
 evidence_id text PRIMARY KEY, run_id text NOT NULL REFERENCES wechat_agent_business.weekly_collection_runs(run_id),
 whitelist_id text NOT NULL, title text NOT NULL, source_account text NOT NULL,
 published_at date, displayed_date text, original_url text NOT NULL, canonical_url text NOT NULL,
 discovery_url text NOT NULL, snippet text NOT NULL DEFAULT '',
 content_status text NOT NULL DEFAULT 'TITLE_ONLY', match_status text NOT NULL,
 reason text, article_id text, imported_at timestamptz NOT NULL DEFAULT now(),
 UNIQUE(run_id,whitelist_id,canonical_url))'''

def checked_url(value,hosts):
 u=urlsplit(value)
 if u.scheme not in ('http','https') or u.hostname not in hosts or u.username or u.password or u.port not in (None,80,443):
  raise ValueError('URL必须来自允许的公开来源域名')
 return u

def canonical_url(value):
 u=checked_url(value,{'mp.weixin.qq.com'})
 if u.path!='/s' and not u.path.startswith('/s/'):raise ValueError('必须提供微信文章链接')
 args=parse_qs(u.query,keep_blank_values=True)
 if u.path=='/s':
  if not all(args.get(k) for k in ('__biz','mid','idx','sn')):raise ValueError('长链接缺少文章标识')
  query=urlencode({k:args[k][0] for k in ('__biz','mid','idx','sn')})
 else:query=''
 return urlunsplit(('https','mp.weixin.qq.com',u.path,query,''))

def classify(source,item):
 canonical=canonical_url(item['original_url'])
 checked_url(item['discovery_url'],{'so.qq.com','www.so.qq.com'})
 if item['source_account'].strip()!=source['account_name'].strip():return canonical,'SOURCE_MISMATCH','搜索结果公众号与白名单来源不一致'
 published=item.get('published_at')
 if not published:return canonical,'DATE_UNCONFIRMED','仅显示相对日期，未推断具体发布日期'
 when=date.fromisoformat(str(published))
 if not date.fromisoformat(str(source['target_start']))<=when<=date.fromisoformat(str(source['target_end'])):
  return canonical,'OUT_OF_RANGE','不在本周任务日期范围'
 return canonical,'BODY_PENDING','公众号名称与日期通过；无需预先核实账号身份，正文仍需核对标题和发布公众号'

def import_results(conn,run_id,whitelist_id,items):
 source=conn.execute('''SELECT * FROM wechat_agent_business.weekly_source_results
  WHERE run_id=%s AND whitelist_id=%s FOR UPDATE''',(run_id,whitelist_id)).fetchone()
 if not source:raise ValueError('该账号不属于本周任务启用白名单')
 if not 1<=len(items)<=20:raise ValueError('每批导入1至20条')
 prepared=[]
 for item in items:
  if not item['title'].strip():raise ValueError('文章标题不能为空')
  canonical,status,reason=classify(source,item)
  eid=hashlib.sha256((run_id+'|'+whitelist_id+'|'+canonical).encode()).hexdigest()[:32]
  prepared.append((item,canonical,status,reason,eid))
 inserted=0;rows=[]
 batch_id=hashlib.sha256((run_id+'|'+whitelist_id+'|'+ '|'.join(sorted(p[1] for p in prepared))).encode()).hexdigest()[:32]
 for item,canonical,status,reason,eid in prepared:
  added=conn.execute('''INSERT INTO wechat_agent_business.yuanbao_search_evidence
   (evidence_id,run_id,whitelist_id,title,source_account,published_at,displayed_date,original_url,
    canonical_url,discovery_url,snippet,match_status,reason)
   VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING RETURNING evidence_id''',
   (eid,run_id,whitelist_id,item['title'],item['source_account'],item.get('published_at'),item.get('displayed_date'),
    item['original_url'],canonical,item['discovery_url'],item.get('snippet',''),status,reason)).fetchone()
  inserted+=bool(added)
  if added:
   conn.execute('UPDATE wechat_agent_business.yuanbao_search_evidence SET batch_id=%s WHERE evidence_id=%s',(batch_id,eid))
  rows.append(dict(conn.execute('SELECT evidence_id,match_status,reason,content_status FROM wechat_agent_business.yuanbao_search_evidence WHERE evidence_id=%s',(eid,)).fetchone()))
 conn.execute('''UPDATE wechat_agent_business.weekly_source_results SET yuanbao_match_status='EVIDENCE_IMPORTED',
  updated_at=now() WHERE run_id=%s AND whitelist_id=%s''',(run_id,whitelist_id))
 return {'imported':inserted,'existing':len(items)-inserted,'batch_id':batch_id,'corpus_articles_added':0,'full_text':0,'rows':rows}
