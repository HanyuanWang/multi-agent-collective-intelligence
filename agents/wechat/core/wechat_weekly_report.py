"""Source-disclosed event timing, independent from job-completion counts."""
from datetime import date,datetime,timedelta,timezone
import re
BJ=timezone(timedelta(hours=8))
def precise_date(value):
 if isinstance(value,datetime):return value.astimezone(BJ).date() if value.tzinfo else None
 if isinstance(value,date):return value
 if not isinstance(value,str) or not re.match(r'^\d{4}-\d{2}-\d{2}(?:$|[T ])',value):return None
 try:return date.fromisoformat(value[:10])
 except ValueError:return None
def summarize(rows,week_start):
 start=date.fromisoformat(week_start)
 if start.weekday()!=0:raise ValueError('周起始日期须为周一')
 end=start+timedelta(days=7)
 groups={k:[] for k in ['occurred_this_week','first_disclosed_this_week','first_evidence_collected_this_week','historical_disclosure_first_collected_this_week','occurrence_date_unknown','announcement_date_unknown','identity_pending','identity_pending_first_collected_this_week']}
 for row in rows:
  occurred=precise_date(row.get('event_date'));announced=precise_date(row.get('first_announcement'));collected=precise_date(row.get('first_evidence_collected'))
  item={**row,'event_date_normalized':occurred,'first_announcement_normalized':announced,'first_evidence_collected_normalized':collected}
  if row.get('identity_pending'):
   groups['identity_pending'].append(item)
   if collected and start<=collected<end:groups['identity_pending_first_collected_this_week'].append(item)
   continue
  if occurred is None:groups['occurrence_date_unknown'].append(item)
  elif start<=occurred<end:groups['occurred_this_week'].append(item)
  if announced is None:groups['announcement_date_unknown'].append(item)
  elif start<=announced<end:groups['first_disclosed_this_week'].append(item)
  if collected and start<=collected<end:
   groups['first_evidence_collected_this_week'].append(item)
   if announced and announced<start:groups['historical_disclosure_first_collected_this_week'].append(item)
 return {'week_start':start,'week_end_exclusive':end,'timezone':'Asia/Shanghai','counts':{k:len(v) for k,v in groups.items()},'groups':groups,
  'basis':'发生日仅使用明确日期；首次披露取当前已关联原文最早发布日期；首次发现口径为最早证据文章入库日，不等同于抽取时间。事件身份有待复核冲突的记录另列，不计入周度发生、披露及首次收录事件数。其余分组可重叠，不能相加。日期缺失不推断；事件均为来源披露候选，尚未独立核验。'}
def report(week_start):
 import wi_db as db
 rows=db.rows('''SELECT e.event_id,e.company_id,c.standard_name,c.primary_sector,e.event_date,e.round,
 EXISTS(SELECT 1 FROM wechat_agent_business.financing_conflicts fc WHERE fc.event_id=e.event_id
  AND fc.status='REVIEW_PENDING' AND fc.field_name IN ('EVENT_IDENTITY','POSSIBLE_DUPLICATE')) identity_pending,
 min(a.published_at) first_announcement,min(a.collected_at) first_evidence_collected,
 count(DISTINCT a.id) evidence_articles
 FROM wechat_agent_business.financing_events e JOIN wechat_agent_business.companies c USING(company_id)
 JOIN wechat_agent_business.financing_evidence f USING(event_id) JOIN articles a ON a.id=f.article_id
 WHERE e.verification_status='SOURCE_REPORTED' AND c.verification_status='SOURCE_REPORTED'
 AND f.field_name='funding_event'
 GROUP BY e.event_id,e.company_id,c.standard_name,c.primary_sector,e.event_date,e.round''')
 return summarize(rows,week_start)
