"""Reuse the original normal-HTTP collector with shared, durable admission."""
import hashlib,json,re
from pathlib import Path
from psycopg.types.json import Jsonb
import wi_db as db
import wi_channels as channels
from wi_acquisition import acquire_url
ROOT=db.ROOT.parent/'wechat-collector-core/runtime/public-body'
def retrieve(account,item):
 url=item['original_url'].replace('http://','https://',1)
 key=hashlib.sha256(('public-wechat-body|'+url).encode()).hexdigest()
 with db.connection() as guard:
  guard.execute('SELECT pg_advisory_lock(hashtextextended(%s,0))',('public-body:'+key,))
  try:
   old=db.one('SELECT * FROM wechat_agent_business.shared_requests WHERE request_key=%s',(key,))
   if old and old['status']=='SUCCEEDED' and old['response_path']:
    return {'article':json.loads(Path(old['response_path']).read_text('utf-8')),'cache_reused':True}
   if old and old['status'] in ('AUTH_REQUIRED','QUOTA_EXHAUSTED','RATE_LIMITED'):
    return {'status':old['status'],'error':old['error'],'request_sent':False}
   if old and old['attempts']>=3:return {'status':'FETCH_FAILED','error':'公开正文已达三次尝试上限','request_sent':False}
   # The original guard honors channel/host holds and independent public budget.
   try:channels.consume_request('public_wechat',host='mp.weixin.qq.com')
   except channels.ChannelBlocked as e:
    return {'status':e.channel_state,'error':channels.sanitize(str(e))[:500],'request_sent':False}
   db.one("""INSERT INTO wechat_agent_business.shared_requests(request_key,arguments,status,attempts)
    VALUES(%s,%s,'RUNNING',1) ON CONFLICT(request_key) DO UPDATE SET status='RUNNING',attempts=wechat_agent_business.shared_requests.attempts+1,updated_at=now() RETURNING request_key""",
    (key,Jsonb({'provider':'PUBLIC_WECHAT_HTTP','url':url})))
   try:
    article=acquire_url(url,source_kind='wechat',store_content=True);meta=article.get('metadata',{})
    observed=channels.record_http_result('public_wechat',meta.get('http_status'),meta.get('content_type',''),
     retry_after=meta.get('retry_after') or None,host='mp.weixin.qq.com',category=meta.get('restriction_category',''),
     evidence={'collector':'wechat-collector-core','integrity_status':article['integrity_status'],'source_url':url})
    if observed['state'] in ('AUTH_REQUIRED','QUOTA_EXHAUSTED','RATE_LIMITED'):
     status=observed['state'];error=article.get('error') or observed.get('reason','公开正文通道暂停')
    elif article['integrity_status'] in ('TITLE_ONLY','PARSE_FAILED','ACCESS_RESTRICTED') or not article.get('markdown','').strip():
     status='FETCH_FAILED';error=article.get('error') or article['integrity_status']
    else:
     norm=lambda s:re.sub(r'\W','',s or '').casefold()
     if (account.get('require_publisher') and not article.get('publisher')) or norm(article.get('title'))!=norm(item['title']) or (article.get('publisher') and norm(article['publisher'])!=norm(account['matched_name'])):
      status='MATCH_UNCERTAIN';error='网页标题或公众号名称与目录不一致，未写入正文'
     else:
      article.setdefault('metadata',{}).update(content_source='PUBLIC_WECHAT_HTTP',whitelist_id=account['whitelist_id'],collector='wechat-collector-core',provider_metadata_title=item['title'])
      ROOT.mkdir(parents=True,exist_ok=True);path=ROOT/(key+'.json');path.write_text(json.dumps(article,ensure_ascii=False),'utf-8')
      db.one("UPDATE wechat_agent_business.shared_requests SET status='SUCCEEDED',response_path=%s,error=NULL,updated_at=now() WHERE request_key=%s RETURNING request_key",(str(path),key))
      return {'article':article,'cache_reused':False}
   except channels.ChannelBlocked as e:status=e.channel_state;error=str(e)
   except Exception as e:status='FETCH_FAILED';error=str(e)
   error=channels.sanitize(error)[:700]
   db.one('UPDATE wechat_agent_business.shared_requests SET status=%s,error=%s,updated_at=now() WHERE request_key=%s RETURNING request_key',(status,error,key))
   return {'status':status,'error':error,'request_sent':True}
  finally:guard.execute('SELECT pg_advisory_unlock(hashtextextended(%s,0))',('public-body:'+key,))
