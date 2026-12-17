"""Windows current-user DPAPI storage. Never fall back to plaintext."""
import ctypes
import os
import time
import uuid
from pathlib import Path
from ctypes import wintypes

SUPPORTED=os.name=='nt'
PREFIX=b'RESEARCH-SIWC-DPAPI-1\0'


class Blob(ctypes.Structure):
    _fields_=[('size',wintypes.DWORD),('data',ctypes.POINTER(ctypes.c_ubyte))]


def _crypt(payload,decrypt=False):
    if not SUPPORTED:raise ValueError('本机不支持 Windows 加密保存；授权只能保留在内存。')
    crypt=ctypes.WinDLL('crypt32',use_last_error=True)
    kernel=ctypes.WinDLL('kernel32',use_last_error=True)
    buffer=ctypes.create_string_buffer(payload)
    source=Blob(len(payload),ctypes.cast(buffer,ctypes.POINTER(ctypes.c_ubyte)))
    output=Blob()
    kernel.LocalFree.argtypes=[ctypes.c_void_p];kernel.LocalFree.restype=ctypes.c_void_p
    if decrypt:
        function=crypt.CryptUnprotectData
        function.argtypes=[ctypes.POINTER(Blob),ctypes.c_void_p,ctypes.c_void_p,ctypes.c_void_p,ctypes.c_void_p,wintypes.DWORD,ctypes.POINTER(Blob)]
        arguments=(ctypes.byref(source),None,None,None,None,1,ctypes.byref(output))
    else:
        function=crypt.CryptProtectData
        function.argtypes=[ctypes.POINTER(Blob),wintypes.LPCWSTR,ctypes.c_void_p,ctypes.c_void_p,ctypes.c_void_p,wintypes.DWORD,ctypes.POINTER(Blob)]
        # Flags omit LOCAL_MACHINE: decryption is tied to the Windows user.
        arguments=(ctypes.byref(source),'Research SIWC authorization',None,None,None,1,ctypes.byref(output))
    function.restype=wintypes.BOOL
    if not function(*arguments):raise ValueError('Windows 授权加密或解密失败，未使用明文保存。')
    try:return ctypes.string_at(output.data,output.size)
    finally:kernel.LocalFree(ctypes.cast(output.data,ctypes.c_void_p))


class CredentialVault:
    def __init__(self,directory):self.path=Path(directory)/'session.dpapi'

    def read(self):
        if not self.path.exists():return None
        payload=self.path.read_bytes()
        if not payload.startswith(PREFIX)or len(payload)>1_000_000:raise ValueError('本机授权文件格式无效，请重新登录。')
        return _crypt(payload[len(PREFIX):],decrypt=True)

    def write(self,payload):
        encrypted=PREFIX+_crypt(payload)
        atomic_write(self.path,encrypted)

    def clear(self):
        self.path.unlink(missing_ok=True)


def atomic_write(path,payload):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    temporary=path.with_name('.'+uuid.uuid4().hex+'.tmp')
    try:
        temporary.write_bytes(payload)
        for attempt in range(8):
            try:temporary.replace(path);break
            except PermissionError:
                if attempt==7:raise
                time.sleep(.04)
    finally:
        if temporary.exists():temporary.unlink()
