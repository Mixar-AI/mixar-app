# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Report which threads use the CPU during a Cycles render, and their priority.

Windows only, in a fresh QA document. A native thread and a Python thread are
started and timed, so a scheduler delay can be told from a wait for the GIL.
"""
import os
from pathlib import Path
import sys
import time

sys.path.insert(0, str(Path(os.environ["QA_HARNESS"]) / "scenarios"))
from lib import QA  # noqa: E402
from render_priority_e2e import CLEANUP, SETUP, stop_render  # noqa: E402

PROBE = r"""
import ctypes, threading, time
from ctypes import wintypes as W
k = ctypes.WinDLL('kernel32', use_last_error=True)
n = ctypes.WinDLL('ntdll')
for name, res, args in (
        ('OpenThread', W.HANDLE, (W.DWORD, W.BOOL, W.DWORD)),
        ('CreateToolhelp32Snapshot', W.HANDLE, (W.DWORD, W.DWORD)),
        ('CreateEventW', W.HANDLE, (W.LPVOID, W.BOOL, W.BOOL, W.LPCWSTR)),
        ('CreateThread', W.HANDLE, (W.LPVOID, ctypes.c_size_t, W.LPVOID, W.LPVOID, W.DWORD, W.LPVOID)),
        ('WaitForSingleObject', W.DWORD, (W.HANDLE, W.DWORD)),
        ('GetThreadPriority', ctypes.c_int, (W.HANDLE,)),
        ('GetCurrentProcess', W.HANDLE, ()), ('GetPriorityClass', W.DWORD, (W.HANDLE,)),
        ('CloseHandle', W.BOOL, (W.HANDLE,))):
    f = getattr(k, name); f.restype = res; f.argtypes = args
k.GetThreadTimes.argtypes = (W.HANDLE,) + (ctypes.POINTER(ctypes.c_ulonglong),) * 4
k.GetThreadDescription.argtypes = (W.HANDLE, ctypes.POINTER(W.LPWSTR))
class_entry = type('E', (ctypes.Structure,), {'_fields_': [
    ('size', W.DWORD), ('usage', W.DWORD), ('tid', W.DWORD), ('pid', W.DWORD),
    ('base', W.LONG), ('delta', W.LONG), ('flags', W.DWORD)]})
def ids():
    snap = k.CreateToolhelp32Snapshot(4, 0)
    e = class_entry(); e.size = ctypes.sizeof(e); out = {}
    ok = k.Thread32First(W.HANDLE(snap), ctypes.byref(e))
    while ok:
        if e.pid == k.GetCurrentProcessId():
            out[e.tid] = e.base
        ok = k.Thread32Next(W.HANDLE(snap), ctypes.byref(e))
    k.CloseHandle(snap)
    return out
def used(h):
    v = [ctypes.c_ulonglong() for _ in range(4)]
    k.GetThreadTimes(h, *[ctypes.byref(x) for x in v])
    return (v[2].value + v[3].value) / 1e4
names = {t.native_id: t.name for t in threading.enumerate()}
opened = {tid: k.OpenThread(0x0840, False, tid) for tid in ids()}
opened = {tid: h for tid, h in opened.items() if h}
begin, before, seen = time.perf_counter(), {t: used(h) for t, h in opened.items()}, {t: set() for t in opened}
while time.perf_counter() - begin < 1.5:
    for t, h in opened.items():
        seen[t].add(k.GetThreadPriority(h))
    time.sleep(.02)
span = (time.perf_counter() - begin) * 1000
rows = []
for t, h in opened.items():
    text = W.LPWSTR(); k.GetThreadDescription(h, ctypes.byref(text))
    rows.append([round(100 * (used(h) - before[t]) / span), t, sorted(seen[t]), names.get(t) or text.value or ''])
    k.CloseHandle(h)
rows.sort(reverse=True)
native, python = [], []
event = k.CreateEventW(None, False, False, None)
start = ctypes.cast(k.SetEvent, W.LPVOID)
for _ in range(5):
    t0 = time.perf_counter()
    h = k.CreateThread(None, 0, start, event, 0, None)
    k.WaitForSingleObject(event, 8000)
    native.append(round((time.perf_counter() - t0) * 1000, 1)); k.CloseHandle(h)
    t0 = time.perf_counter()
    threading.Thread(target=lambda: None, daemon=True).start()
    python.append(round((time.perf_counter() - t0) * 1000, 1))
