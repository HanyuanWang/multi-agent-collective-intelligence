"""Isolated stop-command guard tests. Never stop any actual process or task."""
import importlib.util
import io
import json
import tempfile
import unittest
from contextlib import nullcontext, redirect_stdout
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

SPEC = importlib.util.spec_from_file_location('rt_share_shutdown_guard',
    Path(__file__).resolve().parents[1] / 'scripts/stop_share_background.py')
shutdown = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(shutdown)


class ShareShutdownGuards(unittest.TestCase):
    def task(self):
        action = SimpleNamespace(Path=str(shutdown.pythonw()),
            Arguments=shutdown.expected_task_arguments(), WorkingDirectory=str(shutdown.ROOT))
        actions = SimpleNamespace(Count=1, Item=lambda _: action)
        return SimpleNamespace(Definition=SimpleNamespace(Actions=actions), Enabled=True, State=4), action

    def process(self, role='gateway', pid=200, parent=100, creation=1000):
        process = Mock()
        process.pid = pid
        process.oneshot.return_value = nullcontext()
        process.create_time.return_value = creation
        process.ppid.return_value = parent
        command = shutdown.expected_command(role)
        process.exe.return_value = command[0]
        process.cmdline.return_value = command
        process.children.return_value = []
        return process

    def test_default_is_preview_and_apply_must_be_explicit(self):
        self.assertFalse(shutdown.parser().parse_args([]).apply)
        self.assertTrue(shutdown.parser().parse_args(['--apply']).apply)

    def test_task_guard_rejects_unrelated_action_path_arguments_or_directory(self):
        for field, value in [('Path', 'C:/unrelated/pythonw.exe'),
                             ('Arguments', '--unrelated-task'),
                             ('WorkingDirectory', 'D:/other-project')]:
            with self.subTest(field=field):
                task, action = self.task()
                setattr(action, field, value)
                with self.assertRaises(RuntimeError):
                    shutdown.validate_task(task)
                self.assertTrue(task.Enabled)
        task, _ = self.task()
        task.Definition.Actions.Count = 2
        with self.assertRaises(RuntimeError):
            shutdown.validate_task(task)

    def test_verified_task_action_is_accepted_without_mutation(self):
        task, _ = self.task()
        shutdown.validate_task(task)
        self.assertTrue(task.Enabled)
        self.assertEqual(task.State, 4)

    def test_pid_reuse_parent_and_script_guards_preserve_process(self):
        for changes in ({'creation': 1001}, {'parent': 101}, {'command': ['pythonw.exe', 'other.py']},
                        {'executable': 'D:/other/pythonw.exe'}):
            with self.subTest(changes=changes):
                process = self.process(creation=changes.get('creation', 1000), parent=changes.get('parent', 100))
                if 'command' in changes:
                    process.cmdline.return_value = changes['command']
                if 'executable' in changes:
                    process.exe.return_value = changes['executable']
                with self.assertRaises(RuntimeError):
                    shutdown.inspect_process(200, 'gateway', parent=100, expected_ctime=1000,
                                             factory=lambda _: process)
                process.terminate.assert_not_called()
                process.kill.assert_not_called()
                process.suspend.assert_not_called()

    def test_exact_process_snapshot_contains_creation_time_and_no_action(self):
        process = self.process()
        snapshot = shutdown.inspect_process(200, 'gateway', parent=100, expected_ctime=1000,
                                            factory=lambda _: process)
        self.assertEqual(snapshot['create_time'], 1000)
        self.assertEqual(snapshot['ppid'], 100)
        self.assertEqual(snapshot['role'], 'gateway')
        process.terminate.assert_not_called()

    def test_runtime_older_than_process_creation_is_not_reused(self):
        process = self.process(creation=1005)
        with self.assertRaises(RuntimeError):
            shutdown.inspect_process(200, 'gateway', parent=100, heartbeat=1000,
                                     factory=lambda _: process)

    def test_unrecorded_child_blocks_entire_stop_plan(self):
        host = self.process('host', 100, 99, 900)
        gateway = self.process('gateway', 200, 100)
        tunnel = self.process('tunnel', 300, 100)
        host.children.return_value = [gateway, tunnel, SimpleNamespace(pid=400)]
        processes = {100: host, 200: gateway, 300: tunnel}
        runtime = {'gateway_port': 18791, 'cloudflared': str(shutdown.BINARY),
                   'heartbeat': datetime.fromtimestamp(1010, timezone.utc).isoformat(),
                   'host_pid': 100, 'gateway_pid': 200, 'tunnel_pid': 300}
        with self.assertRaises(RuntimeError):
            shutdown.inspect_runtime(runtime, process_factory=processes.__getitem__)
        for process in processes.values():
            process.terminate.assert_not_called()

    def test_running_task_with_unknown_host_is_never_stopped(self):
        task, _ = self.task()
        with self.assertRaises(RuntimeError):
            shutdown.apply_stop(task, {}, {'host': None, 'children': []})
        self.assertTrue(task.Enabled)

    def test_main_default_only_writes_receipt_and_exact_status_backup(self):
        with tempfile.TemporaryDirectory(prefix='rt-share-stop-test-') as directory:
            runtime = Path(directory)
            (runtime / 'share').mkdir()
            (runtime / 'data/acceptance').mkdir(parents=True)
            original = b'{"test-fixture":"unchanged status bytes"}\n'
            (runtime / 'share/runtime.json').write_bytes(original)
            with patch.object(shutdown, 'RUNTIME', runtime), patch.object(shutdown, 'validate_binary'), \
                    patch.object(shutdown, 'get_task', return_value=None), \
                    patch.object(shutdown, 'inspect_runtime', return_value={'host': None, 'children': []}), \
                    patch.object(shutdown, 'apply_stop') as apply, redirect_stdout(io.StringIO()):
                shutdown.main([])
            apply.assert_not_called()
            self.assertEqual((runtime / 'share/runtime.json').read_bytes(), original)
            receipts = list((runtime / 'data/acceptance').glob('share-stop-preview-*.json'))
            reports = [json.loads(path.read_text('utf-8')) for path in receipts if not path.name.endswith('.runtime-before.json')]
            self.assertEqual(len(reports), 1)
            self.assertTrue(reports[0]['dry_run'])
            self.assertEqual(reports[0]['status'], 'preview_only')
            self.assertEqual(Path(reports[0]['runtime_before_file']).read_bytes(), original)

    def test_already_exited_mock_service_keeps_watchdog_disabled(self):
        # Only a plain Python task fixture is modified; no real task/process is used.
        task, _ = self.task()
        task.State = 3
        with tempfile.TemporaryDirectory(prefix='rt-share-offline-stop-test-') as directory:
            runtime = Path(directory)
            (runtime / 'share').mkdir()
            (runtime / 'share/runtime.json').write_text('{"fixture":"already offline"}', 'utf-8')
            with patch.object(shutdown, 'RUNTIME', runtime), \
                    patch.object(shutdown, 'inspect_runtime', return_value={'host': None, 'children': []}), \
                    patch.object(shutdown, 'terminate_verified') as terminate:
                result = shutdown.apply_stop(task, {}, {'host': None, 'children': []})
            self.assertTrue(result['stopped'])
            self.assertFalse(task.Enabled)
            self.assertFalse(json.loads((runtime / 'share/runtime.json').read_text('utf-8'))['sharing'])
            terminate.assert_not_called()


if __name__ == '__main__':
    unittest.main()
