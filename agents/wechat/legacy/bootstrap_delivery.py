"""Idempotent two-year delivery bootstrap; no network requests or legacy writes."""
import sys
from pathlib import Path
ROOT=Path(__file__).resolve().parent
sys.path[:0]=[str(ROOT.parent/'.local-deps'),str(ROOT)]
import json
import wi_db as db


def main():
    db.migrate()
    from wi_runtime import initialize_scope
    scope=initialize_scope()
    from wi_processing import register_existing_articles
    linked=register_existing_articles()
    db.one('''INSERT INTO runtime_state(key,value) VALUES(%s,%s) ON CONFLICT(key) DO NOTHING RETURNING key''',
           ('quality-tuning-articles',db.Jsonb({'article_ids':[a['id'] for a in db.rows('SELECT id FROM articles')],
             'reason':'此前工程样本已经参与规则调试，不作为独立验收真值'})))
    db.one('''UPDATE directory_articles x SET storage_authorized=true,permission_reason=%s
        FROM articles a WHERE x.article_id=a.id AND a.document->>'provider'='weread_authenticated' RETURNING x.id''',
        ('用户明确委托本人授权会话读取并本机保存，仅限本地投研；不声明再分发权',))
    print(json.dumps({'scope_version':scope['version_id'],'existing_directory_observations':linked,
        'scope_members':db.one('SELECT count(*) AS n FROM scope_members'),
        'monthly_intervals':db.one('SELECT count(*) AS n FROM history_coverage'),
        'queue':db.rows('SELECT kind,count(*) AS n FROM jobs GROUP BY kind')},ensure_ascii=False,default=str))


if __name__=='__main__':main()
