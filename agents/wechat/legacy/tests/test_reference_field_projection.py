import json, unittest
from unittest.mock import patch
import wi_reference_retrieval as r
import wi_reference_access as access

class FieldProjectionTests(unittest.TestCase):
    def _review(self,outcome='CONFLICT'):
        return {'review_id':'review1','evidence_id':'ref:a:1:q','field_name':'funding_amount','field_scope':'FIELD_ONLY','outcome':outcome,'original_evidence':'The funding was $645 million.','original_location':{'line':20,'raw_path':'PRIVATE'},'original_value':{'amount':645,'currency':'USD','raw':'PRIVATE'},'reviewed_value':{'amount':485,'currency':'USD','scope':{'period':'Series B','raw_path':'PRIVATE'}},'conclusion':'Round amount differs from aggregate.','uncovered_scope':'Other assertions in compound quotation remain unverified.','source_text':'PRIVATE','raw_path':'PRIVATE','external_sources':[{'url':'https://example.org/disclosure','quote':'The Series B raised $485 million.','relation':'CONFLICTS','source_type':'official_financial','access_status':'READ','location':{'line':4,'quote':'PRIVATE'},'raw_path':'PRIVATE'}]}

    def test_output_is_whitelisted_and_field_scoped(self):
        result=r._public_field_reviews([self._review()])[0]
        self.assertNotIn('PRIVATE',json.dumps(result))
        self.assertEqual(result['original_value'],{'amount':645,'currency':'USD'})
        self.assertEqual(result['reviewed_value']['scope'],{'period':'Series B'})
        self.assertEqual(result['external_sources'][0]['location'],{'line':4})
        self.assertEqual(result['field_scope'],'FIELD_ONLY')

    def test_field_confirmation_or_conflict_does_not_upgrade_composite(self):
        for outcome in ('CONFLICT','PRIMARY_DISCLOSURE_CONFIRMED'):
            with self.subTest(outcome=outcome),patch('wi_reference_field_review.load_field_reviews',return_value=[self._review(outcome)]):
                item={'evidence_id':'ref:a:1:q','evidence_excerpt':'The funding was $645 million. Other assertions.','verification_status':'UNVERIFIED'}
                r._attach_field_reviews(object(),item);public=r._public_evidence(item)
                self.assertEqual(public['verification_status'],'UNVERIFIED')
                self.assertFalse(public['field_reviews_verify_composite'])
                self.assertEqual(public['has_field_conflicts'],outcome=='CONFLICT')

    def test_invalid_scope_and_oversized_field_quotes_are_dropped(self):
        bad=self._review();bad['field_scope']='WHOLE_ARTICLE'
        long=self._review();long['original_evidence']='x'*401
        self.assertEqual(r._public_field_reviews([None,bad,long]),[])

    def test_stale_reviews_absent_from_loader_cannot_be_reused_from_payload(self):
        with patch('wi_reference_field_review.load_field_reviews',return_value=[]):
            item={'evidence_id':'ref:a:1:q','field_reviews':[self._review()]}
            r._attach_field_reviews(object(),item)
            self.assertEqual(item['field_reviews'],[]);self.assertFalse(item['has_field_conflicts'])

    def test_metric_and_clinical_scope_fields_are_preserved(self):
        values={'benchmark':'SWE-bench','policy':'fixed budget','protocol':'held out','model':'recorded model','date':'2026-01-01','trial':'NCT-example','primary_endpoint':'reported endpoint','comparison':'baseline','result':'not independently audited','announcement_date':'2026-01-01','rounds':['B','extension'],'raw_path':'PRIVATE'}
        expected={k:v for k,v in values.items() if k!='raw_path'}
        self.assertEqual(r._public_review_value(values),expected)

    def test_cache_watermark_changes_for_appended_review(self):
        values=[]
        for review_id in ('r1','r2'):
            with patch.object(access.db,'one',side_effect=[{'documents_at':'same'},{'name':'reference_field_reviews'},{'records':1,'reviewed_at':'same','review_id':review_id}]):
                values.append(access.corpus_watermark())
        self.assertNotEqual(values[0],values[1])

    def test_cache_watermark_works_before_schema_migration(self):
        with patch.object(access.db,'one',side_effect=[{'documents_at':'same'},{'name':None}]):
            self.assertTrue(access.corpus_watermark())

if __name__=='__main__':unittest.main()
