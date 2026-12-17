"""Request-local grouping preserves evidence scope and account matching boundaries."""
import copy
import sys
import unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT.parent/'.local-deps'),str(ROOT),str(ROOT/'tests')]
import wi_dq_reports as reports
from test_dq_reports import fixture,AT

class CountingRows(list):
    def __init__(self,rows):super().__init__(rows);self.iterations=0
    def __iter__(self):self.iterations+=1;return super().__iter__()

class SnapshotIndexesTests(unittest.TestCase):
    def test_latest_claims_are_partitioned_by_campaign_record_type_and_id(self):
        d=fixture()
        d['verification_claims']=[
            {'id':'old','run_id':'old','record_type':'company','raw_record_id':'same','field':'identity','created_at':AT},
            {'id':'earlier','run_id':'run','record_type':'company','raw_record_id':'same','field':'identity','created_at':AT.replace(hour=8)},
            {'id':'current','run_id':'run','record_type':'company','raw_record_id':'same','field':'identity','created_at':AT},
            {'id':'funding','run_id':'run','record_type':'funding','raw_record_id':'same','field':'identity','created_at':AT},
            {'id':'other','run_id':'run','record_type':'company','raw_record_id':'different','field':'identity','created_at':AT}]
        for run,kind,rid,expected in [('run','company','same',['current']),('old','company','same',['old']),('run','funding','same',['funding']),('run','company','different',['other'])]:
            self.assertEqual([r['id'] for r in reports._owner_rows(d,'verification_claims',kind,rid,{'id':run})],expected)
        other=copy.deepcopy(d);other['verification_claims']=[]
        for key in list(other):
            if key.startswith('_'):other.pop(key)
        self.assertEqual(reports._owner_rows(other,'verification_claims','company','same',{'id':'run'}),[])

    def test_reviews_keep_order_without_repeated_global_scans(self):
        d=fixture();rows=CountingRows([{'id':str(i),'run_id':'run','record_type':'company','raw_record_id':str(i%25)} for i in range(500)])
        d['human_review_tasks']=rows
        for i in range(25):
            actual=reports._owner_rows(d,'human_review_tasks','company',str(i),{'id':'run'})
            self.assertEqual([r['id'] for r in actual],[str(n) for n in range(i,500,25)])
        self.assertEqual(rows.iterations,1)

    def test_account_or_match_keeps_first_tie_and_excludes_unrequested_jobs(self):
        d=fixture();base=d['jobs'][0]
        d['jobs']=[
            {**base,'id':'by-source','source_id':'source','payload':{'account_id':'different'},'network_attempts':1,'status':'first'},
            {**base,'id':'both','network_attempts':1,'status':'second'},
            {**base,'id':'by-member','source_id':'different','network_attempts':1,'status':'third'},
            {**base,'id':'no-network','network_attempts':0,'status':'excluded','updated_at':AT.replace(hour=23)},
            {**base,'id':'other-provider','network_attempts':1,'channel_id':'public_url','status':'excluded','updated_at':AT.replace(hour=23)}]
        row=reports._accounts(d)[0]
        self.assertTrue(row['actual_account_check_executed'])
        self.assertEqual(row['last_actual_check_status'],'first')
        self.assertEqual(row['last_actual_check_at'],AT)
        d['scope_members'][0]['source_id']=None
        row=reports._accounts(d)[0]
        self.assertEqual(row['last_actual_check_status'],'second')

    def test_account_batch_order_and_later_batch_override_unchanged(self):
        d=fixture();d['jobs'][0]['network_attempts']=1
        d['account_request_batches']=[{'id':str(i),'account_id':'member','request_sent':True,'provider':'authorized_api','observed_at':AT.replace(hour=10+i),'status':str(i)} for i in range(4)]
        d['account_request_batches'].append({'id':'not-sent','account_id':'member','request_sent':False,'provider':'authorized_api','observed_at':AT.replace(hour=22),'status':'must-ignore'})
        row=reports._accounts(d)[0]
        self.assertEqual(row['last_actual_check_status'],'3')
        self.assertEqual([r['id'] for r in row['account_request_observations']],['1','2','3'])

if __name__=='__main__':unittest.main()
