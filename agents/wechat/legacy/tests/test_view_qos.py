import copy,sys,unittest
from pathlib import Path
from unittest.mock import patch,MagicMock
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT.parent/'.local-deps'),str(ROOT)]
import wi_view_qos as qos
HEALTH={'ok':True,'schema':'wechat_intelligence','port':18780,'read_only':True,'worker_alive':False}


class ViewOnlyQosTests(unittest.TestCase):
    def run_qos(self,before,health=None,owners=(42,42),expected_pid=None):
        process=MagicMock();state=copy.deepcopy(before)
        process.read.side_effect=lambda:copy.deepcopy(state)
        def write(value):state.update(value)
        process.write.side_effect=write
        process.__enter__.return_value=process
        with patch.object(qos,'_health',return_value=HEALTH if health is None else health),patch.object(qos,'confirmed_listener_pid',side_effect=owners),patch.object(qos,'WindowsProcess',return_value=process) as opened:
            result=qos.configure_read_only_web_qos(ROOT,expected_pid=expected_pid,wait_seconds=0)
        return result,process,opened

    def test_only_execution_speed_changes_other_power_flags_preserved(self):
        result,process,_=self.run_qos({'Version':1,'ControlMask':4,'StateMask':4})
        self.assertEqual(result['state'],'HIGH_QOS_SET')
        self.assertEqual(result['before'],{'Version':1,'ControlMask':4,'StateMask':4})
        process.write.assert_called_once_with({'Version':1,'ControlMask':5,'StateMask':4})

    def test_explicit_eco_is_disabled_and_already_high_qos_is_idempotent(self):
        result,process,_=self.run_qos({'Version':1,'ControlMask':1,'StateMask':1})
        self.assertEqual(result['after']['StateMask'],0)
        result,process,_=self.run_qos({'Version':1,'ControlMask':1,'StateMask':0})
        self.assertEqual(result['state'],'ALREADY_HIGH_QOS');process.write.assert_not_called()

    def test_worker_or_non_readonly_or_different_service_never_opens_process(self):
        for change in ({'worker_alive':True},{'read_only':False},{'schema':'another'},{'port':18781},{'ok':False}):
            result,process,opened=self.run_qos({'Version':1,'ControlMask':0,'StateMask':0},health={**HEALTH,**change})
            self.assertEqual(result['state'],'REFUSED_NOT_PAUSED_WEB');opened.assert_not_called()

    def test_unconfirmed_changed_or_different_started_pid_never_writes(self):
        for owners,expected in (((None,),None),((42,),43),((42,43),None)):
            result,process,_=self.run_qos({'Version':1,'ControlMask':0,'StateMask':0},owners=owners,expected_pid=expected)
            self.assertTrue(result['state'].startswith('REFUSED_'));process.write.assert_not_called()

    def test_unavailable_health_is_bounded_and_does_not_mutate(self):
        with patch.object(qos,'_health',side_effect=OSError('offline')),patch.object(qos,'WindowsProcess') as opened:
            result=qos.configure_read_only_web_qos(ROOT,wait_seconds=0)
        self.assertEqual(result['state'],'WEB_NOT_READY');opened.assert_not_called()

    def test_win32_failure_is_reported_without_claiming_success(self):
        with patch.object(qos,'_health',return_value=HEALTH),patch.object(qos,'confirmed_listener_pid',return_value=42),patch.object(qos,'WindowsProcess',side_effect=OSError('secret irrelevant data')):
            result=qos.configure_read_only_web_qos(ROOT,wait_seconds=0)
        self.assertEqual(result['state'],'ERROR');self.assertNotIn('secret',str(result))


class QosStartupTests(unittest.TestCase):
    def test_new_web_pid_is_verified_by_qos_helper_and_audited(self):
        import ensure_view_only as view
        with patch.object(view.supervisor,'ensure_existing_database',return_value=True),patch.object(view.supervisor,'ensure_service',return_value={'state':'STARTED','started_pid':1234}),patch.object(qos,'configure_read_only_web_qos',return_value={'state':'HIGH_QOS_SET','before':{'ControlMask':0}}) as configure,patch.object(view.supervisor,'record_observation') as record:
            self.assertEqual(view.main(),0)
        configure.assert_called_once_with(view.supervisor.ROOT,expected_pid=1234)
        self.assertEqual(record.call_args.args[0]['web_qos']['state'],'HIGH_QOS_SET')

    def test_qos_failure_reports_nonzero_without_restarting_or_enabling_collection(self):
        import ensure_view_only as view
        with patch.object(view.supervisor,'ensure_existing_database',return_value=True),patch.object(view.supervisor,'ensure_service',return_value={'state':'READY','health':HEALTH}) as service,patch.object(qos,'configure_read_only_web_qos',return_value={'state':'ERROR'}),patch.object(view.supervisor,'record_observation') as record:
            self.assertEqual(view.main(),1)
        self.assertEqual(service.call_count,1);self.assertFalse(record.call_args.args[0]['collection_enabled'])



if __name__=='__main__':unittest.main()
