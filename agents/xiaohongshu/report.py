import datetime,html,json,sys
from pathlib import Path
root=Path(r'D:\YanXu\investment-agent\xiaohongshu-intelligence');sys.path.insert(0,str(root));import pg_store as s,corpus_review as r
run=Path(json.loads((root/'runtime/corpus-review-active.json').read_text())['directory'])
with s.db() as c:
 data={'at':str(c.execute('SELECT now() at').fetchone()['at']),'corpus_progress':r.metrics(c),
 'cumulative':{k:c.execute(q).fetchone()['n'] for k,q in {
 'raw_notes':'SELECT count(*) n FROM raw_notes','saved_bodies':'SELECT count(*) n FROM raw_notes WHERE length(body)>0',
 'formal_research_facts':'SELECT count(*) n FROM research_facts',
 'formal_financing':"SELECT count(*) n FROM investment_events WHERE verification_status IN ('verified','disclosure_verified') AND announcement_status NOT LIKE 'duplicate_of:%%'"}.items()},
 'new_review_fields':c.execute("SELECT z->>'verdict' status,count(*) n FROM corpus_review_results r JOIN corpus_review_jobs j ON j.result_id=r.id CROSS JOIN LATERAL jsonb_array_elements(r.checks||r.unmodeled_claims) z GROUP BY 1").fetchall(),
 'actual_model_calls':c.execute("SELECT provider,status,count(*) n FROM model_calls WHERE provider IN ('fulltext_external_search','fulltext_external_review') GROUP BY 1,2").fetchall(),
 'actual_search_queries':c.execute("WITH actions AS(SELECT DISTINCT item->>'id' id,item->'action' action FROM corpus_review_attempts a CROSS JOIN LATERAL jsonb_array_elements(coalesce(a.output->'answer'->'actual_tool_calls','[]'::jsonb)) item WHERE a.status='succeeded') SELECT DISTINCT q.query FROM actions CROSS JOIN LATERAL jsonb_array_elements_text(coalesce(action->'queries',CASE WHEN action->>'query' IS NOT NULL THEN jsonb_build_array(action->>'query') ELSE '[]'::jsonb END)) q(query) WHERE action->>'type'='search'").fetchall(),
 'recent_results':c.execute("SELECT j.note_id,n.payload->>'title' title,split_part(n.original_url,'?',1) note_url,r.disposition,r.explanation,r.checks,r.unmodeled_claims,r.created_at FROM corpus_review_results r JOIN corpus_review_jobs j ON j.id=r.job_id JOIN raw_notes n ON n.note_id=j.note_id ORDER BY r.created_at DESC LIMIT 30").fetchall(),
 'errors':c.execute("SELECT note_id,state,error,next_run FROM corpus_review_jobs WHERE error IS NOT NULL ORDER BY updated_at DESC LIMIT 30").fetchall(),
 'policy':{k:v for k,v in r.config().items() if k in ('saved_content_only','backlog_fetch_enabled','formal_publication_hold','qovia_enabled','corpus_external_review_enabled','corpus_search_batch_size','new_model_calls_daily_limit')}}
 baseline=json.loads((run/'before.json').read_text())
 data['new_formal_records']=(data['cumulative']['formal_research_facts']-baseline['formal_research'][0]['n'])+(data['cumulative']['formal_financing']-baseline['formal_funding'][0]['n'])
 data['new_bodies']=data['cumulative']['saved_bodies']-baseline['bodies'][0]['n']
 stamp=datetime.datetime.now().strftime('%Y%m%d-%H%M%S');dest=run/('report-'+stamp+'.json');dest.write_text(json.dumps(data,ensure_ascii=False,default=str,indent=2),encoding='utf-8')
 (run/'latest-report.json').write_text(dest.read_text(encoding='utf-8'),encoding='utf-8')
 page='<meta charset="utf-8"><title>837篇存量外部复核实测</title><h1>固定存量逐篇复核</h1><p>已复核不等于事实全部通过；所有正式发布继续冻结。数据来自实际数据库。</p><pre>'+html.escape(json.dumps(data,ensure_ascii=False,default=str,indent=2))+'</pre>'
 (run/('report-'+stamp+'.html')).write_text(page,encoding='utf-8')
 print(json.dumps({k:v for k,v in data.items() if k not in ('recent_results','errors')},ensure_ascii=False,default=str));print(dest)
