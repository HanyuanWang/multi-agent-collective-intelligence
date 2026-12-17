"""Source-attributed person profiles and many-to-many company relationships."""
import re,json,uuid,hashlib,datetime
import pg_store as s
from entity_classification_rules import startup_status

DDL='''CREATE TABLE IF NOT EXISTS entity_people(person_id uuid PRIMARY KEY,person_key text UNIQUE NOT NULL,name text,public_handle text,startup_status text NOT NULL CHECK(startup_status IN ('FOUNDER_CONFIRMED','STARTUP_RELATED','NO_STARTUP_EVIDENCE','UNKNOWN')),data jsonb NOT NULL,input_hash text NOT NULL,updated_at timestamptz DEFAULT now());
CREATE TABLE IF NOT EXISTS entity_person_sources(person_id uuid REFERENCES entity_people,note_id text REFERENCES raw_notes,evidence jsonb NOT NULL,PRIMARY KEY(person_id,note_id));
CREATE TABLE IF NOT EXISTS entity_person_companies(person_id uuid REFERENCES entity_people,company_id uuid REFERENCES companies,relation text,note_id text REFERENCES raw_notes,evidence jsonb NOT NULL,PRIMARY KEY(person_id,company_id,relation,note_id));
CREATE TABLE IF NOT EXISTS entity_people_revisions(id bigserial PRIMARY KEY,person_id uuid REFERENCES entity_people,old_value jsonb,new_value jsonb,changed_at timestamptz DEFAULT now());
ALTER TABLE entity_people ADD COLUMN IF NOT EXISTS merged_into uuid REFERENCES entity_people(person_id);
CREATE TABLE IF NOT EXISTS entity_person_merges(old_person_id uuid PRIMARY KEY REFERENCES entity_people,new_person_id uuid REFERENCES entity_people,reason text NOT NULL,evidence jsonb NOT NULL,created_at timestamptz DEFAULT now());'''

def valid_evidence(c,e,nid):
 e=dict(e);origin=e.get('source_note_id') or nid;text=e.get('text') or ''
 if not text and e.get('url'):text=e['url'];e['text']=text
 if not text:return None
 if e.get('type')=='AUTHOR_PROFILE':
  row=c.execute('select profile_text,source_url from ama_author_profile_evidence where note_id=%s',(origin,)).fetchone()
  if not row or (e.get('source_url') and e['source_url']!=row['source_url']):return None
  start=e.get('start');end=e.get('end')
  if not isinstance(start,int) or not isinstance(end,int) or row['profile_text'][start:end]!=text:return None
  e['note_id']=origin
 elif e.get('type')=='AUTHOR_REPLY' and e.get('comment_key'):
  row=c.execute('select content from ama_comments where note_id=%s and comment_key=%s and is_note_author',(origin,e['comment_key'])).fetchone()
  if not row:return None
  start=e.get('start');end=e.get('end')
  if not isinstance(start,int) or not isinstance(end,int) or row['content'][start:end]!=text:return None
  e['note_id']=origin
 elif e.get('type')=='IMAGE_OCR' and e.get('evidence_id'):
  row=c.execute('select e.evidence_text,a.note_id,e.image_id,e.evidence_bbox from image_evidence e join image_assets a using(image_id) where e.evidence_id=%s',(e['evidence_id'],)).fetchone()
  if not row or row['note_id']!=origin or text not in row['evidence_text']:return None
  e.update(note_id=row['note_id'],image_id=str(row['image_id']),bbox=row['evidence_bbox'])
 else:
  row=c.execute('select body,payload from raw_notes where note_id=%s',(origin,)).fetchone()
  if not row:return None
  source=row['payload'].get('title','') if e.get('type')=='NOTE_TITLE' else row['payload'].get('author_nickname','') if e.get('type')=='AUTHOR_NICKNAME' else row['body'] or ''
  start=e.get('start');end=e.get('end')
  if not isinstance(start,int) or not isinstance(end,int) or source[start:end]!=text:return None
  e['note_id']=origin
 return e