k.CloseHandle(event)
result = dict(cpus=os.cpu_count(), process_class=hex(k.GetPriorityClass(k.GetCurrentProcess())),
              main=threading.main_thread().native_id, threads=len(rows), busy=[r for r in rows if r[0] > 1][:40],
              native_start_ms=native, python_start_ms=python)
"""

# Each variant removes one possible reason for a late start: the scheduler
# (priority), DLL attach callbacks, thread creation itself, the process class.
CAUSES = PROBE.split("names = {")[0] + r"""
import queue
n.NtCreateThreadEx.argtypes = (ctypes.POINTER(W.HANDLE), W.DWORD, W.LPVOID, W.HANDLE, W.LPVOID,
                               W.LPVOID, W.ULONG, ctypes.c_size_t, ctypes.c_size_t, ctypes.c_size_t, W.LPVOID)
k.SetThreadPriority.argtypes = (W.HANDLE, ctypes.c_int)
k.ResumeThread.argtypes = (W.HANDLE,)
k.SetPriorityClass.argtypes = (W.HANDLE, W.DWORD)
event = k.CreateEventW(None, False, False, None)
start = ctypes.cast(k.SetEvent, W.LPVOID)
def plain(priority=None):
    h = k.CreateThread(None, 0, start, event, 4 if priority is not None else 0, None)
    if priority is not None:
        k.SetThreadPriority(h, priority); k.ResumeThread(h)
    k.WaitForSingleObject(event, 6000); k.CloseHandle(h)
def no_attach():
    h = W.HANDLE()
    n.NtCreateThreadEx(ctypes.byref(h), 0x1FFFFF, None, k.GetCurrentProcess(), start, event, 2, 0, 0, 0, None)
    k.WaitForSingleObject(event, 6000); k.CloseHandle(h)
jobs, ready = queue.SimpleQueue(), queue.SimpleQueue()
def loop():
    while jobs.get():
        ready.put(1)
threading.Thread(target=loop, daemon=True).start()
def parked():
    jobs.put(1); ready.get()
def many(call):
    out = []
    for _ in range(4):
        t0 = time.perf_counter(); call(); out.append(round((time.perf_counter() - t0) * 1000, 1))
        time.sleep(.05)
    return out
me = k.GetCurrentProcess(); old = k.GetPriorityClass(me)
result = {'parked worker': many(parked), 'plain': many(plain), 'highest priority': many(lambda: plain(2)),
          'no dll attach': many(no_attach)}
k.SetPriorityClass(me, 0x20)
time.sleep(.3)
result['normal class, parked'] = many(parked)
result['normal class, plain'] = many(plain)
k.SetPriorityClass(me, old)
jobs.put(0)
k.CloseHandle(event)
"""


def main():
    if os.name != "nt":
        print("SKIP Windows only")
        return 0
    qa = QA()

    def probe(label):
        value = qa.cmd("eval", code="import os\n" + PROBE, _sock_timeout=60)
        value = value.get("result", value) if isinstance(value, dict) else value
        busy = value.pop("busy")
        print(label, value, flush=True)
        for row in busy:
            print("   cpu {}% tid {} priority {} {}".format(*row), flush=True)

    probe("idle")
    try:
        qa.eval(SETUP)
        time.sleep(6)
        probe("viewport render")
        for label, row in qa.cmd("eval", code="import os\n" + CAUSES, _sock_timeout=80).items():
            print(f"   {label}: {row} ms", flush=True)
        qa.eval("next(a for a in drv.main_window().screen.areas if a.type == 'VIEW_3D')"
                ".spaces.active.shading.type = 'SOLID'")
        qa.eval("w = drv.main_window()\nwith bpy.context.temp_override(window=w, screen=w.screen):\n"
                "    bpy.ops.render.render('INVOKE_DEFAULT')")
        time.sleep(6)
        probe("F12 render")
    finally:
        try:
            stop_render(qa, 30)
        finally:
            qa.eval(CLEANUP)
    return 0


if __name__ == "__main__":
    sys.exit(main())
