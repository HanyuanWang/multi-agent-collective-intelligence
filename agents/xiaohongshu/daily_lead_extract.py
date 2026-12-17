"""Explicitly named project mentions. Never resolves a legal entity from a title."""
import re,uuid,unicodedata
import pg_store as s
AI=re.compile(r'AI|人工智能|大模型|机器人|具身|智能体|世界模型',re.I)
PATTERN=re.compile(r'(?m)^[^\w\u4e00-\u9fff\n]*([A-Za-z\u4e00-\u9fff][A-Za-z0-9\u4e00-\u9fff.·_-]{1,30})[（(]([^\n）)]{2,60})[）)][：:]([^\n]+)')

def mentions(text):
 out=[]
 for m in PATTERN.finditer(text):
  name,context,description=m.groups()
  if not AI.search(context+' '+description):continue
  out.append({'name':name,'context':context,'description':description,'quote':m.group(),'start':m.start(),'end':m.end()})
 # A name is retained only when the author explicitly labels it.
 for m in re.finditer(r'(?:项目名称|公司名称|产品名称)[：:]\s*([A-Za-z\u4e00-\u9fff][A-Za-z0-9\u4e00-\u9fff.·_-]{1,30})',text):
  if AI.search(text):out.append({'name':m.group(1),'context':'明确名称标签；技术归属仍为候选','description':'','quote':m.group(),'start':m.start(),'end':m.end()})
 return out

def persist_mentions(c,n,images):
 author=n['payload'].get('author_id') or n['note_id'];count=0
 units=[{'text':n['body'] or '', 'type':'NOTE_TEXT'}]+[{'text':im['evidence_text'],'type':'IMAGE_OCR','image_id':str(im['image_id']),'image_index':im['image_index'],'bbox':im['evidence_bbox'],'evidence_id':str(im['evidence_id'])} for im in images]
 for unit in units:
  for m in mentions(unit['text']):
   # Same explicit name from the same public author is a provisional project group.
   # Cross-author legal-company merges still require existing identity evidence.
   key='disclosed:'+str(author)+':'+unicodedata.normalize('NFKC',m['name']).casefold()
   mid=uuid.uuid5(uuid.NAMESPACE_URL,n['note_id']+':'+key)
   ev={k:v for k,v in unit.items() if k!='text'};ev.update(text=m['quote'],start=m['start'],end=m['end'])
   fields={'公开项目名':m['name'],'技术方向原文':m['context'],'创业或融资动态原文':m['description'],'信息缺口':['主体身份未独立核验','公司与产品关系仅依据原文','融资完成与金额仅是来源披露'],'事实核验状态':'UNVERIFIED'}
   source='IMAGE_EXTRACTED' if unit['type']=='IMAGE_OCR' else 'SELF_DISCLOSED' if re.search('我们.{0,8}(创办|开发|团队)',unit['text']) else 'THIRD_PARTY_REPORTED'
   c.execute('insert into startup_project_mentions(mention_id,note_id,project_key,project_name,source_label,evidence,fields) values(%s,%s,%s,%s,%s,%s,%s) on conflict(note_id,project_key) do update set evidence=(select jsonb_agg(distinct value) from jsonb_array_elements(startup_project_mentions.evidence || excluded.evidence))',(mid,n['note_id'],key,m['name'],source,s.Jsonb([ev]),s.Jsonb(fields)))
   count+=1
 return count
