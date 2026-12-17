"""Public-source field checks. No data provider keys; no inferred identity merging."""
import datetime,hashlib,json,re,time,urllib.request,urllib.parse,urllib.error,uuid,socket,ipaddress
import pg_store as s
from bs4 import BeautifulSoup
from entity_gate import name_gate
from psycopg.types.json import Jsonb
OFFICIAL_SEEDS={'OpusClip':['https://www.opus.pro/blog/opusclip-celebrates-30m-in-funding-and-the-launch-of-clipanything','https://www.opus.pro/blog/opusclip-raises-a-new-round-of-funding-from-softbank-and-launches-opussearch'],'Medeo':['https://www.medeo.app/about']}
MEDIA=['36kr.com','cyzone.cn','pedaily.cn','chinaventure.com.cn','geekpark.net','jiqizhixin.com','qbitai.com']
class PublicFetchRestricted(RuntimeError):pass

def public_source_requires_verification(title,content):
 # A public news article can contain an optional SMS-login widget. Its
 # 'send code' button is not evidence that reading the article is blocked.
 return bool(re.search(r'captcha|verify you are human|安全验证|请(?:完成|通过|输入).{0,8}验证码|访问受限|访问过于频繁',(title or '')+'\n'+content[:1500],re.I))

def valid_public_url(url):
 u=urllib.parse.urlsplit(url)
 if u.scheme!='https' or not u.hostname or u.username or u.password:raise PublicFetchRestricted('HTTPS_PUBLIC_URL_REQUIRED')
 for row in socket.getaddrinfo(u.hostname,443,type=socket.SOCK_STREAM):
  if not ipaddress.ip_address(row[4][0]).is_global:raise PublicFetchRestricted('NONPUBLIC_ADDRESS_DENIED')
 return u
class Redirects(urllib.request.HTTPRedirectHandler):
 def redirect_request(self,req,fp,code,msg,headers,newurl):
  valid_public_url(newurl);return super().redirect_request(req,fp,code,msg,headers,newurl)
def fetch(url):
 valid_public_url(url)
 request=urllib.request.Request(url,headers={'User-Agent':'VentureIntelligence/1.0 public research contact local-user'})
 try:
  with urllib.request.build_opener(Redirects).open(request,timeout=18) as r:
   if 'text/html' not in r.headers.get('Content-Type',''):raise PublicFetchRestricted('HTML_REQUIRED')
   data=r.read(1500000);encoding=r.headers.get_content_charset() or 'utf-8'
 except urllib.error.HTTPError as e:raise PublicFetchRestricted('HTTP_'+str(e.code)) from None
 html=data.decode(encoding,errors='replace');soup=BeautifulSoup(html,'html.parser')
 for tag in soup(['script','style','nav','footer','header']):tag.decompose()
 content=soup.get_text('\n',strip=True)
 if public_source_requires_verification(soup.title.get_text(strip=True) if soup.title else '',content):raise PublicFetchRestricted('PUBLIC_SOURCE_VERIFICATION_REQUIRED')
 return soup.title.get_text(strip=True) if soup.title else url,content,soup

def source(c,url,kind,title,content):
 h=hashlib.sha256(content.encode()).hexdigest();sid=uuid.uuid4();row=c.execute('INSERT INTO verification_sources(id,url,source_type,title,content,content_hash) VALUES(%s,%s,%s,%s,%s,%s) ON CONFLICT(url,content_hash) DO UPDATE SET title=excluded.title RETURNING id',(sid,url,kind,title,content,h)).fetchone();return row['id']
def excerpt(content,name):
 pos=content.casefold().find(name.casefold())
 if pos<0:return None
 start=max(0,content.rfind('\n',0,pos)+1);end=content.find('\n',pos+len(name));return content[start:end if end>=0 else min(len(content),pos+500)][:1000]

