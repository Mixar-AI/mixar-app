# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Own a QA child and its Windows descendants, never the calling QA desktop."""
from contextlib import contextmanager
import ctypes
import os
from pathlib import Path
import subprocess
import tempfile


@contextmanager
def owned(command, **kwargs):
    # An unnamed job cannot target another QA run, even if a PID is reused.
    job = None
    if os.name == "nt":
        from ctypes.wintypes import BOOL, DWORD, HANDLE, LPCWSTR

        kwargs.setdefault("creationflags", subprocess.CREATE_NO_WINDOW)
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        create = kernel.CreateJobObjectW
        create.argtypes, create.restype = (ctypes.c_void_p, LPCWSTR), HANDLE
        assign = kernel.AssignProcessToJobObject
        assign.argtypes, assign.restype = (HANDLE, HANDLE), BOOL
        terminate = kernel.TerminateJobObject
        terminate.argtypes, terminate.restype = (HANDLE, DWORD), BOOL
        close = kernel.CloseHandle
        close.argtypes, close.restype = (HANDLE,), BOOL
        job = create(None, None)
        if not job:
            raise ctypes.WinError(ctypes.get_last_error())
    try:
        proc = subprocess.Popen(command, stdin=subprocess.DEVNULL, **kwargs)
        try:
            if job and not assign(job, int(proc._handle)):
                error = ctypes.get_last_error()
                if proc.poll() is None:
                    raise ctypes.WinError(error)
            yield proc
        finally:
            # Also retire helpers that survived a crash of their parent.
            if job:
                terminate(job, 1)
            if proc.poll() is None:
                proc.kill()
            proc.wait(timeout=15)
    finally:
        if job:
            close(job)


def captured(command, env, label, timeout=600):
    """Keep the raw stream even when a native assertion or timeout ends a replay."""
    directory = env.get("QA_ORACLE_LOGS")
    output = ((Path(directory) / (label + ".log")).open("w+b") if directory
              else tempfile.TemporaryFile())
    with output:
        with owned(command, env=env, stdout=output, stderr=subprocess.STDOUT) as proc:
            status = proc.wait(timeout=timeout)
        output.seek(0)
        data = output.read().decode("utf-8", errors="replace")
    if not data.strip():
        raise RuntimeError(f"{label} exited {status} with empty output, check the console executable")
    return subprocess.CompletedProcess(command, status, data)
