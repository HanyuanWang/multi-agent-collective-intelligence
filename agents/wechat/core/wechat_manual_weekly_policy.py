"""Policy for the existing collector's manual seven-calendar-day task mode.

No provider requests, database writes, or independent scheduling here.
"""
from datetime import datetime,timedelta,timezone
import hashlib,re
BJ=timezone(timedelta(hours=8))
BATCH_SIZE=20
FUNDING=re.compile(r'种子轮|天使轮|Pre[- ]?A|[AB]\+?轮|融资|获投|领投|跟投|战略投资|被投企业|我们投资了|独家投资',re.I)
AI=re.compile(r'人工智能|具身智能|机器人|VLA|AI\b|RSI|自进化|大模型|智能体|AI芯片|AI基础设施|AI Coding|机器学习',re.I)
ANNOUNCEMENT=re.compile(r'投资|加入|携手|首发|首轮|创业|创始|商业化|新产品|发布',re.I)

def window(now):
 if not isinstance(now,datetime) or now.tzinfo is None:
  raise ValueError('Timezone-aware trigger required')
 local=now.astimezone(BJ)
 # Seven inclusive calendar dates, ending today; never an eight-day query.
 start=local.date()-timedelta(days=6)
 return {'start_date':start.isoformat(),'end_date':local.date().isoformat(),
         'triggered_at':local.isoformat(),'timezone':'Asia/Shanghai',
         'date_basis':'含触发当天的最近7个自然日；当天仅采集触发时已发布内容'}

def task_key(start_date,end_date):
 return hashlib.sha256(('investment|manual_weekly|'+start_date+'|'+end_date).encode()).hexdigest()[:32]

def coarse_screen(title,summary,institution=False):
 text=(title or '')+'\n'+(summary or '')
 funding=bool(FUNDING.search(text));ai=bool(AI.search(text))
 if funding:return {'candidate':True,'reason':'FINANCING_DISCLOSURE_POSSIBLE'}
 if ai and ANNOUNCEMENT.search(text):return {'candidate':True,'reason':'AI_COMPANY_ANNOUNCEMENT_POSSIBLE'}
 if institution and ANNOUNCEMENT.search(text):return {'candidate':True,'reason':'INSTITUTION_INVESTMENT_POSSIBLE'}
 return {'candidate':False,'reason':'NO_RELEVANT_METADATA_SIGNAL'}

def remaining_budget(limit,used,reserved=0):
 if any(type(x) is not int or x<0 for x in (limit,used,reserved)):
  raise ValueError('Nonnegative integer ledger counts required')
 return max(0,limit-used-reserved)

def screen_article(item,institution=False):
 """Metadata first; inspect already-returned text without additional fetching.

 This is candidate routing, never proof of an actual financing event.
 """
 result=coarse_screen(item.get('title'),item.get('summary'),institution)
 if result['candidate']:return result
 body=item.get('body') or ''
 if FUNDING.search(body) and (AI.search(body) or institution):
  return {'candidate':True,'reason':'PROVIDER_BODY_INVESTMENT_SIGNAL'}
 return result
