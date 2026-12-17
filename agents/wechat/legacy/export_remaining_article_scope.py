"""Export actual source-month search coverage without manufacturing queue work."""
import sys,json,csv
from pathlib import Path
from datetime import datetime,timezone
ROOT=Path(__file__).resolve().parent
sys.path[:0]=[str(ROOT.parent/'.local-deps'),str(ROOT)]
import wi_db as db
from wi_article_search import month_windows,BJ

def main():
    folder=Path(sys.argv[1]).resolve();campaign=json.loads((folder/'campaign.json').read_text('utf-8'))
    observed=datetime.now(BJ)
    windows=list(month_windows(campaign['window_start'],observed))
    members=db.rows('SELECT id,subject,account_name,stable_id FROM scope_members ORDER BY subject,id')
    shards=db.rows('SELECT * FROM article_search_shards WHERE campaign_id=%s',(campaign['id'],))
    output=[]
    for member in members:
        for start,end in windows:
            month=start.astimezone(BJ).strftime('%Y-%m')
            matches=[r for r in shards if r['account_id']==member['id'] and r['window_start'].astimezone(BJ).strftime('%Y-%m')==month and r['actual_search_count']>0]
            output.append({'account_id':member['id'],'subject':member['subject'],'query_name':member['account_name'] or member['subject'],
                'historic_stable_mapping_present':bool(member['stable_id']),'month':month,'window_start':start.isoformat(),'window_end':end.isoformat(),
                'actual_search_executions':sum(r['actual_search_count'] for r in matches),'saved_search_leads':sum(r['saved_count'] for r in matches),
                'search_shard_ids':'|'.join(r['id'] for r in matches),'coverage_status':'SEARCHED_PARTIAL' if matches else 'NOT_SEARCHED_THIS_CAMPAIGN',
                'account_directory_complete':False,'published_total':None,'full_history_recall_rate':None})
    stamp=observed.strftime('%Y%m%d-%H%M%S');path=folder/('remaining-history-scope-'+stamp+'.csv')
    with path.open('w',encoding='utf-8-sig',newline='') as stream:
        writer=csv.DictWriter(stream,fieldnames=list(output[0]));writer.writeheader();writer.writerows(output)
    summary={'observed_at':observed.isoformat(),'campaign_id':campaign['id'],'source_members':len(members),'natural_month_intersections':len(windows),
        'source_months':len(output),'source_months_with_actual_search':sum(r['actual_search_executions']>0 for r in output),
        'source_months_not_searched':sum(r['actual_search_executions']==0 for r in output),'verifiably_complete_source_months':0,
        'evidence_csv':str(path),'all_source_months_still_require_completion_proof':True,
        'jobs_created_by_export':0,'database_rows_modified':0,'operator_month_search_does_not_prove_complete_history':True}
    path.with_suffix('.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding='utf-8');print(json.dumps(summary,ensure_ascii=False))

if __name__=='__main__':main()
