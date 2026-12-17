"""Preserve old checkpoints; activate bounded Raw-v1 coverage and independent census."""
import gzip,json,sys
from datetime import datetime,timezone
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'.vendor'),str(ROOT.parent/'.local-deps'),str(ROOT)]
from dotenv import load_dotenv
load_dotenv(ROOT/'.env')
from rt_agent import history,monitor_store as ms,official_inventory,store,submission_census

if __name__=='__main__':
    tag=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    backup=ROOT.parent/'backups'/('coverage-checkpoints-'+tag+'.json.gz')
    with store.connection() as conn,gzip.open(backup,'xt',encoding='utf-8') as target:
        conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
        for table in ('historical_campaigns','historical_partitions','incremental_harvests','coverage_audits','paper_index_state'):
            target.write(json.dumps({'table':table,'rows':conn.execute('SELECT * FROM '+table).fetchall()},ensure_ascii=False,default=str)+'\n')
    store.migrate()
    campaign=store.one('SELECT * FROM historical_campaigns ORDER BY created_at DESC LIMIT 1')
    categories=store.rows('SELECT DISTINCT category,set_spec,scope_type FROM historical_partitions WHERE campaign_id=%s',(campaign['id'],))
    created=0
    with store.connection() as conn:
        for item in categories:
            for start,end in history.month_ranges(campaign['target_start'],campaign['harvest_cutoff']):
                key=ms.digest([campaign['id'],item['set_spec'],str(start),str(end),'arXivRaw'])
                added=conn.execute('''INSERT INTO historical_partitions(id,campaign_id,identity_key,category,scope_type,set_spec,
                    metadata_prefix,start_datestamp,end_datestamp) VALUES(%s,%s,%s,%s,%s,%s,'arXivRaw',%s,%s)
                    ON CONFLICT(identity_key) DO NOTHING RETURNING id''',
                    (store.identifier(),campaign['id'],key,item['category'],item['scope_type'],item['set_spec'],start,end)).fetchone()
                created+=bool(added)
            iid=ms.digest([campaign['id'],item['set_spec'],'incremental','arXivRaw'])[:32]
            conn.execute('''INSERT INTO incremental_harvests(id,campaign_id,category,scope_type,set_spec,metadata_prefix)
                VALUES(%s,%s,%s,%s,%s,'arXivRaw') ON CONFLICT DO NOTHING''',
                (iid,campaign['id'],item['category'],item['scope_type'],item['set_spec']))
        conn.execute('UPDATE historical_campaigns SET config=config||%s WHERE id=%s',
          (json.dumps({'preferred_metadata_prefix':'arXivRaw','coverage_policy_version':'target-window-v1-history-20261103',
            'effective_harvest_start':str(campaign['target_start']),'original_checkpoint_records_retained':True,
            'date_invariant_basis_url':'https://www.openarchives.org/OAI/openarchivesprotocol.html#SelectiveHarvestingandDatestamps',
            'date_validation_boundary':'OAI created alone may be a revision date; original submission requires explicit v1 history'}),campaign['id']))
        repair=history.enqueue(conn,'historical','arxiv_record_repair','user-gim-original-version-history-v1',
          {'ids':['2511.18850','2607.08332','2607.03935'],'force':True,'source':'https://graceim.ai/research/',
           'boundary':'Company inventory plus explicit paper affiliations; no title/name inference'})
        conn.execute("UPDATE pipeline_queue SET next_run_at=now()-interval '1 day' WHERE id=%s AND state<>'completed'",(repair,))
    census=submission_census.seed(campaign['id'])
    inventory=official_inventory.seed()
    with store.connection() as conn:
        conn.execute("UPDATE pipeline_queue SET payload=payload||%s,next_run_at=now()-interval '1 day' WHERE id=ANY(%s) AND state<>'completed'",
                     (json.dumps({'priority':'user_requested'}),inventory))
        acceptance=history.enqueue(conn,'linking','coverage_acceptance','coverage-acceptance:'+campaign['id'],
           {'campaign_id':campaign['id'],'interval_seconds':300,'acceptance_scope':'configured_metadata_sources'})
    record={'created_at':store.timestamp(),'backup':str(backup),'campaign_id':campaign['id'],'raw_partitions_created':created,
        'active_raw_partitions':store.one("SELECT count(*) n FROM historical_partitions WHERE campaign_id=%s AND metadata_prefix='arXivRaw' AND partition_kind='historical'",(campaign['id'],))['n'],
        'original_task_ids_and_raw_pages_retained':True,'census':census,'official_inventories':inventory,'gim_version_history_repair':repair}
    dest=ROOT/'data/acceptance'/('coverage-acceptance-activation-'+tag+'.json')
    dest.write_text(json.dumps(record,ensure_ascii=False,indent=2,default=str),encoding='utf-8')
    print(json.dumps({'activation_record':str(dest),'active_raw_partitions':record['active_raw_partitions'],
       'census_monthly_scopes':census['monthly_scopes'],'official_inventory':inventory,'gim_repair':repair},ensure_ascii=False),flush=True)
