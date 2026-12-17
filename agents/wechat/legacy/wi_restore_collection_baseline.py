"""Reconstruct omitted search evidence without changing the original baseline.

Database operations are SELECTs in a repeatable-read read-only transaction.
Mutable fields without dated evidence are unknown, rather than copied back
from a later state. The original article row set and versions never change.
"""
from __future__ import annotations
import argparse,copy,hashlib,json,sys
from collections import defaultdict
from pathlib import Path
sys.path[:0]=[str(Path(__file__).resolve().parent.parent/'.local-deps'),str(Path(__file__).resolve().parent)]
import wi_article_quality as q
import wi_db as db
from wi_article_search import normalize_result


def restore_baseline(path):
    path=Path(path).resolve();original=path.read_bytes();raw=json.loads(original)
    cutoff=q._date(raw['observed_at']);ids=[r['id'] for r in raw['articles']]
    with db.connection() as conn:
        conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
        versions=conn.execute('SELECT article_id,version,content_hash,document FROM article_versions WHERE article_id=ANY(%s)',(ids,)).fetchall()
        leads=conn.execute('SELECT * FROM article_leads WHERE first_discovered_at<=%s ORDER BY first_discovered_at,id',(cutoff,)).fetchall()
        observations=conn.execute('SELECT id,shard_id,observed_at,results,evidence_hash FROM article_search_observations WHERE observed_at<=%s ORDER BY observed_at,id',(cutoff,)).fetchall()
        links=conn.execute('''SELECT l.lead_id,l.observation_id,l.account_id,l.source_subject FROM article_lead_observations l
            JOIN article_search_observations o ON o.id=l.observation_id WHERE o.observed_at<=%s''',(cutoff,)).fetchall()
        attempts=conn.execute('SELECT * FROM article_acquisition_observations WHERE observed_at<=%s ORDER BY observed_at,id',(cutoff,)).fetchall()
        reviews=conn.execute('SELECT * FROM article_eligibility_reviews WHERE reviewed_at<=%s ORDER BY reviewed_at,id',(cutoff,)).fetchall()
    version_map={(v['article_id'],v['version']):v for v in versions};restored=copy.deepcopy(raw)
    for row in restored['articles']:
        version=version_map.get((row['id'],row['version']))
        if not version or version['content_hash']!=row['content_hash']:raise RuntimeError('Exact immutable baseline version missing: '+row['id'])
        row['document']=version['document']
    observation_map={o['id']:o for o in observations};linkmap=defaultdict(list)
    for link in links:linkmap[link['lead_id']].append(link)
    jobs={j['id']:j for j in raw.get('jobs',[])};associations=defaultdict(list)
    for attempt in attempts:
        lead_id=jobs.get(attempt.get('job_id'),{}).get('payload',{}).get('lead_id')
        if lead_id and attempt.get('article_id') in ids:associations[lead_id].append(attempt)
    article_urls={q.url_key(r['url']):r['id'] for r in raw['articles'] if not r.get('duplicate_of')}
    projected=[];unknown=[];proof=[]
    for lead in leads:
        first=observation_map.get(lead['first_observation_id']);matches=[]
        for item in (first or {}).get('results',[]):
            if not isinstance(item,dict):continue
            normalized=normalize_result(item)
            candidate=(normalized or {}).get('canonical_url') or q.url_key(item.get('url',''))
            if candidate==lead['canonical_url']:matches.append((item,normalized))
        if not first or not matches:
            # URL/id/first_seen are immutable insertion fields, but do not
            # backdate an unproven title, snippet, publication date or owner.
            row={'id':lead['id'],'canonical_url':lead['canonical_url'],'url':lead['url'],'title':'','snippet':'',
                 'published_at':None,'account_name_hint':'','account_id':None,'attribution_status':'UNKNOWN_AS_OF',
                 'source_kind':'wechat' if q.wechat_link_key(lead['url']) else 'public_media',
                 'original_wechat_url':q.wechat_link_key(lead['url']),'article_id':None,
                 'first_observation_id':lead['first_observation_id'],'last_observation_id':None,
                 'first_discovered_at':lead['first_discovered_at'],'last_seen_at':None,
                 'metadata':{'as_of_unknown_fields':['title','snippet','published_at','account_name_hint','account_id','article_id','last_observation_id','last_seen_at'],
                             'as_of_reason':'First observation/result could not be matched; no future values substituted'}}
            unknown.append({'lead_id':lead['id'],'url':lead['url'],'reason':row['metadata']['as_of_reason']})
        else:
            item,norm=matches[0];norm=norm or {}
            first_link=next((l for l in linkmap[lead['id']] if l['observation_id']==first['id']),{})
            related=[observation_map[l['observation_id']] for l in linkmap[lead['id']] if l['observation_id'] in observation_map]
            latest=max(related,key=lambda o:(o['observed_at'],o['id'])) if related else first
            relation=associations[lead['id']]
            association=max(relation,key=lambda a:(a['observed_at'],a['id'])) if relation else None
            direct=article_urls.get(q.url_key(lead['url']))
            article_id=association['article_id'] if association else direct
            row={'id':lead['id'],'canonical_url':lead['canonical_url'],'url':lead['url'],
                 'title':str(item.get('title') or '').strip(),'snippet':str(item.get('snippet') or item.get('description') or '').strip(),
                 'published_at':norm.get('published_at'),'account_name_hint':norm.get('account_name_hint') or first_link.get('source_subject',''),
                 'account_id':first_link.get('account_id'),'attribution_status':'UNKNOWN_AS_OF',
                 'source_kind':norm.get('source_kind') or ('wechat' if q.wechat_link_key(lead['url']) else 'public_media'),
                 'original_wechat_url':norm.get('original_wechat_url') or '', 'article_id':article_id,
                 'first_observation_id':first['id'],'last_observation_id':latest['id'],
                 'first_discovered_at':lead['first_discovered_at'],'last_seen_at':None,
                 'metadata':{'record_type':norm.get('record_type') or 'UNCLASSIFIED_PAGE',
                    'search_observation_id':first['id'],'search_shard_id':first['shard_id'],
                    'as_of_observed_result_at':first['observed_at'],'as_of_last_search_evidence_at':latest['observed_at'],
                    'as_of_unknown_fields':['attribution_status','last_seen_at'],
                    'article_association_basis':'dated_acquisition_observation' if association else 'exact_url_same_baseline_article' if direct else 'UNKNOWN_AS_OF',
                    'article_association_observation_id':association['id'] if association else None,
                    'last_observation_basis':'latest dated search evidence, not a claim of exact mutable row pointer',
                    'identity_verified':False}}
            proof.append({'lead_id':lead['id'],'first_observation_id':first['id'],'search_response_hash':first['evidence_hash'],
                          'original_result_hash':q.digest(item),'article_association_basis':row['metadata']['article_association_basis']})
        projected.append(row)
    without=q.summarize(restored);original_records={r['key']:r for r in q._collect(restored)}
    restored['leads']=projected;restored['attempts']=attempts;restored['eligibility_reviews']=reviews
    restored['as_of_reconstruction']={'cutoff':raw['observed_at'],'original_baseline_path':str(path),
        'original_baseline_sha256':hashlib.sha256(original).hexdigest(),'original_article_row_count':len(ids),
        'exact_article_versions_restored':len(ids),'original_article_ids_and_versions_preserved':True,
        'leads_from_dated_first_observation':len(projected)-len(unknown),'leads_with_unknown_first_result_fields':unknown,
        'attempts_with_immutable_observed_at_lte_cutoff':len(attempts),'lead_evidence':proof,
        'known_limitations':['Lead-observation relation has no insertion timestamp; only raw search evidence observed by cutoff is used.',
            'Mutable account attribution and last_seen_at cannot be restored exactly and are explicitly unknown.',
            'Current article_id pointers were not copied; associations use dated attempts or exact canonical URL in the original baseline.',
            'Verified company/funding projections were absent from original baseline and were not backfilled from future state.'],
        'database_rows_modified':0,'network_requests':0}
    after=q.summarize(restored);new_records={r['key']:r for r in q._collect(restored)}
    difference={'observed_at':raw['observed_at'],'metrics_policy':q.METRICS_VERSION,
        'before_omitted_search_evidence':without['metrics'],'restored_complete_baseline':after['metrics'],
        'additional_article_records_from_omitted_leads':[v for k,v in new_records.items() if k not in original_records],
        'removed_article_records':[v for k,v in original_records.items() if k not in new_records],
        'new_searches_executed':0,'new_articles_acquired_by_reconstruction':0}
    output=path.with_name('before-complete.json');diffpath=path.with_name('before-complete-reconciliation.json')
    for target in (output,diffpath):
        if target.exists():raise FileExistsError(target)
    output.write_text(json.dumps(restored,ensure_ascii=False,indent=2,default=str),'utf-8')
    diffpath.write_text(json.dumps(difference,ensure_ascii=False,indent=2,default=str),'utf-8')
    if path.read_bytes()!=original:raise RuntimeError('Original baseline changed unexpectedly')
    return {'path':str(output),'reconciliation_path':str(diffpath),'cutoff':raw['observed_at'],
        'original_article_rows_preserved':len(ids),'exact_immutable_versions':len(ids),'restored_leads':len(projected),
        'unknown_first_results':len(unknown),'attempts':len(attempts),'before':without['metrics'],'after':after['metrics'],
        'extra_article_records':difference['additional_article_records_from_omitted_leads'],'original_sha256':hashlib.sha256(original).hexdigest()}


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--baseline',type=Path,required=True);args=parser.parse_args()
    print(json.dumps(restore_baseline(args.baseline),ensure_ascii=False,default=str))
