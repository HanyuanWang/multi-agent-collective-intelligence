import unittest
from durable_pipeline import canonical_note,clean_fields
from pipeline_verify import field_support

class DurableGuards(unittest.TestCase):
    def test_real_name_boundary_failures_need_review(self):
        from entity_gate import name_gate
        for name in ('这也是我们在三个月内','美国语音AI公司Deepgram刚','情感语音交互模型初创公司宇生月伴近日'):
            self.assertEqual(name_gate(name),'needs_manual_name_review')
    def test_missing_finance_fields_append_but_conflicts_preserve_old(self):
        from durable_pipeline import supplement_claim_fields
        fields,conflicts=supplement_claim_fields({'round':'Pre-A轮','status':'unknown'},{'round':'B轮','amount_text':'1亿元','status':'completed_claim'})
        self.assertEqual(fields['round'],'Pre-A轮');self.assertEqual(fields['amount_text'],'1亿元')
        self.assertEqual(fields['status'],'completed_claim');self.assertIn('round',conflicts)
    def test_id_url_mismatch(self):
        with self.assertRaises(ValueError):canonical_note('a'*24,'https://www.xiaohongshu.com/explore/'+'b'*24)
    def test_profile_note_path(self):
        nid,url=canonical_note('b'*24,'https://www.xiaohongshu.com/user/profile/'+'a'*24+'/'+'b'*24+'?xsec_token=opaque')
        self.assertEqual(nid,'b'*24);self.assertNotIn('a'*24,url)
    def test_metadata_url_fallback(self):
        a=canonical_note(None,'https://xhslink.com/a/readable?utm_source=x')[0]
        b=canonical_note(None,'https://xhslink.com/a/readable?utm_source=y')[0]
        self.assertEqual(a,b)
    def test_no_homepage_as_note(self):
        with self.assertRaises(ValueError):canonical_note(None,'https://www.xiaohongshu.com/')
    def test_local_or_nonplatform_url_denied(self):
        for u in ('http://127.0.0.1/a','https://evil.example/a'):
            with self.assertRaises(ValueError):canonical_note(None,u)
    def test_uncited_fields_removed(self):
        self.assertEqual(clean_fields({'amount_text':'10亿元','founder':'甲','investors':['机构甲','机构乙']},'机构甲拟投资'),{'investors':['机构甲']})
    def test_missing_body_no_fact(self):
        fields,q,result=field_support({'subject':'甲科技','kind':'funding','fields':{'amount_text':'10亿元'}},'')
        self.assertEqual(result,'UNVERIFIED');self.assertIsNone(q)
    def test_investor_role_requires_exact_clause(self):
        result=clean_fields({'investors':['甲资本','乙资本']},'甲资本领投，乙资本参与本次融资')
        self.assertEqual(result['investor_roles'],['甲资本领投'])
        self.assertNotIn('乙资本跟投',result['investor_roles'])
    def test_name_does_not_verify_event(self):
        _,_,status=field_support({'subject':'甲科技','kind':'funding','fields':{}},'甲科技是一家软件公司')
        self.assertEqual(status,'UNVERIFIED')
    def test_literal_match_never_whole_event_verified(self):
        f,q,result=field_support({'subject':'甲科技','kind':'funding','fields':{'amount_text':'10亿元','status':'completed_claim'}},'甲科技完成10亿元融资')
        self.assertTrue(f['amount_text']['supported']);self.assertEqual(result,'PARTIALLY_VERIFIED')
    def test_agreement_not_completed(self):
        f,_,_=field_support({'subject':'甲科技','kind':'funding','fields':{'status':'completed_claim'}},'甲科技签署融资协议，交割条件尚未满足')
        self.assertFalse(f['status']['supported'])
    def test_other_round_not_a_conflict(self):
        f,_,status=field_support({'subject':'甲科技','kind':'funding','fields':{'round':'Pre-A轮'}},'甲科技完成B轮融资')
        self.assertFalse(f['round']['supported']);self.assertEqual(status,'PARTIALLY_VERIFIED')

if __name__=='__main__':unittest.main()
