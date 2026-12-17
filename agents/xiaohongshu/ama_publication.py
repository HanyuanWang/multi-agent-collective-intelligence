"""Read only the current authorized note's date fields; no cookies or extra requests.

Field references (schema review only, no third-party crawler code incorporated):
https://github.com/xpzouying/xiaohongshu-mcp/blob/main/xiaohongshu/types.go
https://github.com/NanmiCoder/MediaCrawler/blob/main/store/xhs/__init__.py
Platform-reported dates are source evidence, not independently verified facts.
"""
import datetime,json,re,uuid
import pg_store as s

TZ=datetime.timezone(datetime.timedelta(hours=8))

def read_metadata(page,note_id):
 return page.evaluate("(()=>{const id="+json.dumps(note_id)+";const n=window.__INITIAL_STATE__?.note?.noteDetailMap?.[id]?.note;return {path:location.pathname,note_id:n?.noteId,time:n?.time,last_update_time:n?.lastUpdateTime}})()") or {}

def assess(note_id,display,metadata,observed=None):
 now=observed or datetime.datetime.now(TZ)
 if metadata.get('note_id')!=note_id or not re.search(r'/(?:explore|search_result)/'+re.escape(note_id)+r'(?:/|$)',metadata.get('path','')):
  return {'status':'MISSING_OR_MISMATCHED_NOTE_METADATA','published_at':None}
 def epoch(value):
  if isinstance(value,bool) or not isinstance(value,(int,float)) or value<1262304000000:return None
  try:dt=datetime.datetime.fromtimestamp(value/1000,TZ)
  except (OverflowError,ValueError,OSError):return None
  return dt if dt<=now+datetime.timedelta(minutes=5) else None
 published=epoch(metadata.get('time'));updated=epoch(metadata.get('last_update_time'))
 if not published:return {'status':'INVALID_OR_FUTURE_TIMESTAMP','published_at':None}
 if metadata.get('last_update_time') and not updated:return {'status':'INVALID_MODIFIED_TIMESTAMP','published_at':None}
 if updated and updated<published:return {'status':'CONFLICTED_UPDATE_PRECEDES_PUBLICATION','published_at':None}
 edited=bool(re.search(r'编辑|修改|edited|updated',display or '',re.I));target=updated if edited else published
 full=re.search(r'(20\d{2})[-年/.](\d{1,2})[-月/.](\d{1,2})',display or '')
 md=re.search(r'(?<!\d)(\d{1,2})[-月/.](\d{1,2})(?!\d)',display or '') if not full else None
 days=re.search(r'(\d+)\s*天前',display or '')
 if target:
  if full and tuple(map(int,full.groups()))!=(target.year,target.month,target.day):return {'status':'CONFLICTED_VISIBLE_DATE','published_at':None}
  if md and tuple(map(int,md.groups()))!=(target.month,target.day):return {'status':'CONFLICTED_VISIBLE_DATE','published_at':None}
  if days and not int(days[1])-1<=(now.date()-target.date()).days<=int(days[1])+1:return {'status':'CONFLICTED_RELATIVE_DATE','published_at':None}
  relative=re.search(r'(\d+)\s*(小时|分钟)前',display or '')
  if relative:
   units=(now-target).total_seconds()/(3600 if relative[2]=='小时' else 60)
   if not max(0,int(relative[1])-1)<=units<=int(relative[1])+2:return {'status':'CONFLICTED_RELATIVE_DATE','published_at':None}
  for word,days_before in [('昨天',1),('前天',2)]:
   if word in (display or '') and (now.date()-target.date()).days!=days_before:return {'status':'CONFLICTED_RELATIVE_DATE','published_at':None}
  if '刚刚' in (display or '') and not -60<=(now-target).total_seconds()<=600:return {'status':'CONFLICTED_RELATIVE_DATE','published_at':None}
 return {'status':'PLATFORM_REPORTED_TIMESTAMP','published_at':published.isoformat(),'modified_at':updated.isoformat() if updated else None,'display_comparison':'matched' if target and (full or md or days) else 'not_available'}

