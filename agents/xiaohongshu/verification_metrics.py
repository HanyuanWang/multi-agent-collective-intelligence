"""All counts and evidence come from PostgreSQL; work completion is not factual verification."""
def metrics(c):
 return {
  'event_work':c.execute('SELECT status,conclusion,count(*) n FROM verification_work GROUP BY 1,2').fetchall(),
  'latest_event_results':c.execute('SELECT status,core_status,count(*) n FROM (SELECT DISTINCT ON(event_id) status,core_status FROM event_verification_results ORDER BY event_id,at DESC,id DESC) r GROUP BY 1,2').fetchall(),
  'company_identity':c.execute('SELECT identity_status,count(*) n FROM companies WHERE merged_into IS NULL GROUP BY 1').fetchall(),
  'actual_network_searches':c.execute('SELECT provider,count(*) FILTER(WHERE network_executed) requests,count(*) FILTER(WHERE error IS NOT NULL) errors FROM verification_searches GROUP BY 1').fetchall(),
  'source_reads':c.execute('SELECT provider,status,cache_hit,count(*) n FROM verification_reads GROUP BY 1,2,3').fetchall(),
  'recent_errors':c.execute('SELECT subject,kind,status,conclusion,error,finished_at FROM verification_work WHERE error IS NOT NULL ORDER BY finished_at DESC NULLS LAST LIMIT 15').fetchall(),
  'recent_results':c.execute('''SELECT r.id,r.status,r.core_status,r.missing,r.conflicts,ce.subject,ce.kind,n.original_url,
      (SELECT jsonb_agg(jsonb_build_object('field',f.field,'status',f.status,'quote',f.quote,'url',v.url)) FROM event_field_checks f JOIN verification_sources v ON v.id=f.source_id WHERE f.result_id=r.id) evidence
      FROM event_verification_results r JOIN candidate_events ce ON ce.id=r.event_id JOIN raw_notes n ON n.note_id=ce.note_id ORDER BY r.at DESC LIMIT 20''').fetchall(),
  'backlog_fetch_runs':c.execute('SELECT outcome,count(*) n FROM backlog_fetch_runs WHERE at>=current_date GROUP BY 1').fetchall(),
  'scope':'Public identity, individual fields, public financing disclosure core, and full event verification are different states; sources may republish the same disclosure.'}
