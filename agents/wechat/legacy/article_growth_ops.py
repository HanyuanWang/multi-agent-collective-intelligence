"""Preserve and operate the real article-first collection repair."""
from __future__ import annotations
import argparse,hashlib,json,sys
from collections import Counter
from datetime import datetime,timezone,timedelta
from pathlib import Path
ROOT=Path(__file__).resolve().parent
sys.path[:0]=[str(ROOT.parent/'.local-deps'),str(ROOT)]
import wi_db as db
BJ=timezone(timedelta(hours=8))

def digest(value):
    return hashlib.sha256(json.dumps(value,ensure_ascii=False,sort_keys=True,default=str).encode()).hexdigest()

def write(path,value):
    if path.exists():raise RuntimeError('Existing evidence preserved: '+str(path))
    path.write_text(json.dumps(value,ensure_ascii=False,indent=2,default=str),encoding='utf-8')

def baseline():
    folder=ROOT/'acceptance'/('article-growth-'+datetime.now(BJ).strftime('%Y%m%d-%H%M%S'))
    folder.mkdir(parents=True)
    with db.connection() as conn:
        conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
        tables={}
        for name in ('articles','article_versions','companies','funding_events','facts','directory_articles','history_coverage','scope_members','scope_versions'):
            values=conn.execute('SELECT * FROM '+name).fetchall()
            keys={str(row.get('id') or str(row.get('article_id'))+':'+str(row.get('version'))):digest(row) for row in values}
            tables[name]={'count':len(values),'hashes':keys}
        articles=conn.execute('''SELECT id,url,title,publisher,source_kind,integrity_status,analysis_allowed,
            published_at,version,duplicate_of,content_hash,collected_at,last_checked_at,document->'metadata' metadata FROM articles''').fetchall()
        directory=conn.execute('SELECT * FROM directory_articles').fetchall()
        jobs=conn.execute('SELECT id,kind,status,payload,attempts,network_attempts,error,blocked_state FROM jobs').fetchall()
        channels=conn.execute('SELECT * FROM collection_channels').fetchall()
        # Article-first coverage also lives in search leads and versioned
        # reviews. Omitting them undercounts an ongoing campaign's baseline.
        search_evidence={key:conn.execute('SELECT * FROM '+table).fetchall() for key,table in (
            ('leads','article_leads'),('attempts','article_acquisition_observations'),
            ('eligibility_reviews','article_eligibility_reviews'),('verified_entities','verified_entities'),
            ('verified_funding','verified_funding_events'))}
    visible=[r for r in articles if not r['duplicate_of']]
    result={'observed_at':datetime.now(BJ).isoformat(),'window_start':'2025-01-01T00:00:00+08:00',
      'preservation':tables,'articles':articles,'directory':directory,'jobs':jobs,'channels':channels,
      **search_evidence,
      'stats':{'articles_unique':len(visible),'article_states':dict(Counter(r['integrity_status'] for r in visible)),
       'text_complete':sum(r['analysis_allowed'] and r['integrity_status'] in ('FULL_VERIFIED','TEXT_COMPLETE_ASSETS_PARTIAL') for r in visible),
       'media_complete':sum(r['analysis_allowed'] and r['integrity_status']=='FULL_VERIFIED' for r in visible),
       'directory_count':len(directory),'article_source_kinds':dict(Counter(r['source_kind'] for r in visible)),
       'directory_channels':dict(Counter(r['acquisition_channel'] for r in directory))}}
    write(folder/'before.json',result)
    print(json.dumps({'run_dir':str(folder),'stats':result['stats']},ensure_ascii=False))