def capture(page,detail):
 metadata=read_metadata(page,detail['note_id']);assessment=assess(detail['note_id'],detail.get('date_display'),metadata)
 if not metadata.get('note_id'):return assessment
 observed=datetime.datetime.now(TZ).isoformat()
 raw={'metadata':metadata,'visible_date':detail.get('date_display'),'assessment':assessment,'observed_at':observed}
 # Stable evidence key avoids duplicate observations on comment pagination.
 stable={k:v for k,v in raw.items() if k!='observed_at'}
 with s.db() as c:
  old=c.execute('select published_at from raw_notes where note_id=%s for update',(detail['note_id'],)).fetchone()
  if not old:return {'status':'RAW_NOTE_NOT_PERSISTED','published_at':None}
  c.execute('insert into publication_evidence(id,note_id,raw_value,locator,precision,source_url) values(%s,%s,%s,%s,%s,%s) on conflict do nothing',(uuid.uuid4(),detail['note_id'],json.dumps(stable,ensure_ascii=False,sort_keys=True),'page_note_metadata:raw','raw_platform_metadata',detail['original_url']))
  selected=assessment['published_at']
  if selected:
   value=datetime.datetime.fromisoformat(selected)
   previous=c.execute("select published_at,precision,locator from publication_evidence where note_id=%s and precision in ('day','timestamp') and published_at is not null and locator not in ('public_jsonld:datePublished','page_note_metadata:time')",(detail['note_id'],)).fetchall()
   conflict=any((r['published_at'].astimezone(TZ).date()!=value.date()) if r['precision']=='day' else abs((r['published_at']-value).total_seconds())>1 for r in previous)
   if conflict:
    assessment={**assessment,'status':'CONFLICTED_EXISTING_DATE_EVIDENCE','published_at':None};selected=None
  c.execute('insert into publication_evidence(id,note_id,raw_value,locator,precision,source_url) values(%s,%s,%s,%s,%s,%s) on conflict do nothing',(uuid.uuid4(),detail['note_id'],json.dumps(assessment,ensure_ascii=False,sort_keys=True),'page_note_metadata:assessment','validation_outcome',detail['original_url']))
  c.execute('insert into publication_evidence(id,note_id,raw_value,locator,published_at,precision,source_url) values(%s,%s,%s,%s,%s,%s,%s) on conflict do nothing',(uuid.uuid4(),detail['note_id'],assessment.get('published_at') or str(metadata.get('time')),'page_note_metadata:time',selected,'timestamp' if selected else 'conflicted_or_unconfirmed_metadata',detail['original_url']))
  if selected:
   if old['published_at']!=datetime.datetime.fromisoformat(selected):
    c.execute("insert into pipeline_changes(note_id,entity_type,entity_id,old_value,new_value,reason) values(%s,'raw_note_date',%s,%s,%s,%s)",(detail['note_id'],detail['note_id'],s.Jsonb({'published_at':str(old['published_at']) if old['published_at'] else None}),s.Jsonb({'published_at':selected,'locator':'page_note_metadata:time','status':'PLATFORM_REPORTED_TIMESTAMP'}),'Same-note ID and timestamp bounds checked; visible date compared; raw source fields preserved in publication_evidence. Not independent fact verification.'))
    c.execute('update raw_notes set published_at=%s where note_id=%s',(selected,detail['note_id']))
   scope='in_scope' if selected[:10]>='2025-01-01' else 'outside_scope'
   c.execute("insert into note_scope(note_id,status,reason) values(%s,%s,'平台当前笔记原始时间字段；已核对笔记ID、时间范围及可见日期') on conflict(note_id) do update set status=excluded.status,reason=excluded.reason",(detail['note_id'],scope))
 return assessment
