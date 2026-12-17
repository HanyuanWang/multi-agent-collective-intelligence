"""Named AI financing/investment/founding events only; verify primary disclosure before publication."""
import hashlib,json,re,uuid
from urllib.parse import urlsplit
import pg_store
import importlib,funding_rounds
round_signature=importlib.reload(funding_rounds).round_signature
from psycopg.types.json import Jsonb
VERSION='named-events-v1'
PRIMARY={'fishaudio':{'fish.audio'},'opusclip':{'opus.pro'},'厘清智能':{'litchibot.com','shunwei.com'},'破壳机器人':{'shunwei.com'},'诺仕机器人':{'shunwei.com'},'擎羽科技':{'shunwei.com'}}
def compact(value):return re.sub(r'\s+','',value or '').casefold()
def assess(result,body):
 if not isinstance(result,dict) or result.get('category') in ['unreviewed','uncertain']:return 'pending_extraction','尚待具体主体和事件复核',[]
 if result.get('category')!='ai_venture_event':return 'excluded','非具体AI融资、投资或成立/创业事件',[]
 if result.get('review_stage')=='screen':return 'pending_extraction','初筛不能作为高价值入库依据',[]
 if not re.search(r'AI|人工智能|智能体|模型|机器人|芯片|具身|机器学习|算力',body,re.I):return 'excluded','缺少可定位的AI业务依据',[]
 candidates=[]
 for claim in result.get('claims') or []:
  if not isinstance(claim,dict):continue
  quote=claim.get('quote');fields=claim.get('fields') or {};kind=claim.get('kind');subject=claim.get('company_name') or fields.get('founder')
  if not isinstance(quote,str) or quote not in body or not isinstance(subject,str) or subject not in quote:continue
  from entity_gate import name_gate
  if name_gate(subject) or subject in ['我','我们','某公司','这家公司','公司','团队']:continue
  if fields.get('status') in ['planned','fundraising','intent','rumor','negated','opinion']:continue
  if re.search(r'尚未|未完成|计划|拟融资|正在融资|寻求融资|传闻|据传|网传|可能|否认|如果|假如|假设|如何|能否',quote):continue
  if kind=='funding':
   if not re.search(r'完成.{0,25}融资|获得.{0,15}融资|获投|追加投资|增资|领投|宣布投资|投资了',quote):continue
  elif kind=='team':
   if not re.search(r'成立|创办|创立|离职创业|组建.{0,8}(公司|创业团队)',quote):continue
  else:continue
  clean={}
  for key in ['round','amount_text','currency','event_date_text','founder']:
   value=fields.get(key)
   clean[key]=value if isinstance(value,str) and value in quote else None
  investors=fields.get('investors') or []
  clean['investors']=[v for v in investors if isinstance(v,str) and v in quote] if isinstance(investors,list) else []
  clean['status']=fields.get('status','unknown')
  candidates.append({'subject':subject,'kind':kind,'quote':quote,'fields':clean})
 return ('pending_verification','明确主体与事件已提取；等待核对原始披露',candidates) if candidates else ('excluded','没有正文支持的明确主体及目标事件',[])

def stage(c,note_id,result,body):
 status,reason,items=assess(result,body)
 for item in items:
  key=hashlib.sha256((note_id+'|'+item['kind']+'|'+item['subject']+'|'+item['quote']).encode()).hexdigest()
  c.execute('INSERT INTO strict_lead_candidates(id,candidate_key,note_id,subject,kind,quote,fields) VALUES(%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING',(uuid.uuid4(),key,note_id,item['subject'],item['kind'],item['quote'],Jsonb(item['fields'])))
 admitted=c.execute("SELECT 1 FROM strict_lead_candidates WHERE note_id=%s AND status='admitted'",(note_id,)).fetchone()
 if admitted:status='admitted';reason='核心事件与原始权威披露一致；未证实字段保留在隔离候选'
 c.execute('INSERT INTO note_admission(note_id,status,reason,policy_version) VALUES(%s,%s,%s,%s) ON CONFLICT(note_id) DO UPDATE SET status=excluded.status,reason=excluded.reason,policy_version=excluded.policy_version,updated_at=now()',(note_id,status,reason,VERSION))
 return status

