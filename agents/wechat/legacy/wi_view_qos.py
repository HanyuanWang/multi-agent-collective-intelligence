"""Give only the confirmed, paused WeChat web process explicit interactive QoS.

No system power-plan, priority, affinity, worker or database configuration changes.
Microsoft: https://learn.microsoft.com/en-us/windows/win32/api/processthreadsapi/nf-processthreadsapi-setprocessinformation
"""
from __future__ import annotations
import ctypes,json,os,time,urllib.request
from ctypes import wintypes
from pathlib import Path
from wi_service_guard import confirmed_listener_pid

PORT=18780
EXECUTION_SPEED=1
PROCESS_POWER_THROTTLING=4
DOCUMENTATION='https://learn.microsoft.com/en-us/windows/win32/api/processthreadsapi/nf-processthreadsapi-setprocessinformation'


class PowerState(ctypes.Structure):
    _fields_=[('Version',wintypes.DWORD),('ControlMask',wintypes.DWORD),('StateMask',wintypes.DWORD)]


class WindowsProcess:
    def __init__(self,pid):
        self.kernel=ctypes.WinDLL('kernel32',use_last_error=True)
        k=self.kernel
        k.OpenProcess.argtypes=[wintypes.DWORD,wintypes.BOOL,wintypes.DWORD];k.OpenProcess.restype=wintypes.HANDLE
        k.CloseHandle.argtypes=[wintypes.HANDLE];k.CloseHandle.restype=wintypes.BOOL
        k.GetProcessInformation.argtypes=[wintypes.HANDLE,ctypes.c_int,ctypes.c_void_p,wintypes.DWORD]
        k.GetProcessInformation.restype=wintypes.BOOL
        k.SetProcessInformation.argtypes=k.GetProcessInformation.argtypes;k.SetProcessInformation.restype=wintypes.BOOL
        # Query limited information + set information, only for this user's exact web PID.
        self.handle=k.OpenProcess(0x1000|0x0200,False,pid)
        if not self.handle:raise ctypes.WinError(ctypes.get_last_error())

    def __enter__(self):return self
    def __exit__(self,*args):self.kernel.CloseHandle(self.handle)

    def read(self):
        state=PowerState(1,0,0)
        if not self.kernel.GetProcessInformation(self.handle,PROCESS_POWER_THROTTLING,ctypes.byref(state),ctypes.sizeof(state)):
            raise ctypes.WinError(ctypes.get_last_error())
        return {name:getattr(state,name) for name in ('Version','ControlMask','StateMask')}

    def write(self,values):
        state=PowerState(values['Version'],values['ControlMask'],values['StateMask'])
        if not self.kernel.SetProcessInformation(self.handle,PROCESS_POWER_THROTTLING,ctypes.byref(state),ctypes.sizeof(state)):
            raise ctypes.WinError(ctypes.get_last_error())


def _health():
    opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open('http://127.0.0.1:18780/api/health',timeout=2) as response:
        return json.load(response)


def _paused_web(health):
    return (health.get('ok') is True and health.get('schema')=='wechat_intelligence'
        and health.get('port')==PORT and health.get('read_only') is True and health.get('worker_alive') is False)


def configure_read_only_web_qos(root,*,expected_pid=None,wait_seconds=10):
    """Opt out of execution-speed throttling, after endpoint and PID ownership checks.

    PowerThrottling ControlMask=0 means system-managed QoS, not proof that
    effective throttling is off. Explicitly control only EXECUTION_SPEED;
    retain all other bits, and keep the observed state for audit/rollback.
    """
    report={'policy':'CONFIRMED_VIEW_ONLY_WEB_HIGH_QOS','port':PORT,'documentation':DOCUMENTATION}
    if os.name!='nt':return {**report,'state':'UNSUPPORTED_PLATFORM','changed':False}
    try:
        deadline=time.monotonic()+max(0,min(float(wait_seconds),15))
        while True:
            try:health=_health()
            except (OSError,ValueError):health=None
            if health is not None:break
            if time.monotonic()>=deadline:return {**report,'state':'WEB_NOT_READY','changed':False}
            time.sleep(.1)
        if not _paused_web(health):return {**report,'state':'REFUSED_NOT_PAUSED_WEB','changed':False}
        script=Path(root).resolve()/'server.py';pid=confirmed_listener_pid(script,PORT)
        if not pid or (expected_pid is not None and pid!=expected_pid):
            return {**report,'state':'REFUSED_UNCONFIRMED_OWNERSHIP','changed':False}
        report['pid']=pid
        with WindowsProcess(pid) as process:
            # Hold the process handle and revalidate listener ownership before mutation.
            if confirmed_listener_pid(script,PORT)!=pid:
                return {**report,'state':'REFUSED_OWNERSHIP_CHANGED','changed':False}
            before=process.read();report['before']=before
            desired={**before,'ControlMask':before['ControlMask']|EXECUTION_SPEED,
                'StateMask':before['StateMask']&~EXECUTION_SPEED}
            changed=desired!=before
            if changed:process.write(desired)
            after=process.read();report.update(after=after,changed=changed)
            if not after['ControlMask']&EXECUTION_SPEED or after['StateMask']&EXECUTION_SPEED:
                return {**report,'state':'VERIFY_FAILED'}
        return {**report,'state':'HIGH_QOS_SET' if changed else 'ALREADY_HIGH_QOS'}
    except Exception as exc:
        # Report no credentials, environment or arbitrary command lines.
        return {**report,'state':'ERROR','changed':report.get('changed',False),
            'error_type':type(exc).__name__,'winerror':getattr(exc,'winerror',None)}
