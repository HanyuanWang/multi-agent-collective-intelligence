"""Persist actual public-source reading and field decisions; never invent financing facts."""
import json
from pathlib import Path
import pg_store as s
from public_verify import source
from psycopg.types.json import Jsonb
folder=Path(json.loads((s.ROOT/'runtime/active-collection-round.json').read_text(encoding='utf-8'))['directory'])
round_id=folder.name
sources={
 'better':('https://www.betteryeah.com/report','company_statement','BetterYeah官方融资公告','BetterYeah AI近日完成超亿元人民币B轮融资，由阿里云领投、名川资本跟投'),
 'better_identity':('https://www.betteryeah.com/ai-agent/','company_identity_statement','BetterYeah官网主体署名','BetterYeah (斑头雁（杭州）智能科技有限责任公司)'),
 'moss':('https://www.moss.cn/news/moss-ai-1b-pre-a-funding-all-modal-realtime-interaction-base','company_statement','模思智能融资公告','模思智能官宣完成超10亿元Pre-A轮融资，由华控基金领投\n国开科创、上海科创基金、新微资本\n元禾控股'),
 'jingshuo':('https://ir.weride.ai/node/9421/html','issuer_regulatory_filing','WeRide 2026-10-29 Form 6-K','Jingshuo\nRMB70,000,000\nsubject to satisfaction or waiver of the conditions precedent'),
 'acorn':('https://www.niocapital.com/news/492.html','investor_statement','蔚来资本八月行业大事记','蔚来资本八月行业大事记\n联合领投橡木果机器人天使轮融资'),
 'freecall':('https://www.freecallai.com/about','company_statement','福客AI公司发展史','福客AI\n2025年5月\n天使轮融资由蔡文胜领投、新加坡基金Rsquared跟投'),
 'k2':('https://www.36kr.com/newsflashes/4042354643571842','media_original_company_disclosure','36氪：K2Lab天使+轮','K2Lab”宣布完成由凯泰资本投资的数千万元天使+轮融资'),
 'ace':('https://www.cs.com.cn/ssgs/01/2026/09/04/detail_2026090410036990.html','media_original_reporting','中国证券报：ACE融资','AI音乐公司ACE完成近4000万美元新一轮融资'),
 'loopit':('https://www.36kr.com/p/3777297159014406','media_republication_same_origin','投资界报道转载：Loopit','最新完成一轮5000万美元融资，由全球头部游戏厂商Garena领投'),
}
cases={
 '斑头雁':('better','ready_for_primary_gate',[
 ('round','B轮','corroborated',None),('investor:阿里云','阿里云','corroborated',None),('amount_text','超亿元人民币','corroborated',None),('currency','人民币','corroborated',None)]),
 '模思智能':('moss','partial_date_unconfirmed',[
 ('amount_text','超10亿元','corroborated',None),('round','Pre-A','corroborated',None),('investor:华控基金','华控基金','corroborated',None),('investor:国开科创','国开科创','corroborated','国开科创、上海科创基金、新微资本'),('investor:上海科创基金','上海科创基金','corroborated','国开科创、上海科创基金、新微资本'),('investor:新微资本','新微资本','corroborated','国开科创、上海科创基金、新微资本'),('investor:元禾控股','元禾控股','corroborated','元禾控股'),('event_date_text',None,'not_confirmed',None)]),
 '景烁科技':('jingshuo','completion_not_established',[
 ('amount_text','RMB70,000,000','corroborated','RMB70,000,000'),('status','agreement_signed_conditions_precedent','completion_unconfirmed','subject to satisfaction or waiver of the conditions precedent'),('round',None,'not_confirmed',None)]),
 '橡木果机器人':('acorn','partial_date_and_investors',[
 ('round','天使轮','corroborated','联合领投橡木果机器人天使轮融资'),('investor:蔚来资本','蔚来资本','corroborated',None),('event_date_text',None,'not_confirmed',None),('investor:招商局创投',None,'not_confirmed',None),('investor:水木清华校友种子基金',None,'not_confirmed',None)]),
 '福客AI':('freecall','partial_round_and_date',[
 ('round','天使轮','different_wording',None),('investor:蔡文胜','蔡文胜','corroborated','天使轮融资由蔡文胜领投、新加坡基金Rsquared跟投'),('investor:Rsquared','Rsquared','corroborated','天使轮融资由蔡文胜领投、新加坡基金Rsquared跟投'),('event_date_text','2025年5月','not_resolved_relative_date',None),('amount_text',None,'not_disclosed',None)]),
 'K2Lab':('k2','different_round_source',[
 ('round','天使+轮','different_round',None),('investor:凯泰资本','凯泰资本','different_round',None),('whole_event',None,'primary_disclosure_not_found_this_batch',None)]),
 'ACE（时域科技）':('ace','secondary_amount_precision_and_round',[
 ('amount_text','近4000万美元','precision_differs',None),('round','新一轮融资','not_confirmed',None),('whole_event',None,'primary_disclosure_not_found_this_batch',None)]),
 'Loopit':('loopit','secondary_reporting_only',[
 ('amount_text','5000万美元','secondary_consistent',None),('investor:Garena','Garena','secondary_consistent',None),('whole_event',None,'primary_disclosure_not_found_this_batch',None)]),
}
summary=[]
with s.db() as c:
 saved={key:source(c,*data) for key,data in sources.items()}
 for subject,(key,verdict,checks) in cases.items():
  rows=c.execute("SELECT l.* FROM strict_lead_candidates l JOIN note_admission a USING(note_id) WHERE l.subject=%s AND l.kind='funding' AND l.status='pending_verification' AND a.status='pending_verification'",(subject,)).fetchall()
  inserted=0
  for row in rows:
   for field,observed,outcome,quote in checks:
    quote=quote or sources[key][3].split('\n')[0]
    assert quote in sources[key][3]
    if outcome=='corroborated' and field not in ['investor:蔚来资本']:assert observed and observed in sources[key][3]
    claimed=row['fields'].get(field) if not field.startswith('investor:') else (field.split(':',1)[1] if field.split(':',1)[1] in row['fields'].get('investors',[]) else None)
    result=c.execute('INSERT INTO candidate_field_reviews(candidate_id,field,claimed_value,observed_value,outcome,source_id,quote,locator,review_round) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING RETURNING id',(row['id'],field,str(claimed) if claimed is not None else None,observed,outcome,saved[key],quote,'connected_web_reader:field_excerpt',round_id)).fetchone()
    inserted+=bool(result)
   c.execute('UPDATE strict_lead_candidates SET verification=verification||%s WHERE id=%s',(Jsonb({'field_review_outcome':verdict,'field_review_round':round_id,'review_reason':verdict}),row['id']))
  summary.append({'subject':subject,'candidates_checked':len(rows),'field_checks_added':inserted,'decision':verdict,'source_url':sources[key][0]})
 registry_path=s.ROOT/'primary-source-registry.json';registry=json.loads(registry_path.read_text(encoding='utf-8-sig'))
 registry['斑头雁']=[{'url':sources['better'][0],'role':'company_statement','reviewed_on':'2026-11-04','subject_aliases':[{'name':'BetterYeah','evidence_source_id':str(saved['better_identity'])}]}]
 registry['模思智能']=[{'url':sources['moss'][0],'role':'company_statement','reviewed_on':'2026-11-04'}]
 (folder/'registry-before-field-batch.json').write_text(registry_path.read_text(encoding='utf-8-sig'),encoding='utf-8') if not (folder/'registry-before-field-batch.json').exists() else None
 registry_path.write_text(json.dumps(registry,ensure_ascii=False,indent=2),encoding='utf-8')
 c.execute("INSERT INTO job_logs(status,detail) VALUES('candidate_verification_batch',%s)",(json.dumps({'round':round_id,'cases':summary},ensure_ascii=False),))
(folder/'field-verification-batch.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding='utf-8')
print(json.dumps({'cases':summary,'source_records':len(saved)},ensure_ascii=False))
