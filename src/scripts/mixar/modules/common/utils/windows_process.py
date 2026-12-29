# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later

"""Read-only Windows process checks for local worker and editor discovery."""


def windows_pid_alive(pid: int, since: float = 0.0) -> bool:
    """A process ``pid`` is running and started before ``since`` (epoch s;
    0 skips that check: a younger process reused the pid of a dead session).
    Unreadable reads as alive: a live session's folder is never swept."""
    import ctypes
    from ctypes import wintypes
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        # ERROR_INVALID_PARAMETER: no such process. Anything else (access
        # denied: another user's process) exists.
        return ctypes.get_last_error() != 87
    try:
        code = wintypes.DWORD()
        if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
            return True
        if code.value != 259:  # STILL_ACTIVE
            return False
        if since:
            times = [wintypes.FILETIME() for _ in range(4)]
            kernel32.GetProcessTimes.argtypes = [wintypes.HANDLE] + [
                ctypes.POINTER(wintypes.FILETIME)] * 4
            if kernel32.GetProcessTimes(handle, *[ctypes.byref(t) for t in times]):
                created = (times[0].dwHighDateTime << 32) | times[0].dwLowDateTime
                # FILETIME: 100 ns ticks since 1601; a minute of slack for clocks.
                if (created - 116444736000000000) / 1e7 > since + 60:
                    return False
        return True
    finally:
        kernel32.CloseHandle(handle)
