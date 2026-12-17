"""Preview stopping only this project's viewer; --apply is explicitly required.

Examples:
    python scripts/stop_share_background.py          # inspect, no service changes
    python scripts/stop_share_background.py --apply  # disable viewer task and stop its own processes
    python scripts/install_share_background.py       # explicitly enable/start viewer again

The research API, research workers, PostgreSQL, credentials and URL history are
preserved. A new receipt and exact pre-stop runtime copy are retained on D:.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RUNTIME = Path('D:/ResearchTechnologyIntelligenceAgent-runtime')
NAME = 'ResearchTechnologyIntelligenceShare'
BINARY = RUNTIME / 'tools/cloudflared/2026.10.7/cloudflared-windows-amd64.exe'
BINARY_SHA = '2493dbc168923bb3e59e5e7716f71deced92992eea9acd6e9d74f84ac7751343'
sys.path[:0] = [str(ROOT.parent / '.local-deps'), str(ROOT / '.vendor'), str(ROOT)]
import psutil


def timestamp():
    return datetime.now(timezone.utc).isoformat()


def normalized(path):
    return os.path.normcase(str(Path(path).resolve()))


def pythonw():
    return Path(sys.executable).with_name('pythonw.exe')


def expected_task_arguments():
    return f'"{ROOT / "share_host.py"}" --cloudflared "{BINARY}"'


def validate_task(task):
    if task is None:
        return
    actions = task.Definition.Actions
    if actions.Count != 1:
        raise RuntimeError('Unexpected viewer task action count; task and processes preserved')
    action = actions.Item(1)
    if (normalized(action.Path) != normalized(pythonw()) or
            action.Arguments != expected_task_arguments() or
            normalized(action.WorkingDirectory) != normalized(ROOT)):
        raise RuntimeError('An unrelated task owns the viewer name; task and processes preserved')


def expected_command(role):
    if role == 'host':
        return [str(pythonw()), str(ROOT / 'share_host.py'), '--cloudflared', str(BINARY)]
    if role == 'gateway':
        return [str(pythonw()), str(ROOT / 'run_share.py')]
    if role == 'tunnel':
        return [str(BINARY), 'tunnel', '--no-autoupdate', '--url',
                'http://127.0.0.1:18791', '--protocol', 'http2', '--loglevel', 'info']
    raise RuntimeError('Unknown viewer process role')


def command_matches(actual, expected, role):
    if len(actual) != len(expected):
        return False
    paths = {0, 1, 3} if role == 'host' else {0, 1} if role == 'gateway' else {0}
    return all(normalized(left) == normalized(right) if index in paths else left == right
               for index, (left, right) in enumerate(zip(actual, expected)))


def inspect_process(pid, role, *, parent=None, expected_ctime=None, heartbeat=None, factory=None):
    if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0:
        raise RuntimeError('Invalid viewer PID; processes preserved')
    factory = factory or psutil.Process
    try:
        process = factory(pid)
        with process.oneshot():
            creation = process.create_time()
            actual_parent = process.ppid()
            executable = process.exe()
            arguments = process.cmdline()
        expected = expected_command(role)
        if (expected_ctime is not None and abs(creation - expected_ctime) > 0.001 or
                heartbeat is not None and creation > heartbeat + 2 or
                parent is not None and actual_parent != parent or
                normalized(executable) != normalized(expected[0]) or
                not command_matches(arguments, expected, role)):
            raise RuntimeError('Viewer PID identity changed or mismatched; process preserved')
        return {'role': role, 'pid': pid, 'ppid': actual_parent, 'create_time': creation,
                'exe': executable, 'cmdline': arguments}
    except psutil.NoSuchProcess:
        return None


def validate_binary():
    with BINARY.open('rb') as source:
        if hashlib.file_digest(source, 'sha256').hexdigest() != BINARY_SHA:
            raise RuntimeError('Viewer tunnel binary no longer matches the approved SHA256')


def inspect_runtime(runtime, *, process_factory=None, frozen_host=None):
    if runtime.get('gateway_port') != 18791 or normalized(runtime.get('cloudflared', '')) != normalized(BINARY):
        raise RuntimeError('Unexpected viewer runtime identity; processes preserved')
    heartbeat = datetime.fromisoformat(runtime['heartbeat']).timestamp()
    host_pid = runtime['host_pid']
    host = inspect_process(host_pid, 'host', heartbeat=heartbeat,
                           expected_ctime=frozen_host['create_time'] if frozen_host else None,
                           factory=process_factory)
    children = []
    for role in ('gateway', 'tunnel'):
        pid = runtime.get(role + '_pid')
        if pid is not None:
            child = inspect_process(pid, role, parent=host_pid, heartbeat=heartbeat,
                                    factory=process_factory)
            if child:
                children.append(child)
    if host:
        process = (process_factory or psutil.Process)(host_pid)
        actual_children = {child.pid for child in process.children(recursive=False)}
        if actual_children != {child['pid'] for child in children}:
            raise RuntimeError('Unrecorded or changed viewer children; processes preserved')
        if any(child['create_time'] < host['create_time'] for child in children):
            raise RuntimeError('Viewer child predates host; processes preserved')
    return {'host': host, 'children': children}


def get_task():
    import pywintypes
    import win32com.client
    scheduler = win32com.client.Dispatch('Schedule.Service')
    scheduler.Connect()
    try:
        return scheduler.GetFolder('\\').GetTask(NAME)
    except pywintypes.com_error as exc:
        code = exc.excepinfo[5] if exc.excepinfo and len(exc.excepinfo) > 5 else exc.hresult
        if code not in (-2147024894, -2147024893):
            raise
        return None


def task_snapshot(task):
    return {'exists': task is not None, 'enabled': bool(task.Enabled) if task else False,
            'state': int(task.State) if task else None, 'task_name': NAME}


def terminate_verified(snapshot, actions):
    current = inspect_process(snapshot['pid'], snapshot['role'], parent=snapshot['ppid'],
                              expected_ctime=snapshot['create_time'])
    if current is None:
        actions.append({'role': snapshot['role'], 'pid': snapshot['pid'], 'already_exited': True})
        return
    process = psutil.Process(snapshot['pid'])
    process.terminate()
    try:
        process.wait(timeout=5)
    except psutil.TimeoutExpired:
        # Re-check identity before escalation; never kill a recycled PID.
        if inspect_process(snapshot['pid'], snapshot['role'], parent=snapshot['ppid'],
                           expected_ctime=snapshot['create_time']) is not None:
            process.kill()
            process.wait(timeout=5)
    actions.append({'role': snapshot['role'], 'pid': snapshot['pid'], 'stopped': True})


def apply_stop(task, before, plan):
    validate_task(task)
    enabled_before = bool(task.Enabled) if task else False
    host = plan['host']
    if task is not None and int(task.State) == 4 and host is None:
        raise RuntimeError('Running viewer task lacks a verified host identity; service preserved')
    suspended = False
    mutated_processes = False
    completed = False
    actions = []
    try:
        # Disable the exact verified watchdog first. No unrelated task is touched.
        if task:
            task.Enabled = False
        if host:
            current = inspect_process(host['pid'], 'host', expected_ctime=host['create_time'])
            if current is None:
                raise RuntimeError('Viewer host exited during stop planning; retry the preview')
            psutil.Process(host['pid']).suspend()
            suspended = True
        # Freezing the own host prevents it creating replacement children while
        # we re-read and validate runtime and exact live child identities.
        current_bytes = (RUNTIME / 'share/runtime.json').read_bytes()
        current_runtime = json.loads(current_bytes)
        frozen_plan = inspect_runtime(current_runtime, frozen_host=host)
        if host and (not frozen_plan['host'] or frozen_plan['host']['pid'] != host['pid']):
            raise RuntimeError('Viewer host changed; no children stopped')
        for child in frozen_plan['children']:
            mutated_processes = True
            terminate_verified(child, actions)
        if host:
            mutated_processes = True
            terminate_verified(host, actions)
            suspended = False
        if task and int(task.State) == 4:
            validate_task(task)
            task.Stop(0)
        snapshots = ([host] if host else []) + frozen_plan['children']
        remaining = []
        for snapshot in snapshots:
            found = inspect_process(snapshot['pid'], snapshot['role'], parent=snapshot['ppid'],
                                    expected_ctime=snapshot['create_time'])
            if found:
                remaining.append(found['role'])
        success = not remaining and (task is None or not bool(task.Enabled))
        if not success:
            raise RuntimeError('Viewer stop could not be verified; sharing=false was not written')
        stopped = dict(current_runtime, sharing=False, host_running=False,
                       gateway_running=False, tunnel_running=False,
                       stopped_at=timestamp(), status='stopped_by_user')
        temporary = RUNTIME / 'share/runtime-stop.tmp'
        temporary.write_text(json.dumps(stopped, indent=2), 'utf-8')
        os.replace(temporary, RUNTIME / 'share/runtime.json')
        completed = True
        return {'stopped': True, 'sharing': False, 'actions': actions,
                'task_after': task_snapshot(task), 'remaining_verified_roles': remaining}
    finally:
        if suspended and host:
            if inspect_process(host['pid'], 'host', expected_ctime=host['create_time']):
                psutil.Process(host['pid']).resume()
        # If a guard failed before any process stop, preserve the original
        # scheduler setting rather than leaving a silently disabled live service.
        if not completed and not mutated_processes and task:
            validate_task(task)
            task.Enabled = enabled_before


def parser():
    result = argparse.ArgumentParser(description=__doc__)
    result.add_argument('--apply', action='store_true', help='Actually disable and stop only the verified viewer')
    return result


def main(argv=None):
    arguments = parser().parse_args(argv)
    validate_binary()
    task = get_task()
    validate_task(task)
    source = RUNTIME / 'share/runtime.json'
    if source.stat().st_size > 32768:
        raise RuntimeError('Unexpected viewer runtime file size; service preserved')
    runtime_bytes = source.read_bytes()
    before = json.loads(runtime_bytes)
    plan = inspect_runtime(before)
    tag = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    receipt = RUNTIME / 'data/acceptance' / ('share-stop-' + ('applied-' if arguments.apply else 'preview-') + tag + '.json')
    report = {'created_at': timestamp(), 'dry_run': not arguments.apply,
              'task_before': task_snapshot(task), 'verified_plan': plan,
              'runtime_before_sha256': hashlib.sha256(runtime_bytes).hexdigest(),
              'approved_tunnel_sha256': BINARY_SHA,
              'research_api_workers_and_database_preserved': True,
              'credentials_url_history_and_research_data_preserved': True,
              'no_network_requests': True,
              'restart_command': 'python scripts/install_share_background.py'}
    # Preserve exact original status bytes before any task/process mutation.
    prior = receipt.with_suffix('.runtime-before.json')
    prior.write_bytes(runtime_bytes)
    report['runtime_before_file'] = str(prior)
    report['status'] = 'preview_only'
    receipt.write_text(json.dumps(report, indent=2), 'utf-8')
    if arguments.apply:
        try:
            report.update(apply_stop(task, before, plan))
            report['status'] = 'stopped'
        except Exception as exc:
            report.update(status='stop_failed_or_guard_refused', error_type=type(exc).__name__, error=str(exc))
            receipt.write_text(json.dumps(report, indent=2), 'utf-8')
            raise
    receipt.write_text(json.dumps(report, indent=2), 'utf-8')
    print(json.dumps({'dry_run': not arguments.apply, 'status': report['status'],
                      'receipt': str(receipt), 'would_stop_roles':
                      (['host'] if plan['host'] else []) + [item['role'] for item in plan['children']],
                      'apply_command': 'python scripts/stop_share_background.py --apply',
                      'restart_command': report['restart_command']}))


if __name__ == '__main__':
    main()
