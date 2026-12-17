"""A note is usable only after its source-backed projection has committed."""
import pg_store as s

class IngestCommitError(RuntimeError):
 pass

def commit_note(note_id):
 from daily_leads import save_score
 from workbench_structured import document
 try:
  from startup_sector_model import prepare,apply
  # 主赛道判断依赖已授权的模型。未授权时不能让整条采集流水线停摆：
  # 正文、评分、结构化字段照常入库，主赛道标记为待补判，等模型可用后再补。
  try:
   review=prepare(note_id)
  except RuntimeError as e:
   if 'AUTHORIZATION_REQUIRED' not in str(e):raise
   review=None
  with s.db() as c:
   n=c.execute('select * from raw_notes where note_id=%s',(note_id,)).fetchone()
   if not n or not (n.get('body') or '').strip():
    raise IngestCommitError('BODY_NOT_AVAILABLE:'+note_id)
   result=save_score(c,n)
   sectors=apply(c,n,review) if review else []
   document(c,n)
   c.execute("update daily_lead_backlog set status='processed',updated_at=now() where note_id=%s",(note_id,))
  # A separate transaction verifies durable visibility, not just execute() success.
  with s.db() as c:
   row=c.execute('select n.note_id,l.classification from raw_notes n join startup_leads l using(note_id) join workbench_documents d using(note_id) where n.note_id=%s and length(trim(n.body))>0',(note_id,)).fetchone()
   if not row:raise IngestCommitError('COMMIT_NOT_VISIBLE:'+note_id)
  return {'ingest_committed':1,'structured_note_id':note_id,'score':result['score'],'classification':row['classification'],'verification':'source_statement_only','sector_companies':len(sectors),'sector_classified':sum(x['status']=='CLASSIFIED' for x in sectors),'sector_pending_model':review is None,'model_calls':0 if not review or review['cache_reused'] else 1,'model_tokens':None if (review and not review['cache_reused']) else 0,'sector_cache_reused':bool(review and review['cache_reused'])}
 except IngestCommitError:
  raise
 except Exception as e:
  raise IngestCommitError(type(e).__name__+':'+str(e)[:250]) from e
