"""Bounded author-only queue, provenance layers, no model calls or paper corpus scans."""
import hashlib,json,re,uuid,time,ipaddress,socket
from datetime import datetime,timezone
from urllib.parse import urlsplit
from psycopg.types.json import Jsonb
from . import store

FORMAL={'published_journal','published_conference','published','journal_article','conference_paper'}
def digest(x):return hashlib.sha256(json.dumps(x,ensure_ascii=False,sort_keys=True,default=str).encode()).hexdigest()
def identifiers(p):
 out=[]
 for k in ('doi','arxiv_id'):
  v=str(p.get(k) or '').lower().strip().removeprefix('https://doi.org/').removeprefix('http://doi.org/')
  if v:out.append(k+':'+(re.sub(r'v\d+$','',v) if k=='arxiv_id' else v))
 title=re.sub(r'\W+','',str(p.get('title','')).casefold())
 if len(title)>=25:out.append('title:'+title)
 if not out:out.append('id:'+str(p.get('paper_id') or digest(p)))
 return out
def counts(papers,now=None):
 # Union transitive DOI/arXiv aliases. Formal version wins over preprint in same component.
 parent={}
 def find(x):
  parent.setdefault(x,x)
  if parent[x]!=x:parent[x]=find(parent[x])
  return parent[x]
 for p in papers:
  ids=identifiers(p)
  for x in ids[1:]:parent[find(x)]=find(ids[0])
 groups={}
 for p in papers:groups.setdefault(find(identifiers(p)[0]),[]).append(p)
 yr=(now or datetime.now(timezone.utc)).year
 formal=sum(any(p.get('publication_status') in FORMAL for p in ps) for ps in groups.values())
 recent=sum(any(str(p.get('publish_date') or p.get('year') or p.get('publication_year') or '')[:4].isdigit() and yr-2<=int(str(p.get('publish_date') or p.get('year') or p.get('publication_year'))[:4])<=yr for p in ps) for ps in groups.values())
 return formal,recent,len(groups)
def observe(c,aid,field,value,url,kind,status,at,quote,run=None):
 if value is None or not url or not str(url).startswith(('https://','http://')):return 0
 key=digest([str(aid),field,value,url,kind,status])
 r=c.execute('''INSERT INTO author_field_observations VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,now()) ON CONFLICT DO NOTHING RETURNING observation_id''',(key,aid,field,Jsonb(value),url,kind,at,status,quote,run)).fetchone()
 return int(bool(r))
def seed():
 result={'authors':0,'observations_inserted':0,'jobs_inserted':0,'stats_updated':0}
 with store.connection() as c:
  c.execute("SET LOCAL statement_timeout='10s'")
  rows=c.execute('''SELECT s.author_id,s.document,s.updated_at,d.document dd FROM author_profile_snapshots s LEFT JOIN LATERAL(SELECT document FROM researcher_dd_reports WHERE author_id=s.author_id ORDER BY published_at DESC LIMIT 1)d ON true''').fetchall()
  ext=c.execute('SELECT author_id,metadata FROM author_external_works WHERE author_id=ANY(%s::uuid[]) AND binding_status=\'confirmed\'',([str(x['author_id']) for x in rows],)).fetchall()
  eligible_ids={str(r['author_id']) for r in c.execute("SELECT DISTINCT author_id FROM author_field_observations WHERE author_id=ANY(%s::uuid[]) AND field_name='collection.eligibility' AND source_type IN ('A','B') AND verification_status IN ('source_supported','reviewed_existing','verified') AND source_url LIKE 'http%' AND field_value->>'basis' IN ('中国教育经历','公开中国教育经历','公开华人背景')",([str(x['author_id']) for x in rows],)).fetchall()}
  for row in rows:
   aid=row['author_id'];doc=row['document'];dd=row['dd'] or {};profile=doc['profile'];sources=dd.get('sources',{});proof={str(e['evidence_id']):e for e in doc['evidence']};result['authors']+=1
   for f in dd.get('fields',[]):
    for key in f.get('evidence_ids',[]):
     s=sources.get(key)
     if not s:continue
     url=s['url'];kind='A' if any(h in urlsplit(url).netloc for h in ('openalex.org','orcid.org','semanticscholar.org')) else 'B'
     status={'verified':'reviewed_existing','partial':'source_supported','conflict':'conflict','insufficient':'needs_review'}.get(f['status'],'needs_review')
     if f['key'] in ('review.scope','bibliography.coverage','bibliography.rsi','bibliography.publication'):kind='D';status='needs_review'
     result['observations_inserted']+=observe(c,aid,f['key'],f['value'],url,kind,status,s['checked_at'],s.get('quote',''))
   for f in doc['facts']:
    e=proof.get(str(f['evidence_id']))
    if e:result['observations_inserted']+=observe(c,aid,{'affiliation':'employment','asset':'assets','company':'company'}.get(f['kind'],f['kind'])+'.'+f['identity_key'],f['value'],e['source_url'],'B','reviewed_existing' if f['verification_status']=='verified' else 'source_supported',e['checked_at'],e['quote'])
   ps=doc['papers']+[e['metadata'] for e in ext if e['author_id']==aid]
   # Only bound works count; due-diligence bibliography can contain unresolved observations.
   pub,rec,total=counts(ps);complete=sum(bool(profile.get(k)) for k in ['personal_website','orcid','openalex_id','name_aliases'])
   priority='education_source_supported' if str(aid) in eligible_ids else 'background_unscreened'
   fp=digest([[(p.get('paper_id'),p.get('publication_status'),p.get('doi'),p.get('arxiv_id'),p.get('publish_date'),p.get('year')) for p in ps],profile])
   r=c.execute('''INSERT INTO author_collection_stats VALUES(%s,%s,%s,%s,%s,%s,%s,now()) ON CONFLICT(author_id) DO UPDATE SET published_count=excluded.published_count,recent_count=excluded.recent_count,observed_count=excluded.observed_count,identity_completeness=excluded.identity_completeness,priority_basis=excluded.priority_basis,source_fingerprint=excluded.source_fingerprint,updated_at=now() WHERE author_collection_stats.source_fingerprint<>excluded.source_fingerprint OR author_collection_stats.priority_basis<>excluded.priority_basis RETURNING author_id''',(aid,pub,rec,total,complete,priority,fp)).fetchone();result['stats_updated']+=int(bool(r))
   # Refresh changed snapshots or seven-day-old collection; do not enqueue a repeated immediate crawl.
   due=c.execute("SELECT 1 FROM author_collection_jobs WHERE author_id=%s AND (state IN ('pending','running','retry') OR updated_at>now()-interval '7 days') LIMIT 1",(aid,)).fetchone()
   if not due:
    c.execute("INSERT INTO author_collection_jobs(job_id,author_id) VALUES(%s,%s) ON CONFLICT DO NOTHING",(uuid.uuid4(),aid));result['jobs_inserted']+=1
  c.execute("INSERT INTO author_collection_events(event_type,details) VALUES('seed',%s)",(Jsonb(result),))
 return result
