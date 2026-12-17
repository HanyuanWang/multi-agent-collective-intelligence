"""Explicit third-party team sections; never infer the publisher is a founder."""
import re

def extract(note,aliases):
 text=note['body'] or '';nid=note['note_id']
 header=re.search(r'(?:核心团队|创始团队)\s*[：:]\s*',text)
 if not header:return []
 prefix=text[:header.start()]
 # Scope a team only to an explicit company introduction or financing subject.
 subjects=[]
 for name,ids in aliases.items():
  if len(ids)!=1 or len(name)<3:continue
  pattern=r'(?:公司介绍\s*[：:]\s*'+re.escape(name)+r'(?=是一家|是一|，|,)|【'+re.escape(name)+r'】[^\n。]{0,50}(?:完成|获得)[^\n。]{0,30}融资)'
  m=re.search(pattern,prefix)
  if m:subjects.append((name,next(iter(ids)),m))
 if len(subjects)!=1:return []
 company,cid,context=subjects[0]
 end=re.search(r'\n\s*(?:核心业务|核心产品|业务介绍|P\.S\.|融资情况)',text[header.end():])
 stop=header.end()+end.start() if end else len(text)
 section=text[header.end():stop]
 out=[]
 role_pattern=r'(?:联合创始人|创始人|联创)(?:[&＆兼/](?:首席科学家|CEO|CTO))?|首席科学家|CEO|CTO'
 for line in re.finditer(r'[^\n]+',section):
  m=re.match(r'\s*(?:\d+[.、]\s*)?('+role_pattern+r')\s+([\u4e00-\u9fff]{2,4})\s*[：:]',line.group(),re.I)
  if not m:continue
  base=header.end()+line.start();start=base+m.start(2);name=m[2]
  ev={'type':'NOTE_TEXT','note_id':nid,'text':line.group(),'start':base,'end':base+len(line.group()),'source_label':'THIRD_PARTY_REPORTED','verification_status':'NOT_INDEPENDENTLY_VERIFIED'}
  ctx={'type':'NOTE_TEXT','note_id':nid,'text':context.group(),'start':context.start(),'end':context.end()}
  role=m[1];relation='founder' if re.search('创始人|联创',role) else 'executive'
  fields={'affiliations':[ev],'career':[ev] if re.search('曾|此前|担任',line.group()) else [],'education':[ev] if re.search('本硕|本科|硕士|博士|毕业',line.group()) else [],'topics':[ev] if re.search('研究|实验室|从事',line.group()) else []}
  out.append({'document_type':'THIRD_PARTY_TEAM_PROFILE','name':name,'name_evidence':{'type':'NOTE_TEXT','note_id':nid,'text':name,'start':start,'end':start+len(name)},'fields':fields,'team_relation':dict(ev,company_id=str(cid),relation=relation,subject_attributed=True,attribution='explicit_named_team_section',company_context=ctx)})
 return out
