"""Windows DPAPI 加密登录会话；文件名只使用内部数字编号。"""
import ctypes
import json
import os
from ctypes import wintypes
from pathlib import Path
from config import BASE_DIR

VAULT_DIR = Path(BASE_DIR) / '.tracking_sessions'


class Blob(ctypes.Structure):
    _fields_ = [('size', wintypes.DWORD), ('data', ctypes.POINTER(ctypes.c_ubyte))]


def _transform(data, decrypt=False):
    if os.name != 'nt':
        raise RuntimeError('当前会话加密仅支持 Windows DPAPI')
    buffer = (ctypes.c_ubyte * len(data)).from_buffer_copy(data)
    incoming = Blob(len(data), buffer)
    outgoing = Blob()
    crypt = ctypes.WinDLL('crypt32', use_last_error=True)
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    method = crypt.CryptUnprotectData if decrypt else crypt.CryptProtectData
    method.argtypes = [ctypes.POINTER(Blob), ctypes.c_void_p, ctypes.c_void_p,
                       ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(Blob)]
    method.restype = wintypes.BOOL
    kernel.LocalFree.argtypes = [ctypes.c_void_p]
    kernel.LocalFree.restype = ctypes.c_void_p
    if not method(ctypes.byref(incoming), None, None, None, None, 1, ctypes.byref(outgoing)):
        raise RuntimeError('登录会话加解密失败，请重新登录')
    try:
        return ctypes.string_at(outgoing.data, outgoing.size)
    finally:
        kernel.LocalFree(outgoing.data)


def _path(connection_id):
    if type(connection_id) is not int or connection_id < 1:
        raise ValueError('官网连接编号无效')
    return VAULT_DIR / f'{connection_id}.dpapi'


def save(connection_id, state):
    encoded = _transform(json.dumps(state).encode('utf-8'))
    VAULT_DIR.mkdir(exist_ok=True)
    path = _path(connection_id)
    temporary = path.with_suffix('.tmp')
    temporary.write_bytes(encoded)
    temporary.replace(path)


def load(connection_id):
    path = _path(connection_id)
    if not path.exists():
        return None
    return json.loads(_transform(path.read_bytes(), decrypt=True))


def forget(connection_id):
    _path(connection_id).unlink(missing_ok=True)
