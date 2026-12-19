# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Recognize Mixar's own headless worker invocations in this Windows logon."""

import ctypes
import ntpath
from ctypes import wintypes
from functools import lru_cache


class _UnicodeString(ctypes.Structure):
    _fields_ = [('length', wintypes.USHORT), ('maximum', wintypes.USHORT),
                ('buffer', ctypes.c_void_p)]


@lru_cache(maxsize=1)
def _api():
    adv = ctypes.WinDLL("advapi32", use_last_error=True)
    nt = ctypes.WinDLL("ntdll")
    shell = ctypes.WinDLL("shell32")
    kernel = ctypes.WinDLL("kernel32")
    dword_ptr = ctypes.POINTER(wintypes.DWORD)
    adv.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
    adv.GetTokenInformation.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p,
                                        wintypes.DWORD, dword_ptr]
    nt.NtQueryInformationProcess.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p,
                                             wintypes.ULONG, dword_ptr]
    nt.NtQueryInformationProcess.restype = wintypes.LONG
    shell.CommandLineToArgvW.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(ctypes.c_int)]
    shell.CommandLineToArgvW.restype = ctypes.POINTER(wintypes.LPWSTR)
    kernel.LocalFree.argtypes = [ctypes.c_void_p]
    kernel.LocalFree.restype = ctypes.c_void_p
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    return adv, nt, shell, kernel


def _logon_id(handle):
    adv, _, _, kernel = _api()
    token = wintypes.HANDLE()
    if not adv.OpenProcessToken(handle, 0x0008, ctypes.byref(token)):  # TOKEN_QUERY
        return None
    try:
        size = wintypes.DWORD()
        stats = ctypes.create_string_buffer(64)
        if not adv.GetTokenInformation(token, 10, stats, len(stats), ctypes.byref(size)):
            return None
        # TOKEN_STATISTICS begins with TokenId and AuthenticationId, both 8-byte LUIDs.
        return stats.raw[8:16]
    finally:
        kernel.CloseHandle(token)


def _argv(handle):
    _, nt, shell, kernel = _api()
    size = wintypes.DWORD()
    nt.NtQueryInformationProcess(handle, 60, None, 0, ctypes.byref(size))
    if not ctypes.sizeof(_UnicodeString) <= size.value <= 128 * 1024:
        return []
    buf = ctypes.create_string_buffer(size.value)
    if nt.NtQueryInformationProcess(handle, 60, buf, len(buf), ctypes.byref(size)) < 0:
        return []
    line = _UnicodeString.from_buffer(buf)
    start = ctypes.addressof(buf)
    if (not line.buffer or line.length % 2 or not start <= line.buffer
            or line.buffer + line.length > start + len(buf)):
        return []
    count = ctypes.c_int()
    args = shell.CommandLineToArgvW(ctypes.wstring_at(line.buffer, line.length // 2),
                                    ctypes.byref(count))
    if not args:
        return []
    try:
        return args[1:count.value]
    finally:
        kernel.LocalFree(args)


def worker_script(args, binary):
    from .app_paths import is_within

    if len(args) == 4 and args[:3] == ["--background", "-noaudio", "--python"]:
        kind, suffix = "render", r"\scripts\mixar\modules\common\render_worker\worker_main.py"
    elif (len(args) == 6 and args[:3] == ["-b", "--factory-startup", "--python"]
          and args[4] == "--"):
        kind, suffix = "preview", r"\scripts\mixar\modules\asset_search\core\preview_worker_script.py"
    else:
        return ""
    path = ntpath.normcase(ntpath.normpath(args[3]))
    return kind if path.endswith(suffix) and is_within(path, ntpath.dirname(binary)) else ""


def identify(handle, binary):
    try:
        ours = _logon_id(_api()[3].GetCurrentProcess())
        if ours is not None and _logon_id(handle) == ours:
            return worker_script(_argv(handle), binary)
    except (AttributeError, OSError, ValueError):
        pass
    return ""
