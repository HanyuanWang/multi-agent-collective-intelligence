"""Process-held singleton and parent lifetime guard for the author worker only."""
import atexit
import os


class Lifetime:
    def __init__(self, path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.file = path.open('a+b')
        self.parent_pid = os.getppid()
        self.parent_handle = None
        if os.name == 'nt':
            import ctypes
            from ctypes import wintypes
            self.api = ctypes.WinDLL('kernel32', use_last_error=True)
            self.api.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
            self.api.OpenProcess.restype = wintypes.HANDLE
            self.api.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
            self.api.WaitForSingleObject.restype = wintypes.DWORD
            self.api.CloseHandle.argtypes = [wintypes.HANDLE]
            self.parent_handle = self.api.OpenProcess(0x00100000, False, self.parent_pid)
            if not self.parent_handle:
                self.file.close()
                raise OSError('Cannot acquire parent process lifetime handle')
        atexit.register(self.close)

    def acquire(self):
        self.file.seek(0, 2)
        if not self.file.tell():
            self.file.write(b'0'); self.file.flush()
        self.file.seek(0)
        try:
            if os.name == 'nt':
                import msvcrt
                msvcrt.locking(self.file.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.file, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except OSError:
            return False

    def parent_alive(self):
        if os.name == 'nt':
            return self.api.WaitForSingleObject(self.parent_handle, 0) == 258
        return os.getppid() == self.parent_pid

    def close(self):
        if not self.file.closed:
            self.file.close()
        if self.parent_handle:
            self.api.CloseHandle(self.parent_handle)
            self.parent_handle = None