def source_check(candidate,source):
 from public_evidence_review import money_signature
 subject=candidate['subject'];host=urlsplit(source['url']).hostname or '';allowed=PRIMARY.get(compact(subject),set())
 trusted_host=any(host==domain or host.endswith('.'+domain) for domain in allowed)
 try:
  registry=json.loads((pg_store.ROOT/'primary-source-registry.json').read_text(encoding='utf-8-sig'))
  entries=[entry for entry in registry.get(compact(subject),[]) if entry['url'].rstrip('/')==source['url'].rstrip('/')]
  trusted_url=bool(entries)
 except (OSError,ValueError,KeyError,TypeError):trusted_url=False;entries=[]
 if not (trusted_host or trusted_url):return None
 if source['source_type']=='search_index_only':return None
 text=source['content'];fields=candidate['fields'];names=[compact(subject)]
 for entry in entries:
  for alias in entry.get('subject_aliases',[]):
   identity=source.get('identity_sources',{}).get(alias.get('evidence_source_id'))
   if identity and compact(subject) in compact(identity['content']) and compact(alias['name']) in compact(identity['content']):names.append(compact(alias['name']))
 paragraphs=[p for p in text.split('\n') if any(name in compact(p) for name in names)]
 paragraphs.sort(key=lambda p:sum(i.casefold() in p.casefold() for i in fields.get('investors',[])),reverse=True)
 for paragraph in paragraphs:
  action=r'raised|announc.{0,80}funding|完成.{0,40}融资|追加投资|领投|宣布投资|成立|创办|创立'
  if not re.search(action,paragraph,re.I):continue
  if candidate['kind']=='funding' and not re.search(r'raised|announc.{0,80}funding|完成.{0,40}融资|追加投资|领投|宣布投资',paragraph,re.I):continue
  if re.search(r'尚待交割|尚未交割|待满足先决条件|subject to (?:the )?satisfaction',paragraph,re.I):continue
  if re.search(r'尚未|未完成|否认|not raised|denied|寻求融资|正在融资|计划融资|拟融资|将成立|计划成立',paragraph,re.I):continue
  if re.search(r'累计|总计|total funding|to date',paragraph,re.I) and not re.search(r'累计|总计',candidate['quote']):continue
  if candidate['kind']=='team' and not re.search(r'成立|创办|创立',paragraph):continue
  amount=fields.get('amount_text');round_=fields.get('round')
  if amount and amount not in paragraph and (not money_signature(amount) or money_signature(amount)!=money_signature(paragraph)):continue
  if round_:
   claimed_round=round_signature(round_);observed_round=round_signature(paragraph)
   if claimed_round and claimed_round!=observed_round:continue
   if not claimed_round and compact(round_) not in compact(paragraph):continue
  currency=fields.get('currency');signature=money_signature(paragraph)
  currencies={'美元':'USD','USD':'USD','人民币':'CNY','RMB':'CNY','CNY':'CNY'}
  if currency and currency not in paragraph and (not signature or signature[1]!=currencies.get(currency)):continue
  reviews=[v for v in candidate.get('_field_reviews',[]) if str(v['source_id'])==str(source['id']) and v.get('quote') and v['quote'] in text]
  withheld_fields={}
  if fields.get('event_date_text') and fields['event_date_text'] not in paragraph:
   core_checked=any(v['field']=='event_core' and v['outcome']=='corroborated' for v in reviews)
   date_unconfirmed=any(v['field']=='event_date_text' and v['outcome']=='not_confirmed' for v in reviews)
   if not (core_checked and date_unconfirmed):continue
   withheld_fields['event_date_text']={'claimed_value':fields['event_date_text'],'status':'not_confirmed'}
  if candidate['kind']=='team' and fields.get('founder') and fields['founder'] not in paragraph:continue
  # Investor names not corroborated by this disclosure never become formal relationships.
  approved=[i for i in fields.get('investors',[]) if i.casefold() in paragraph.casefold() or any(v['field']=='investor:'+i and v['outcome']=='corroborated' and v['observed_value']==i and i in v['quote'] for v in reviews)]
  withheld=[i for i in fields.get('investors',[]) if i not in approved]
  return {'quote':paragraph,'withheld_fields':withheld_fields,'source_id':str(source['id']),'approved_investors':approved,'withheld_investors':withheld,'verification_level':'primary_disclosure_core_checked_not_bank_settlement'}
 return None

def supplement_fields(fields,reviews,source):
 effective=dict(fields);audit={}
 for review in reviews:
  key=review['field'];value=review['observed_value'];quote=review['quote'] or ''
  if key not in ['amount_text','currency','round'] or effective.get(key) or review['outcome']!='corroborated':continue
  if str(review['source_id'])!=str(source['id']) or not quote or quote not in source['content'] or not isinstance(value,str) or not value or value not in quote:continue
  if key=='amount_text':
   prefix=quote[:quote.find(value)][-12:]
   if re.search(r'估值|valuation',prefix,re.I):continue
  effective[key]=value;audit[key]={'value':value,'source_id':str(source['id']),'quote':quote,'method':'primary_field_review'}
 return effective,audit

