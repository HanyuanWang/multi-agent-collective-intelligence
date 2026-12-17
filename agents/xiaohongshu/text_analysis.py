"""Evidence-based text features; never assert model inference as verified fact."""
import datetime,json,re,uuid,hashlib
import pg_store
from psycopg.types.json import Jsonb
from expand_scope import GROUPS

def date_from_display(text):
 m=re.search(r'(20\d{2})[-年/.](\d{1,2})[-月/.](\d{1,2})',text or '')
 if not m:return None
 try:return datetime.datetime(*map(int,m.groups()),tzinfo=datetime.timezone(datetime.timedelta(hours=8))).isoformat()
 except ValueError:return None

def annotate(c,p):
 text=p.get('title','')+'\n'+p.get('body','');aliases={'基础模型':['大模型','LLM','多模态'],'Agent与自进化':['Agent','智能体'],'AI基础设施':['vLLM','SGLang','推理加速'],'具身智能':['具身','机器人'],'AI for Science':['科学智能','蛋白质'],'垂直行业AI':['企业AI','医疗 AI','金融 AI']}
 tags=[sector for sector,terms in GROUPS.items() if any(t.casefold() in text.casefold() for t in terms+aliases.get(sector,[]))]
 c.execute("INSERT INTO note_analysis(note_id,sector_tags,relevance,method) VALUES(%s,%s,'pending_model_review','lexical_broad_recall_v2') ON CONFLICT(note_id) DO UPDATE SET sector_tags=excluded.sector_tags",(p['note_id'],Jsonb(tags)))
 # Entity candidates are staged only after strict model review; no rule-only formal writes.
 return
 body=p.get('body','')
 # Candidate project keys dedup project mentions only, never legal company identity.
 patterns=[r'([\u4e00-\u9fffA-Za-z][\u4e00-\u9fffA-Za-z0-9·_-]{1,20})是一家(?:早期|AI|人工智能|科技|创业|初创)',r'(?:项目名称|公司名称|创业项目|项目名)[：:为\s]+([\u4e00-\u9fffA-Za-z0-9·_-]{2,24})',r'(?:视频agent产品|产品名为|产品叫做)\s*([A-Za-z][A-Za-z0-9_-]{2,40})']
 for pattern in patterns:
  for m in re.finditer(pattern,body,re.I):
   name=m.group(1);key='project-name:'+name.casefold();c.execute('SELECT pg_advisory_xact_lock(hashtext(%s))',(key,))
   row=c.execute('SELECT id FROM companies WHERE candidate_key=%s',(key,)).fetchone()
   if row:cid=row['id']
   else:
    # Reuse a single existing exact candidate as a mention group, not a verified identity.
    rows=c.execute("SELECT id FROM companies WHERE name=%s AND merged_into IS NULL AND status='candidate'",(name,)).fetchall()
    cid=rows[0]['id'] if len(rows)==1 else uuid.uuid4()
    if len(rows)==1:c.execute('UPDATE companies SET candidate_key=%s WHERE id=%s',(key,cid))
    else:c.execute("INSERT INTO companies(id,name,candidate_key,sector) VALUES(%s,%s,%s,%s)",(cid,name,key,','.join(tags)))
    c.execute('INSERT INTO company_aliases(company_id,alias) VALUES(%s,%s) ON CONFLICT DO NOTHING',(cid,name))
   c.execute('INSERT INTO note_company_mentions(note_id,company_id,quote) VALUES(%s,%s,%s) ON CONFLICT DO NOTHING',(p['note_id'],cid,m.group()))
   old=c.execute('SELECT id FROM evidence_records WHERE note_id=%s AND quote=%s',(p['note_id'],m.group())).fetchone()
   if not old:
    eid=uuid.uuid4();c.execute("INSERT INTO evidence_records(id,note_id,locator,quote,char_start,char_end) VALUES(%s,%s,'body',%s,%s,%s)",(eid,p['note_id'],m.group(),m.start(),m.end()))
    c.execute("INSERT INTO verification_tasks(id,kind,subject_id,reason,evidence_id) VALUES(%s,'identity_review',%s,'Project-name grouping; legal entity and source statement unverified',%s)",(uuid.uuid4(),str(cid),eid))
   c.execute('UPDATE investment_events SET company_id=%s WHERE company_id IS NULL AND evidence_id IN(SELECT id FROM evidence_records WHERE note_id=%s)',(cid,p['note_id']))
