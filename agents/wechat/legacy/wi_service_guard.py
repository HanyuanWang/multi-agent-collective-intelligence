"""Local service admission guards. Never stop processes or open the database.

The launcher mutex spans inspect -> spawn -> PID write. The service mutex must
span the complete server lifetime and be acquired before database initialization.
Windows named mutexes are released by the OS after a crash; no stale lock files.
"""
from __future__ import annotations
import ctypes
import errno
import hashlib
import json
import os
from pathlib import Path
import shlex
import socket
import subprocess
from contextlib import contextmanager


class ServiceGuardError(RuntimeError):
    pass


class ServiceAlreadyRunning(ServiceGuardError):
    pass


def _identity(script, port, purpose):
    value = f'{Path(script).resolve()}|{int(port)}|{purpose}'.casefold()
    return 'Global\\YanXuService-' + hashlib.sha256(value.encode()).hexdigest()


@contextmanager
def named_guard(script, port, purpose, wait_ms=0):
    """Cross-process admission; failure to inspect/acquire is never permission."""
    if os.name != 'nt':
        raise ServiceGuardError('Windows service guard is unavailable on this platform')
    from ctypes import wintypes
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
    kernel.CreateMutexW.restype = wintypes.HANDLE
    kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel.WaitForSingleObject.restype = wintypes.DWORD
    kernel.ReleaseMutex.argtypes = [wintypes.HANDLE]
    kernel.ReleaseMutex.restype = wintypes.BOOL
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = kernel.CreateMutexW(None, False, _identity(script, port, purpose))
    if not handle:
        raise ServiceGuardError('Unable to create local service admission mutex')
    acquired = False
    try:
        status = kernel.WaitForSingleObject(handle, max(0, int(wait_ms)))
        # WAIT_ABANDONED is safe: the previous owner exited without release.
        if status not in (0, 0x80):
            if status == 0x102:
                raise ServiceAlreadyRunning('Service or another launcher is already active')
            raise ServiceGuardError('Unable to acquire local service admission mutex')
        acquired = True
        yield
    finally:
        if acquired:
            kernel.ReleaseMutex(handle)
        kernel.CloseHandle(handle)


def _command_arguments(command):
    if os.name != 'nt':
        return shlex.split(command)
    from ctypes import wintypes
    shell = ctypes.WinDLL('shell32', use_last_error=True)
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    shell.CommandLineToArgvW.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(ctypes.c_int)]
    shell.CommandLineToArgvW.restype = ctypes.POINTER(wintypes.LPWSTR)
    kernel.LocalFree.argtypes = [ctypes.c_void_p]
    kernel.LocalFree.restype = ctypes.c_void_p
    count = ctypes.c_int()
    ptr = shell.CommandLineToArgvW(command, ctypes.byref(count))
    if not ptr:
        raise ServiceGuardError('Unable to inspect local Python process arguments')
    try:
        return [ptr[i] for i in range(count.value)]
    finally:
        kernel.LocalFree(ptr)


def _process_match(command, script):
    """Exact canonical script argument, never a substring in arbitrary arguments."""
    target = Path(script).resolve()
    args = _command_arguments(command)
    # Python options precede the script. A matching later option/value is not code.
    tokens = iter(args[1:])
    for token in tokens:
        if token in ('-c', '-m'):
            return False
        if token in ('-X', '-W'):
            next(tokens, None)
            continue
        if token == '--':
            token = next(tokens, '')
        elif token.startswith('-'):
            continue
        if not token:
            return False
        candidate = Path(token)
        if not candidate.is_absolute():
            if candidate.name.casefold() == target.name.casefold():
                # CIM does not expose cwd. Preserve ambiguous relative launches.
                raise ServiceGuardError('A relative service script process requires ownership inspection')
            return False
        return str(candidate.resolve()).casefold() == str(target).casefold()
    return False


def matching_process_ids(script, exclude_pid=None):
    if os.name != 'nt':
        raise ServiceGuardError('Local process ownership probe is unavailable')
    query = ("[Console]::OutputEncoding=[System.Text.UTF8Encoding]::new(); "
             "$ErrorActionPreference='Stop'; @(Get-CimInstance Win32_Process "
             "-Filter \"Name='python.exe' OR Name='pythonw.exe'\" | "
             "Select-Object ProcessId,CommandLine) | ConvertTo-Json -Compress")
    try:
        result = subprocess.run(['powershell', '-NoProfile', '-Command', query],
            capture_output=True, stdin=subprocess.DEVNULL, text=True, encoding='utf-8-sig', errors='replace',
            timeout=15, check=True, creationflags=subprocess.CREATE_NO_WINDOW)
        values = json.loads(result.stdout or '[]')
        if isinstance(values, dict):
            values = [values]
        found = []
        for row in values:
            pid = int(row['ProcessId'])
            if pid == exclude_pid:
                continue
            command = row.get('CommandLine')
            if not command:
                raise ServiceGuardError('Unable to establish ownership of a local Python process')
            if _process_match(command, script):
                found.append(pid)
        return sorted(found)
    except ServiceGuardError:
        raise
    except Exception as exc:
        # Do not include captured command lines, environment or credentials.
        raise ServiceGuardError(f'Local process ownership inspection failed: {type(exc).__name__} (winerror={getattr(exc,"winerror",None)})') from exc


