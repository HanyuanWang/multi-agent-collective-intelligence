"""Operator commands for the existing AlphaPai queue; never controls other services."""
import argparse,json,sys,time
from pathlib import Path
ROOT=Path(__file__).resolve().parent
sys.path[:0]=[str(ROOT.parent/'.local-deps'),str(ROOT)]
import wi_alphapai as a
def resume_local_budget():
    with a.db.connection() as c:
        c.execute("SELECT pg_advisory_xact_lock(hashtext('alphapai-budget'))")
        used=c.execute("SELECT count(*) AS n FROM alphapai_calls WHERE (started_at AT TIME ZONE 'Asia/Shanghai')::date=(now() AT TIME ZONE 'Asia/Shanghai')::date").fetchone()['n']
        if used>=a.BUDGET:return 0
        return c.execute("""UPDATE jobs SET status='queued',business_state='QUEUED',available_at=now(),
          blocked_state='',blocked_condition='',error='',updated_at=now()
          WHERE payload->>'collection_run'=%s AND kind='alphapai_history' AND status='quota_exhausted'
            AND error LIKE '本地 Alpha派日调用预算%%'""",(a.RUN,)).rowcount
def incremental():
    from datetime import datetime
    from zoneinfo import ZoneInfo
    end=datetime.now(ZoneInfo('Asia/Shanghai')).date().isoformat()
    for account in a.db.rows("SELECT * FROM alpha_whitelist_accounts WHERE enabled AND identity_status='MATCHED' ORDER BY stage,account_name"):
        latest=a.db.one('SELECT max(published_at) AS latest FROM alphapai_article_links WHERE whitelist_id=%s',(account['whitelist_id'],))['latest']
        start=latest[:10] if latest else a.START
        if start>end:continue
        a.db.one('''INSERT INTO alphapai_history_windows(whitelist_id,start_date,end_date) VALUES(%s,%s,%s)
          ON CONFLICT DO NOTHING RETURNING whitelist_id''',(account['whitelist_id'],start,end))
        a.queue_window(account,start,end)
def main():
    parser=argparse.ArgumentParser();parser.add_argument('command',choices=['resume','incremental','bodies','status'])
    parser.add_argument('--max-jobs',type=int,default=1000);args=parser.parse_args()
    if args.command in ('resume','incremental'):
        resume_local_budget()
        if args.command=='incremental':incremental()
        a.run(args.max_jobs,kinds=['alphapai_history'])
    elif args.command=='bodies':
        a.queue_bodies()
        hold=a.db.one("SELECT * FROM channel_host_holds WHERE channel_id='public_wechat' AND host='mp.weixin.qq.com'")
        if hold and hold['state'] in ('AUTH_REQUIRED','RATE_LIMITED','QUOTA_EXHAUSTED'):
            print(json.dumps({'state':hold['state'],'reason':hold['reason'],'requests_sent':0},ensure_ascii=False))
        else:a.run(args.max_jobs,kinds=['acquire'])
    report=a.export()
    print(json.dumps({'links':report['article_links'],'database_writes':report['database_writes'],'body_counts':report['body_counts'],'calls':report['calls']},ensure_ascii=False,default=str))
if __name__=='__main__':
    sys.stdout.reconfigure(encoding='utf-8');main()
