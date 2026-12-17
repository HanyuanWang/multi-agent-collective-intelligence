"""Read-only source delta proof for every changed live source generation.

All current boundary and changed historical enumerations are reparsed; unchanged identity
sets are checked against the prior full853-page proof. No source requests or
paper insertion. A current source denominator is withheld until all550 are ready.
"""
import hashlib,json,os,sys,uuid
from datetime import datetime,timezone
from pathlib import Path
from collections import defaultdict
from urllib.parse import parse_qs,urlsplit
from defusedxml import ElementTree as ET
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'.vendor'),str(ROOT.parent/'.local-deps'),str(ROOT)]
from dotenv import load_dotenv
load_dotenv(ROOT/'.env')
from rt_agent import acquisition,arxiv_monitor,store,submission_census as census
from rt_agent.paper_dedup import normalize_arxiv
PRIOR=ROOT/'data/acceptance/monthly-census-fresh-verification-20261104T030449421602Z-d0210dab.json'
PRIOR_SHA='bcd862aa2e7b8c43c5ec627e4a2f76283fbb81f65abfe5ea90d95ee8e7386840'
BOUNDARY_START='2026-11-01';BOUNDARY_END='2026-11-02'
def digest(v):return hashlib.sha256(json.dumps(v,ensure_ascii=False,sort_keys=True,default=str).encode()).hexdigest()
def verify():
 raw=PRIOR.read_bytes();assert hashlib.sha256(raw).hexdigest()==PRIOR_SHA
 prior=json.loads(raw);old={r['id']:r for r in prior['source_scope_checks']}
 with store.connection() as conn:
  conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY');conn.execute("SET LOCAL statement_timeout='30s'");conn.execute("SET LOCAL work_mem='16MB'")
  rows=conn.execute('SELECT * FROM submission_census_scopes WHERE campaign_id=%s AND parent_id IS NULL ORDER BY category,start_date',(prior['campaign_id'],)).fetchall()
  boundary=[r for r in rows if str(r['start_date'])==BOUNDARY_START and str(r['end_date'])==BOUNDARY_END]
  boundary_ids={r['id'] for r in boundary}
  selected=[r for r in rows if r['id'] in boundary_ids or r['generation']!=old.get(r['id'],{}).get('generation') or digest(sorted(r['source_ids']))!=old.get(r['id'],{}).get('source_ids_sha256') or r['state']=='reference_refresh_needed'];IDS=[r['id'] for r in selected]
  if len(rows)!=550 or len(boundary)!=22 or any(r['generation']<3 or not r['source_complete'] for r in selected):
   print(json.dumps({'ready':False,'checked_at':store.timestamp(),'scopes':[{'id':r['id'],'category':r['category'],'generation':r['generation'],'state':r['state'],'error':r['error']} for r in selected]},ensure_ascii=False,default=str));return
  pages=conn.execute('''SELECT p.* FROM submission_census_pages p JOIN submission_census_scopes s ON s.id=p.scope_id AND s.generation=p.generation
    WHERE s.id=ANY(%s) ORDER BY p.scope_id,COALESCE((p.request_cursor->>'start')::int,0),p.created_at''',(IDS,)).fetchall()
  old_pages=conn.execute('SELECT scope_id,source_ids,raw_sha256 FROM submission_census_pages WHERE scope_id=ANY(%s) AND generation=2',(IDS,)).fetchall()
  grouped=defaultdict(list);previous=defaultdict(set)
  for p in pages:grouped[p['scope_id']].append(p)
  for p in old_pages:previous[p['scope_id']].update(p['source_ids'])
  results=[]
  for row in selected:
   scope={'provider':'arxiv_api','categories':[row['category']],'start_date':str(row['start_date']),'end_date':str(row['end_date']),'sort_by':'submittedDate','sort_order':'ascending'}
   query=arxiv_monitor.build_query(scope);offset=0;terminal=False;observed=set();checks=[]
   for page in grouped[row['id']]:
    path=Path(page['raw_path']).resolve();raw=path.read_bytes()
    assert acquisition.allowed_raw_path(path) and hashlib.sha256(raw).hexdigest()==page['raw_sha256']
    feed=ET.fromstring(raw);ns='{http://www.w3.org/2005/Atom}';ids=[];outside=[]
    for entry in feed.findall(ns+'entry'):
     value=normalize_arxiv(entry.findtext(ns+'id'));stamp=datetime.fromisoformat(entry.findtext(ns+'published').replace('Z','+00:00'))
     assert value and stamp.tzinfo is not None;ids.append(value)
     if not row['start_date']<=stamp.astimezone(timezone.utc).date()<=row['end_date']:outside.append(value)
    good=(ids==page['source_ids'] and int(feed.findtext('{http://a9.com/-/spec/opensearch/1.1/}totalResults'))==row['source_total']==page['source_total']
      and not outside and not page['unparsed'] and page['coverage'].get('calendar_date_policy')==arxiv_monitor.DATE_SCOPE_POLICY
      and urlsplit(page['source_url']).hostname=='export.arxiv.org' and parse_qs(urlsplit(page['source_url']).query).get('search_query')==[query]
      and int(page['request_cursor'].get('start',0))==offset and not terminal)
    checks.append({'page_id':page['id'],'source_url':page['source_url'],'raw_sha256':page['raw_sha256'],'source_feed_updated_at':feed.findtext(ns+'updated'),'passed':good})
    observed.update(ids);offset=int(page['next_cursor'].get('start',-1));terminal=page['exhausted']
   results.append({'scope_id':row['id'],'category':row['category'],'generation':row['generation'],'source_total':row['source_total'],
    'source_ids_sha256':digest(sorted(observed)),'added_source_ids':sorted(observed-previous[row['id']]),'removed_source_ids':sorted(previous[row['id']]-observed),
    'source_pages':checks,'passed':bool(checks and all(c['passed'] for c in checks) and terminal and observed==set(row['source_ids']) and len(observed)==row['source_total'])})
  inspections,policies=census._inspect_reference_batch(selected,connection=conn)
  for row,result in zip(selected,results):
   result['inspection']=inspections[row['id']];result['source_enumeration_passed']=result['passed'];result['stored_state']=row['state'];result['passed']=result['passed'] and row['state']=='verified' and policies[row['id']] and not census._actual_reference_change(row,inspections[row['id']])
  unchanged=[];all_ids=set()
  for row in rows:
   all_ids.update(row['source_ids'])
   if row['id'] in IDS:continue
   before=old.get(row['id'],{})
   unchanged.append({'scope_id':row['id'],'generation':row['generation'],'stored_state':row['state'],
    'source_generation_identity_unchanged':bool(row['generation']==before.get('generation') and digest(sorted(row['source_ids']))==before.get('source_ids_sha256')
     and row['source_total']==before.get('source_total') and row['state']=='verified' and row['source_complete'])})
  ready=len(rows)==550 and len(unchanged)==550-len(selected) and all(u['source_generation_identity_unchanged'] for u in unchanged) and all(r['passed'] for r in results)
 doc={'checked_at':store.timestamp(),'read_only':True,'production_mutations':0,'network_requests':0,'passed':ready,
   'prior_full_primary_proof':{'path':str(PRIOR),'sha256':PRIOR_SHA,'source_pages_originally_reparsed':prior['source_pages_reparsed']},
   'required_total_scopes':550,'refreshed_scope_count':len(selected),'boundary_scope_count':len(boundary),'unchanged_scope_count':len(unchanged),'refreshed_scope_checks':results,'unchanged_scope_witnesses':unchanged,'current_source_unique_total':len(all_ids) if ready else None,'independent_source_enumeration_unique_total':len(all_ids),'refreshed_primary_enumerations_passed':sum(r['source_enumeration_passed'] for r in results),
   'current_source_ids_sha256':digest(sorted(all_ids)) if ready else None,
   'boundary':'All22 final-boundary and every other changed live official API source generation are re-enumerated; every other source ID set and generation is pinned to the prior complete primary proof. Full current550 metadata recomparison is reported independently by native acceptance, not inferred from this delta.'}
 raw=json.dumps(doc,ensure_ascii=False,sort_keys=True,indent=2,default=str).encode();p=ROOT/'data/acceptance'/('current-source-delta-verification-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')+'-'+uuid.uuid4().hex[:8]+'.json')
 with p.open('xb') as f:f.write(raw);f.flush();os.fsync(f.fileno())
 print(json.dumps({'ready':ready,'proof':str(p),'sha256':hashlib.sha256(raw).hexdigest(),'passed':ready,'current_source_unique_total':doc['current_source_unique_total'],'source_enumeration_unique_total':doc['independent_source_enumeration_unique_total'],'refreshed_enumerations_passed':doc['refreshed_primary_enumerations_passed'],'metadata_passed':sum(r['passed'] for r in results),'refreshed_scopes':len(selected),'unchanged_scopes':len(unchanged),'refreshed_source_deltas':[{'category':r['category'],'added':r['added_source_ids'],'removed':r['removed_source_ids']} for r in results]},ensure_ascii=False))
if __name__=='__main__':
 if hasattr(sys.stdout,'reconfigure'):sys.stdout.reconfigure(encoding='utf-8')
 verify()