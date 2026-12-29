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

# What a late thread is waiting for: its scheduler state and priority, beside
# every other thread's. Other processes are only counted, never named.
STATES = PROBE.split("names = {")[0] + r"""
import collections, struct
NAMES = {0: 'initialized', 1: 'ready', 2: 'running', 3: 'standby', 4: 'terminated', 5: 'waiting',
         6: 'transition', 7: 'deferred ready', 8: 'gate wait', 9: 'process swapped'}
n.NtQuerySystemInformation.argtypes = (W.ULONG, W.LPVOID, W.ULONG, ctypes.POINTER(W.ULONG))
size = 8 << 20
buffer = ctypes.create_string_buffer(size)
def table():
    need = W.ULONG()
    assert n.NtQuerySystemInformation(5, buffer, size, ctypes.byref(need)) == 0
    raw, at, out = ctypes.string_at(buffer, need.value), 0, []
    while True:
        step, count = struct.unpack_from('<II', raw, at)
        pid = struct.unpack_from('<Q', raw, at + 80)[0]
        for i in range(count):
            row = at + 256 + 80 * i
            tid = struct.unpack_from('<Q', raw, row + 48)[0]
            priority, base, _, state, reason = struct.unpack_from('<iiIII', raw, row + 56)
            out.append((pid, tid, state, reason, priority, base))
        if not step:
            return out
        at += step
def describe(row):
    kind = NAMES.get(row[2], str(row[2]))
    return f"{kind}{' reason ' + str(row[3]) if row[2] == 5 else ''} priority {row[4]} base {row[5]}"
event = k.CreateEventW(None, False, False, None)
start = ctypes.cast(k.SetEvent, W.LPVOID)
me, late, waits = k.GetCurrentProcessId(), [], []
for _ in range(10):
    tid = W.DWORD()
    t0 = time.perf_counter()
    h = k.CreateThread(None, 0, start, event, 0, ctypes.byref(tid))
    created = time.perf_counter() - t0
    seen = []
    while k.WaitForSingleObject(event, 60) == 258 and time.perf_counter() - t0 < 4:
        rows = table()
        mine = [x for x in rows if x[0] == me and x[1] == tid.value]
        seen.append(describe(mine[0]) if mine else 'gone')
        if len(seen) == 1:
            ours = collections.Counter(describe(x) for x in rows if x[0] == me and x[2] in (1, 2, 3, 7))
            others = collections.Counter(describe(x) for x in rows if x[0] not in (0, me) and x[2] in (1, 2, 3, 7))
            snapshot = {'our threads': dict(ours), 'other processes': dict(others)}
    waits.append([round(created * 1000, 1), round((time.perf_counter() - t0) * 1000, 1)])
    k.CloseHandle(h)
    if seen:
        late.append({'late thread': dict(collections.Counter(seen)), **snapshot})
    time.sleep(.05)
k.CloseHandle(event)
result = {'create ms, start ms': waits, 'late': late[:3]}
"""

# Windows raises the threads of the foreground program above their base priority.
# Every new thread of a console program waits for a reply from its console host,
# another process, so render threads must stay below it with that boost included.
BOOST = STATES.split("event = k.CreateEventW")[0] + r"""
k.SetThreadPriorityBoost.argtypes = (W.HANDLE, W.BOOL)
event = k.CreateEventW(None, False, False, None)
start = ctypes.cast(k.SetEvent, W.LPVOID)
me = k.GetCurrentProcessId()
def hosts():
    raw, at, out = ctypes.string_at(buffer, size), 0, set()
    while True:
        step = struct.unpack_from('<I', raw, at)[0]
        length, pointer = struct.unpack_from('<H', raw, at + 56)[0], struct.unpack_from('<Q', raw, at + 64)[0]
        if pointer and ctypes.string_at(pointer, length).decode('utf-16-le').lower() == 'conhost.exe':
            out.add(struct.unpack_from('<Q', raw, at + 80)[0])
        if not step:
            return out
        at += step
def starts():
    waits, running, waiting = [], collections.Counter(), collections.Counter()
    for _ in range(8):
        t0 = time.perf_counter()
        h = k.CreateThread(None, 0, start, event, 0, None)
        late = k.WaitForSingleObject(event, 60) == 258
        rows = table()
        running.update(f"{x[4]} (base {x[5]})" for x in rows if x[0] == me and x[2] == 2)
        if late:
            consoles = hosts()
            waiting.update(f"console host {x[4]} (base {x[5]})" for x in rows if x[2] in (1, 7) and x[0] in consoles)
            k.WaitForSingleObject(event, 8000)
        waits.append(round((time.perf_counter() - t0) * 1000, 1)); k.CloseHandle(h)
        time.sleep(.05)
    return {'start ms': waits, 'our running priorities': dict(running), 'ready but not running': dict(waiting)}
handles = {x[1]: k.OpenThread(0x0860, False, x[1]) for x in table() if x[0] == me}
before = {t: used(h) for t, h in handles.items() if h}
time.sleep(1)
busy = [handles[t] for t in before if used(handles[t]) - before[t] > 500]
result = {'boost allowed': starts()}
changed = [k.SetThreadPriorityBoost(h, True) for h in busy]
time.sleep(.5)
result['boost off for %d render threads' % sum(map(bool, changed))] = starts()
for h in busy:
    k.SetThreadPriorityBoost(h, False)
time.sleep(.5)
result['boost allowed again'] = starts()
for h in handles.values():
    if h:
        k.CloseHandle(h)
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

    def compare(label):
        for mode, row in qa.cmd("eval", code="import os\n" + BOOST, _sock_timeout=200).items():
            print(f"{label}, {mode}:", flush=True)
            for name, value in row.items():
                print(f"   {name}: {value}", flush=True)

    probe("idle")
    try:
        qa.eval(SETUP)
        time.sleep(6)
        probe("viewport render")
        compare("viewport render")
        qa.eval("next(a for a in drv.main_window().screen.areas if a.type == 'VIEW_3D')"
                ".spaces.active.shading.type = 'SOLID'")
        qa.eval("w = drv.main_window()\nwith bpy.context.temp_override(window=w, screen=w.screen):\n"
                "    bpy.ops.render.render('INVOKE_DEFAULT')")
        time.sleep(6)
        probe("F12 render")
        compare("F12 render")
    finally:
        try:
            stop_render(qa, 30)
        finally:
            qa.eval(CLEANUP)
    return 0


if __name__ == "__main__":
    sys.exit(main())