def verify_pending(limit=30):
 import pg_store as s
 from identity import resolve_candidate
 from disclosure_keys import disclosure_anchor
 from model_review import proof
 verified=0
 with s.db() as c:
  if not c.execute("SELECT pg_try_advisory_xact_lock(hashtext('xhs_primary_publication')) AS ok").fetchone()['ok']:return {'status':'busy','candidates_checked':0,'admitted_after_primary_check':0}
  prior=c.execute("SELECT p.company_id,p.investment_event_id,l.subject,l.verification,v.url FROM lead_publications p JOIN strict_lead_candidates l ON l.id=p.candidate_id JOIN verification_sources v ON v.id=p.source_id WHERE p.investment_event_id IS NOT NULL").fetchall()
  published={disclosure_anchor(p['subject'],p['url'],p['verification']['quote']):p for p in prior}
  rows=c.execute("SELECT * FROM strict_lead_candidates WHERE status='pending_verification' AND EXISTS(SELECT 1 FROM note_admission a WHERE a.note_id=strict_lead_candidates.note_id AND a.status IN ('pending_verification','admitted')) AND NOT EXISTS(SELECT 1 FROM candidate_field_reviews r WHERE r.candidate_id=strict_lead_candidates.id AND r.field='status' AND r.outcome='completion_unconfirmed' AND NOT EXISTS(SELECT 1 FROM candidate_field_reviews newer WHERE newer.candidate_id=r.candidate_id AND newer.field='status' AND newer.outcome='corroborated' AND newer.id>r.id)) ORDER BY verification->>'checked_at' NULLS FIRST,created_at LIMIT %s FOR UPDATE SKIP LOCKED",(limit,)).fetchall()
  sources=c.execute('SELECT * FROM verification_sources ORDER BY collected_at DESC').fetchall()
  identities={str(v['id']):v for v in sources}
  sources=[dict(v,identity_sources=identities) for v in sources]
  for row in rows:
   c.execute("UPDATE strict_lead_candidates SET verification=coalesce(verification,'{}'::jsonb)||jsonb_build_object('checked_at',now()::text,'reason','Awaiting primary disclosure with consistent subject and round') WHERE id=%s",(row['id'],))
   row['_field_reviews']=c.execute('SELECT field,outcome,observed_value,quote,source_id FROM candidate_field_reviews WHERE candidate_id=%s',(row['id'],)).fetchall()
   match=next((check for source in sources if (check:=source_check(row,source))),None)
   if not match:continue
   primary=identities[match['source_id']]
   checks=c.execute("SELECT field,observed_value,quote,outcome,source_id FROM candidate_field_reviews WHERE candidate_id=%s AND source_id=%s AND outcome='corroborated'",(row['id'],match['source_id'])).fetchall()
   effective_fields,supplements=supplement_fields(row['fields'],checks,primary)
   match['supplemented_fields']=supplements
   source_url=next(source['url'] for source in sources if str(source['id'])==match['source_id'])
   signature=disclosure_anchor(row['subject'],source_url,match['quote'])
   previous=published.get(signature) if row['kind']=='funding' else None
   from formal_hold import defer
   if defer(c,row['note_id'],'strict_lead',row['id'],{'match':match,'fields':effective_fields}):continue
   cid=previous['company_id'] if previous else resolve_candidate(c,row['subject'])
   eid=proof(c,row['note_id'],row['quote']);event_id=None
   if row['kind']=='funding':
    fields=effective_fields
    old={'id':previous['investment_event_id']} if previous else c.execute('SELECT id FROM investment_events WHERE event_key=%s',(signature,)).fetchone()
    if old:event_id=old['id']
    else:
     event_id=uuid.uuid4();announcement='completion_claim' if re.search(r'完成|获得.{0,15}融资|获投',row['quote']) else 'investment_disclosure';c.execute("INSERT INTO investment_events(id,company_id,event_key,announcement_status,round,amount_text,currency,investors,verification_status,evidence_id) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,'disclosure_verified',%s)",(event_id,cid,signature,announcement,fields.get('round'),fields.get('amount_text'),fields.get('currency'),Jsonb(match['approved_investors']),eid))
    published[signature]={'company_id':cid,'investment_event_id':event_id}
    c.execute('INSERT INTO event_evidence(event_id,evidence_id) VALUES(%s,%s) ON CONFLICT DO NOTHING',(event_id,eid))
   c.execute('INSERT INTO lead_publications(candidate_id,company_id,investment_event_id,source_id) VALUES(%s,%s,%s,%s) ON CONFLICT DO NOTHING',(row['id'],cid,event_id,match['source_id']))
   c.execute("UPDATE strict_lead_candidates SET status='admitted',verification=%s,verified_source_id=%s WHERE id=%s",(Jsonb(match),match['source_id'],row['id']))
   c.execute("UPDATE note_admission SET status='admitted',reason='核心事件已与原始权威披露核对；未确认投资方不进入正式关系',updated_at=now() WHERE note_id=%s",(row['note_id'],));verified+=1
 return {'admitted_after_primary_check':verified,'candidates_checked':len(rows)}