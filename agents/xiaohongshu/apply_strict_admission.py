import ast,datetime,json,shutil
from pathlib import Path
root=Path('D:/YanXu/investment-agent/xiaohongshu-intelligence');backup=root/'runtime/source-backups'/datetime.datetime.now().strftime('%Y%m%d-%H%M%S-strict-admission');backup.mkdir(parents=True)
names=['model_review.py','pg_store.py','text_analysis.py','api.py','source_selection.py','quality.py','round_audit.py','pg-index.html','relevance-prompt.txt','model_worker.py']
texts={n:(root/n).read_text(encoding='utf-8-sig') for n in names}
for n in names:shutil.copy2(root/n,backup/n)
text=texts['model_review.py'].replace("HIGH={'ai_venture_event','ai_investment_view'}","HIGH={'ai_venture_event'}")
a=text.index('def save_results(');b=text.index('\ndef select_batch(',a)
text=text[:a]+'''def save_results(c,results,call_id,model,version):
 from lead_admission import stage
 for r in results:
  nid=r['note_id'];cat=r['category']
  c.execute("UPDATE note_analysis SET category=%s,value_score=%s,review_reason=%s,review_version=%s,model_name=%s,model_result=%s,relevance=%s,method='strict_named_event_review',model_status='reviewed_unverified',extracted_at=now() WHERE note_id=%s",(cat,r['value_score'],r['reason'],version,model,Jsonb(r),'related' if cat in HIGH else 'uncertain' if cat=='uncertain' else 'unrelated',nid))
  for quote in r['evidence_quotes']:proof(c,nid,quote)
  body=c.execute('SELECT body FROM raw_notes WHERE note_id=%s',(nid,)).fetchone()['body']
  stage(c,nid,r,body)
  # Company and investment-event publication happens only in verify_pending.
''' +text[b:]
text=text.replace("r['claims']=[];r['companies']=[]","r['claims']=[];r['companies']=[];r['review_stage']='screen'")
text=text.replace('这是快速相关性筛选，不提取融资数值；后续会单独深抽。','这是快速相关性筛选，不提取融资数值；后续会单独深抽。ai_venture_event仅限明确公司/机构/人物主体的已完成融资、实际投资/增资、公司成立或团队明确创业。泛投资观点和创业方法不是高价值，产品发布/技术进展本轮仅作背景。无具体主体须uncertain。')
texts['model_review.py']=text
texts['pg_store.py']=texts['pg_store.py'].replace('claims=extract(p);stable=','claims=[];stable=')
texts['text_analysis.py']=texts['text_analysis.py'].replace(" body=p.get('body','')"," # Entity candidates are staged only after strict model review; no rule-only formal writes.\n return\n body=p.get('body','')",1)
text=texts['api.py']
old="coalesce(a.category IN ('ai_venture_event','ai_investment_view') AND a.value_score>=65 AND coalesce(sc.status,'date_unknown')<>'outside_scope',false) AS high_value"
new="coalesce((SELECT status='admitted' FROM note_admission na WHERE na.note_id=n.note_id),false) AND coalesce(sc.status,'date_unknown')<>'outside_scope' AS high_value,(SELECT status FROM note_admission na WHERE na.note_id=n.note_id) AS lead_status"
assert old in text;text=text.replace(old,new)
text=text.replace("AND i.verification_status<>'excluded_nonventure' ORDER BY", "AND i.verification_status IN ('verified','disclosure_verified') ORDER BY")
text += '''
@app.get('/api/leads')
def strict_leads(status:str='pending_verification'):
 if status not in ['pending_verification','admitted']:raise HTTPException(400)
 with store.db() as c:return c.execute('SELECT l.*,n.original_url,n.published_at,s.url AS verification_url FROM strict_lead_candidates l JOIN raw_notes n USING(note_id) LEFT JOIN verification_sources s ON s.id=l.verified_source_id WHERE l.status=%s ORDER BY l.created_at DESC LIMIT 500',(status,)).fetchall()
'''
# Route declarations must precede the executable uvicorn launch.
launch="if __name__=='__main__':\n import uvicorn\n uvicorn.run(app,host='127.0.0.1',port=18777,access_log=False)"
assert launch in text;text=text.replace(launch,'')+'\n'+launch+'\n';texts['api.py']=text
texts['source_selection.py']=texts['source_selection.py'].replace("a.category IN ('ai_venture_event','ai_investment_view') AND a.value_score>=65","EXISTS(SELECT 1 FROM note_admission na WHERE na.note_id=n.note_id AND na.status IN ('pending_verification','admitted'))")
texts['source_selection.py']=texts['source_selection.py'].replace("r['high']>=2 and r['high']*2>=r['reviewed']","r['high']>=2 and r['high']*5>=r['reviewed']*3").replace("else 'promising_candidate' if r['high']>=1","else 'promising_candidate' if r['high']>=1 and r['high']*2>=r['reviewed']")
texts['source_selection.py']=texts['source_selection.py'].replace('高价值','具体投融资/创业事件候选')
texts['quality.py']=texts['quality.py'].replace("a.category IN ('ai_venture_event','ai_investment_view') AND a.value_score>=65","EXISTS(SELECT 1 FROM note_admission na WHERE na.note_id=a.note_id AND na.status='admitted')")
text=texts['round_audit.py'].replace("a.category,a.value_score,coalesce(sc.status,'date_unknown') AS scope","a.category,a.value_score,coalesce(na.status,'pending_extraction') AS admission_status,coalesce(sc.status,'date_unknown') AS scope").replace("LEFT JOIN note_scope sc USING(note_id) WHERE n.collected_at", "LEFT JOIN note_scope sc USING(note_id) LEFT JOIN note_admission na USING(note_id) WHERE n.collected_at")
text=text.replace("n['category'] in ['ai_venture_event','ai_investment_view'] and (n['value_score'] or 0)>=65","n['admission_status']=='admitted'")
text=text.replace("'new_company_candidates':new_companies", "'new_specific_events_pending_verification':sum(n['admission_status']=='pending_verification' for n in notes),'new_company_candidates':new_companies")
text=text.replace("## 本轮新增正文原文（最多20条）", "## 本轮正式核验入库事件（最多20条）")
text=text.replace("for note in notes[:20]:md.append", "for note in [n for n in notes if n['admission_status']=='admitted'][:20]:md.append")
text=text.replace("  md+=['','历史仍为部分索引覆盖。", "  md+=['','## 明确主体事件待核验（不是正式入库）','']\n  for note in [n for n in notes if n['admission_status']=='pending_verification'][:20]:md.append('- ['+(note['title'] or note['note_id'])+']('+note['original_url']+') · 待核验')\n  md+=['','历史仍为部分索引覆盖。")
texts['round_audit.py']=text
text=texts['pg-index.html'].replace('高价值 · 待核实','原始披露已核验').replace("noteFilter==='pending'&&n.model_status!=='reviewed_unverified'","noteFilter==='pending'&&n.lead_status==='pending_verification'")
text=text.replace('文字笔记库','原始暂存库').replace('高价值线索','已核验事件').replace('待复核或全部原文存档','具体事件待核验或全部原始暂存')
texts['pg-index.html']=text
texts['relevance-prompt.txt'] += '\n本轮最高优先规则覆盖宽口径价值判断：只有明确主体的实际融资完成、机构实际投资/追加投资、公司成立、具名团队/人物明确创业属于目标事件。投资观点、赛道清单、一人公司攻略、教程、普通产品/技术新闻均不得评为高价值事件。观点继续保留但不入高价值库。所有事件先暂存候选，须原始披露字段核对后才能正式发布。\n'
texts['model_worker.py']=texts['model_worker.py'].replace('result=importlib.reload(model_review).run_batch();refresh_sources();maintenance();',"result=importlib.reload(model_review).run_batch();\n   from lead_admission import verify_pending\n   verification_gate=verify_pending();refresh_sources();maintenance();")
for n,t in texts.items():
 if n.endswith('.py'):ast.parse(t)
for n,t in texts.items():(root/n).write_text(t,encoding='utf-8')
print(json.dumps({'backup':str(backup),'strict_gate_written':True},ensure_ascii=True))