def _listener_process_snapshot(port):
    """Read listener ownership and Python command lines without exposing them."""
    port=int(port)
    if os.name!='nt' or not 1<=port<=65535:
        raise ServiceGuardError('Listener ownership inspection is unavailable')
    query=("[Console]::OutputEncoding=[System.Text.UTF8Encoding]::new(); "
           "$ErrorActionPreference='Stop'; "
           f"$listeners=@(Get-NetTCPConnection -State Listen -LocalPort {port} | "
           "Where-Object { $_.LocalAddress -in @('127.0.0.1','0.0.0.0','::1','::') } | "
           "Select-Object -ExpandProperty OwningProcess -Unique); "
           "$processes=@(Get-CimInstance Win32_Process "
           "-Filter \"Name='python.exe' OR Name='pythonw.exe'\" | Select-Object ProcessId,CommandLine); "
           "@{listener_pids=$listeners;processes=$processes} | ConvertTo-Json -Depth 4 -Compress")
    try:
        result=subprocess.run(['powershell','-NoProfile','-Command',query],capture_output=True,stdin=subprocess.DEVNULL,
            text=True,encoding='utf-8-sig',errors='replace',timeout=15,check=True,
            creationflags=subprocess.CREATE_NO_WINDOW)
        return json.loads(result.stdout)
    except Exception as exc:
        raise ServiceGuardError('Unable to confirm local listener ownership') from exc


def confirmed_listener_pid(script,port):
    """Only one exact project process AND the one listener owner can repair PID."""
    snapshot=_listener_process_snapshot(port)
    owners={int(pid) for pid in snapshot.get('listener_pids',[])}
    if len(owners)!=1:
        return None
    matching=[]
    for row in snapshot.get('processes',[]):
        command=row.get('CommandLine')
        if not command:
            return None
        if _process_match(command,script):
            matching.append(int(row['ProcessId']))
    if len(matching)==1 and matching[0] in owners:
        return matching[0]
    return None


def port_occupied(port):
    """Short exclusive bind avoids Windows connect timeout/WSAEWOULDBLOCK.

    The socket is never listened on or used for traffic. A successful bind is
    released before returning; lifetime/launcher mutexes guard the startup race.
    A reserved (bound but not listening) port is also correctly preserved.
    """
    with socket.socket(socket.AF_INET,socket.SOCK_STREAM) as probe:
        try:
            if os.name=='nt':
                probe.setsockopt(socket.SOL_SOCKET,socket.SO_EXCLUSIVEADDRUSE,1)
            probe.bind(('127.0.0.1',int(port)))
            return False
        except OSError as exc:
            if exc.errno in (errno.EADDRINUSE,10048) or getattr(exc,'winerror',None)==10048:
                return True
            raise ServiceGuardError('Local listening-port inspection was inconclusive') from exc


def inspect_service(script, port, exclude_pid=None):
    occupied = port_occupied(port)
    try:
        pids = matching_process_ids(script, exclude_pid=exclude_pid)
    except ServiceGuardError:
        if occupied:
            return {'port_occupied': True, 'matching_pids': [], 'ownership': 'UNKNOWN'}
        # 端口空闲时，同名相对路径进程（例如另一个目录下的 run.py）不构成重复启动。
        # 归属无法从命令行判定时以端口为准，否则换端口启动第二个实例会被误拦。
        return {'port_occupied': False, 'matching_pids': [], 'ownership': 'UNKNOWN'}
    return {'port_occupied': occupied, 'matching_pids': pids, 'ownership': 'MATCHED' if pids else 'UNKNOWN'}


@contextmanager
def service_instance(script, port):
    """Use around the server lifetime, before migrate/startup or worker creation."""
    with named_guard(script, port, 'service'):
        state = inspect_service(script, port, exclude_pid=os.getpid())
        if state['port_occupied'] or state['matching_pids']:
            raise ServiceAlreadyRunning('Existing listener or matching service process preserved')
        yield
