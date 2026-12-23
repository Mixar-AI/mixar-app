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
# (priority), DLL attach callbacks, thread creation itself. The process keeps the
# priority class its launcher chose: on a shared PC, that puts the owner first.
CAUSES = PROBE.split("names = {")[0] + r"""
import queue
n.NtCreateThreadEx.argtypes = (ctypes.POINTER(W.HANDLE), W.DWORD, W.LPVOID, W.HANDLE, W.LPVOID,
                               W.LPVOID, W.ULONG, ctypes.c_size_t, ctypes.c_size_t, ctypes.c_size_t, W.LPVOID)
k.SetThreadPriority.argtypes = (W.HANDLE, ctypes.c_int)
k.ResumeThread.argtypes = (W.HANDLE,)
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
result = {'parked worker': many(parked), 'plain': many(plain), 'highest priority': many(lambda: plain(2)),
          'no dll attach': many(no_attach)}
jobs.put(0)
k.CloseHandle(event)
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

# Where a late thread is stuck, and what a runnable thread that gets no CPU was
# doing: code addresses on their stacks, newest first, with symbols if present.
STACKS = STATES.split("event = k.CreateEventW")[0] + r"""
d = ctypes.WinDLL('dbghelp', use_last_error=True)
process = k.GetCurrentProcess()
d.SymInitializeW.argtypes = (W.HANDLE, W.LPCWSTR, W.BOOL)
d.SymSetOptions.argtypes = (W.DWORD,)
d.SymFromAddr.argtypes = (W.HANDLE, ctypes.c_ulonglong, ctypes.POINTER(ctypes.c_ulonglong), W.LPVOID)
d.SymRefreshModuleList.argtypes = (W.HANDLE,)
k.ReadProcessMemory.argtypes = (W.HANDLE, W.LPVOID, W.LPVOID, ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t))
k.VirtualQuery.argtypes = (W.LPVOID, W.LPVOID, ctypes.c_size_t); k.VirtualQuery.restype = ctypes.c_size_t
k.GetModuleHandleExW.argtypes = (W.DWORD, W.LPVOID, ctypes.POINTER(W.HMODULE))
k.GetModuleFileNameW.argtypes = (W.HMODULE, W.LPWSTR, W.DWORD)
k.GetThreadContext.argtypes = (W.HANDLE, W.LPVOID)
n.NtQueryInformationThread.argtypes = (W.HANDLE, W.ULONG, W.LPVOID, W.ULONG, W.LPVOID)
def read(address, count):
    data, got = ctypes.create_string_buffer(count), ctypes.c_size_t()
    k.ReadProcessMemory(process, address, data, count, ctypes.byref(got))
    return data.raw[:got.value]
def capture(tid):
    h = k.OpenThread(0x0048, False, tid)
    if not h:
        return b''
    basic = ctypes.create_string_buffer(48)
    n.NtQueryInformationThread(h, 0, basic, 48, None)
    base, limit = struct.unpack('<QQ', read(struct.unpack_from('<Q', basic, 8)[0] + 8, 16))
    room = ctypes.create_string_buffer(1232 + 16)
    at = (ctypes.addressof(room) + 15) & ~15
    ctypes.c_uint32.from_address(at + 0x30).value = 0x100001
    ok = k.GetThreadContext(h, at)
    top = ctypes.c_uint64.from_address(at + 0x98).value if ok else limit
    k.CloseHandle(h)
    top = top if limit <= top < base else limit
    return read(top, min(base - top, 1 << 16))
modules, code = {}, {}
def is_code(address):
    page = address >> 12
    if page not in code:
        info = ctypes.create_string_buffer(48)
        got = k.VirtualQuery(address, info, 48)
        state, protect, kind = struct.unpack_from('<III', info, 32) if got else (0, 0, 0)
        code[page] = state == 0x1000 and kind == 0x1000000 and bool(protect & 0xF0)
    return code[page]
def name(address):
    module = W.HMODULE()
    if not k.GetModuleHandleExW(6, address, ctypes.byref(module)):
        return None
    if module.value not in modules:
        path = ctypes.create_unicode_buffer(512)
        k.GetModuleFileNameW(module, path, 512)
        modules[module.value] = path.value.replace('/', chr(92)).rsplit(chr(92), 1)[-1]
    info, offset = ctypes.create_string_buffer(88 + 512), ctypes.c_ulonglong()
    struct.pack_into('<I', info, 0, 88); struct.pack_into('<I', info, 80, 500)
    label = ''
    if d.SymFromAddr(process, address, ctypes.byref(offset), info):
        label = '!' + ctypes.string_at(ctypes.addressof(info) + 84).decode('ascii', 'replace')[:90]
    return f"{modules[module.value]}{label}+{offset.value if label else address - module.value:#x}"
def frames(raw, most=45):
    out = []
    for (address,) in struct.iter_unpack('<Q', raw[:len(raw) & ~7]):
        if 0x10000 < address < 0x7FFFFFFF0000 and is_code(address):
            text = name(address)
            if text and (not out or out[-1] != text):
                out.append(text)
                if len(out) == most:
                    break
    return out
d.SymSetOptions(0x4 | 0x2)
d.SymInitializeW(process, None, True) or d.SymRefreshModuleList(process)
event = k.CreateEventW(None, False, False, None)
start = ctypes.cast(k.SetEvent, W.LPVOID)
me, found = k.GetCurrentProcessId(), []
for _ in range(8):
    tid = W.DWORD()
    t0 = time.perf_counter()
    h = k.CreateThread(None, 0, start, event, 0, ctypes.byref(tid))
    if k.WaitForSingleObject(event, 100) == 258:
        stuck = capture(tid.value)
        ready = [x[1] for x in table() if x[0] == me and x[2] in (1, 7)][:2]
        ready = [(t, capture(t)) for t in ready]
        again = k.WaitForSingleObject(event, 400) == 258
        later = capture(tid.value) if again else b''
        k.WaitForSingleObject(event, 8000)
        found.append((round((time.perf_counter() - t0) * 1000), stuck, later, ready))
    k.CloseHandle(h)
    if len(found) == 3:
        break
k.CloseHandle(event)
result = [{'ms': ms, 'late thread': frames(stuck), 'same place 0.4 s later': frames(stuck) == frames(later),
           'ready threads': {str(t): frames(raw, 25) for t, raw in ready}} for ms, stuck, later, ready in found]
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
        states = qa.cmd("eval", code="import os\n" + STATES, _sock_timeout=80)
        print("   create ms, start ms:", states["create ms, start ms"], flush=True)
        for row in states["late"]:
            for label, value in row.items():
                print(f"   {label}: {value}", flush=True)
        for row in qa.cmd("eval", code="import os\n" + STACKS, _sock_timeout=200):
            print(f"   late by {row['ms']} ms, same place 0.4 s later: {row['same place 0.4 s later']}", flush=True)
            for label, stack in [("late", row["late thread"]), *row["ready threads"].items()]:
                print(f"     {label}: " + " < ".join(stack), flush=True)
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