def initialize(folder):
    db.migrate()
    from wi_channels import ensure_channels,set_state,now,resume_eligible_jobs
    from wi_article_search import create_campaign
    config_path=ROOT/'delivery_config.json';config=json.loads(config_path.read_text('utf-8'))
    if not (folder/'budget-policy-before.json').exists():write(folder/'budget-policy-before.json',config)
    day=datetime.now(BJ).date().isoformat()
    config.setdefault('daily_channel_budgets',{}).setdefault(day,{})['official_articles']=1200
    config_path.write_text(json.dumps(config,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    ensure_channels()
    channel=db.one("SELECT * FROM collection_channels WHERE channel_id='official_articles'")
    used=db.one('SELECT used FROM channel_budget_counters WHERE channel_id=%s AND day_bj=%s',('official_articles',day))
    if (channel['state']=='QUOTA_EXHAUSTED' and channel['evidence'].get('quota_origin')=='LOCAL_POLICY'
        and (used or {}).get('used',0)<1200):
        set_state('official_articles','UNKNOWN','按本轮真实采集指令增加当日免费本地准入余量，计数不清零；等待实际响应',
            evidence={'quota_origin':'LOCAL_POLICY','previous_limit':1000,'new_limit':1200,'used':(used or {}).get('used',0),
                'paid_requests_added':0,'authorization_holds_unchanged':True},
            next_allowed_condition='正常公开请求并继续遵守来源既有授权/限流及robots条件')
    resumed=resume_eligible_jobs()
    campaign_file=folder/'campaign.json'
    if campaign_file.exists():campaign=json.loads(campaign_file.read_text('utf-8'))
    else:
        campaign=create_campaign(parameters={'article_first':True,'identity_not_required':True,
            'operator_search_runtime':'explicit_tool_bridge_plus_bounded_public_rss',
            'baseline_path':str(folder/'before.json'),'independent_monthly_provider_available':False})
        write(campaign_file,campaign)
    write(folder/('initialization-'+datetime.now(BJ).strftime('%H%M%S')+'.json'),{'campaign_id':campaign['id'],
        'resumed':resumed,'local_daily_limits':{'article_search':200,'article_body':300,'official_articles':1200},
        'used_counters_preserved':True,'provider_quota_changed':False,'paid_requests_added':0})
    print(json.dumps({'campaign_id':campaign['id'],'resumed':resumed['resumed'],'no_upstream_request_from_initialization':True},ensure_ascii=False))

def import_member_results(folder):
    """Commit each actual eight-query file atomically using one CLI connection.

    This process-local binding avoids thousands of connection handshakes; it
    never changes the independent server's database helpers or credentials.
    """
    import wi_article_search as search
    from contextlib import contextmanager
    campaign=json.loads((folder/'campaign.json').read_text('utf-8'))['id']
    original_connection=db.connection;stats=[]
    for source in sorted(folder.glob('members-search-[0-9][0-9][0-9].json')):
        data=json.loads(source.read_text('utf-8'))
        for row in data['searches']:row['raw_tool_sha256']=search.digest(row['raw_tool_text'])
        evidence=source.with_name(source.stem+'-hashed.json')
        if not evidence.exists():write(evidence,data)
        with original_connection() as session:
            @contextmanager
            def batch_connection():yield session
            db.connection=batch_connection
            try:r=search.import_tool_searches(campaign,evidence)
            finally:db.connection=original_connection
        stats.append({'file':source.name,'observations':r['searches_imported'],
                      'saved_hits':sum(o.get('saved_leads',0) for o in r['outcomes']),
                      'already_imported':sum(bool(o.get('already_imported')) for o in r['outcomes'])})
        print(json.dumps(stats[-1],ensure_ascii=False),flush=True)
    write(folder/('members-ingestion-'+datetime.now(BJ).strftime('%H%M%S')+'.json'),{'files':stats,'body_requests_from_import':0})

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('mode',choices=['baseline','initialize','import-members']);p.add_argument('--run-dir',type=Path);a=p.parse_args()
    if a.mode=='baseline':baseline()
    elif a.mode=='initialize':initialize(a.run_dir.resolve())
    else:import_member_results(a.run_dir.resolve())
