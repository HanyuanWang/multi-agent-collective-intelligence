import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch
sys.path[:0]=[str(Path(__file__).resolve().parents[2]/'.local-deps'),str(Path(__file__).resolve().parents[1])]
import wi_recovery as recovery
from wi_channels import ChannelBlocked


class RecoveryAdmissionTests(unittest.TestCase):
    def test_configured_api_defers_auth_admission_to_revision_bound_real_probe(self):
        policy={'state':'AUTH_REQUIRED','reason':'需要实际授权复验','retry_at':None,'next_allowed_condition':'真实请求成功'}
        with patch.object(recovery,'job_route',return_value=('authorized_api','')),\
             patch.object(recovery.db,'one',side_effect=[{'id':'j'},policy]),\
             patch.dict(os.environ,{'WI_PROVIDER_AUTHORIZED':'1','WI_AUTHORIZED_API_URL':'https://provider.example/articles'}):
            self.assertEqual(recovery.channel_guard({'id':'j','payload':{}}),('authorized_api',''))
        self.assertEqual(policy['state'],'AUTH_REQUIRED')

    def test_provider_configuration_cannot_unlock_wechat_human_verification(self):
        policy={'state':'AUTH_REQUIRED','reason':'-2041真人验证','retry_at':None,'next_allowed_condition':'本人验证后实际复验'}
        with patch.object(recovery,'job_route',return_value=('weread','')),\
             patch.object(recovery.db,'one',side_effect=[{'id':'j'},policy]),\
             patch.dict(os.environ,{'WI_PROVIDER_AUTHORIZED':'1','WI_AUTHORIZED_API_URL':'https://provider.example/articles'}):
            with self.assertRaises(ChannelBlocked) as blocked:recovery.channel_guard({'id':'j','payload':{}})
        self.assertEqual(blocked.exception.channel_state,'AUTH_REQUIRED')

    def test_channel_specific_api_authorization_does_not_require_global_flag(self):
        policy={'state':'AUTH_REQUIRED','reason':'需要实际授权复验','retry_at':None,'next_allowed_condition':'实际响应成功'}
        with patch.object(recovery,'job_route',return_value=('authorized_api','')),\
             patch.object(recovery.db,'one',side_effect=[{'id':'j'},policy]),\
             patch.dict(os.environ,{'WI_PROVIDER_AUTHORIZED':'0','WI_AUTHORIZED_API_AUTHORIZED':'1',
                                   'WI_AUTHORIZED_API_URL':'https://provider.example/articles'}):
            self.assertEqual(recovery.channel_guard({'id':'j','payload':{}}),('authorized_api',''))

    def test_history_rate_result_is_typed_for_persistent_resumption(self):
        with patch.object(recovery.db,'one',return_value={'retry_at':None,'next_allowed_condition':'需提供方明确允许重试'}):
            with self.assertRaises(ChannelBlocked) as error:
                recovery.capture_result({'id':'j'},{'restriction_category':'rate_limited'},'weread','')
        self.assertEqual(error.exception.channel_state,'RATE_LIMITED')


if __name__=='__main__':unittest.main()
