"""One bounded retry for the previously corrected screen schema error."""
import datetime,json
import pg_store as s
with s.db() as c:
 rows=c.execute("""SELECT a.* FROM note_analysis a WHERE a.model_status='screen_failed:AttributeError'
 AND NOT EXISTS(SELECT 1 FROM model_calls mc WHERE mc.status='running' AND mc.note_ids ? a.note_id)
 AND (SELECT count(*) FROM model_calls mc WHERE mc.provider='account_semantic_screen' AND mc.note_ids ? a.note_id)<2
 FOR UPDATE OF a""").fetchall()
 stamp=datetime.datetime.now().strftime('%Y%m%d-%H%M%S')
 path=s.ROOT/'runtime'/('failed-review-before-retry-'+stamp+'.json')
 path.write_text(json.dumps(rows,ensure_ascii=False,default=str,indent=2),encoding='utf-8')
 for row in rows:
  c.execute("UPDATE note_analysis SET category='unreviewed',model_status='pending_corrected_schema_retry',review_version=NULL,extracted_at=now(),review_reason='Previous schema-error output retained in model call journal and retry snapshot; one bounded retry queued' WHERE note_id=%s",(row['note_id'],))
 if rows:c.execute("INSERT INTO job_logs(status,detail) VALUES('model_schema_retry',%s)",(json.dumps({'notes':len(rows),'snapshot':str(path),'active_calls_untouched':True}),))
 print(json.dumps({'requeued':len(rows),'snapshot':str(path),'active_calls_untouched':True},ensure_ascii=False))