def run_one():
 with s.db() as lock:
  if not lock.execute("SELECT pg_try_advisory_lock(hashtext('xhs_public_verifier')) AS ok").fetchone()['ok']:return {'status':'busy'}
  try:
   with s.db() as c:
    recent=c.execute("SELECT 1 FROM job_logs WHERE status='public_verification' AND at>now()-interval '60 seconds' LIMIT 1").fetchone()
    if recent:return {'status':'paced'}
    co=c.execute("SELECT co.* FROM companies co WHERE merged_into IS NULL AND status NOT IN ('extraction_rejected','non_company') AND NOT EXISTS(SELECT 1 FROM entity_validation ev WHERE ev.company_id=co.id) ORDER BY CASE WHEN co.name IN ('OpusClip','Medeo') THEN 0 ELSE 1 END LIMIT 1").fetchone()
    if not co:return {'status':'idle'}
    gate=name_gate(co['name'])
    if gate:
     c.execute('INSERT INTO entity_validation(company_id,entity_type,status,reason) VALUES(%s,%s,%s,%s)',(co['id'],'noise_or_unresolved','rejected_name' if gate!='needs_manual_name_review' else 'pending',gate))
     if gate!='needs_manual_name_review':c.execute("UPDATE companies SET status='extraction_rejected' WHERE id=%s",(co['id'],))
     return {'status':'name_gate','name':co['name']}
   urls=list(OFFICIAL_SEEDS.get(co['name'],[]));errors=[]
   if not urls:
    try:
     url='https://www.bing.com/search?q='+urllib.parse.quote('"'+co['name']+'" AI 融资 官网')
     title,content,soup=fetch(url)
     for a in soup.select('li.b_algo h2 a'):
      href=a.get('href','');host=urllib.parse.urlsplit(href).hostname or ''
      if any(host==d or host.endswith('.'+d) for d in MEDIA):urls.append(href)
     # Search snippets are leads only, never facts or independent verification.
     with s.db() as c:source(c,url,'search_index_only',title,content)
    except Exception as e:errors.append(type(e).__name__+':'+str(e)[:120])
   matched=0
   for url in urls[:2]:
    try:
     title,content,_=fetch(url);quote=excerpt(content,co['name'])
     with s.db() as c:
      sid=source(c,url,'official_candidate' if co['name'] in OFFICIAL_SEEDS else 'media',title,content)
      if quote:
       matched+=1;c.execute('INSERT INTO field_verifications(id,company_id,field,claimed_value,observed_value,status,source_id,quote,locator) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s)',(uuid.uuid4(),co['id'],'name',co['name'],co['name'],'public_name_match_identity_pending',sid,quote,'public_html:text'))
      events=c.execute('SELECT * FROM investment_events WHERE company_id=%s AND announcement_status NOT LIKE %s',(co['id'],'duplicate_of:%')).fetchall()
      for event in events:
       values=[(key,event.get(key)) for key in ['round','amount_text','currency','event_date']]
       values += [('investor',i) for i in (event.get('investors') or []) if isinstance(i,str)]
       for field,val in values:
        if not val:continue
        val=str(val)
        pos=content.find(val);field_quote=content[max(0,pos-100):pos+len(val)+200] if pos>=0 else None
        c.execute('INSERT INTO field_verifications(id,company_id,event_id,field,claimed_value,observed_value,status,source_id,quote,locator) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)',(uuid.uuid4(),co['id'],event['id'],field,val,val if pos>=0 else None,'text_match_event_identity_pending' if pos>=0 else 'not_confirmed',sid,field_quote,'public_html:text'))
      c.execute("INSERT INTO job_logs(status,detail) VALUES('public_verification',%s)",(co['name']+' | '+url+' | raw source and field evidence stored; no automatic whole-event verification',))
     time.sleep(2)
    except Exception as e:errors.append(type(e).__name__+':'+str(e)[:120])
   with s.db() as c:
    c.execute('INSERT INTO entity_validation(company_id,entity_type,status,reason) VALUES(%s,%s,%s,%s) ON CONFLICT(company_id) DO UPDATE SET status=excluded.status,reason=excluded.reason,updated_at=now()',(co['id'],'candidate_company_or_product','public_sources_found_identity_pending' if matched else 'pending_public_evidence',json.dumps({'matches':matched,'errors':errors},ensure_ascii=False)))
    if not matched:c.execute("INSERT INTO job_logs(status,detail) VALUES('public_verification',%s)",(co['name']+' | no authoritative identity conclusion; '+json.dumps(errors),))
   return {'status':'source_checked','name':co['name'],'source_matches':matched,'errors':errors}
  finally:lock.execute("SELECT pg_advisory_unlock(hashtext('xhs_public_verifier'))")
if __name__=='__main__':print(json.dumps(run_one(),ensure_ascii=False),flush=True)
