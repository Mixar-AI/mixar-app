# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Orbit the main solid viewport in an idle, local QA app. No retention API required."""
import json
import os
from pathlib import Path
from statistics import median
import subprocess
import sys
import time

FRAMES = 1500
CHUNK = 50
WARMUP = 300
MIB = 1024 * 1024

VIEW = """
import os
from mathutils import Quaternion
w = drv.main_window()
a = max((a for a in w.screen.areas if a.type == 'VIEW_3D'), key=lambda a: a.width*a.height)
r, = [r for r in a.regions if r.type == 'WINDOW']
rv = r.data
"""

ORBIT = """
assert a.spaces.active.shading.type == 'SOLID' and rv.view_perspective != 'CAMERA'
with bpy.context.temp_override(window=w, screen=w.screen, area=a, region=r):
    for frame in range(first, first + count):
        rv.view_rotation = Quaternion((0,0,1), frame * .021) @ Quaternion(initial)
        a.tag_redraw()
        status = bpy.ops.wm.redraw_timer(type='DRAW_WIN_SWAP', iterations=1)
        assert status == {'FINISHED'}, status
result = os.getpid()
"""


def windows_memory(pid):
    import ctypes as c
    from ctypes import wintypes as w

    class Counters(c.Structure):
        _fields_ = [("cb", w.DWORD), ("PageFaultCount", w.DWORD)] + [
            (name, c.c_size_t) for name in (
                "PeakWorkingSetSize", "WorkingSetSize", "QuotaPeakPagedPoolUsage",
                "QuotaPagedPoolUsage", "QuotaPeakNonPagedPoolUsage", "QuotaNonPagedPoolUsage",
                "PagefileUsage", "PeakPagefileUsage", "PrivateUsage")]

    kernel = c.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.argtypes = (w.DWORD, w.BOOL, w.DWORD)
    kernel.OpenProcess.restype = w.HANDLE
    kernel.CloseHandle.argtypes = (w.HANDLE,)
    read = c.WinDLL("psapi", use_last_error=True).GetProcessMemoryInfo
    read.argtypes = (w.HANDLE, c.POINTER(Counters), w.DWORD)
    read.restype = w.BOOL
    handle = kernel.OpenProcess(0x0400 | 0x0010, False, pid)  # QUERY_INFORMATION | VM_READ
    if not handle:
        raise c.WinError(c.get_last_error())
    try:
        data = Counters(cb=c.sizeof(Counters))
        if not read(handle, c.byref(data), data.cb):
            raise c.WinError(c.get_last_error())
        return {"rss": data.WorkingSetSize / MIB, "private": data.PrivateUsage / MIB}
    finally:
        kernel.CloseHandle(handle)


def sample(pid):
    # Sample from the local driver, so process queries never block the app's UI thread.
    if sys.platform == "win32":
        return windows_memory(pid)
    if sys.platform == "darwin":
        rss = subprocess.check_output(["ps", "-o", "rss=", "-p", str(pid)])
        return {"rss": int(rss) / 1024}
    if sys.platform.startswith("linux"):
        root = Path("/proc") / str(pid)
        rss = next(line for line in (root / "status").read_text().splitlines()
                   if line.startswith("VmRSS:"))
        with (root / "maps").open("rb") as maps:
            return {"rss": int(rss.split()[1]) / 1024, "maps": sum(1 for _ in maps)}
    raise RuntimeError(f"Unsupported platform {sys.platform}")


def check(series):
    # Four 300-frame windows smooth allocator noise. Require growth across all
    # three transitions so one late cache allocation cannot fail the replay.
    # 96 MiB across 900 frames allows ~109 KiB per frame. For mappings allow
    # about one new persistent mapping per frame over the same interval.
    warm = [row for row in series if row["frame"] > WARMUP]
    width = (FRAMES - WARMUP) // (4 * CHUNK)
    assert len(warm) == width * 4
    failures = {}
    for key in ("rss", "private", "maps"):
        if key not in warm[0]:
            continue
        limit = 900 if key == "maps" else 96
        levels = [median(row[key] for row in warm[i:i + width])
                  for i in range(0, len(warm), width)]
        if levels[-1] - levels[0] > limit and all(
                b - a > limit / 8 for a, b in zip(levels, levels[1:])):
            failures[key] = levels
    assert not failures, f"Steady post-warm-up growth in window medians {failures}"


def run(qa):
    from lib import ensure_scenes_drawer
    ensure_scenes_drawer(qa)

    def execute(code):
        return qa.cmd("eval", code=VIEW + code, _sock_timeout=90)

    pid, rotation = execute("result = [os.getpid(), list(rv.view_rotation)]")
    start = time.monotonic()
    series = []
    try:
        for frame in range(0, FRAMES + 1, CHUNK):
            if frame:
                observed = execute(f"first, count, initial = {frame-CHUNK+1}, {CHUNK}, {rotation!r}\n"
                                   + ORBIT)
                assert observed == pid, "QA process changed"
            row = {"frame": frame, **sample(pid)}
            series.append(row)
            print(json.dumps(row), flush=True)
    finally:
        execute(f"rv.view_rotation = Quaternion({rotation!r})\na.tag_redraw()")
    check(series)
    return {"frames": FRAMES, "seconds": round(time.monotonic() - start, 2), "memory_unit": "MiB"}


if __name__ == "__main__":
    sys.path.insert(0, str(Path(os.environ["QA_HARNESS"]) / "scenarios"))
    from lib import QA
    print(json.dumps(run(QA()), indent=2))
