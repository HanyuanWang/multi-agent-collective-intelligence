"""Read shared financing facts without importing or rewriting events."""
import os
from pathlib import Path
from datetime import datetime,timezone
import psycopg
from psycopg.rows import dict_row

def financing_summary(result):
 """Derived display fields only. Financing events remain in the shared store."""
 events=result.get('events',[]) if result.get('status')=='available' else []
 latest=events[0] if events else {}
 return {'financing_status':result['status'],
  'latest_financing_round':latest.get('round'),
  'latest_financing_event_id':latest.get('event_id'),
  'financing_event_count':len(events),
  'financing_source_table':'wechat_agent_business.financing_events',
  'financing_notice':result.get('reason') or ('共享融资记录，核验状态以事件及原始证据为准' if events else '未获取到公开融资证据')}

def read_financing(registry_ids,dsn=None):
 """IDs must come from reviewed registry crosswalks, never fuzzy names."""
 ids=sorted(set(registry_ids))
 now=datetime.now(timezone.utc).isoformat()
 if not ids:return {'status':'unmapped','events':[],'checked_at':now,'reason':'尚未建立共享融资公司ID映射'}
 dsn=dsn or os.getenv('RT_SHARED_FINANCING_DSN','')
 if not dsn:
  # 复用本机已配置的库连接：优先本仓库结构，其次兼容旧的平级目录布局。
  from dotenv import dotenv_values
  base=Path(__file__).resolve().parents[2]
  for _env in (base/'wechat/legacy/.env',base/'wechat-intelligence/.env',
               base/'investment-os/.env',base.parent/'.env'):
   if not _env.exists():continue
   _v=dotenv_values(_env)
   dsn=_v.get('WI_DATABASE_URL') or _v.get('DATABASE_URL')
   if dsn:break
 if not dsn:return {'status':'unavailable','events':[],'checked_at':now,'reason':'共享融资连接尚未配置'}
 try:
  with psycopg.connect(dsn,row_factory=dict_row,connect_timeout=4,application_name='research-startup-financing-readonly') as c:
   c.execute('SET TRANSACTION READ ONLY')
   c.execute("SET LOCAL statement_timeout='4s'")
   events=c.execute('''SELECT event_id,company_id,round,event_date,announcement_date,
    financing_amount,currency,valuation,verification_status,disclosure
    FROM wechat_agent_business.financing_events WHERE company_id=ANY(%s)
    ORDER BY coalesce(nullif(event_date,''),nullif(announcement_date,'')) DESC NULLS LAST,event_id''',(ids,)).fetchall()
   event_ids=[e['event_id'] for e in events]
   investors=c.execute('''SELECT ci.event_id,i.name,ci.role FROM wechat_agent_business.company_investors ci
    JOIN wechat_agent_business.investors i USING(investor_id) WHERE ci.event_id=ANY(%s)''',(event_ids,)).fetchall() if events else []
   evidence=c.execute('''SELECT e.evidence_id,e.event_id,e.article_id,e.field_name,e.quote,
    coalesce(to_jsonb(a)->>'original_url',to_jsonb(a)->>'url',to_jsonb(a)->>'source_url') source_url
    FROM wechat_agent_business.financing_evidence e
    JOIN wechat_intelligence.articles a ON a.id=e.article_id WHERE e.event_id=ANY(%s)''',(event_ids,)).fetchall() if events else []
   for event in events:
    event['source_table']='wechat_agent_business.financing_events'
    event['investors']=[i for i in investors if i['event_id']==event['event_id']]
    event['evidence_items']=[e for e in evidence if e['event_id']==event['event_id']]
   return {'status':'available' if events else 'no_public_evidence','events':events,'checked_at':now}
 except psycopg.Error as exc:
  # Do not leak DSNs, credentials or raw driver messages to frontend/logs.
  return {'status':'unavailable','events':[],'checked_at':now,'reason':'共享融资查询失败','error_type':type(exc).__name__}
