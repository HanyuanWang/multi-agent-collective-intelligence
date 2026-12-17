"""Register a current-user Task Scheduler host using the native COM API.

Does not change PowerShell execution policy, request credentials, or replace an
unrelated task. pywin32 is a deployment-only Windows dependency already installed.
"""
import json
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pywintypes
import win32api
import win32com.client

ROOT = Path(__file__).resolve().parents[1]
NAME = 'ResearchTechnologyIntelligenceAgent'


def main():
    service_file = str(ROOT / 'service.py')
    pythonw = str(Path(sys.executable).with_name('pythonw.exe'))
    if not Path(pythonw).is_file():
        raise RuntimeError('pythonw.exe missing')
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
    if existing:
        actions = existing.Definition.Actions
        if (actions.Count != 1 or actions.Item(1).Type != 0
                or actions.Item(1).Arguments != '"' + service_file + '"'
                or Path(actions.Item(1).Path).resolve() != Path(pythonw).resolve()
                or Path(actions.Item(1).WorkingDirectory).resolve() != ROOT):
            raise RuntimeError('An unrelated task owns this name; preserved')
        task = existing
        task.Enabled = True
    else:
        definition = scheduler.NewTask(0)
        definition.RegistrationInfo.Description = 'Independent read-only research monitoring API + persistent worker; no LLM calls or research-code execution'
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
        logon = definition.Triggers.Create(9)
        logon.UserId = user
        timer = definition.Triggers.Create(1)
        timer.StartBoundary = (datetime.now() + timedelta(minutes=1)).replace(microsecond=0).isoformat()
        timer.Repetition.Interval = 'PT5M'
        action = definition.Actions.Create(0)
        action.Path = pythonw
        action.Arguments = '"' + service_file + '"'
        action.WorkingDirectory = str(ROOT)
        task = folder.RegisterTaskDefinition(NAME, definition, 2, user, None, 3)
    task.Run('')
    result = {'task_name': NAME, 'state': task.State, 'execute': pythonw,
              'arguments': task.Definition.Actions.Item(1).Arguments,
              'execution_policy_changed': False, 'logon_type': 'interactive_current_user',
              'limitation': 'Runs while this Windows user session is logged in; sleep/offline stops production'}
    print(json.dumps(result, ensure_ascii=False))


if __name__ == '__main__':
    main()
