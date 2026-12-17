"""Job-scoped SQL counts. Existing records and new records remain distinct."""
from datetime import date

def recorded_date(value):
 if not isinstance(value,str) or len(value)<10:return None
 try:return date.fromisoformat(value[:10])
 except ValueError:return None

def metrics(conn,job):
 plans=job['plan_ids'];baseline=job['baseline']
 articles=conn.execute('''SELECT DISTINCT a.id,a.integrity_status FROM articles a
 JOIN wechat_agent_business.batch_items b ON b.article_id=a.id WHERE b.plan_id=ANY(%s)
 UNION SELECT a.id,a.integrity_status FROM articles a JOIN wechat_agent_business.yuanbao_search_evidence y ON y.article_id=a.id
 WHERE y.manual_job_id=%s AND y.match_status='MATCHED' AND y.fetch_state='COMPLETED' ''',(plans,job.get('job_id'))).fetchall()
 ids=[a['id'] for a in articles]
 classifications=conn.execute('''SELECT cl.category,count(*) n FROM wechat_agent_business.article_financing_classifications cl JOIN articles a ON a.id=cl.article_id
 WHERE a.id=ANY(%s) AND a.content_hash=cl.content_hash GROUP BY cl.category''',(ids,)).fetchall()
 extraction=conn.execute('''SELECT j.status,count(*) n FROM wechat_agent_business.business_extraction_jobs j JOIN articles a ON a.id=j.article_id
 WHERE j.article_id=ANY(%s) AND j.content_hash=a.content_hash GROUP BY j.status''',(ids,)).fetchall()
 events=conn.execute('''SELECT DISTINCT e.event_id,e.company_id,e.verification_status,c.verification_status company_status,
 e.event_date,e.announcement_date,c.primary_sector,
 c.profile->'ai_relevance'->>'status' ai_status,
 EXISTS(SELECT 1 FROM wechat_agent_business.financing_conflicts fc WHERE fc.event_id=e.event_id AND fc.status='REVIEW_PENDING') conflict
 FROM wechat_agent_business.financing_events e JOIN wechat_agent_business.companies c USING(company_id)
 JOIN wechat_agent_business.financing_evidence f USING(event_id) JOIN articles a ON a.id=f.article_id
 WHERE a.id=ANY(%s) AND f.field_name='funding_event' AND f.content_hash=a.content_hash
 AND f.start_offset>=0 AND f.end_offset>f.start_offset
 AND substring(a.document->>'markdown' FROM f.start_offset+1 FOR GREATEST(0,f.end_offset-f.start_offset))=f.quote''',(ids,)).fetchall()
 active=[e for e in events if e['verification_status']=='SOURCE_REPORTED' and e['company_status']=='SOURCE_REPORTED']
 pending={e['company_id'] for e in events if e['verification_status'] in ('SOURCE_REPORTED','REVIEW_PENDING') and e['company_status'] in ('SOURCE_REPORTED','REVIEW_PENDING') and (e['verification_status']=='REVIEW_PENDING' or e['conflict'] or e['ai_status']!='SOURCE_REPORTED')}
 baseline_events=set(baseline['financing_events'])
 newevents=[e for e in active if e['event_id'] not in baseline_events and not e['conflict']]
 first,last=job['start_date'],job['end_date']
 dated=[(recorded_date(e['event_date']),recorded_date(e['announcement_date'])) for e in newevents]
 occurred=sum(when is not None and first<=when<=last for when,_ in dated)
 disclosed=sum(when is not None and first<=when<=last for _,when in dated)
 historical=sum(when is not None and when<first for when in (
  recorded_date(e['event_date']) for e in events
  if e['event_id'] not in baseline_events and not e['conflict']
  and e['verification_status'] in ('SOURCE_REPORTED','HISTORICAL_REFERENCE')
  and e['company_status']=='SOURCE_REPORTED'
 ))
 newai={e['company_id'] for e in active if e['company_id'] not in set(baseline['companies']) and e['ai_status']=='SOURCE_REPORTED'}
 batches=conn.execute('''SELECT count(*) n FROM (
 SELECT metadata->>'body_batch_id' FROM wechat_agent_business.batch_items WHERE plan_id=ANY(%s) AND metadata ? 'body_batch_id'
 GROUP BY metadata->>'body_batch_id' HAVING bool_and(status NOT IN ('DISCOVERED','BODY_PENDING'))) x''',(plans,)).fetchone()['n']
 categories={r['category']:r['n'] for r in classifications}
 return {'linked_articles':len(ids),'complete_texts':sum(a['integrity_status'] in ('FULL_VERIFIED','TEXT_COMPLETE_ASSETS_PARTIAL') for a in articles),
 'partial_texts':sum(a['integrity_status']=='PARTIAL_CONTENT' for a in articles),
 'classified_articles':categories,'financing_evidence_articles':categories.get('A',0),
 'new_financing_candidates':len(newevents),'new_ai_company_candidates':len(newai),
 'new_events_occurred_in_window':occurred,'new_events_disclosed_in_window':disclosed,
 'new_events_occurred_before_window':historical,
 'companies_with_primary_sector':len({e['company_id'] for e in active if e['primary_sector']}),
 'linked_company_candidates':len({e['company_id'] for e in active}),'pending_companies':len(pending),
 'merged_event_records':sum(e['verification_status']=='MERGED_DUPLICATE' for e in events),
 'completed_body_batches':batches,'completed_page_batches':batches,'extraction_states':extraction,
 'basis':'按本任务关联文章和当前正文证据统计；新增按建任务时的ID基线去重，纠错替换记录不等于新发生融资。A类及AI企业均为来源披露候选，并非独立核验结果。批次按跨页累计的至多20篇候选记录统计，尾批不足20篇也处理；处理完成不等于全文成功。'}
