import unittest
import pg_store as s
from research_channel import add_claim,epistemic
class IndustrySafety(unittest.TestCase):
 def test_successful_deep_review_has_independent_completion(self):
  with s.db() as c:self.assertEqual(c.execute("SELECT count(*) n FROM research_articles a JOIN research_jobs j USING(note_id,body_hash) WHERE a.method='model_semantic_review' AND a.model_status='completed' AND a.classification IN ('valuable_research','technical_tutorial') AND j.status='succeeded' AND a.structure_status<>'completed'").fetchone()['n'],0)
 def test_baseline_classification_not_lost_when_deep_stage_changes(self):
  with s.db() as c:
   run=c.execute('SELECT cohort FROM research_runs ORDER BY started_at DESC LIMIT 1').fetchone()
   self.assertIsNotNone(run)
   # A genuinely changed body needs reclassification; unchanged baseline must stay complete.
   ids=[n['note_id'] for n in run['cohort'] if c.execute('SELECT content_hash FROM raw_notes WHERE note_id=%s',(n['note_id'],)).fetchone()['content_hash']==n['content_hash']]
   self.assertEqual(c.execute("""SELECT count(*) n FROM research_articles a WHERE note_id=ANY(%s) AND (
    classification_status='completed' OR (
      classification_status='pending'
      AND EXISTS(SELECT 1 FROM research_article_versions v WHERE v.note_id=a.note_id AND v.body_hash<>a.body_hash)
      AND EXISTS(SELECT 1 FROM research_jobs j WHERE j.note_id=a.note_id AND j.body_hash=a.body_hash AND j.status IN ('queued','running'))))""",(ids,)).fetchone()['n'],len(ids))
 def test_missing_quote_cannot_create_fact(self):
  self.assertFalse(add_claim(None,{'body':'原文'},'market_size','正文不存在的预测市场规模100亿元'))
 def test_investor_benchmark_is_not_performance(self):
  q='公司完成融资，Benchmark领投。'
  self.assertFalse(add_claim(None,{'body':q},'benchmark',q))
 def test_projection_is_not_history(self):self.assertEqual(epistemic('预计2030年市场规模达到100亿元'),'forecast_unattributed')
 def test_actual_evidence_positions(self):
  with s.db() as c:
   row=c.execute('SELECT count(*) n FROM research_evidence e JOIN raw_notes n USING(note_id) WHERE e.body_hash=n.content_hash AND substring(n.body from e.char_start+1 for e.char_end-e.char_start)<>e.quote').fetchone()
   self.assertEqual(row['n'],0)
 def test_every_current_body_has_independent_classification(self):
  with s.db() as c:self.assertEqual(c.execute('SELECT count(*) n FROM raw_notes n LEFT JOIN research_articles a USING(note_id) WHERE length(n.body)>0 AND a.note_id IS NULL').fetchone()['n'],0)
 def test_false_investor_benchmark_not_active(self):
  with s.db() as c:self.assertEqual(c.execute("SELECT count(*) n FROM research_claims WHERE kind='benchmark' AND statement ~* 'Benchmark.{0,12}领投' AND status<>'EXTRACTION_ERROR'").fetchone()['n'],0)
if __name__=='__main__':unittest.main()
