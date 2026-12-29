# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later

"""Read the Windows file change stamp without reading archive data."""

import ctypes
import msvcrt
from ctypes import wintypes


class _FileBasicInfo(ctypes.Structure):
    _fields_ = [
        ("CreationTime", ctypes.c_int64),
        ("LastAccessTime", ctypes.c_int64),
        ("LastWriteTime", ctypes.c_int64),
        ("ChangeTime", ctypes.c_int64),
        ("FileAttributes", wintypes.DWORD),
    ]


_file_info = ctypes.WinDLL("kernel32").GetFileInformationByHandleEx
_file_info.argtypes = (wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD)
_file_info.restype = wintypes.BOOL


def file_change_time(path):
    """Return the native 100 ns stamp or a never-matching value for a cache miss."""
    info = _FileBasicInfo()
    try:
        with path.open("rb", buffering=0) as stream:
            handle = msvcrt.get_osfhandle(stream.fileno())
            # FILE_INFO_BY_HANDLE_CLASS.FileBasicInfo == 0
            if _file_info(handle, 0, ctypes.byref(info), ctypes.sizeof(info)) and info.ChangeTime:
                return info.ChangeTime
    except OSError:
        pass  # A concurrent removal or unreadable file needs full validation.
    return object()
