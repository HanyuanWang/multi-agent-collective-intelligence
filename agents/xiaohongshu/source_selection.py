"""Source selection based on model-reviewed note evidence; identity verification stays separate."""
import pg_store as s

def refresh_sources():
 with s.db() as c:
  rows=c.execute("""SELECT n.payload->>'author_id' AS aid,count(*) AS reviewed,
 count(*) FILTER(WHERE EXISTS(SELECT 1 FROM note_admission na WHERE na.note_id=n.note_id AND na.status IN ('pending_verification','admitted'))) AS high,
 count(*) FILTER(WHERE a.category IN ('tutorial','generic_finance','unrelated')) AS low,
 avg(a.value_score) AS score FROM raw_notes n JOIN note_analysis a USING(note_id)
 WHERE a.model_status='reviewed_unverified' AND n.payload->>'author_id' IS NOT NULL GROUP BY 1""").fetchall()
  for r in rows:
   status='priority_candidate' if r['high']>=2 and r['high']*5>=r['reviewed']*3 else 'promising_candidate' if r['high']>=1 and r['high']*2>=r['reviewed'] else 'low_signal' if r['low']>=1 else 'needs_more_evidence'
   reason=f"模型已复核{r['reviewed']}篇；具体投融资/创业事件候选{r['high']}篇；教程/泛融资/无关{r['low']}篇。价值筛选不是账号身份核验。"
   c.execute('UPDATE source_accounts SET research_status=%s,research_score=%s,reviewed_notes=%s,selection_reason=%s WHERE id=%s',(status,round(85*r['high']/r['reviewed']+min(r['high'],5)*3),r['reviewed'],reason,r['aid']))
   c.execute("UPDATE daily_schedules SET enabled=%s WHERE kind='account' AND target=%s",(status in ['priority_candidate','promising_candidate'],r['aid']))
   if status in ['priority_candidate','promising_candidate']:
    revived=c.execute("UPDATE collection_jobs SET status='queued',blocked_reason=NULL WHERE kind='account' AND target=%s AND status='paused' AND (blocked_reason LIKE 'Source relevance review:%%' OR blocked_reason='Low-signal account; retained for audit') RETURNING id",(r['aid'],)).fetchall()
    for job in revived:c.execute("INSERT INTO job_logs(job_id,status,detail) VALUES(%s,'source_priority_resumed','New model-reviewed venture evidence; relevance-paused task restored. Manual pauses and access blocks untouched')",(job['id'],))
   if status in ['low_signal','needs_more_evidence']:
    c.execute("UPDATE collection_jobs SET status='paused',blocked_reason='Source relevance review: insufficient venture signal; evidence retained' WHERE kind='account' AND target=%s AND status IN ('queued','retry')",(r['aid'],))
  return len(rows)
if __name__=='__main__':print('Sources scored:',refresh_sources())
