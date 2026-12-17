"""Index actual model summaries and literal technical terms, explicitly separate from factual claims."""
def index(c):
 rows=c.execute("SELECT * FROM research_articles WHERE classification='valuable_research' AND structure_status='completed'").fetchall()
 for a in rows:
  summary=(a['model_result'] or {}).get('reason','').strip()
  if summary:
   c.execute("UPDATE research_articles SET theme_summary=%s,theme_basis='model_research_problem_summary_not_author_literal_statement' WHERE note_id=%s",(summary,a['note_id']))
   c.execute("INSERT INTO research_topics(name,topic_type) VALUES(%s,'model_topic_summary') ON CONFLICT(name) DO NOTHING",(summary,))
   tid=c.execute('SELECT id FROM research_topics WHERE name=%s',(summary,)).fetchone()['id']
   c.execute("INSERT INTO research_article_topics(note_id,topic_id,basis) VALUES(%s,%s,'model_summary_not_factual_assertion') ON CONFLICT DO NOTHING",(a['note_id'],tid))
  terms=c.execute("SELECT t.name,rc.id,e.quote FROM technology_routes t JOIN research_claims rc ON rc.id=t.claim_id JOIN research_evidence e ON e.id=rc.evidence_id WHERE rc.note_id=%s AND rc.origin='model_reviewed_candidate'",(a['note_id'],)).fetchall()
  for term in terms:
   if len(term['name'])>60 or term['name'] not in term['quote']:continue
   c.execute("INSERT INTO research_topics(name,topic_type) VALUES(%s,'literal_technology_term') ON CONFLICT(name) DO NOTHING",(term['name'],))
   tid=c.execute('SELECT id FROM research_topics WHERE name=%s',(term['name'],)).fetchone()['id']
   c.execute("INSERT INTO research_article_topics(note_id,topic_id,claim_id,basis) VALUES(%s,%s,%s,'literal_term_in_linked_evidence') ON CONFLICT DO NOTHING",(a['note_id'],tid,term['id']))
 return len(rows)
