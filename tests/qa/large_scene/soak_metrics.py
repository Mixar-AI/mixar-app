# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Sample this process on a worker and judge sustained growth after undo and cache warm-up."""
import ctypes as c
import os
from pathlib import Path
from statistics import median
import sys

UNDO_STEPS = 4
UNDO_MIB = 256
# Undo history fills in a few rounds, allocator and driver pools take longer.
WARMUP = 16
# The allocator reaches its working size only after some 70 opens of a large file.
OPEN_WARMUP = 80
WINDOWS = 4
MEMORY = ("private", "rss")
LIMIT_KIB = 640
STEP_KIB = 256
# The graphics stack keeps two named handles (one mutant, one section) of a single
# shared object for every window it has seen, four with OpenGL. A file open replaces
# the chat window. windows_open_handles_e2e.py checks that a plain window costs the same.
WINDOW_HANDLES = 4


def counters(platform):
    common = (*MEMORY, "handles", "threads")
    if platform == "win32":
        return (*common, "gdi", "user")
    if platform.startswith("linux"):
        return (*common, "maps")
    if platform == "darwin":
        return common
    raise ValueError(f"Unsupported platform {platform}")


def check(samples, rounds, platform, handles=0, warmup=WARMUP):
    """Require complete, ordered samples, including warm-up. Memory units are bytes.

    ``handles`` is the growth per round that is known and accepted.
    """
    keys = counters(platform)
    width, remainder = divmod(rounds - warmup, WINDOWS)
    if width < 2 or remainder or len(samples) != rounds:
        raise ValueError(f"Expected {rounds} rounds with four full windows, got {len(samples)}")
    for i, row in enumerate(samples, 1):
        if row.get("round") != i:
            raise ValueError(f"Missing or out-of-order sample at round {i}")
        for key in keys:
            minimum = 0 if key in ("gdi", "user") else 1
            if type(row.get(key)) is not int or row[key] < minimum:
                raise ValueError(f"Missing or invalid {key} at round {i}")

    levels, rates, failures = {}, {}, []
    for key in keys:
        values = [row[key] for row in samples[warmup:]]
        levels[key] = bins = [median(values[i:i + width]) for i in range(0, len(values), width)]
        changes = [b - a for a, b in zip(bins, bins[1:])]
        if key in MEMORY:
            # Compare window centres. A single jump can dominate the overall
            # slope, so require a meaningful rise in every transition too.
            rates[key] = sum(changes) / (1024 * width * len(changes))
            growing = rates[key] >= LIMIT_KIB and min(changes) >= STEP_KIB * 1024 * width
        else:
            growing = min(changes) > (handles * width if key == "handles" else 0)
        if growing:
            failures.append(key)
    return dict(medians=levels, kib_per_round=rates, failures=failures)


def windows_threads(kernel):
    from ctypes import wintypes as w

    class Entry(c.Structure):
        _fields_ = [(name, w.DWORD) for name in
                    ("size", "usage", "thread", "owner", "priority", "delta", "flags")]

    kernel.CreateToolhelp32Snapshot.restype = w.HANDLE
    handle = kernel.CreateToolhelp32Snapshot(4, 0)  # TH32CS_SNAPTHREAD
    if handle == w.HANDLE(-1).value:
        raise c.WinError(c.get_last_error())
    try:
        entry = Entry(size=c.sizeof(Entry))
        first, advance = kernel.Thread32First, kernel.Thread32Next
        first.argtypes = advance.argtypes = (w.HANDLE, c.POINTER(Entry))
        if not first(handle, c.byref(entry)):
            raise c.WinError(c.get_last_error())
        count = 0
        while True:
            count += entry.owner == os.getpid()
            entry.size = c.sizeof(Entry)
            if not advance(handle, c.byref(entry)):
                if c.get_last_error() != 18:  # ERROR_NO_MORE_FILES
                    raise c.WinError(c.get_last_error())
                return count
    finally:
        kernel.CloseHandle(w.HANDLE(handle))


def windows():
    from ctypes import wintypes as w
    from redraw_memory_e2e import MIB, windows_memory

    memory = windows_memory(os.getpid())
    kernel = c.WinDLL("kernel32", use_last_error=True)
    gui = c.WinDLL("user32", use_last_error=True).GetGuiResources
    process = w.HANDLE(-1)  # GetCurrentProcess pseudo-handle

    def resources(kind):
        # A window can own zero objects of a particular type.
        c.set_last_error(0)
        value = gui(process, kind)
        if not value and c.get_last_error():
            raise c.WinError(c.get_last_error())
        return value

    handles = w.DWORD()
    if not kernel.GetProcessHandleCount(process, c.byref(handles)):
        raise c.WinError(c.get_last_error())
    return dict(rss=int(memory["rss"] * MIB), private=int(memory["private"] * MIB),
                handles=handles.value, gdi=resources(0), user=resources(1),
                threads=windows_threads(kernel))


def linux():
    root = Path("/proc/self")
    with (root / "smaps_rollup").open() as stream:
        kb = {line.split(":")[0]: int(line.split()[1]) for line in stream
              if line.startswith(("Rss:", "Private_Clean:", "Private_Dirty:", "Private_Hugetlb:"))}
    with (root / "maps").open("rb") as stream:
        maps = sum(1 for _ in stream)
    private = kb["Private_Clean"] + kb["Private_Dirty"] + kb.get("Private_Hugetlb", 0)
    # /proc/self/fd includes the directory descriptor used for enumeration.
    return dict(rss=kb["Rss"] * 1024, private=private * 1024, maps=maps,
                threads=len(os.listdir(root / "task")), handles=len(os.listdir(root / "fd")) - 1)


def footprint(lib):
    """Private bytes including compressed pages, which leave the resident set while still in use."""
    info = (c.c_uint64 * 19)()  # TASK_VM_INFO up to phys_footprint
    count = c.c_uint32(c.sizeof(info) // 4)
    status = lib.task_info(c.c_uint.in_dll(lib, "mach_task_self_"), 22, info, c.byref(count))
    if status or count.value < c.sizeof(info) // 4:
        raise RuntimeError(f"task_info failed ({status})")
    return info[18]


def macos():
    lib = c.CDLL(None, use_errno=True)
    query = lib.proc_pidinfo
    query.argtypes = (c.c_int, c.c_int, c.c_uint64, c.c_void_p, c.c_int)
    # PROC_PIDTASKINFO: six uint64 fields followed by twelve int32 fields.
    info = (c.c_int32 * 24)()
    pid = os.getpid()
    if query(pid, 4, 0, info, c.sizeof(info)) != c.sizeof(info):
        raise OSError(c.get_errno(), "PROC_PIDTASKINFO")
    capacity = query(pid, 1, 0, None, 0)  # PROC_PIDLISTFDS
    if capacity <= 0:
        raise OSError(c.get_errno(), "PROC_PIDLISTFDS")
    buf = c.create_string_buffer(capacity + 512)
    used = query(pid, 1, 0, buf, len(buf))
    if not 0 < used < len(buf) or used % 8:
        raise OSError(c.get_errno(), "incomplete proc_fdinfo records")
    return dict(rss=c.c_uint64.from_buffer(info, 8).value, threads=info[21], handles=used // 8,
                private=footprint(lib))


def sample():
    if sys.platform == "win32":
        return windows()
    if sys.platform == "darwin":
        return macos()
    if sys.platform.startswith("linux"):
        return linux()
    raise RuntimeError(f"Unsupported platform {sys.platform}")
