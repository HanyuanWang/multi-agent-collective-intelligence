"""Real disposable-PG equivalence against immutable pre-performance SQL, no result stubs."""
import copy,json,sys,unittest,uuid
from pathlib import Path
from contextlib import contextmanager
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT.parent/'.local-deps'),str(ROOT)]
import wi_db as db
import wi_research_quality as quality
from tests import test_quantitative_effective_body_projection as bodytests

class ResearchOverviewSingleStatementPGTests(unittest.TestCase):
 setUpClass=classmethod(bodytests.EffectiveClaimBodyProjectionPGTests.setUpClass.__func__)
 tearDownClass=classmethod(bodytests.EffectiveClaimBodyProjectionPGTests.tearDownClass.__func__)
 fixture=bodytests.EffectiveClaimBodyProjectionPGTests.fixture
 change_document=bodytests.EffectiveClaimBodyProjectionPGTests.change_document
 snapshot=bodytests.EffectiveClaimBodyProjectionPGTests.snapshot
 def reference(self):
  statements=json.loads((ROOT/'tests/fixtures/research-overview-reference-09ef-statements.json').read_text(encoding='utf8'));sql=[x['sql'] for x in statements]
  with db.connection() as c:
   c.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
   structure={**c.execute(sql[1]).fetchone(),**c.execute(sql[0]).fetchone()};quality=c.execute(sql[2]).fetchone()
   for key,i in [('linked_primary_papers_reports',3),('linked_official_benchmarks',4),('chain_quantitative_records',5),('field_corrections',6),('rule_field_corrections',8),('technical_route_confirmed_disclosures',11),('performance_confirmed_disclosures',12),('pilot_cases',13),('missing_primary_source_records',14)]:quality[key]=c.execute(sql[i]).fetchone()['n']
   quality['eligibility_counts']=c.execute(sql[7]).fetchall();quality['backlog']=c.execute(sql[9]).fetchall();quality['backlog_history']=c.execute(sql[10]).fetchone();quality['metadata_candidates']=structure['metadata_candidates'];quality.update(c.execute(sql[15]).fetchone())
   cohorts=c.execute(sql[16]).fetchall();current=c.execute(sql[17]).fetchall();history=c.execute(sql[18]).fetchall();quality['current_reviewed_records']=sum(x['unique_research_records'] for x in current);quality['conflict_rechecks']=c.execute(sql[19]).fetchone();quantities=c.execute(sql[20]).fetchall()
  return {'structure':structure,'quality':quality,'pilot_by_cohort':cohorts,'current_by_status':current,'historical_by_status':history,'quantity_types':quantities}
 def normalize(self,x):
  if isinstance(x,dict):return {k:self.normalize(v) for k,v in x.items()}
  if isinstance(x,list):return sorted([self.normalize(v) for v in x],key=lambda v:json.dumps(v,sort_keys=True,default=str))
  return x
 def test_every_original_aggregate_and_group_is_equivalent_on_real_mixed_body_data(self):
  a,d,o,rid=self.fixture();a2,d2,o2,rid2=self.fixture();a3,d3,o3,rid3=self.fixture();self.change_document(d2,False);self.change_document(d3,True,True)
  iid=db.uid()
  with db.connection() as c:
   c.execute("INSERT INTO rq_imports(id,packet_hash,source_path,case_count,receipt) VALUES(%s,%s,'synthetic-isolated-overview-reference',1,'{}')",(iid,uuid.uuid4().hex))
   c.execute("INSERT INTO rq_cases(id,research_id,import_id,cohort,outcome,conclusion,comparison,evidence_count,packet_case) VALUES(%s,%s,%s,'commercialization','PRIMARY_DISCLOSURE_CONFIRMED','Synthetic isolated reference only','{}',0,'{}')",(db.uid(),rid,iid))
   c.execute("UPDATE rq_claims SET verification_status='PRIMARY_DISCLOSURE_CONFIRMED' WHERE research_id=%s",(rid,))
  before=[self.snapshot(*x) for x in [(a,o,rid),(a2,o2,rid2),(a3,o3,rid3)]];reference=self.reference();new=quality.overview();actual={k:new[k] for k in reference}
  self.assertEqual(self.normalize(actual),self.normalize(reference));self.assertEqual([self.snapshot(*x) for x in [(a,o,rid),(a2,o2,rid2),(a3,o3,rid3)]],before)
 def test_overview_executes_exactly_one_real_select_and_returns_all_original_fields(self):
  self.fixture();original=db.connection;queries=[]
  class ActualConnection:
   def __init__(self,c):self.c=c
   def execute(self,sql,*args,**kwargs):queries.append(sql);return self.c.execute(sql,*args,**kwargs)
   def __getattr__(self,name):return getattr(self.c,name)
  @contextmanager
  def connection():
   with original() as c:yield ActualConnection(c)
  with patch.object(db,'connection',connection):result=quality.overview()
  selects=[s for s in queries if not s.startswith('SET ')];self.assertEqual(selects,[quality.OVERVIEW_SQL]);self.assertIn('quantity_types',result);self.assertIn('backlog_history',result['quality']);self.assertIn('linked_primary_papers_reports',result['quality']);self.assertFalse(result['source_rows_modified'])
 def test_overview_materialization_omits_raw_document_and_case_payload_columns(self):
  self.assertNotIn('current AS (SELECT r.* FROM cq_active_documents',quality.OVERVIEW_SQL)
  self.assertNotIn('SELECT DISTINCT ON(k.research_id) k.*',quality.OVERVIEW_SQL)
  self.assertNotIn('to_jsonb(q)',quality.OVERVIEW_SQL);self.assertNotIn('to_jsonb(current)',quality.OVERVIEW_SQL);self.assertNotIn('packet_case',quality.OVERVIEW_SQL)
  self.assertIn('claim_document_ids AS MATERIALIZED',quality.OVERVIEW_SQL);self.assertIn('active_claims AS MATERIALIZED',quality.OVERVIEW_SQL)
 def test_shared_immutable_guard_and_effective_edge_roles_are_retained(self):
  from wi_research_claim_anchors import IMMUTABLE_CLAIM_CURRENT_MATCH
  self.assertIn(IMMUTABLE_CLAIM_CURRENT_MATCH,quality.OVERVIEW_SQL)
  self.assertIn('COALESCE(e.evidence_source_role,s.source_type)',quality.OVERVIEW_SQL)
  self.assertIn('cq_active_external_evidence',quality.OVERVIEW_SQL);self.assertIn('cq_active_sources',quality.OVERVIEW_SQL)
 def test_prior_active_primary_evidence_survives_latest_unverified_case_without_evidence(self):
  from tests import test_research_quality as original
  before=quality.overview()['quality']['missing_primary_source_records']
  a,d,o,rid=self.fixture();self.out=ROOT/'acceptance'/('overview-history-role-test-'+uuid.uuid4().hex);self.out.mkdir()
  path,packet=original.ResearchQualityPGTests.packet(self,o,outcome='UNVERIFIED')
  packet['cases'][0]['external_evidence'][0]['source']['source_type']='original_research_report'
  original.ResearchQualityPGTests.write(self,path,packet);quality.import_packet(path)
  later=copy.deepcopy(packet);later['cases'][0]['external_evidence']=[];later['cases'][0]['conclusion']='Synthetic latest U retains historical source, no new verification'
  path2=self.out/'later-case.json';original.ResearchQualityPGTests.write(self,path2,later);quality.import_packet(path2)
  actual=quality.overview();self.assertEqual(actual['quality']['missing_primary_source_records'],before)
  self.assertEqual(self.normalize({k:actual[k] for k in self.reference()}),self.normalize(self.reference()))
  self.assertEqual(db.one('SELECT verification_status FROM rq_claims WHERE research_id=%s',(rid,))['verification_status'],'UNVERIFIED')
 def test_computation_time_and_fingerprint_are_bound_to_the_real_SQL_statement(self):
  from datetime import datetime
  self.fixture();r=quality.overview();meta=r['statistics_computation']
  self.assertEqual(meta['sql_fingerprint'],quality.overview_sql_fingerprint())
  self.assertLessEqual(datetime.fromisoformat(meta['as_of']),datetime.fromisoformat(meta['completed_at']))
  self.assertIn('statement_timestamp()',quality.OVERVIEW_SQL)
 def test_pure_snapshot_contract_lists_every_actual_count_group_and_required_field(self):
  self.fixture();r=quality.overview();c=quality.overview_snapshot_contract()
  self.assertTrue(set(c['required_top_level']).issubset(r))
  self.assertEqual(set(c['structure_counts']),set(r['structure']))
  self.assertEqual(set(c['quality_counts'])|set(c['quality_arrays'])|set(c['quality_objects']),set(r['quality']))
  for key in c['structure_counts']:self.assertIs(type(r['structure'][key]),int)
  for key in c['quality_counts']:self.assertIs(type(r['quality'][key]),int)
  c['structure_counts'].append('Synthetic caller mutation')
  self.assertNotIn('Synthetic caller mutation',quality.overview_snapshot_contract()['structure_counts'])
 def test_background_seven_real_groups_equal_every_original_nonempty_SQL_aggregate(self):
  self.fixture();a,d,o,rid=self.fixture();self.change_document(d,False)
  reference=self.reference();r=quality.overview_background()
  self.assertEqual(self.normalize({k:r[k] for k in reference}),self.normalize(reference))
  plan=quality.overview_snapshot_plan();meta=r['statistics_computation']
  self.assertEqual(meta['execution_mode'],'GROUPED_REPEATABLE_READ');self.assertEqual(meta['sql_fingerprint'],quality.overview_snapshot_fingerprint())
  self.assertEqual([x['name'] for x in meta['executed_groups']],[x['name'] for x in plan['groups']]);self.assertEqual(len(meta['executed_groups']),7)
  self.assertEqual({x['snapshot_token'] for x in meta['executed_groups']},{meta['snapshot_token']});self.assertEqual({x['as_of'] for x in meta['executed_groups']},{meta['as_of']})
  self.assertTrue(r['sql']['overview_single_statement_reference_only']);self.assertFalse(r['sql']['executed_single_statement'])
 def test_background_failure_after_two_actual_groups_never_returns_a_partial_report(self):
  a,d,o,rid=self.fixture();before=self.snapshot(a,o,rid);original=db.connection;target=quality.overview_snapshot_plan()['groups'][2]['sql'];executed=[]
  class FailAtThird:
   def __init__(self,c):self.c=c
   def execute(self,sql,*args,**kwargs):
    if sql==target:raise RuntimeError('Synthetic third group failure')
    if sql in [g['sql'] for g in quality.overview_snapshot_plan()['groups']]:executed.append(sql)
    return self.c.execute(sql,*args,**kwargs)
   def __getattr__(self,name):return getattr(self.c,name)
  @contextmanager
  def connection():
   with original() as c:yield FailAtThird(c)
  with patch.object(db,'connection',connection):
   with self.assertRaisesRegex(RuntimeError,'source_evidence_coverage after 2/7'):quality.overview_background()
  self.assertEqual(len(executed),2);self.assertEqual(self.snapshot(a,o,rid),before)
 def test_background_later_groups_keep_first_snapshot_after_other_connection_commits(self):
  a,d,o,rid=self.fixture();before=self.reference()['quality']['primary_disclosure_quantitative'];original=db.connection;first=quality.overview_snapshot_plan()['groups'][0]['sql'];committed=[]
  class ConcurrentWriterAfterFirstRealQuery:
   def __init__(self,c):self.c=c
   def execute(self,sql,*args,**kwargs):
    result=self.c.execute(sql,*args,**kwargs)
    if sql==first:
     with original() as writer:writer.execute("UPDATE rq_claims SET verification_status='PRIMARY_DISCLOSURE_CONFIRMED' WHERE research_id=%s",(rid,))
     committed.append(True)
    return result
   def __getattr__(self,name):return getattr(self.c,name)
  @contextmanager
  def connection():
   with original() as c:yield ConcurrentWriterAfterFirstRealQuery(c)
  with patch.object(db,'connection',connection):r=quality.overview_background()
  self.assertEqual(committed,[True]);self.assertEqual(r['quality']['primary_disclosure_quantitative'],before)
  self.assertEqual(self.reference()['quality']['primary_disclosure_quantitative'],before+1)
if __name__=='__main__':unittest.main()
