import pg_store as s
with s.db() as c:
 rows=c.execute("UPDATE companies SET status='extraction_rejected' WHERE id='7bc88592-a86b-47fb-8f05-0b3133c46b47' AND name='最近刚' RETURNING id").fetchall()
 for r in rows:c.execute("UPDATE verification_tasks SET status='resolved',reason=reason||' | 复核：时间副词误识别，已排除企业候选，原记录保留审计' WHERE subject_id=%s",(str(r['id']),))
 c.execute("INSERT INTO job_logs(status,detail) VALUES('correction','Temporal adverb incorrectly recognized as company; retained original audit row with extraction_rejected status; source funding points to explicit project 探索无尽')")
print('Extraction correction preserved with audit status')
