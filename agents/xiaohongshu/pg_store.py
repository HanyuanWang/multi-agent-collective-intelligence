import sys,os,json,uuid,hashlib
from pathlib import Path
ROOT=Path(__file__).resolve().parent
sys.path[:0]=[str(ROOT.parent/'.local-deps'),str(ROOT)]
import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from dotenv import load_dotenv
load_dotenv(ROOT/'.env')
def db():
 dsn=os.getenv('XHS_DATABASE_URL')
 if not dsn:raise RuntimeError('XHS_DATABASE_URL_REQUIRED')
 return psycopg.connect(dsn,row_factory=dict_row,options='-c search_path=xhs_venture,public -c timezone=Asia/Shanghai',connect_timeout=5)
def migrate():
 with db() as c:
  for migration in sorted((ROOT/'migrations').glob('*.sql')):c.execute(migration.read_text(encoding='utf-8-sig'))
def seed():
 import agent
 with db() as c:
  for a in agent.snapshot()['accounts']:
   c.execute('INSERT INTO source_accounts(id,red_id,nickname,identity_evidence) VALUES(%s,%s,%s,%s) ON CONFLICT DO NOTHING',(a['id'],a['id'] if not a['id'].startswith('candidate:') else None,a['name'],Jsonb([a['evidence']] if a['evidence'] else [])))
  layers={'sector':['大模型','AI Agent','RSI','自进化模型','AI for Science','具身智能','机器人','世界模型','算力基础设施','AI芯片','推理优化','AI Coding','金融AI','医疗AI','企业级AI'],'funding':['天使轮','Pre-A','A轮','B轮','融资','领投','跟投'],'technology':['开源模型','Benchmark','论文成果','产品发布']}
  for layer,words in layers.items():
   for word in words:c.execute('INSERT INTO search_keywords(keyword,layer) VALUES(%s,%s) ON CONFLICT DO NOTHING',(word,layer))
def enqueue(kind,target):
 if kind not in ['account','keyword','detail']:raise ValueError('Unsupported job kind')
 with db() as c:
  existing=c.execute("SELECT id FROM collection_jobs WHERE kind=%s AND target=%s AND status IN ('queued','running','blocked','retry','paused')",(kind,target)).fetchone()
  if existing:return str(existing['id'])
  i=uuid.uuid4();c.execute("INSERT INTO collection_jobs(id,scope_id,kind,target,range_start,range_end) VALUES(%s,'scope-20250101-v1',%s,%s,'2025-01-01T00:00:00+08:00',now())",(i,kind,target));return str(i)
def store(p):
 from pipeline import extract
 claims=[];stable={k:p.get(k) for k in ['note_id','title','body','author_id','published_at','images','media_policy']};raw=json.dumps(stable,sort_keys=True,ensure_ascii=False);h=hashlib.sha256(raw.encode()).hexdigest()
 # Exclude collection timestamp and expiring URL query from the semantic content hash.
 with db() as c:
  c.execute('SELECT pg_advisory_xact_lock(hashtext(%s))',(p['note_id'],))
  old=c.execute('SELECT content_hash,body,payload,body_status FROM raw_notes WHERE note_id=%s FOR UPDATE',(p['note_id'],)).fetchone()
  if old:
   c.execute('INSERT INTO raw_note_versions(note_id,content_hash,payload) VALUES(%s,%s,%s) ON CONFLICT DO NOTHING',(p['note_id'],old['content_hash'],Jsonb(old['payload'])))
   c.execute('INSERT INTO raw_note_versions(note_id,content_hash,payload) VALUES(%s,%s,%s) ON CONFLICT DO NOTHING',(p['note_id'],h,Jsonb(p)))
   if not old['body'] and p.get('body'):
    c.execute("INSERT INTO pipeline_changes(note_id,entity_type,entity_id,old_value,new_value,reason) VALUES(%s,'raw_note',%s,%s,%s,'upgrade metadata-only discovery using actual captured body')",(p['note_id'],p['note_id'],Jsonb(old['payload']),Jsonb(p)))
    c.execute("UPDATE raw_notes SET original_url=%s,body=%s,body_status='obtained',payload=%s,content_hash=%s,published_at=coalesce(%s,published_at),fetch_status='FULL_TEXT',fetch_error=NULL,fetched_at=now() WHERE note_id=%s",(p['original_url'],p['body'],Jsonb(p),h,p.get('published_at'),p['note_id']))
    from durable_pipeline import on_body
    on_body(c,p['note_id'])
    return {'status':'upgraded_from_metadata'}
   from durable_pipeline import on_body
   on_body(c,p['note_id'])
   return {'status':'duplicate' if old['content_hash']==h else 'revision_preserved'}
  c.execute('INSERT INTO raw_notes(note_id,original_url,published_at,body,body_status,media_status,payload,content_hash) VALUES(%s,%s,%s,%s,%s,%s,%s,%s)',(p['note_id'],p['original_url'],p.get('published_at'),p.get('body'), 'obtained' if p.get('body') else 'missing','not_collected_text_only' if p.get('media_policy')=='text_only' else 'partial_or_unknown',Jsonb(p),h))
  from durable_pipeline import on_body
  on_body(c,p['note_id'])
  for claim in claims:
   loc=claim['locator'];text=p.get('body','') if loc=='body' else p['images'][int(loc.split(':')[1])].get('ocr_text','');start=text.index(claim['quote']);eid=uuid.uuid4()
   c.execute('INSERT INTO evidence_records(id,note_id,locator,quote,char_start,char_end) VALUES(%s,%s,%s,%s,%s,%s)',(eid,p['note_id'],loc,claim['quote'],start,start+len(claim['quote'])))
   cid=None
   if claim.get('subject'):
    # Names alone cannot safely establish identity; enqueue review instead of auto merging.
    from identity import resolve_candidate
    cid=resolve_candidate(c,claim['subject'])
   if claim['kind']=='funding_claim':
    c.execute('INSERT INTO investment_events(id,company_id,announcement_status,amount_text,evidence_id) VALUES(%s,%s,%s,%s,%s)',(uuid.uuid4(),cid,claim['assertion_status'],claim.get('amount_text'),eid))
   else:c.execute('INSERT INTO technology_events(id,company_id,kind,description,evidence_id) VALUES(%s,%s,%s,%s,%s)',(uuid.uuid4(),cid,claim['kind'],claim['quote'],eid))
   c.execute('INSERT INTO verification_tasks(id,kind,subject_id,reason,evidence_id) VALUES(%s,%s,%s,%s,%s)',(uuid.uuid4(),'entity_and_fact',str(cid) if cid else None,'Check identity, source independence and assertion; rules are not verification',eid))
 return {'status':'stored','claims':len(claims)}
if __name__=='__main__':migrate();seed();print('Independent PostgreSQL schema migrated; registry and keyword seeds loaded. No notes fabricated.')
