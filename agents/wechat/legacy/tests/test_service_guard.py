"""Startup safety regression tests. No server, collection or database is started."""
import contextlib
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import subprocess
import socket
import errno
import sys
import threading
import unittest
from unittest.mock import patch
import uuid

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
import ensure_running as supervisor
import wi_service_guard as guard


@contextlib.contextmanager
def unlocked(*args,**kwargs):
    yield


class StartupBoundaryTests(unittest.TestCase):
    def setUp(self):
        self.script=ROOT/'acceptance'/('guard-test-'+uuid.uuid4().hex)/'server.py'
        self.args=(self.script,[],self.script.with_suffix('.pid'),'server',18780,'/api/health','wechat_intelligence')

    def check_case(self,health,state=None,error=None,allow_start=True):
        with patch.object(supervisor,'named_guard',unlocked),patch.object(supervisor,'health',return_value=health),\
             patch.object(supervisor,'inspect_service',return_value=state,side_effect=error) as inspect,\
             patch.object(supervisor,'reconcile_pidfile',return_value={'pid_file_status':'UNCONFIRMED'}),\
             patch.object(supervisor,'launch',return_value=99999) as launch:
            result=supervisor.ensure_service(*self.args,allow_start=allow_start)
            return result,launch.call_count,inspect.call_count

    def test_timeout_with_listener_preserves_unknown_service(self):
        result,launched,_=self.check_case(None,{'port_occupied':True,'matching_pids':[],'ownership':'UNKNOWN'})
        self.assertEqual(result['state'],'DEGRADED_EXISTING')
        self.assertEqual(launched,0)

    def test_timeout_before_bind_with_matching_process_never_duplicates(self):
        result,launched,_=self.check_case(None,{'port_occupied':False,'matching_pids':[8228],'ownership':'MATCHED'})
        self.assertEqual(result['state'],'DEGRADED_EXISTING')
        self.assertEqual(result['matching_pids'],[8228])
        self.assertEqual(launched,0)

    def test_inconclusive_process_inspection_blocks_start(self):
        result,launched,_=self.check_case(None,error=guard.ServiceGuardError('Ownership unavailable'))
        self.assertEqual(result['state'],'START_BLOCKED')
        self.assertEqual(launched,0)

    def test_unknown_healthy_port_is_not_replaced(self):
        result,launched,inspected=self.check_case({'ok':True,'schema':'other_project'})
        self.assertEqual(result['state'],'OCCUPIED_UNKNOWN')
        self.assertEqual((launched,inspected),(0,0))

    def test_healthy_expected_service_is_preserved(self):
        result,launched,inspected=self.check_case({'ok':True,'schema':'wechat_intelligence'})
        self.assertEqual(result['state'],'READY')
        self.assertEqual((launched,inspected),(0,0))

    def test_unready_database_does_not_start_another_server(self):
        result,launched,_=self.check_case(None,{'port_occupied':False,'matching_pids':[],'ownership':'UNKNOWN'},allow_start=False)
        self.assertEqual(result['state'],'BLOCKED_DATABASE')
        self.assertEqual(launched,0)

    def test_only_confirmed_absence_allows_launch(self):
        result,launched,_=self.check_case(None,{'port_occupied':False,'matching_pids':[],'ownership':'UNKNOWN'})
        self.assertEqual(result['state'],'STARTED')
        self.assertEqual(launched,1)

    @unittest.skipUnless(os.name=='nt','Windows named admission mutex')
    def test_concurrent_launcher_check_spawn_boundary_is_serialized(self):
        created=[]
        ready=threading.Barrier(2)
        def inspect(*args,**kwargs):
            return {'port_occupied':False,'matching_pids':created[:],'ownership':'MATCHED' if created else 'UNKNOWN'}
        def launch(*args,**kwargs):
            created.append(99999)
            return 99999
        def run():
            ready.wait(timeout=3)
            return supervisor.ensure_service(*self.args)
        with patch.object(supervisor,'health',return_value=None),patch.object(supervisor,'inspect_service',side_effect=inspect),\
             patch.object(supervisor,'reconcile_pidfile',return_value={'pid_file_status':'UNCONFIRMED'}),\
             patch.object(supervisor,'launch',side_effect=launch),ThreadPoolExecutor(max_workers=2) as pool:
            first=pool.submit(run)
            second=pool.submit(run)
            results=[first.result(timeout=5),second.result(timeout=5)]
        self.assertEqual(created,[99999])
        self.assertEqual(sorted(r['state'] for r in results),['DEGRADED_EXISTING','STARTED'])

    @unittest.skipUnless(os.name=='nt','Windows command-line and path canonicalization')
    def test_exact_script_matching_and_python_flags(self):
        command=subprocess.list2cmdline([sys.executable,'-X','utf8','-B',str(self.script)])
        self.assertTrue(guard._process_match(command,self.script))
        self.assertFalse(guard._process_match(subprocess.list2cmdline([sys.executable,'-c',str(self.script)]),self.script))
        self.assertFalse(guard._process_match(subprocess.list2cmdline([sys.executable,str(self.script)+'-other']),self.script))
        self.assertFalse(guard._process_match(subprocess.list2cmdline([sys.executable,str(ROOT/'other.py'),str(self.script)]),self.script))

    @unittest.skipUnless(os.name=='nt','Windows process ambiguity preservation')
    def test_relative_script_is_not_assumed_to_belong_to_this_project(self):
        with self.assertRaises(guard.ServiceGuardError):
            guard._process_match(subprocess.list2cmdline([sys.executable,'server.py']),self.script)

    def test_service_lifetime_blocks_before_database_initialization(self):
        with patch.object(guard,'named_guard',unlocked),patch.object(guard,'inspect_service',return_value={'port_occupied':False,'matching_pids':[8228]}) as inspect:
            initialized=False
            with self.assertRaises(guard.ServiceAlreadyRunning):
                with guard.service_instance(self.script,18780):
                    initialized=True
            self.assertFalse(initialized)
            self.assertEqual(inspect.call_args.kwargs['exclude_pid'],os.getpid())

    @unittest.skipUnless(os.name=='nt','Windows OS mutex lifecycle')
    def test_real_cross_process_mutex_blocks_and_recovers_after_owner_exit(self):
        # This helper owns only an isolated test mutex; it never starts a service.
        purpose='test-'+uuid.uuid4().hex
        code="""import os,sys,time
sys.path.insert(0,sys.argv[1])
from wi_service_guard import named_guard
with named_guard(sys.argv[2],18780,sys.argv[3]):
 print('locked',flush=True)
 time.sleep(0.5)
 os._exit(0)
"""
        helper=subprocess.Popen([sys.executable,'-B','-c',code,str(ROOT),str(self.script),purpose],
            stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,creationflags=subprocess.CREATE_NO_WINDOW)
        try:
            self.assertEqual(helper.stdout.readline().strip(),'locked')
            with self.assertRaises(guard.ServiceAlreadyRunning):
                with guard.named_guard(self.script,18780,purpose):
                    self.fail('A second process acquired the held mutex')
            self.assertEqual(helper.wait(timeout=5),0)
            with guard.named_guard(self.script,18780,purpose):
                pass
        finally:
            helper.stdout.close()
            helper.stderr.close()

    @unittest.skipUnless(os.name=='nt','Windows ownership confirmation')
    def test_pid_repair_requires_one_exact_process_that_owns_the_port(self):
        command=subprocess.list2cmdline([sys.executable,str(self.script)])
        snapshots=[
            ({'listener_pids':[8228],'processes':[{'ProcessId':8228,'CommandLine':command}]},8228),
            ({'listener_pids':[17392],'processes':[{'ProcessId':8228,'CommandLine':command}]},None),
            ({'listener_pids':[8228],'processes':[{'ProcessId':8228,'CommandLine':command},{'ProcessId':17392,'CommandLine':command}]},None),
            ({'listener_pids':[8228,17392],'processes':[{'ProcessId':8228,'CommandLine':command}]},None),
            ({'listener_pids':[],'processes':[{'ProcessId':8228,'CommandLine':command}]},None),
            ({'listener_pids':[8228],'processes':[{'ProcessId':8228,'CommandLine':subprocess.list2cmdline([sys.executable,str(ROOT/'other.py')])}]},None),
        ]
        for snapshot,expected in snapshots:
            with self.subTest(snapshot=snapshot),patch.object(guard,'_listener_process_snapshot',return_value=snapshot):
                self.assertEqual(guard.confirmed_listener_pid(self.script,18780),expected)

    def test_confirmed_stale_pid_is_atomically_replaced(self):
        pidfile=self.script.with_suffix('.pid')
        with patch.object(supervisor,'confirmed_listener_pid',return_value=8228),\
             patch.object(Path,'exists',return_value=True),patch.object(Path,'read_text',return_value='18608'),\
             patch.object(Path,'write_text') as write,patch.object(supervisor.os,'replace') as replace:
            result=supervisor.reconcile_pidfile(self.script,18780,pidfile)
        self.assertEqual(result,{'pid_file_status':'REPAIRED','confirmed_listener_pid':8228})
        write.assert_called_once_with('8228',encoding='ascii')
        self.assertEqual(replace.call_args.args[1],pidfile)
        self.assertNotEqual(replace.call_args.args[0],pidfile)

    def test_unconfirmed_owner_or_probe_error_never_overwrites_pid(self):
        for error in (None,guard.ServiceGuardError('Unavailable')):
            with self.subTest(error=error),patch.object(supervisor,'confirmed_listener_pid',return_value=None,side_effect=error),\
                 patch.object(Path,'write_text') as write,patch.object(supervisor.os,'replace') as replace:
                result=supervisor.reconcile_pidfile(self.script,18780,self.script.with_suffix('.pid'))
                self.assertEqual(result['pid_file_status'],'UNCONFIRMED')
                write.assert_not_called()
                replace.assert_not_called()

    def test_already_correct_pid_does_not_rewrite(self):
        with patch.object(supervisor,'confirmed_listener_pid',return_value=8228),\
             patch.object(Path,'exists',return_value=True),patch.object(Path,'read_text',return_value='8228'),\
             patch.object(Path,'write_text') as write,patch.object(supervisor.os,'replace') as replace:
            result=supervisor.reconcile_pidfile(self.script,18780,self.script.with_suffix('.pid'))
        self.assertEqual(result['pid_file_status'],'CONFIRMED')
        write.assert_not_called()
        replace.assert_not_called()

    def test_health_success_and_degraded_both_reconcile_confirmed_owner(self):
        for service in ({'ok':True,'schema':'wechat_intelligence'},None):
            with self.subTest(service=service),patch.object(supervisor,'named_guard',unlocked),\
                 patch.object(supervisor,'health',return_value=service),\
                 patch.object(supervisor,'inspect_service',return_value={'port_occupied':True,'matching_pids':[8228],'ownership':'MATCHED'}),\
                 patch.object(supervisor,'reconcile_pidfile',return_value={'pid_file_status':'REPAIRED','confirmed_listener_pid':8228}) as reconcile,\
                 patch.object(supervisor,'launch') as launch:
                result=supervisor.ensure_service(*self.args)
                self.assertEqual(result['pid_file_status'],'REPAIRED')
                reconcile.assert_called_once_with(self.script,18780,self.script.with_suffix('.pid'))
                launch.assert_not_called()

    @unittest.skipUnless(os.name=='nt','Windows exclusive bind probe')
    def test_real_free_port_is_available_without_connect_timeout(self):
        with socket.socket(socket.AF_INET,socket.SOCK_STREAM) as reservation:
            reservation.bind(('127.0.0.1',0))
            port=reservation.getsockname()[1]
        self.assertFalse(guard.port_occupied(port))
        # Probe closed its socket: a second real exclusive bind can own the port.
        with socket.socket(socket.AF_INET,socket.SOCK_STREAM) as reservation:
            reservation.setsockopt(socket.SOL_SOCKET,socket.SO_EXCLUSIVEADDRUSE,1)
            reservation.bind(('127.0.0.1',port))

    @unittest.skipUnless(os.name=='nt','Windows exclusive bind probe')
    def test_real_listening_port_is_preserved(self):
        with socket.socket(socket.AF_INET,socket.SOCK_STREAM) as listener:
            listener.bind(('127.0.0.1',0))
            listener.listen(1)
            self.assertTrue(guard.port_occupied(listener.getsockname()[1]))

    @unittest.skipUnless(os.name=='nt','Windows exclusive bind probe')
    def test_real_reserved_non_listening_port_is_preserved(self):
        with socket.socket(socket.AF_INET,socket.SOCK_STREAM) as reservation:
            reservation.bind(('127.0.0.1',0))
            self.assertTrue(guard.port_occupied(reservation.getsockname()[1]))

    def test_port_permission_error_is_not_misreported_as_free(self):
        with patch.object(guard.socket,'socket') as factory:
            factory.return_value.__enter__.return_value.bind.side_effect=OSError(errno.EACCES,'Denied')
            with self.assertRaises(guard.ServiceGuardError):
                guard.port_occupied(18780)


if __name__=='__main__':
    unittest.main()
