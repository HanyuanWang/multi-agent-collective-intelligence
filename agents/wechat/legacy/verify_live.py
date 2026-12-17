"""Preserve current records, reconcile exact duplicates and save live acceptance."""
import sys
from pathlib import Path
ROOT=Path(__file__).resolve().parent
sys.path[:0]=[str(ROOT.parent/'.local-deps'),str(ROOT)]
import json
from datetime import datetime,timezone
import wi_db as db
import wi_worker
import wi_weread


def main():
    db.migrate()
    stamp=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    backup=ROOT/'backups'/('new-agent-before-validation-'+stamp+'.json')
    tables=('sources','articles','article_versions','companies','facts','jobs','logs','funding_events','people','extraction_runs','article_aliases')
    backup.write_text(json.dumps({t:db.rows('SELECT * FROM '+t) for t in tables},ensure_ascii=False,default=str),encoding='utf-8')
    groups={}
    for row in db.rows('SELECT * FROM articles ORDER BY collected_at'):
        if not row['document'].get('markdown'):continue
        key=(row['content_hash'],row['source_kind'],row['title'])
        if key in groups:
            canonical=groups[key]
            db.one('UPDATE articles SET duplicate_of=%s WHERE id=%s RETURNING id',(canonical['id'],row['id']))
            db.one('INSERT INTO article_aliases(url,article_id) VALUES(%s,%s) ON CONFLICT(url) DO NOTHING RETURNING url',(row['url'],canonical['id']))
        else:groups[key]=row
    for row in db.rows('SELECT * FROM articles WHERE duplicate_of IS NULL AND analysis_allowed'):
        from wi_extract import extract
        db.save_extraction(row,extract(row['document']))
    for job in db.rows("SELECT * FROM jobs WHERE kind='weread_read' AND status='completed' AND source_id IS NOT NULL"):
        result=job['result']
        if result.get('integrity_status') in ('FULL_VERIFIED','TEXT_COMPLETE_ASSETS_PARTIAL'):
            db.one('UPDATE sources SET capabilities=capabilities || %s WHERE id=%s RETURNING id',
                   (db.Jsonb({'full_text':result['integrity_status'],'last_body_success_at':str(job['updated_at'])}),job['source_id']))
    articles=[]
    for row in db.rows('SELECT * FROM articles WHERE duplicate_of IS NULL ORDER BY collected_at DESC'):
        doc=row['document']
        articles.append({k:row[k] for k in ('id','title','url','source_kind','integrity_status','version')})
        articles[-1].update(characters=len(doc.get('markdown','')),paragraphs=len(doc.get('paragraphs',[])),
                            provider=doc.get('provider') or doc.get('metadata',{}).get('provider'))
        if doc.get('provider')=='weread_authenticated':
            (ROOT/'acceptance'/('weread-article-'+row['id']+'.json')).write_text(json.dumps(doc,ensure_ascii=False,indent=2),encoding='utf-8')
    report={'validated_at':datetime.now(timezone.utc).isoformat(),'articles':articles,
            'weread_status':wi_weread.status(),
            'monitors':db.rows('SELECT name,kind,interval_minutes,next_run_at,capabilities FROM sources WHERE enabled'),
            'jobs':db.rows('SELECT kind,status,count(*) AS n FROM jobs GROUP BY kind,status'),
            'current_facts':db.one('SELECT count(*) AS n FROM facts f JOIN articles a ON a.id=f.article_id AND a.version=f.article_version WHERE f.active AND a.duplicate_of IS NULL')['n'],
            'funding_events':db.rows('SELECT company_name,round,amount_original,data,evidence_group FROM funding_events'),
            'boundaries':{'assets_all_verified':False,'all_registered_accounts_tested':False,'history_directory_verified':False,
                          'model_calls':0,'legacy_business_tables_modified':False}}
    (ROOT/'acceptance/final-live.json').write_text(json.dumps(report,ensure_ascii=False,indent=2,default=str),encoding='utf-8')
    print(json.dumps({'articles':len(articles),'weread_articles':sum(a['provider']=='weread_authenticated' for a in articles),
                      'facts':report['current_facts'],'monitors':len(report['monitors']),'backup':str(backup)},ensure_ascii=False))


if __name__=='__main__':main()
