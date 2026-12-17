"""Read-only, repeatable delivery audit; never fetches external sources or modifies source rows."""
import sys,json,pathlib,hashlib,csv,datetime
ROOT=pathlib.Path(__file__).resolve().parent
sys.path[:0]=[str(ROOT.parent/'.local-deps'),str(ROOT)]
import wi_db as db
from wi_industry_store import CURRENT,digest
from wi_industry_research import _paragraphs
from wi_research_quality import overview,_source_proof
RUN=ROOT/'acceptance/research-evidence-20261105'
def audit():
 stamp=datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%SZ')
 dest=RUN/('delivery-'+stamp);dest.mkdir()
 result={'observed_at':datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=8))).isoformat(),'read_only_audit':True,'network_requests':0}
 with db.connection() as c:
  c.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
  cases=c.execute('SELECT k.*,q.observation_id,q.article_id,q.article_version,q.document_id,q.claim_text,q.original_evidence,q.evidence_location,q.source_url,q.claim_kind,q.eligibility FROM rq_cases k JOIN rq_claims q ON q.research_id=k.research_id ORDER BY k.cohort,k.id').fetchall()
  ev=c.execute('SELECT e.*,s.url,s.title,s.publisher,s.source_type,s.access_status,s.method,s.http_status,s.tool_reference,s.raw_path,s.raw_sha256,s.text_sha256,s.source_text FROM rq_external_evidence e JOIN rq_sources s ON s.id=e.source_id ORDER BY e.case_id,e.id').fetchall()
  corrs=c.execute('SELECT * FROM rq_field_corrections ORDER BY created_at,id').fetchall()
  tables=[r['table_name'] for r in c.execute("SELECT table_name FROM information_schema.tables WHERE table_schema=current_schema() AND left(table_name,3)='rq_' ORDER BY table_name").fetchall()]
  counts={t:c.execute('SELECT count(*) n FROM '+t).fetchone()['n'] for t in tables}
  budgets=c.execute('SELECT * FROM channel_budget_counters WHERE day_bj=%s',('2026-11-05',)).fetchall()
  channels=c.execute('SELECT * FROM collection_channels').fetchall()
  holds=c.execute("SELECT * FROM channel_host_holds WHERE state IN ('AUTH_REQUIRED','RATE_LIMITED')").fetchall()
  backlog=c.execute('SELECT status,priority,count(*) records FROM rq_verification_backlog GROUP BY status,priority ORDER BY status,priority').fetchall()
  vers={str(r['article_id'])+':'+str(r['version']):r for r in c.execute('SELECT article_id,version,content_hash,document FROM article_versions').fetchall()}
  errors=[]
  for imp in c.execute('SELECT * FROM rq_imports').fetchall():
   source_file=pathlib.Path(imp['source_path'])
   if not source_file.is_file() or hashlib.sha256(source_file.read_bytes()).hexdigest()!=imp['packet_hash']:errors.append({'import_id':imp['id'],'error':'immutable import packet hash mismatch'})
  for k in cases:
   v=vers.get(str(k['article_id'])+':'+str(k['article_version']))
   if not v:errors.append({'case':k['id'],'error':'missing immutable version'});continue
   p=next((p['text'] for p in _paragraphs(v['document']) if str(p['id'])==str(k['evidence_location']['paragraph_id'])),None)
   loc=k['evidence_location']
   if not p or p[loc['character_start']:loc['character_end']]!=k['original_evidence']:errors.append({'case':k['id'],'error':'original offset mismatch'})
   if loc['article_content_hash']!=v['content_hash'] or loc['article_document_sha256']!=digest(v['document']):errors.append({'case':k['id'],'error':'immutable hash mismatch'})
   for e in k['packet_case'].get('external_evidence',[]):
    try:_source_proof(e['source'],e)
    except Exception as exc:errors.append({'case':k['id'],'error':'external proof: '+str(exc)})
  base=json.loads((RUN/'documents-before.json').read_text('utf-8'))
  old_bodies=[x for x in base if x['body_complete']]
  preserved=0
  for x in old_bodies:
   v=vers.get(str(x['source_article_id'])+':'+str(x['source_version']))
   if v and x['provenance'].get('source_content_hash')==v['content_hash'] and x['provenance'].get('article_document_hash')==digest(v['document']):preserved+=1
  base_obs=json.loads((RUN/'observations-before.json').read_text('utf-8'))
  # All old fields, quotes and their rich numeric provenance stay immutable.
  fields=['id','document_id','field','quote','paragraph_id','assertion_kind','verification_status','data_year','unit','scope','data','created_at']
  actual={r['id']:digest({k:r[k] for k in fields}) for r in c.execute('SELECT '+','.join(fields)+' FROM research_observations').fetchall()}
  mismatch=[r['id'] for r in base_obs if actual.get(r['id'])!=digest({k:r[k] for k in fields})]
  # Canonical datetime strings differ between SQL ISO and JSON default=str only if format changes; report mismatch explicitly.
 result.update({'pilot_cases':len(cases),'unique_observations':len({x['observation_id'] for x in cases}),'cohorts':{},'outcomes':{},'source_fragments':len(ev),'unique_external_urls':len({e['url'] for e in ev}),'database_new_quality_table_rows':counts,'total_new_quality_rows':sum(counts.values()),'field_corrections':len(corrs),'body_sources_before':len(old_bodies),'body_versions_preserved':preserved,'original_observations_before':len(base_obs),'original_observation_hash_mismatches':mismatch,'proof_errors':errors,'budgets':budgets,'channels':channels,'restricted_hosts':holds,'backlog':backlog})
 for k in cases:
  result['cohorts'][k['cohort']]=result['cohorts'].get(k['cohort'],0)+1
  result['outcomes'][k['outcome']]=result['outcomes'].get(k['outcome'],0)+1
 (dest/'independent-audit.json').write_text(json.dumps(result,ensure_ascii=False,indent=2,default=str),encoding='utf-8')
 view=overview()
 (dest/'statistics.json').write_text(json.dumps(view,ensure_ascii=False,indent=2,default=str),encoding='utf-8')
 (dest/'statistics.sql').write_text('\n\n'.join('-- '+k+'\n'+v+';' for k,v in view['sql'].items()),encoding='utf-8')
 (dest/'cases-full.json').write_text(json.dumps({'cases':cases,'evidence':ev,'corrections':corrs},ensure_ascii=False,indent=2,default=str),encoding='utf-8')
 columns=['case_id','cohort','outcome','observation_id','research_id','article_id','article_version','original_article_url','evidence_location','claim_kind','original_evidence','external_urls','external_evidence_positions','conclusion','verified_at','database_write_result']
 with (dest/'pilot-80.csv').open('w',encoding='utf-8-sig',newline='') as f:
  writer=csv.DictWriter(f,fieldnames=columns);writer.writeheader()
  for k in cases:
   evidence=[e for e in ev if e['case_id']==k['id']]
   row={'case_id':k['id'],'cohort':k['cohort'],'outcome':k['outcome'],'observation_id':k['observation_id'],'research_id':k['research_id'],'article_id':k['article_id'],'article_version':k['article_version'],'original_article_url':k['source_url'],'evidence_location':json.dumps(k['evidence_location'],ensure_ascii=False),'claim_kind':k['claim_kind'],'original_evidence':k['original_evidence'],'external_urls':'\n'.join(e['url'] for e in evidence),'external_evidence_positions':'\n'.join(str(e['location']) for e in evidence),'conclusion':k['conclusion'],'verified_at':k['verified_at'],'database_write_result':json.dumps({'persisted':True,'import_id':k['import_id'],'evidence_rows':len(evidence)},ensure_ascii=False)}
   writer.writerow(row)
 print(json.dumps({'delivery_dir':str(dest),'pilot_cases':len(cases),'source_hash_errors':len(errors),'old_observation_mismatches':len(mismatch),'body_preserved':preserved,'quality_rows':sum(counts.values())},ensure_ascii=False))
if __name__=='__main__':audit()
