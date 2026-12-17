"""Apply source-validated founder proposals; legal identity stays unverified."""
import re,uuid

def founder_edge(c,p,pid,ev,proposal,aliases,review_hash):
 if p.get('person_basis')!='AUTHOR_SELF_DISCLOSURE' or not p.get('name'):return None
 if proposal.get('entity_type')!='company' or proposal.get('relation')!='founder':return None
 company=proposal.get('company_name','');quote=proposal.get('role_quote','');text=ev['text']
 if not company or not quote or quote not in text:return None
 subject_context=None
 if ev.get('type')=='NOTE_TEXT' and isinstance(ev.get('start'),int):
  row=c.execute('select body from raw_notes where note_id=%s',(ev['note_id'],)).fetchone()
  if row and row['body'][ev['start']:ev['end']]==text:
   begin=max(0,ev['start']-180);text=row['body'][begin:ev['end']]
   subject_context={'type':'NOTE_TEXT','note_id':ev['note_id'],'text':text,'start':begin,'end':ev['end']}
 intro=re.search(r'我是\s*'+re.escape(p['name'])+r'[，,、。]',text)
 role=re.search(re.escape(company)+r'(?:的|，|,)?\s*(?:联合创始人|创始人)',text)
 if not intro or not role or not re.search(re.escape(company)+r'(?:的|，|,)?\s*(?:联合创始人|创始人)',quote):return None
 if role.start()<intro.start() or role.start()-intro.end()>120:return None
 prefix=text[intro.start():role.end()]
 if re.search(r'招聘|寻找|招募|计划|曾任|此前|离职|不是|并非|他是|她是|创始人是|想成为',prefix):return None
 # An investment institution/community/university is not an AI startup company.
 if re.search(r'投资|投行|PEVC|基金|资本|社区|社群|大学|学院|协会|研究院|Capital|Ventures',company,re.I):return None
 ids=aliases.get(company,set());alias_context=None
 if not ids:
  bracket=re.fullmatch(r'(.+?)[（(]([^（）()]+)[）)]',company)
  if bracket and len(aliases.get(bracket[1],set()))==1:
   ids=aliases[bracket[1]];alias_context={'disclosed_name':company,'matched_name':bracket[1],'text':role.group(),'note_id':ev['note_id']}
 if len(ids)>1:return None
 if ids:cid=next(iter(ids))
 else:
  # Source-scoped candidate. No registry/financing verification is implied.
  key='reviewed-founder-company:'+str(pid)+':'+company
  cid=uuid.uuid5(uuid.NAMESPACE_URL,key)
  c.execute("insert into companies(id,name,status,candidate_key) values(%s,%s,'candidate',%s) on conflict do nothing",(cid,company,key))
  aliases.setdefault(company,set()).add(cid)
 c.execute('insert into note_company_mentions(note_id,company_id,quote) values(%s,%s,%s) on conflict do nothing',(ev['note_id'],cid,role.group()))
 return dict(ev,company_id=str(cid),relation='founder',subject_attributed=True,attribution='reviewed_explicit_self_disclosure',review_input_hash=review_hash,company_name_disclosed=company,alias_context=alias_context,subject_context=subject_context,verification_status='NOT_INDEPENDENTLY_VERIFIED')
