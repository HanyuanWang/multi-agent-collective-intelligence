"""Explicit, auditable current-user recovery for this research project's tasks.

install registers the one-minute guard, but does not opt in to recovery.
resume opts in; pause writes maintenance before stopping owned tasks/processes.
check never acts when intent is missing/maintenance, and never controls sharing,
PostgreSQL, or another project's tasks. Use pause for intentional maintenance.
"""
import argparse
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import sys
import uuid

ROOT = Path(__file__).resolve().parents[1]
GUARD = 'ResearchTechnologyServiceGuard'
MAIN = 'ResearchTechnologyIntelligenceAgent'
TASK_NAMES = (MAIN, 'ResearchTechnologyTopicDiscovery', 'ResearchTechnologyTopicIndex')


def now():
    return datetime.now(timezone.utc).isoformat()


def canonical(path):
    return os.path.normcase(str(Path(path).resolve()))


def atomic_json(path, value):
    temporary = path.with_name(path.name + '.' + uuid.uuid4().hex + '.tmp')
    with temporary.open('x', encoding='utf-8') as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temporary, path)


def read_json(path, fallback=None):
    if not path.exists():
        return fallback
    return json.loads(path.read_text('utf-8'))


class ControlBusy(RuntimeError):
    pass


@contextmanager
def control_lock(directory):
    directory.mkdir(parents=True, exist_ok=True)
    with (directory / 'service-control.lock').open('a+b') as lock:
        lock.seek(0, 2)
        if not lock.tell():
            lock.write(b'0'); lock.flush()
        lock.seek(0)
        try:
            if os.name == 'nt':
                import msvcrt
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise ControlBusy('Another research service control operation is active') from exc
        try:
            yield
        finally:
            if os.name == 'nt':
                lock.seek(0); msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(lock.fileno(), fcntl.LOCK_UN)


class Scheduler:
    def __init__(self):
        import win32com.client
        self.service = win32com.client.Dispatch('Schedule.Service')
        self.service.Connect()
        self.folder = self.service.GetFolder('\\')

    def task(self, name):
        return self.folder.GetTask(name)

    def snapshot(self, name):
        task = self.task(name)
        actions = task.Definition.Actions
        if actions.Count != 1 or actions.Item(1).Type != 0:
            raise ValueError('Unexpected action count/type: ' + name)
        action = actions.Item(1)
        return {'name': name, 'execute': action.Path, 'arguments': action.Arguments,
                'working_directory': action.WorkingDirectory, 'enabled': bool(task.Enabled),
                'state': int(task.State), 'xml': task.Xml}

    def enable(self, name, value):
        self.task(name).Enabled = bool(value)

    def start(self, name):
        self.task(name).Run('')

    def stop(self, name):
        self.task(name).Stop(0)


