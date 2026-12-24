# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Shared definitions. No Blender or third-party dependencies."""
import ctypes
import math
from pathlib import Path
import statistics
import sys
import time


GROUPS = {
    "loop": ("open_file", "idle", "idle_after_edit", "move_one", "move_many", "duplicate_delete"),
    "input": ("undo_redo", "select_toggle", "orbit_solid", "mouse_move"),
    "writes": ("save_copy", "autosave", "recovery_point", "prompt_checkpoint"),
    "scripts": ("agent_script_single", "agent_script_burst"),
}
CASES = sum(GROUPS.values(), ())
METRICS = ("longest_gap_ms", "frozen_ms", "p50_ms", "p95_ms", "cpu_pct", "rss_mb",
           "peak_rss_mb", "output_bytes", "landed_ms")


def rss():
    """Current resident bytes (working set on Windows)."""
    if sys.platform.startswith("linux"):
        with Path("/proc/self/status").open() as stream:
            for line in stream:
                if line.startswith("VmRSS:"):
                    return int(line.split()[1]) * 1024
    elif sys.platform == "darwin":
        lib = ctypes.CDLL(None)
        task = ctypes.c_uint.in_dll(lib, "mach_task_self_")
        info = (ctypes.c_uint64 * 8)()
        count = ctypes.c_uint(ctypes.sizeof(info) // 4)
        if lib.task_info(task, 20, info, ctypes.byref(count)) == 0:  # MACH_TASK_BASIC_INFO
            return info[1]
    elif sys.platform == "win32":
        class Counters(ctypes.Structure):
            _fields_ = [("size", ctypes.c_uint32), ("faults", ctypes.c_uint32),
                        ("peak", ctypes.c_size_t), ("working", ctypes.c_size_t),
                        ("rest", ctypes.c_size_t * 6)]
        info = Counters()
        info.size = ctypes.sizeof(info)
        if ctypes.windll.psapi.GetProcessMemoryInfo(ctypes.c_void_p(-1), ctypes.byref(info), info.size):
            return info.working
    raise RuntimeError("cannot read resident memory")


def distribution(samples):
    if not samples:
        raise ValueError("no operation samples")
    return statistics.median(samples), sorted(samples)[math.ceil(.95 * len(samples)) - 1]


class ActionLog:
    """Action timings and write receipts, without process queries on the UI thread."""

    def __init__(self, case):
        self.case = case
        self.ops = []
        self.sync = []
        self.files = {}
        self.landed = None
        self.start = self.last = time.perf_counter()

    def tick(self, now):
        self.last = now


class Meter(ActionLog):
    def __init__(self, case):
        super().__init__(case)
        self.gaps = []
        self.start_rss = self.peak = rss()
        self.cpu = time.process_time()
        self.start = self.last = self.sampled = time.perf_counter()

    def tick(self, now):
        self.gaps.append((now - self.last) * 1000)
        self.last = now
        if now - self.sampled >= .25:
            self.peak = max(self.peak, rss())
            self.sampled = now

    def finish(self):
        elapsed = self.last - self.start
        cpu = (time.process_time() - self.cpu) * 100 / elapsed
        end_rss = rss()
        if self.case in ("idle", "idle_after_edit"):
            self.ops = self.gaps
        median, p95 = distribution(self.ops)
        return dict(case=self.case, duration_ms=elapsed * 1000, samples=len(self.ops),
                    longest_gap_ms=max(self.gaps), frozen_ms=sum(g for g in self.gaps if g > 100),
                    over_16ms=sum(g > 16 for g in self.gaps), ticks=len(self.gaps),
                    p50_ms=median, p95_ms=p95, op_ms=self.ops, sync_ms=self.sync,
                    cpu_pct=cpu, rss_mb=end_rss / 2**20, start_rss_mb=self.start_rss / 2**20,
                    peak_rss_mb=max(end_rss, self.peak) / 2**20, files=self.files,
                    output_bytes=sum(self.files.values()), landed_ms=self.landed)