def public_url(url):
 p=urlsplit(url)
 if p.scheme not in ('https','http') or not p.hostname or p.username or p.password:raise ValueError('Invalid public source URL')
 for a in socket.getaddrinfo(p.hostname,p.port or (443 if p.scheme=='https' else 80)):
  if not ipaddress.ip_address(a[4][0]).is_global:raise ValueError('Non-public source address')
 return url
def retrieve(url,accounting=None):
 import requests
 from bs4 import BeautifulSoup
 for _ in range(4):
  public_url(url)
  if accounting is not None:accounting['http_requests']+=1
  r=requests.get(url,timeout=(5,10),allow_redirects=False,stream=True,headers={'User-Agent':'ResearchAuthorCollector/1.0'})
  if r.is_redirect:
   from urllib.parse import urljoin
   url=urljoin(url,r.headers['Location']);r.close();continue
  r.raise_for_status();parts=[];size=0
  for chunk in r.iter_content(65536):
   size+=len(chunk)
   if size>2000000:r.close();raise ValueError('Source size limit')
   parts.append(chunk)
  soup=BeautifulSoup(b''.join(parts),'html.parser');r.close()
  for e in soup(['script','style','nav','footer']):e.decompose()
  return dict(url=url,text=soup.get_text(' ',strip=True),collected_at=datetime.now(timezone.utc).isoformat())
 raise ValueError('Too many redirects')
