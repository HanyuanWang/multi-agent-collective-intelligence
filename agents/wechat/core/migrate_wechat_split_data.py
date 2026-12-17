"""Populate additive business projections. Original rows and verification history untouched."""
import sys,json,hashlib
from pathlib import Path
from urllib.parse import urlsplit
ROOT=Path(__file__).resolve().parent
sys.path[:0]=[str(ROOT),str(ROOT.parent/'wechat-intelligence'),str(ROOT.parent/'.local-deps')]
import wi_db as db
from wechat_business_extract import analyze,persist
from wi_collection_ui import body_admission_reason

def fingerprint():
 return db.rows("""SELECT id,content_hash,integrity_status,analysis_allowed,version,
 md5(document::text) document_hash FROM articles ORDER BY id""")
before=fingerprint();results=[]
for row in db.rows("SELECT * FROM articles WHERE length(COALESCE(document->>'markdown',''))>0 ORDER BY id"):
 doc=row['document'] or {};meta=doc.get('metadata') or {}
 wx=row['source_kind']=='wechat' or urlsplit(row['url'] or '').hostname=='mp.weixin.qq.com' or meta.get('original_source_kind')=='wechat'
 if not wx or body_admission_reason(row['title'],doc.get('markdown')):continue
 r=analyze(row);persist(row,r)
 results.append({'article_id':row['id'],'research':r.get('research_related',False),'investment':r.get('investment_related',False),'funding_events':len(r.get('investment',{}).get('events',[]))})
after=fingerprint();assert before==after,'Raw article invariant failed'
report={'processed':len(results),'research':sum(r['research'] for r in results),'investment':sum(r['investment'] for r in results),'event_observations':sum(r['funding_events'] for r in results),'raw_articles_unchanged':True,'articles':results}
out=ROOT/'acceptance';out.mkdir(exist_ok=True)
(out/'migration-report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),'utf-8')
print(json.dumps({k:v for k,v in report.items() if k!='articles'},ensure_ascii=False))
