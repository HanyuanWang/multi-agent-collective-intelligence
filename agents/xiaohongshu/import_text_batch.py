import json,uuid,re
from pathlib import Path
import pg_store as s
from pipeline import archive
root=Path(__file__).resolve().parent
reports=[]
for f in sorted((root/'runtime').glob('text-note-*.json')):
 p=json.loads(f.read_text(encoding='utf-8'))
 if p.get('blocked') or not p.get('body'):continue
 p['dom_evidence']=archive('text_dom',p)
 result=s.store(p)
 with s.db() as c:
  # This is processing completion for a discovered note, never account history completion.
  c.execute("INSERT INTO job_logs(status,detail) VALUES('text_obtained',%s)",(p['note_id']+' | '+p['title']+' | browser visible body; images not collected',))
  # Exact explicit project/company expressions; unknown legal entity stays candidate.
  matches=list(re.finditer(r'([\u4e00-\u9fff]{2,12})是一家早期创业公司|视频agent产品([A-Za-z][A-Za-z0-9_-]{2,40})',p['body']))
  for match in matches:
   name=match.group(1) or match.group(2);quote=match.group(0)
   existing=c.execute("SELECT id FROM evidence_records WHERE note_id=%s AND locator='body' AND quote=%s",(p['note_id'],quote)).fetchone()
   if existing:continue
   cid=uuid.uuid4();eid=uuid.uuid4()
   c.execute("INSERT INTO companies(id,name,sector,status) VALUES(%s,%s,'AI Agent','candidate')",(cid,name))
   c.execute('INSERT INTO company_aliases(company_id,alias) VALUES(%s,%s)',(cid,name))
   c.execute("INSERT INTO evidence_records(id,note_id,locator,quote,char_start,char_end) VALUES(%s,%s,'body',%s,%s,%s)",(eid,p['note_id'],quote,match.start(),match.end()))
   c.execute("INSERT INTO technology_events(id,company_id,kind,description,evidence_id) VALUES(%s,%s,'project_discovery',%s,%s)",(uuid.uuid4(),cid,'原作者提及项目／团队：'+name,eid))
   c.execute("INSERT INTO verification_tasks(id,kind,subject_id,reason,evidence_id) VALUES(%s,'company_identity',%s,'核验项目/团队法人主体；不因机构接触确认投资关系',%s)",(uuid.uuid4(),str(cid),eid))
   if len(matches)==1:
    c.execute("UPDATE investment_events SET company_id=%s WHERE evidence_id IN (SELECT id FROM evidence_records WHERE note_id=%s) AND verification_status='unverified'",(cid,p['note_id']))
  if p['note_id']=='6a6d8c280000000008011fb2':
   quote='所以现在就一个问题：你这个事，通用agent为什么做不了？'
   found=c.execute('SELECT id FROM evidence_records WHERE note_id=%s AND quote=%s',(p['note_id'],quote)).fetchone()
   if quote in p['body'] and not found:
    eid=uuid.uuid4();start=p['body'].index(quote)
    c.execute("INSERT INTO evidence_records(id,note_id,locator,quote,char_start,char_end) VALUES(%s,%s,'body',%s,%s,%s)",(eid,p['note_id'],quote,start,start+len(quote)))
    c.execute("INSERT INTO technology_events(id,kind,description,evidence_id) VALUES(%s,'author_opinion',%s,%s)",(uuid.uuid4(),'L一刀：讨论垂类Agent壁垒；身份未核验，不作为市场事实',eid))
 reports.append({'note_id':p['note_id'],'title':p['title'],'characters':len(p['body']),'status':result['status']})
(root/'runtime'/'text-batch-report.json').write_text(json.dumps(reports,ensure_ascii=False,indent=2),encoding='utf-8')
print(json.dumps(reports,ensure_ascii=False))