def collect_one():
 accounting={'http_requests':0}
 with store.connection() as c:
  c.execute("UPDATE author_collection_jobs SET state='retry',due_at=now(),lease_until=NULL WHERE state='running' AND lease_until<now()")
  j=c.execute('''SELECT j.*,p.name,p.personal_website FROM author_collection_jobs j JOIN author_profiles p USING(author_id) JOIN author_collection_stats s USING(author_id) WHERE j.state IN ('pending','retry') AND j.due_at<=now() ORDER BY s.published_count DESC,s.recent_count DESC,s.identity_completeness DESC,j.author_id FOR UPDATE OF j SKIP LOCKED LIMIT 1''').fetchone()
  if not j:return None
  c.execute("UPDATE author_collection_jobs SET state='running',attempts=attempts+1,lease_until=now()+interval '3 minutes',updated_at=now() WHERE job_id=%s",(j['job_id'],))
 try:
  url=j['personal_website']
  if not url:raise ValueError('No confirmed author homepage; identity review required')
  cached=store.one("SELECT document FROM author_collection_http_cache WHERE url=%s AND collected_at>now()-interval '7 days'",(url,));network=not bool(cached)
  doc=cached['document'] if cached else retrieve(url,accounting);text=doc['text']
  # A homepage may mention many people: preserve snippets as source statements, never inferred degrees.
  patterns={'education.public_statement':r'(?:I |He |She |'+re.escape(j['name'])+r' )?(?:received|earned|obtained|completed|finished)[^.\n]{0,180}(?:Ph\.?D|bachelor|master|B\.S|B\.E)[^\n]{0,220}',
   'employment.public_statement':r'(?:I am|I’m|I\x27m|'+re.escape(j['name'])+r' is)[^.\n]{0,250}(?:Professor|professor|postdoc|researcher)[^.\n]{0,120}',
   'company.public_statement':r'(?:I am|I’m|I\x27m|I co-founded|'+re.escape(j['name'])+r' is)[^.\n]{0,200}(?:founder|CTO|CEO|company)[^.\n]{0,120}'}
  inserted=0
  with store.connection() as c:
   for field,pattern in patterns.items():
    for m in list(re.finditer(pattern,text))[:3]:
     inserted+=observe(c,j['author_id'],field,{'source_statement':m.group(0),'scope':'来源原文摘录，尚未结构化为确定学位、职务或企业角色'},doc['url'],'B','needs_review' if field.startswith('company') else 'source_supported',doc['collected_at'],m.group(0),j['job_id'])
   inserted+=structured_education(c,j['author_id'],doc,j['job_id'])
   education_score(c,j['author_id'])
   # Academic identifiers are stored as candidates; never merge based only on a name.
   for field,pattern in [('identity.orcid_candidate',r'\b\d{4}-\d{4}-\d{4}-\d{3}[\dX]\b'),('identity.openalex_candidate',r'https://openalex.org/A\d+')]:
    for m in list(re.finditer(pattern,text))[:3]:inserted+=observe(c,j['author_id'],field,m.group(0),doc['url'],'A' if 'openalex.org' in doc['url'] else 'B','needs_review',doc['collected_at'],m.group(0),j['job_id'])
   if network:c.execute('INSERT INTO author_collection_http_cache VALUES(%s,%s,now()) ON CONFLICT(url) DO UPDATE SET document=excluded.document,collected_at=now()',(url,Jsonb(doc)))
   info=dict(name=j['name'],observations_inserted=inserted,network_requests=int(network),http_requests=accounting['http_requests'],cache_hit=not network,model_calls=0,model_tokens=0,source_url=doc['url'])
   c.execute("UPDATE author_collection_jobs SET state='done',checkpoint=%s,lease_until=NULL,updated_at=now() WHERE job_id=%s",(Jsonb(info),j['job_id']))
   c.execute("INSERT INTO author_collection_events(job_id,author_id,event_type,details) VALUES(%s,%s,'done',%s)",(j['job_id'],j['author_id'],Jsonb(info)))
  return info
 except Exception as e:
  info=dict(name=j['name'],error=str(e)[:300],network_requests=int(bool(j['personal_website'])),http_requests=accounting['http_requests'],model_calls=0,model_tokens=0)
  with store.connection() as c:
   c.execute("UPDATE author_collection_jobs SET state=%s,error=%s,due_at=now()+interval '1 hour',lease_until=NULL,updated_at=now() WHERE job_id=%s",('failed' if j['attempts']>=2 else 'retry',info['error'],j['job_id']))
   c.execute("INSERT INTO author_collection_events(job_id,author_id,event_type,details) VALUES(%s,%s,'failed',%s)",(j['job_id'],j['author_id'],Jsonb(info)))
  return info
def structured_education(c,aid,doc,run=None):
 total=0
 pattern=r"(?:I|He|She) (?:received|earned|obtained|completed|finished) (?:my |his |her |a |an |the )?(Ph\.?D\.?|bachelor(?:'s)?(?: degree)?|B\.?S\.?|B\.?E\.?|Master(?:'s)?(?: degrees?)?)(?: degree)?(?: in [^.;,]{1,90}?)? (?:from|at) ([^.;\n]{2,220})"
 for m in re.finditer(pattern,doc['text'],re.I):
  deg=m.group(1);key='phd' if deg.lower().startswith('ph') else 'master' if deg.lower().startswith('master') else 'bachelor';inst=re.split(r',| in (?:[A-Za-z]+ )?\d{4}| advised| where | and my | and won | with | supervised',m.group(2))[0].strip()
  if ('Department' in inst or 'class' in inst) and ' at ' in inst:inst=inst.rsplit(' at ',1)[1].strip()
  if 'class' in inst and ',' in m.group(2):inst=re.split(r' where | in \d{4}| and ',m.group(2).split(',',1)[1])[0].strip()
  if len(inst)<3:continue
  total+=observe(c,aid,'education.'+key+'.source_supported',dict(degree=deg,institution=inst,graduation_year=None,note='本人/官方来源明确的学位陈述；名称未做院校实体合并，年份未猜测'),doc['url'],'B','source_supported',doc['collected_at'],m.group(0),run)
 return total

