"""Event-time filtering from current field-level evidence, never publication dates."""
from __future__ import annotations
import calendar,re
from datetime import date,datetime
from wi_verification_policy import primary_support

DATE_KINDS=('announcement','event','funding_month','release','founding')
FIELD_KINDS={
 'announcement_date':'announcement','event_date':'event','funding_date':'event','financing_date':'event',
 'financing_month':'funding_month','funding_month':'funding_month','release_date':'release',
 'founding_date':'founding','founding_month':'founding','disclosed_founding_month':'founding'}
JSON_DATE_KEYS=('announcement_date','event_date','funding_date','financing_date','financing_month','funding_month','release_date','founding_date','founding_month')
# SQL recall only. Exact current anchors, source access and date precision are checked below.
DATE_RECALL_SQL="""EXISTS(SELECT 1 FROM reference_field_reviews event_review
 WHERE event_review.article_id=current.source_article_id AND event_review.article_version=current.source_version
 AND event_review.outcome IN ('PRIMARY_DISCLOSURE_CONFIRMED','INDEPENDENTLY_CORROBORATED')
 AND (event_review.field_name ~ '(^|[.])(announcement_date|event_date|funding_date|financing_date|financing_month|funding_month|release_date|founding_date|founding_month|disclosed_founding_month)$'
 OR (jsonb_typeof(event_review.reviewed_value)='object' AND event_review.reviewed_value ?| ARRAY['announcement_date','event_date','funding_date','financing_date','financing_month','funding_month','release_date','founding_date','founding_month'])))"""

def filter_requested(req):
 return bool(req.get('event_start_date') or req.get('event_end_date') or req.get('event_date_kind'))

def date_interval(value):
 """Calendar bounds describe precision; they are not an invented event day."""
 if not isinstance(value,str):return None
 raw=value.strip()
 match=re.fullmatch(r'(\d{4})(?:[-年/](\d{1,2})(?:[-月/](\d{1,2})日?)?月?)?年?',raw)
 if not match:
  try:
   if not re.match(r'^\d{4}-\d{2}-\d{2}T',raw):return None
   value=datetime.fromisoformat(raw.replace('Z','+00:00')).date()
   return {'raw':raw,'granularity':'DAY','date':value.isoformat(),'interval_start':value.isoformat(),'interval_end':value.isoformat()}
  except ValueError:return None
 year,month,day=(int(x) if x else None for x in match.groups())
 try:
  if day:
   point=date(year,month,day)
   return {'raw':raw,'granularity':'DAY','date':point.isoformat(),'interval_start':point.isoformat(),'interval_end':point.isoformat()}
  if month:
   start=date(year,month,1);end=date(year,month,calendar.monthrange(year,month)[1]);grain='MONTH'
  else:start=date(year,1,1);end=date(year,12,31);grain='YEAR'
 except (ValueError,TypeError):return None
 return {'raw':raw,'granularity':grain,'date':None,'interval_start':start.isoformat(),'interval_end':end.isoformat()}

def date_values(review):
 value=review.get('reviewed_value');field=str(review.get('field_name') or '').split('.')[-1]
 if isinstance(value,dict):
  if value.get('is_estimate') is True:return []
  explicit=[(key,FIELD_KINDS[key],value[key]) for key in JSON_DATE_KEYS if key in value]
  if explicit:return explicit
  if field in FIELD_KINDS:
   raw=value.get('date',value.get('value'))
   return [(field,FIELD_KINDS[field],raw)] if raw is not None else []
 elif field in FIELD_KINDS:return [(field,FIELD_KINDS[field],value)]
 return []

def project_event_dates(reviews):
 result=[];seen=set()
 for review in reviews:
  if review.get('field_scope')!='FIELD_ONLY' or review.get('outcome') not in ('PRIMARY_DISCLOSURE_CONFIRMED','INDEPENDENTLY_CORROBORATED'):continue
  sources=[s for s in review.get('external_sources') or [] if primary_support(s)]
  if not sources:continue
  for field,kind,raw in date_values(review):
   parsed=date_interval(raw)
   if not parsed:continue
   key=(review.get('review_id'),field,parsed['raw'])
   if key in seen:continue
   seen.add(key)
   result.append({**parsed,'date_kind':kind,'date_basis':field,'field_name':review.get('field_name'),
    'review_id':review.get('review_id'),'evidence_id':review.get('evidence_id'),
    'verification_status':review['outcome'],'field_scope':'FIELD_ONLY',
    'source_urls':list(dict.fromkeys(s.get('url') or s.get('source_url') for s in sources))[:6],
    'original_evidence':str(review.get('original_evidence') or '')[:400],
    'publication_date_substituted':False,'interval_bounds_are_precision_limits':parsed['granularity']!='DAY'})
 return result

def matches_date(item,req):
 if req.get('event_date_kind') and item['date_kind']!=req['event_date_kind']:return False
 if req.get('event_start_date') and item['interval_start']<req['event_start_date']:return False
 if req.get('event_end_date') and item['interval_end']>req['event_end_date']:return False
 return True

def load_event_dates(conn,article_id,article_version):
 if not article_id or not article_version:return []
 from wi_reference_field_review import load_field_reviews
 rows=conn.execute("""SELECT DISTINCT evidence_id FROM reference_field_reviews
   WHERE article_id=%s AND article_version=%s
   ORDER BY evidence_id LIMIT 100""",(article_id,article_version)).fetchall()
 reviews=[]
 for row in rows:reviews.extend(load_field_reviews(conn,row['evidence_id']))
 return project_event_dates(reviews)
