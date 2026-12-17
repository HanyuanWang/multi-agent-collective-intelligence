"""Install this project's authenticated viewer supervisor as a per-user task."""
import hashlib
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pywintypes
import win32api
import win32com.client

ROOT = Path(__file__).resolve().parents[1]
RUNTIME = Path('D:/ResearchTechnologyIntelligenceAgent-runtime')
NAME = 'ResearchTechnologyIntelligenceShare'
BINARY = RUNTIME / 'tools/cloudflared/2026.10.7/cloudflared-windows-amd64.exe'
SHA256 = '2493dbc168923bb3e59e5e7716f71deced92992eea9acd6e9d74f84ac7751343'


def main():
    with BINARY.open('rb') as source:
        if hashlib.file_digest(source, 'sha256').hexdigest() != SHA256:
            raise RuntimeError('Official tunnel binary differs from approved SHA256')
    if not (RUNTIME / 'private/share-login/auth.json').is_file():
        raise RuntimeError('Provision login before publishing')
    host = ROOT / 'share_host.py'
    pythonw = Path(sys.executable).with_name('pythonw.exe')
    if not host.is_file() or not pythonw.is_file():
        raise RuntimeError('Viewer host or hidden Python executable missing')
    scheduler = win32com.client.Dispatch('Schedule.Service')
    scheduler.Connect()
    folder = scheduler.GetFolder('\\')
    existing = None
    try:
        existing = folder.GetTask(NAME)
    except pywintypes.com_error as exc:
        code = exc.excepinfo[5] if exc.excepinfo and len(exc.excepinfo) > 5 else exc.hresult
        if code not in (-2147024894, -2147024893):
            raise
    expected_arguments = f'"{host}" --cloudflared "{BINARY}"'
    tag = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    if existing:
        if (existing.Definition.Actions.Count != 1 or existing.Definition.Actions.Item(1).Arguments != expected_arguments
+                or Path(existing.Definition.Actions.Item(1).Path).resolve() != pythonw.resolve()
+                or Path(existing.Definition.Actions.Item(1).WorkingDirectory).resolve() != ROOT):
            raise RuntimeError('An unrelated task owns the viewer task name; preserved')
        task = existing
    else:
        definition = scheduler.NewTask(0)
        definition.RegistrationInfo.Description = 'Authenticated read-only research viewer and HTTPS tunnel; management remains loopback-only'
        user = win32api.GetUserNameEx(2)
        definition.Principal.UserId = user
        definition.Principal.LogonType = 3
        definition.Principal.RunLevel = 0
        definition.Settings.Enabled = True
        definition.Settings.ExecutionTimeLimit = 'PT0S'
        definition.Settings.MultipleInstances = 2
        definition.Settings.StartWhenAvailable = True
        definition.Settings.DisallowStartIfOnBatteries = False
        definition.Settings.StopIfGoingOnBatteries = False
        definition.Settings.RestartCount = 3
        definition.Settings.RestartInterval = 'PT1M'
        login = definition.Triggers.Create(9)
        login.UserId = user
        watchdog = definition.Triggers.Create(1)
        watchdog.StartBoundary = (datetime.now() + timedelta(minutes=1)).replace(microsecond=0).isoformat()
        watchdog.Repetition.Interval = 'PT5M'
        action = definition.Actions.Create(0)
        action.Path = str(pythonw)
        action.Arguments = expected_arguments
        action.WorkingDirectory = str(ROOT)
        task = folder.RegisterTaskDefinition(NAME, definition, 2, user, None, 3)
    task.Enabled = True
    task.Run('')
    report = {'task_name': NAME, 'enabled': task.Enabled, 'state': task.State,
              'arguments': expected_arguments, 'cloudflared_sha256': SHA256,
              'execution_time_limit': task.Definition.Settings.ExecutionTimeLimit,
              'created_at': datetime.now(timezone.utc).isoformat(),
              'management_service_preserved': True, 'firewall_or_system_proxy_changed': False}
    target = RUNTIME / 'data/acceptance' / ('share-background-installed-' + tag + '.json')
    target.write_text(json.dumps(report, indent=2), 'utf-8')
    print(json.dumps(dict(report, receipt=str(target))))


if __name__ == '__main__':
    main()