class Controller:
    def __init__(self, root, directory, scheduler, pythonw, process_capture=None):
        self.root = Path(root).resolve()
        self.directory = Path(directory)
        self.scheduler = scheduler
        self.pythonw = str(Path(pythonw).resolve())
        self.process_capture = process_capture or (lambda: [])
        self.intent_file = self.directory / 'desired-state.json'
        self.status_file = self.directory / 'guard-status.json'
        self.expected = {
            MAIN: '"' + str(self.root / 'service.py') + '"',
            TASK_NAMES[1]: '-B "' + str(self.root / 'scripts/run_topic_service.py') + '" discovery',
            TASK_NAMES[2]: '-B "' + str(self.root / 'scripts/run_topic_service.py') + '" index',
        }

    def intent(self):
        value = read_json(self.intent_file)
        if value is None:
            return {'mode': 'unconfigured'}
        if (value.get('schema') != 1 or not isinstance(value.get('project_root'), str)
                or not value['project_root'] or canonical(value['project_root']) != canonical(self.root)
                or value.get('mode') not in ('running', 'maintenance')):
            raise ValueError('Invalid research desired-state; no recovery performed')
        return value

    def validate(self):
        snapshots = [self.scheduler.snapshot(name) for name in TASK_NAMES]
        for task in snapshots:
            self.validate_task(task)
        return snapshots

    def validate_task(self, task):
        if (canonical(task['execute']) != canonical(self.pythonw)
                or task['arguments'] != self.expected[task['name']]
                or canonical(task['working_directory']) != canonical(self.root)):
            raise ValueError('Task identity differs; preserved: ' + task['name'])

    def audit(self, event, **fields):
        self.directory.mkdir(parents=True, exist_ok=True)
        with (self.directory / 'service-control.jsonl').open('a', encoding='utf-8') as stream:
            stream.write(json.dumps({'at': now(), 'event': event, **fields}, ensure_ascii=False) + '\n')

    def save_xml(self, task):
        directory = self.directory / 'guard-evidence'
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / (datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S') + '-' + uuid.uuid4().hex[:8] + '-' + task['name'] + '.xml')
        # Task Scheduler XML declares UTF-16; keep its declaration and bytes in
        # agreement so the saved original can be imported directly if needed.
        with path.open('x', encoding='utf-16') as stream:
            stream.write(task['xml'])
        return str(path)

    def check(self):
        intent = self.intent()
        if intent['mode'] != 'running':
            result = {'checked_at': now(), 'mode': intent['mode'], 'actions': [], 'recovery_enabled': False}
            atomic_json(self.status_file, result)
            return result
        # Validate all three before changing any task, to avoid partial takeover.
        snapshots = self.validate()
        actions = []
        for original in snapshots:
            name = original['name']
            original = self.scheduler.snapshot(name)
            self.validate_task(original)
            if original['enabled'] and original['state'] in (2, 4):
                continue  # Queued/running must never be started twice.
            if original['enabled'] and original['state'] != 3:
                raise ValueError('Unexpected scheduler state; preserved: ' + name)
            backup = self.save_xml(original)
            self.audit('task_recovery_requested', task=name, before_enabled=original['enabled'],
                       before_state=original['state'], definition_backup=backup,
                       reason='persisted_running_intent', intent_updated_at=intent.get('updated_at'))
            if not original['enabled']:
                self.scheduler.enable(name, True)
            # Recheck after enabling: the scheduler may already have queued it.
            current = self.scheduler.snapshot(name)
            self.validate_task(current)
            if current['state'] not in (2, 4):
                self.scheduler.start(name)
            actions.append(name)
            self.audit('task_recovered', task=name)
        result = {'checked_at': now(), 'mode': 'running', 'actions': actions, 'recovery_enabled': True,
                  'tasks': [{key: value for key, value in t.items() if key != 'xml'}
                            for t in (self.scheduler.snapshot(name) for name in TASK_NAMES)]}
        atomic_json(self.status_file, result)
        return result

    def set_mode(self, mode, reason):
        prior = self.intent()
        value = {'schema': 1, 'project_root': str(self.root), 'mode': mode,
                 'updated_at': now(), 'reason': reason}
        atomic_json(self.intent_file, value)
        self.audit('desired_state_changed', before=prior, after=value)

    def resume(self, reason):
        self.validate()
        self.set_mode('running', reason)
        return self.check()

    def pause(self, reason):
        # Persist maintenance first, including if a later identity check fails.
        self.set_mode('maintenance', reason)
        snapshots = self.validate()
        owned_processes = self.process_capture()
        for task in snapshots:
            task = self.scheduler.snapshot(task['name'])
            self.validate_task(task)
            backup = self.save_xml(task)
            self.audit('task_pause_requested', task=task['name'], definition_backup=backup)
            self.scheduler.enable(task['name'], False)
            if task['state'] in (2, 4):
                self.scheduler.stop(task['name'])
        stopped = []
        for process in owned_processes:
            # psutil process objects retain create_time, so PID reuse is rejected.
            try:
                if process.is_running():
                    process.terminate()
                    stopped.append(process.pid)
            except Exception as exc:
                if type(exc).__name__ != 'NoSuchProcess':
                    self.audit('owned_process_stop_error', pid=process.pid, error_type=type(exc).__name__)
                    raise
        self.audit('maintenance_enabled', terminated_owned_pids=stopped)
        return self.check()

    def record_error(self, exc):
        detail = {'type': type(exc).__name__, 'message': str(exc)[:500]}
        signature = hashlib.sha256(json.dumps(detail, sort_keys=True).encode()).hexdigest()
        try:
            previous = read_json(self.status_file, {})
        except (ValueError, OSError):
            previous = {}
        if previous.get('error_signature') != signature:
            self.audit('control_error', **detail)
        atomic_json(self.status_file, {'checked_at': now(), 'error': detail, 'error_signature': signature})


def capture_owned_processes(root, pythonw):
    """Capture only exact project commands before pausing; never name-wide kill."""
    import psutil
    allowed = {str(root / 'service.py'): [],
               str(root / 'scripts/run_topic_service.py'): ['discovery', 'index']}
    hosts = []
    captured = {}
    for process in psutil.process_iter(['pid', 'exe', 'cmdline', 'create_time']):
        try:
            args = process.info['cmdline'] or []
            if not process.info['exe'] or canonical(process.info['exe']) != canonical(pythonw):
                continue
            if len(args) == 2 and args[1] in allowed and not allowed[args[1]]:
                hosts.append(process); captured[process.pid] = process
            elif len(args) == 4 and args[1] == '-B' and args[2] in allowed and args[3] in allowed[args[2]]:
                captured[process.pid] = process
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    python = str(Path(pythonw).with_name('python.exe'))
    for host in hosts:
        try:
            children = host.children(recursive=False)
        except psutil.NoSuchProcess:
            # A host may finish between enumeration and child inspection. Its
            # absence must not prevent maintenance from stopping other tasks.
            continue
        # AccessDenied remains an explicit error, never a silently complete pause.
        for process in children:
            try:
                args = process.cmdline()
                if canonical(process.exe()) == canonical(python) and len(args) >= 2 and args[1] in (str(root/'run.py'), str(root/'stage_worker.py')):
                    process.create_time()
                    captured[process.pid] = process
            except psutil.NoSuchProcess:
                continue
    return list(captured.values())


def install_guard(root, scheduler, pythonw, directory):
    import pywintypes
    import win32api
    command = '-B "' + str(root / 'scripts/research_service_control.py') + '" check'
    try:
        task = scheduler.snapshot(GUARD)
    except pywintypes.com_error as exc:
        code = exc.excepinfo[5] if exc.excepinfo and len(exc.excepinfo) > 5 else exc.hresult
        if code not in (-2147024894, -2147024893):
            raise
        task = None
    controller = Controller(root, directory, scheduler, pythonw)
    if task:
        if (canonical(task['execute']) != canonical(pythonw) or task['arguments'] != command
                or canonical(task['working_directory']) != canonical(root)):
            raise ValueError('Unrelated task uses guard name; preserved')
        if not task['enabled']:
            controller.save_xml(task)
            scheduler.enable(GUARD, True)
        return {'guard': GUARD, 'existing': True, 'intent_unchanged': True}
    definition = scheduler.service.NewTask(0)
    user = win32api.GetUserNameEx(2)
    definition.RegistrationInfo.Description = 'Research service recovery only when desired-state.json explicitly requests running; pause through research_service_control.py pause'
    definition.Principal.UserId = user
    definition.Principal.LogonType = 3
    definition.Principal.RunLevel = 0
    settings = definition.Settings
    settings.Enabled = True; settings.ExecutionTimeLimit = 'PT1M'; settings.MultipleInstances = 2
    settings.StartWhenAvailable = True; settings.DisallowStartIfOnBatteries = False; settings.StopIfGoingOnBatteries = False
    settings.RestartCount = 3; settings.RestartInterval = 'PT1M'
    logon = definition.Triggers.Create(9); logon.UserId = user
    trigger = definition.Triggers.Create(1)
    trigger.StartBoundary = (datetime.now() + timedelta(minutes=1)).replace(microsecond=0).isoformat()
    trigger.Repetition.Interval = 'PT1M'
    action = definition.Actions.Create(0)
    action.Path = pythonw; action.Arguments = command; action.WorkingDirectory = str(root)
    scheduler.folder.RegisterTaskDefinition(GUARD, definition, 2, user, None, 3)
    controller.audit('guard_installed', task=GUARD, check_interval_seconds=60)
    return {'guard': GUARD, 'existing': False, 'intent_unchanged': True}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=('install', 'check', 'status', 'pause', 'resume'))
    parser.add_argument('--reason', default='explicit_research_service_control')
    args = parser.parse_args()
    sys.path[:0] = [str(ROOT.parent / '.local-deps'), str(ROOT / '.vendor')]
    scheduler = Scheduler()
    directory = ROOT / 'data/service'
    pythonw = str(Path(sys.executable).with_name('pythonw.exe'))
    controller = Controller(ROOT, directory, scheduler, pythonw,
                            lambda: capture_owned_processes(ROOT, pythonw))
    if args.command == 'status':
        print(json.dumps({'intent': controller.intent(), 'guard': read_json(controller.status_file),
                          'tasks': [{k:v for k,v in task.items() if k != 'xml'} for task in controller.validate()]}, ensure_ascii=False))
        return
    try:
        with control_lock(directory):
            try:
                if args.command == 'install':
                    result = install_guard(ROOT, scheduler, pythonw, directory)
                elif args.command in ('pause', 'resume'):
                    result = getattr(controller, args.command)(args.reason)
                else:
                    result = controller.check()
            except Exception as exc:
                controller.record_error(exc)
                raise
        print(json.dumps(result, ensure_ascii=False))
    except ControlBusy as exc:
        if args.command != 'check':
            raise
        print(json.dumps({'state': 'busy', 'message': str(exc)}))


if __name__ == '__main__':
    main()
