"""Behavior tests with synthetic scheduler; no production tasks are touched."""
import importlib.util
import json
from pathlib import Path
import tempfile
import types
import unittest
from unittest.mock import patch

script = Path(__file__).resolve().parents[1] / 'scripts/research_service_control.py'
if not script.is_file():
    script = Path(__file__).with_name('research_service_control.py')
spec = importlib.util.spec_from_file_location('research_service_control', script)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)


class FakeScheduler:
    def __init__(self, root, pythonw):
        self.calls = []
        args = ['"'+str(root/'service.py')+'"',
                '-B "'+str(root/'scripts/run_topic_service.py')+'" discovery',
                '-B "'+str(root/'scripts/run_topic_service.py')+'" index']
        self.tasks = {name: {'name': name, 'execute': str(pythonw), 'arguments': arg,
                            'working_directory': str(root), 'enabled': True, 'state': 4,
                            'xml': '<SYNTHETIC name="'+name+'" />'}
                      for name, arg in zip(mod.TASK_NAMES, args)}
        self.on_stop = None

    def snapshot(self, name):
        return dict(self.tasks[name])

    def enable(self, name, value):
        self.calls.append(('enable', name, value))
        self.tasks[name]['enabled'] = value
        if value and self.tasks[name]['state'] == 1:
            self.tasks[name]['state'] = 3

    def start(self, name):
        self.calls.append(('start', name))
        self.tasks[name]['state'] = 4

    def stop(self, name):
        if self.on_stop:
            self.on_stop()
        self.calls.append(('stop', name))
        self.tasks[name]['state'] = 1


class ControlTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.directory = self.root/'data/service'
        self.directory.mkdir(parents=True)
        self.pythonw = self.root/'pythonw.exe'
        self.scheduler = FakeScheduler(self.root, self.pythonw)
        self.controller = mod.Controller(self.root, self.directory, self.scheduler, self.pythonw)

    def arm(self):
        self.controller.set_mode('running', 'SYNTHETIC explicit opt-in')

    def test_absent_intent_and_maintenance_never_reenable_tasks(self):
        self.scheduler.tasks[mod.MAIN].update(enabled=False, state=1)
        self.assertFalse(self.controller.check()['recovery_enabled'])
        self.controller.set_mode('maintenance', 'SYNTHETIC intentional maintenance')
        self.assertFalse(self.controller.check()['recovery_enabled'])
        self.assertEqual([], self.scheduler.calls)

    def test_only_owned_disabled_and_ready_tasks_recovered_once(self):
        self.arm()
        self.scheduler.tasks[mod.MAIN].update(enabled=False, state=1)
        self.scheduler.tasks[mod.TASK_NAMES[1]].update(state=3)
        self.scheduler.tasks[mod.TASK_NAMES[2]].update(state=2)
        result = self.controller.check()
        self.assertEqual([mod.MAIN, mod.TASK_NAMES[1]], result['actions'])
        self.assertEqual([('enable', mod.MAIN, True), ('start', mod.MAIN), ('start', mod.TASK_NAMES[1])], self.scheduler.calls)
        self.assertEqual([], self.controller.check()['actions'])
        self.assertEqual(3, len(self.scheduler.calls))
        backups = list((self.directory/'guard-evidence').glob('*.xml'))
        self.assertEqual(2, len(backups))
        self.assertTrue(all('SYNTHETIC' in p.read_text('utf-16') for p in backups))
        events = [json.loads(line)['event'] for line in (self.directory/'service-control.jsonl').read_text('utf-8').splitlines()]
        self.assertEqual(2, events.count('task_recovered'))

    def test_mismatched_action_prevents_any_partial_recovery(self):
        self.arm()
        self.scheduler.tasks[mod.MAIN].update(enabled=False, state=1)
        self.scheduler.tasks[mod.TASK_NAMES[2]]['arguments'] = '"some-other-project.py"'
        with self.assertRaisesRegex(ValueError, 'identity differs'):
            self.controller.check()
        self.assertEqual([], self.scheduler.calls)

    def test_wrong_executable_or_directory_is_not_adopted(self):
        self.arm()
        for field in ('execute', 'working_directory'):
            original = self.scheduler.tasks[mod.MAIN][field]
            self.scheduler.tasks[mod.MAIN][field] = str(self.root/'other')
            with self.assertRaisesRegex(ValueError, 'identity differs'):
                self.controller.check()
            self.scheduler.tasks[mod.MAIN][field] = original
        self.assertEqual([], self.scheduler.calls)

    def test_pause_records_maintenance_before_stopping_and_guard_honors_it(self):
        self.arm()
        self.scheduler.on_stop = lambda: self.assertEqual('maintenance', self.controller.intent()['mode'])
        result = self.controller.pause('SYNTHETIC intentional stop')
        self.assertEqual('maintenance', result['mode'])
        self.assertEqual(3, sum(call[0] == 'stop' for call in self.scheduler.calls))
        calls = list(self.scheduler.calls)
        self.controller.check()
        self.assertEqual(calls, self.scheduler.calls)
        resumed = self.controller.resume('SYNTHETIC explicit resume')
        self.assertEqual('running', resumed['mode'])
        self.assertEqual(3, len(resumed['actions']))

    def test_failed_pause_identity_check_still_leaves_maintenance(self):
        self.arm()
        self.scheduler.tasks[mod.MAIN]['arguments'] = 'changed-command'
        with self.assertRaises(ValueError):
            self.controller.pause('SYNTHETIC maintenance')
        self.assertEqual('maintenance', self.controller.intent()['mode'])
        self.assertEqual([], self.scheduler.calls)

    def test_invalid_or_foreign_intent_fails_closed(self):
        for data in ({'schema': 1, 'mode': 'running'},
                     {'schema': 1, 'mode': 'running', 'project_root': str(self.root/'foreign')},
                     {'schema': 1, 'mode': 'invalid', 'project_root': str(self.root)}):
            mod.atomic_json(self.controller.intent_file, data)
            with self.assertRaisesRegex(ValueError, 'desired-state'):
                self.controller.check()
        self.assertEqual([], self.scheduler.calls)

    def test_repeated_failure_is_audited_once_without_hiding_latest_check(self):
        self.controller.record_error(ValueError('SYNTHETIC mismatched task'))
        self.controller.record_error(ValueError('SYNTHETIC mismatched task'))
        lines = (self.directory/'service-control.jsonl').read_text('utf-8').splitlines()
        self.assertEqual(1, len(lines))
        self.assertEqual('ValueError', mod.read_json(self.controller.status_file)['error']['type'])

    def test_control_lock_serializes_pause_and_repair(self):
        with mod.control_lock(self.directory):
            with self.assertRaises(mod.ControlBusy):
                with mod.control_lock(self.directory):
                    self.fail('Concurrent control acquired the same lock')
        with mod.control_lock(self.directory):
            pass

    def process_fixture(self, child_error):
        class NoSuchProcess(Exception):
            pass
        class AccessDenied(Exception):
            pass
        class Process:
            def __init__(self, pid, arguments):
                self.pid = pid
                self.info = {'pid': pid, 'exe': str(self_pythonw), 'cmdline': arguments,
                             'create_time': 1.0}
            def children(self, recursive=False):
                raise (NoSuchProcess if child_error == 'exited' else AccessDenied)('SYNTHETIC host inspection')
        self_pythonw = self.pythonw
        host = Process(1001, [str(self.pythonw), str(self.root/'service.py')])
        topic = Process(1002, [str(self.pythonw), '-B', str(self.root/'scripts/run_topic_service.py'), 'discovery'])
        return types.SimpleNamespace(NoSuchProcess=NoSuchProcess, AccessDenied=AccessDenied,
                                     process_iter=lambda attrs: iter((host, topic))), host, topic

    def test_host_exit_during_owned_process_capture_keeps_other_task_capture(self):
        fake, host, topic = self.process_fixture('exited')
        with patch.dict('sys.modules', {'psutil': fake}):
            captured = mod.capture_owned_processes(self.root, self.pythonw)
        self.assertIn(topic, captured)
        self.assertIn(host, captured)  # A later is_running() prevents PID reuse.

    def test_owned_host_access_denied_is_not_reported_as_successful_capture(self):
        fake, _, _ = self.process_fixture('denied')
        with patch.dict('sys.modules', {'psutil': fake}):
            with self.assertRaises(fake.AccessDenied):
                mod.capture_owned_processes(self.root, self.pythonw)


if __name__ == '__main__':
    unittest.main()