def run():
 counts={'persons_written':0,'cached':0,'invalid_evidence':0,'ambiguous_company_names':0}
 with s.db() as c:
  c.execute(DDL)
  aliases={}
  for r in c.execute("select id,name from companies where merged_into is null and status not in ('merged','extraction_rejected')").fetchall():aliases.setdefault(r['name'],set()).add(r['id'])
  for r in c.execute('select a.alias,a.company_id from company_aliases a join companies c on c.id=a.company_id where a.verified and c.merged_into is null').fetchall():aliases.setdefault(r['alias'],set()).add(r['company_id'])
  rows=c.execute('select p.*,n.body,n.original_url from ama_profile_documents p join raw_notes n using(note_id) order by p.note_id').fetchall()
  from entity_team_profiles import extract as extract_team
  team_notes=c.execute("select note_id,body,original_url from raw_notes where body ~ '(核心团队|创始团队)' order by note_id").fetchall()
  for n in team_notes:
   for bio in extract_team(n,aliases):rows.append({**n,'structured':bio})
  # Non-AMA self-introductions have their own source rows. Do not reopen AMA
  # materials previously excluded by the dedicated quality review.
  additional=c.execute("select note_id,body,payload,original_url from raw_notes n where coalesce(body,'')<>'' and not exists(select 1 from ama_profile_documents p where p.note_id=n.note_id) and (coalesce(payload->>'title','')||body) !~* 'AMA|ask me anything|有问必答' and body ~ '我是' order by note_id").fetchall()
  for n in additional:
   intro=re.search(r'我是([\u4e00-\u9fff]{2,4})[，,]',n['body'][:350])
   if not intro or re.search(r'虚构|虚拟人物|角色扮演',n['body'][:350]):continue
   if not re.search(r'AI|人工智能|机器人|大模型|智能体|教授|研究所',n['body'],re.I):continue
   fields={k:[] for k in ('affiliations','career','education','projects','topics','links')}
   patterns={'affiliations':r'大学|研究所|教授|创始人|CEO|CTO|博士','career':r'曾任|此前|离职|工作经历','education':r'毕业|硕士|博士|Ph\.?D','projects':r'产品|平台|创办|开发','topics':r'研究|专注|方向'}
   for m in re.finditer(r'[^\n。！？]+',n['body']):
    if m.group().lstrip().startswith('#') or re.search(r'招聘|招募|岗位|欢迎|寻找',m.group()):continue
    for field,pattern in patterns.items():
     if re.search(pattern,m.group(),re.I):fields[field].append({'text':m.group(),'start':m.start(),'end':m.end(),'type':'NOTE_TEXT'})
   bio={'document_type':'NON_AMA_SELF_INTRODUCTION','name':intro[1],'name_evidence':{'text':intro[1],'start':intro.start(1),'end':intro.end(1),'type':'NOTE_TEXT'},'fields':fields,'author_id':n['payload'].get('author_id'),'public_handle':n['payload'].get('author_nickname')}
   rows.append({**n,'structured':bio})
  grouped={}
  for row in rows:
   bio=row['structured'];nid=row['note_id'];self_source=bio.get('document_type') in ('SELF_INTRODUCTION','TEAM_INTRODUCTION','PRODUCT_DEVELOPER_AMA','AUTHOR_AMA_FOLLOWUP','NON_AMA_SELF_INTRODUCTION')
   name_ev=valid_evidence(c,bio.get('name_evidence') or {},nid)
   name=bio.get('name') if name_ev else None
   # A named guest is a source-scoped person mention, never the publishing author.
   if not self_source and not name:continue
   key=('author:'+str(bio.get('author_id') or nid)+':'+str(name or 'public_handle')) if self_source else 'guest:'+nid+':'+name
   p=grouped.setdefault(key,{'name':name,'public_handle':bio.get('public_handle') if self_source else None,'person_basis':'AUTHOR_SELF_DISCLOSURE' if self_source else 'THIRD_PARTY_NAMED_GUEST','fields':{},'sources':[],'relations':[],'name_evidence':[]})
   if name_ev:p['name_evidence'].append(name_ev)
   if bio.get('document_type')=='THIRD_PARTY_TEAM_PROFILE':
    edge=bio.get('team_relation',{});ev=valid_evidence(c,edge,nid);ctx=valid_evidence(c,edge.get('company_context',{}),nid)
    if ev and ctx and name_ev and name in ev['text']:p['relations'].append(ev)
   p['sources'].append({'note_id':nid,'url':row['original_url']})
   for field,items in (bio.get('fields') or {}).items():
    for e in items:
     ev=valid_evidence(c,e,nid)
     if ev and (self_source or (name and name in ev['text'])):p['fields'].setdefault(field,[]).append(ev)
     elif not ev:counts['invalid_evidence']+=1
   # Only an explicit self/name + company + role statement establishes the edge.
   for field in ('affiliations','career','projects'):
    for e in p['fields'].get(field,[]):
     text=e['text']
     if re.search(r'招聘|寻找|招募|计划|拟|讨论|如何|希望|曾任|此前|离职',text):continue
     for alias,ids in aliases.items():
      if len(alias)<2 or alias not in text:continue
      if any(alias!=other and alias in other and other in text for other in aliases):continue
      prefix=(r'(?:我是|我担任|我作为|'+re.escape(name)+r')' if name else r'(?:我是|我担任|我作为)') if self_source else re.escape(name)
      found=re.search(prefix+r'[^。！？\n]{0,80}?'+re.escape(alias)+r'(?:[（(][^（）()\n]{1,45}[）)])?(?:的)?\s*(联合创始人|创始人|CEO|CTO|工程师|研究员|顾问|员工)',text,re.I)
      if not found:continue
      # A longer public biography must not cross an explicit change of subject.
      if re.search(r'他是|她是|他们|她们|其创始人|创始人是|介绍一下|提到|例如|比如|推荐',found.group()):continue
      if len(ids)!=1:counts['ambiguous_company_names']+=1;continue
      role=found[1]
      if re.match(r'^[ &＆、]*(联合创始人|创始人)',text[found.end():]):role='创始人'
      relation='founder' if '创始人' in role else 'executive' if role.upper() in ('CEO','CTO') else 'advisor' if role=='顾问' else 'employee'
      p['relations'].append(dict(e,company_id=str(next(iter(ids))),relation=relation,subject_attributed=True,attribution='explicit_person_company_role'))
  for key,p in grouped.items():
   pid=uuid.uuid5(uuid.NAMESPACE_URL,'yanxu:person:'+key)
   # Reuse completed model reviews only when the current source still contains
   # the same explicit self-introduction. A model proposal is not verification.
   if c.execute("select to_regclass('entity_review_tasks') t").fetchone()['t']:
    reviews=c.execute("select input_hash,payload,result from entity_review_tasks where subject_type='person' and subject_id=%s and kind='relationship_gap' and status='reviewed_proposal'",(str(pid),)).fetchall()
    for review in reviews:
     if p['person_basis']!='AUTHOR_SELF_DISCLOSURE' or not p['name']:continue
     for proposal in review['result'].get('source_validated_proposals',[]):
      idx=proposal.get('evidence_index');pool=review['payload'].get('unresolved_startup_evidence',[])[:6]
      if type(idx) is not int or not 0<=idx<len(pool):continue
      original=pool[idx]
      current=[e for values in p['fields'].values() for e in values if e.get('note_id')==original.get('note_id') and e.get('text')==original.get('text')]
      if not current:continue
      ev=valid_evidence(c,current[0],original['note_id'])
      if ev:
       from entity_relationship_review import founder_edge
       edge=founder_edge(c,p,pid,ev,proposal,aliases,review['input_hash'])
       if edge:p['relations'].append(edge)
   p['relations']=list({json.dumps(e,sort_keys=True,ensure_ascii=False):e for e in p['relations']}.values())
   p.update(startup_status(p['relations'],bool(p['name_evidence'])))
   unresolved=[e for field in ('affiliations','projects') for e in p['fields'].get(field,[]) if re.search(r'创始人|创办了|创立了',e['text']) and not re.search(r'招聘|寻找|招募|如何|计划|讨论',e['text'])]
   if p['startup_status']=='NO_STARTUP_EVIDENCE' and unresolved:
    p['startup_status']='UNKNOWN';p['relationship_gap']='Startup identity mentioned but person/company edge not yet resolved';p['unresolved_startup_evidence']=unresolved
   digest=hashlib.sha256(json.dumps(p,sort_keys=True,ensure_ascii=False).encode()).hexdigest()
   old=c.execute('select input_hash,data from entity_people where person_id=%s',(pid,)).fetchone()
   if old and old['input_hash']==digest:counts['cached']+=1;continue
   c.execute('insert into entity_people(person_id,person_key,name,public_handle,startup_status,data,input_hash) values(%s,%s,%s,%s,%s,%s,%s) on conflict(person_id) do update set name=excluded.name,public_handle=excluded.public_handle,startup_status=excluded.startup_status,data=excluded.data,input_hash=excluded.input_hash,updated_at=now()',(pid,key,p['name'],p['public_handle'],p['startup_status'],s.Jsonb(p),digest))
   c.execute('insert into entity_people_revisions(person_id,old_value,new_value) values(%s,%s,%s)',(pid,s.Jsonb(old['data']) if old else None,s.Jsonb(p)))
   # Previous relationships are retained in the revision above before replacing
   # the current derived edges; source notes and original profiles are untouched.
   c.execute('delete from entity_person_companies where person_id=%s',(pid,))
   for source in p['sources']:c.execute('insert into entity_person_sources values(%s,%s,%s) on conflict(person_id,note_id) do update set evidence=excluded.evidence',(pid,source['note_id'],s.Jsonb(source)))
   for e in p['relations']:c.execute('insert into entity_person_companies values(%s,%s,%s,%s,%s) on conflict(person_id,company_id,relation,note_id) do update set evidence=excluded.evidence',(pid,e['company_id'],e['relation'],e['note_id'],s.Jsonb(e)))
   counts['persons_written']+=1
  counts['merged_anonymous_profiles']=0
  anonymous=c.execute("select * from entity_people where name is null and merged_into is null and person_key like '%%:public_handle'").fetchall()
  for old in anonymous:
   author_prefix=old['person_key'].rsplit(':',1)[0]+':'
   candidates=c.execute("select * from entity_people where name is not null and merged_into is null and left(person_key,%s)=%s",(len(author_prefix),author_prefix)).fetchall()
   old_notes={x['note_id'] for x in old['data'].get('sources',[])}
   candidates=[p for p in candidates if old_notes and old_notes.issubset({x['note_id'] for x in p['data'].get('sources',[])}) and p['data'].get('name_evidence')]
   if len(candidates)!=1:continue
   target=candidates[0]
   # Never discard relationships unique to an old profile.
   if c.execute('select 1 from entity_person_companies where person_id=%s limit 1',(old['person_id'],)).fetchone():continue
   ev={'shared_note_ids':sorted(old_notes),'name_evidence':target['data']['name_evidence'],'same_account_key':author_prefix}
   c.execute('insert into entity_person_merges(old_person_id,new_person_id,reason,evidence) values(%s,%s,%s,%s) on conflict do nothing',(old['person_id'],target['person_id'],'Same account and same source notes; explicit name evidence now available',s.Jsonb(ev)))
   c.execute('update entity_people set merged_into=%s where person_id=%s',(target['person_id'],old['person_id']))
   counts['merged_anonymous_profiles']+=1
  counts['states']=c.execute('select startup_status,count(*) n from entity_people where merged_into is null group by startup_status').fetchall()
  counts['relationships']=c.execute('select count(*) n from entity_person_companies').fetchone()['n']
 path=s.ROOT/'runtime'/('entity-person-classification-'+datetime.datetime.now().strftime('%Y%m%d-%H%M%S')+'.json');path.write_text(json.dumps(counts,ensure_ascii=False,indent=2),encoding='utf-8')
 print(json.dumps({'report':str(path),**counts},ensure_ascii=False))
if __name__=='__main__':run()