def statistics():
 with store.connection() as c:
  return dict(authors=c.execute('SELECT count(*) n FROM author_profiles').fetchone()['n'],queue=c.execute('SELECT state,count(*) n FROM author_collection_jobs GROUP BY state').fetchall(),
   fields=c.execute("SELECT split_part(field_name,'.',1) category,count(*) records,count(DISTINCT author_id) authors FROM author_field_observations GROUP BY 1").fetchall(),
   quality=c.execute('SELECT source_type,verification_status,count(*) n FROM author_field_observations GROUP BY 1,2').fetchall(),
   mutations=c.execute("SELECT count(*) observations FROM author_field_observations").fetchone(),
   calls=c.execute("SELECT COALESCE(sum((details->>'network_requests')::int),0) network_requests,COALESCE(sum((details->>'model_calls')::int),0) model_calls,COALESCE(sum((details->>'model_tokens')::int),0) model_tokens FROM author_collection_events").fetchone())

def education_score(c,aid):
 rows=c.execute("SELECT * FROM author_field_observations WHERE author_id=%s AND field_name ~ '^education[.](bachelor|master|phd)(_[a-z]+)?[.]source_supported$' AND field_value->>'degree' IS NOT NULL AND verification_status='source_supported' ORDER BY collected_at DESC",(aid,)).fetchall()
 if not rows:return
 row=max(rows,key=lambda x:75 if x['field_name'].startswith('education.phd') else 65 if x['field_name'].startswith('education.master') else 55);score=75 if row['field_name'].startswith('education.phd') else 65 if row['field_name'].startswith('education.master') else 55
 # No degree inferred from PhD-student, advisor, lab-member, or institution prestige.
 doc=dict(dimension_key='education',dimension_name='院校学历',score=score,confidence=.6,verification_status='来源支持的初评；未独立核验',evidence_count=1,explanation='学历规则：明确取得的本科55、硕士65、博士75；采用已披露最高学位，未披露的更高学位不推断。此为训练阶段指标，不是学校声望或研究能力排名。',evidence_items=[dict(title='学位明确陈述',type=row['source_type'],url=row['source_url'],note=row['quote'],updated_at=str(row['collected_at']))],updated_at=str(row['collected_at']),missing_data_flag=True,missing_data_status='起止时间、完整学历和专业仍可能缺失',scoring_version='source-supported-education-v1',details=[])
 c.execute('INSERT INTO author_collection_scores VALUES(%s,\'education\',%s,now()) ON CONFLICT(author_id,metric_name) DO UPDATE SET document=excluded.document,updated_at=now() WHERE author_collection_scores.document<>excluded.document',(aid,Jsonb(doc)))

def structured_refresh():
 import requests
 with store.connection() as c:rows=c.execute("SELECT author_id,external_id FROM author_identity_claims WHERE provider='openalex' AND status='confirmed'").fetchall()
 for row in rows:
  ident=row['external_id'].rstrip('/').split('/')[-1]
  if not re.fullmatch('A[0-9]+',ident):continue
  url='https://api.openalex.org/authors/'+ident
  if store.one("SELECT 1 FROM author_collection_http_cache WHERE url=%s AND collected_at>now()-interval '7 days'",(url,)):continue
  info={'provider':'OpenAlex','network_requests':1,'http_requests':1,'model_calls':0,'model_tokens':0}
  try:
   r=requests.get(url,timeout=(5,10));r.raise_for_status();d=r.json();assert d['id'].endswith('/'+ident)
   with store.connection() as c:
    info['observations_inserted']=observe(c,row['author_id'],'citations.openalex',dict(openalex_id=d['id'],works_count=d.get('works_count'),citation_count=d.get('cited_by_count'),summary_stats=d.get('summary_stats'),counts_by_year=d.get('counts_by_year'),note='提供方统计，不等于本平台完整论文目录或领域归一化影响力'),url,'A','source_supported',datetime.now(timezone.utc),json.dumps(d,ensure_ascii=False)[:500])
    c.execute('INSERT INTO author_collection_http_cache VALUES(%s,%s,now()) ON CONFLICT(url) DO UPDATE SET document=excluded.document,collected_at=now()',(url,Jsonb(d)))
    c.execute("INSERT INTO author_collection_events(author_id,event_type,details) VALUES(%s,'structured_api',%s)",(row['author_id'],Jsonb(info)))
  except Exception as e:
   info['error']=str(e)[:250]
   with store.connection() as c:c.execute("INSERT INTO author_collection_events(author_id,event_type,details) VALUES(%s,'structured_api_failure',%s)",(row['author_id'],Jsonb(info)))
