"""Measured prediction-task accuracy versus future target; no network or writes."""
import copy,sys,unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT.parent/'.local-deps'),str(ROOT)]
from wi_research_quality import claim_kind
from wi_quantitative_scope import reviewed_claim_kind
REAL='Simile首席执行官Joon Sung Park透露，在模拟电话会议中，系统对问题的预测准确率达到了80%。'
GENERIC='在本次测试中，模型对问题的预测准确率实测为82.5%。'
class MeasuredPredictionKindTests(unittest.TestCase):
    def row(self,text,kind='FORECAST',publisher=''):
        return {'quote':text,'assertion_kind':kind,'publisher':publisher}
    def reject(self,text):self.assertIn(claim_kind(self.row(text)),('FORECAST','AUTHOR_OPINION','INFERENCE'))
    def test_real_Simile_completed_single_call_accuracy_is_candidate(self):self.assertEqual(claim_kind(self.row(REAL)),'OBJECTIVE_CANDIDATE')
    def test_generic_completed_experiment_decimal_accuracy_is_candidate(self):self.assertEqual(claim_kind(self.row(GENERIC)),'OBJECTIVE_CANDIDATE')
    def test_identified_publisher_yields_reported_disclosure_only(self):self.assertEqual(claim_kind(self.row(REAL,publisher='Reported original source')),'REPORTED_DISCLOSURE')
    def test_no_experiment_context_cannot_clear_upstream_forecast(self):self.reject('系统对问题的预测准确率达到了80%。')
    def test_uncompleted_reach_without_past_tense_stays_forecast(self):self.reject('在模拟电话会议中，系统对问题的预测准确率达到80%。')
    def test_planned_at_modifier_is_not_confused_with_simulation_word(self):self.reject('公司拟在模拟电话会议中，系统对问题的预测准确率达到了80%。')
    def test_future_will_reach_remains_forecast(self):self.reject('在模拟电话会议中，系统对问题的预测准确率将达到80%。')
    def test_expected_before_completed_word_cannot_bypass(self):self.reject('预计在本次测试中，模型对问题的预测准确率实测为82.5%。')
    def test_anticipated_before_completed_word_cannot_bypass(self):self.reject('预期在本次测试中，模型对问题的预测准确率实测为82.5%。')
    def test_future_target_after_completed_measurement_needs_separate_scope(self):self.reject(GENERIC+'目标未来提高至90%。')
    def test_next_year_test_even_with_past_word_rejected(self):self.reject('明年在模拟电话会议中，系统对问题的预测准确率达到了80%。')
    def test_next_period_modifier_still_rejected(self):self.reject(GENERIC+'下一季度将达到95%。')
    def test_uncertain_measurement_word_does_not_assert_result(self):self.reject('可能在本次测试中，模型对问题的预测准确率实测为82.5%。')
    def test_explicit_original_author_opinion_not_promoted(self):self.assertEqual(claim_kind(self.row(REAL,'AUTHOR_OPINION')),'AUTHOR_OPINION')
    def test_textual_author_opinion_kept_even_with_completed_accuracy(self):self.assertEqual(claim_kind(self.row('我们认为，'+GENERIC)),'AUTHOR_OPINION')
    def test_inference_kept_even_with_experiment_language(self):self.assertEqual(claim_kind(self.row('据此，'+GENERIC)),'INFERENCE')
    def test_nonpercentage_count_cannot_be_task_accuracy(self):self.reject('在本次测试中，模型对问题的预测准确率实测为82个人。')
    def test_revenue_prediction_is_not_task_accuracy(self):self.reject('在本次实验中，系统预测收入达到了80%。')
    def test_no_input_row_mutation_or_automatic_verification_status(self):
        r=self.row(REAL);original=copy.deepcopy(r);claim_kind(r);self.assertEqual(r,original);self.assertNotIn('verification_status',r)
    def test_prior_English_predictive_task_and_real_future_guards_remain(self):
        self.assertEqual(claim_kind(self.row('Predictive accuracy retained 80% compared with the original model.')),'OBJECTIVE_CANDIDATE')
        self.reject('Predictive accuracy retained 80% compared with the original model; it will reach 90%.')
    def test_actual_reviewed_claim_kind_no_metric_scope_integration(self):
        row=self.row(REAL);case={'outcome':'PRIMARY_DISCLOSURE_CONFIRMED','quantitative':{'value':'80%','metric_type':'model_performance'}}
        self.assertEqual(reviewed_claim_kind(row,case,claim_kind),'OBJECTIVE_CANDIDATE')
if __name__=='__main__':unittest.main()
