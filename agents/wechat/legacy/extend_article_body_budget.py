"""One dated free-public-body allowance; no counter reset or upstream changes."""
import sys,json
from pathlib import Path
from datetime import datetime
ROOT=Path(__file__).resolve().parent
sys.path[:0]=[str(ROOT.parent/'.local-deps'),str(ROOT)]
import wi_db as db
import wi_channels as ch

def main():
    folder=Path(sys.argv[1]).resolve()
    if not folder.is_relative_to(ROOT):raise ValueError('Project evidence path required')
    limit=int(sys.argv[2]) if len(sys.argv)>2 else 600
    if not 1<=limit<=2000:raise ValueError('Dated public request allowance must be between 1 and 2000')
    day=ch.now().astimezone(ch.BJ).date().isoformat()
    used=db.one('SELECT used FROM channel_budget_counters WHERE channel_id=%s AND day_bj=%s',('article_body',day))
    previous=db.one("SELECT * FROM collection_channels WHERE channel_id='article_body'")
    if not previous or previous['quota_origin']!='LOCAL_POLICY':raise ValueError('Only the local policy can be adjusted')
    if limit<previous['daily_limit']:raise ValueError('This command only extends the existing local allowance')
    path=ROOT/'delivery_config.json';config=json.loads(path.read_text('utf-8'))
    evidence=folder/('body-budget-extension-'+ch.now().strftime('%Y%m%dT%H%M%S%fZ')+'.json')
    receipt={'day_bj':day,'before':previous,'counter_before':used,'config_before':json.loads(json.dumps(config)),'new_limit':limit,
             'upstream_quota_changed':False,'paid_requests_added':0,'used_counters_reset':False,'authorization_and_host_holds_changed':False}
    evidence.write_text(json.dumps(ch.sanitize(receipt),ensure_ascii=False,indent=2,default=str),encoding='utf-8')
    config.setdefault('daily_channel_budgets',{}).setdefault(day,{})['article_body']=limit
    path.write_text(json.dumps(config,ensure_ascii=False,indent=2)+'\n',encoding='utf-8');ch.ensure_channels()
    if previous['state']=='QUOTA_EXHAUSTED' and previous['quota_origin']=='LOCAL_POLICY' and (used or {}).get('used',0)<limit:
        ch.set_state('article_body','UNKNOWN','继续本轮真实公开正文采集；增加当日本地免费预算，不改变来源限制',
            evidence={'quota_origin':'LOCAL_POLICY','previous_limit':previous['daily_limit'],'new_limit':limit,'counter_preserved':used,
                      'paid_requests_added':0,'request_sent':False},next_allowed_condition='实际请求仍须满足来源robots、授权及限流条件')
    receipt['resumed']=ch.resume_eligible_jobs(1000)
    receipt['after']=db.one("SELECT * FROM collection_channels WHERE channel_id='article_body'")
    receipt['counter_after']=db.one('SELECT used FROM channel_budget_counters WHERE channel_id=%s AND day_bj=%s',('article_body',day))
    evidence.write_text(json.dumps(ch.sanitize(receipt),ensure_ascii=False,indent=2,default=str),encoding='utf-8')
    db.log('按本轮真实文章采集要求增加当日本地免费正文预算；已用计数、授权和来源暂停保留',details={'day_bj':day,'new_limit':limit,'prior_used':(used or {}).get('used'),'resumed':receipt['resumed']['resumed'],'evidence_path':str(evidence)})
    print(json.dumps({'path':str(evidence),'previous_used':(used or {}).get('used'),'new_limit':limit,'resumed':receipt['resumed']['resumed'],'network_request_from_this_command':False},ensure_ascii=False))

if __name__=='__main__':main()
