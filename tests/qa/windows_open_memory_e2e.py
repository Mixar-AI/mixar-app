# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Find what keeps memory when a large file is opened again and again on Windows.

Replays variants of windows_open_handles_e2e.py on the 10,000 object soak fixture.
Two samples after warm-up show whether the growth sits in a Windows heap, in regions
of one size or in Python objects. The two long cases open the file until the allocator
has settled, and the rate over their last third decides whether the test passes.
`trimmed` asks tbbmalloc to return its free memory after every open, and `small` shows
whether the growth follows the size of the file.
"""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import ctypes as c
import gc
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile

# The app runs this file as a script, without its folder on the path.
sys.path.insert(0, str(Path(__file__).resolve().parent))
import windows_open_handles_e2e as probe  # noqa: E402

probe.WARMUP, probe.OPENS = 16, 48
# Name: replay of the shared script, app flags.
CASES = {
    "long": ("background", ()),
    "long_window": ("normal", ()),
    "trimmed": ("background", ()),
    "small": ("background", ()),
}
LONG = 128, 192  # Opens before the second and the last sample.
CLEAN_ALL_BUFFERS = 0  # TBBMALLOC_CLEAN_ALL_BUFFERS
TIMEOUT = 900
LIMIT_KIB = 640
MIB = 2 ** 20
MEM_COMMIT, MEM_PRIVATE, MEM_MAPPED = 0x1000, 0x20000, 0x40000


class Counters(c.Structure):
    """PROCESS_MEMORY_COUNTERS_EX."""
    _fields_ = [("size", c.c_uint32), ("faults", c.c_uint32)] + [
        (name, c.c_size_t) for name in ("peak_rss", "rss", "peak_paged", "paged", "peak_nonpaged",
                                        "nonpaged", "pagefile", "peak_pagefile", "private")]


class Region(c.Structure):
    """MEMORY_BASIC_INFORMATION, 64 bit."""
    _fields_ = [("base", c.c_size_t), ("allocation", c.c_size_t), ("allocation_protect", c.c_uint32),
                ("partition", c.c_uint16), ("size", c.c_size_t), ("state", c.c_uint32),
                ("protect", c.c_uint32), ("type", c.c_uint32)]


class HeapSummary(c.Structure):
    _fields_ = [("size", c.c_uint32), ("allocated", c.c_size_t), ("committed", c.c_size_t),
                ("reserved", c.c_size_t), ("maximum", c.c_size_t)]


class Memory:
    """Stands in for the handle census of the shared replay."""

    def __init__(self):
        self.trim = None
        if "trimmed" in sys.argv:
            self.trim = c.CDLL("tbbmalloc").scalable_allocation_command
            self.trim.argtypes = c.c_int, c.c_void_p
        self.kernel = c.WinDLL("kernel32", use_last_error=True)
        self.kernel.GetCurrentProcess.restype = c.c_void_p
        self.info = self.kernel.K32GetProcessMemoryInfo
        self.info.argtypes = c.c_void_p, c.c_void_p, c.c_uint32
        self.query = self.kernel.VirtualQuery
        self.query.argtypes, self.query.restype = (c.c_void_p, c.c_void_p, c.c_size_t), c.c_size_t
        self.heaps = self.kernel.GetProcessHeaps
        self.heaps.argtypes = c.c_uint32, c.c_void_p
        self.summary = self.kernel.HeapSummary
        self.summary.argtypes = c.c_void_p, c.c_uint32, c.c_void_p

    def total(self):
        if self.trim:
            self.trim(CLEAN_ALL_BUFFERS, None)
        value = Counters(size=c.sizeof(Counters))
        if not self.info(self.kernel.GetCurrentProcess(), c.byref(value), value.size):
            raise c.WinError(c.get_last_error())
        return value.private

    def sample(self, opened):
        gc.collect()
        regions, spans = {}, Counter()
        address, region = 0, Region()
        while self.query(address, c.byref(region), c.sizeof(region)):
            if region.state == MEM_COMMIT and region.type in (MEM_PRIVATE, MEM_MAPPED):
                spans[region.type, region.allocation] += region.size
            address = region.base + region.size
        for (kind, _), size in spans.items():
            label = f"{'private' if kind == MEM_PRIVATE else 'mapped'} {size / 1024:.0f} KiB"
            count, total = regions.get(label, (0, 0))
            regions[label] = count + 1, total + size
        handles = (c.c_void_p * 256)()
        heaps = {}
        for i in range(min(self.heaps(len(handles), handles), len(handles))):
            info = HeapSummary(size=c.sizeof(HeapSummary))
            if self.summary(handles[i], 0, c.byref(info)):
                heaps[f"{handles[i]:#x}"] = [info.allocated, info.committed]
        return dict(opened=opened, private=self.total(), regions=regions, heaps=heaps,
                    python_blocks=sys.getallocatedblocks(), python_objects=len(gc.get_objects()))


def slope(values):
    middle = (len(values) - 1) / 2
    mean = sum(values) / len(values)
    return (sum((i - middle) * (v - mean) for i, v in enumerate(values))
            / sum((i - middle) ** 2 for i in range(len(values))))


def report(data):
    totals, (_, warm, last) = data["totals"], data["samples"]
    opens = last["opened"] - warm["opened"]
    rate = slope(totals[warm["opened"]:]) / 1024
    print(f"\n{data['variant']}: {rate:+.0f} KiB per round, private MiB",
          *[f"{v / MIB:.0f}" for v in totals[::max(4, len(totals) // 16)]])
    print(f"  python blocks {(last['python_blocks'] - warm['python_blocks']) / opens:+.0f},"
          f" objects {(last['python_objects'] - warm['python_objects']) / opens:+.0f} per round")
    rows = []
    for heap in warm["heaps"].keys() | last["heaps"].keys():
        a, b = (s["heaps"].get(heap, (0, 0)) for s in (warm, last))
        rows.append((b[1] - a[1], f"heap {heap} allocated {(b[0] - a[0]) / opens / 1024:+.0f}"))
    for label in warm["regions"].keys() | last["regions"].keys():
        a, b = (s["regions"].get(label, (0, 0)) for s in (warm, last))
        rows.append((b[1] - a[1], f"{label} count {a[0]} -> {b[0]}"))
    for size, label in sorted(rows, key=lambda row: -abs(row[0]))[:10]:
        print(f"  {size / opens / 1024:+9.0f} KiB per round  {label}")
    return rate


def main():
    if sys.platform != "win32":
        print("SKIP Windows memory census")
        return 0
    from large_scene import run
    from windows_qa import binary, evidence

    exe, out = binary(), evidence("open-memory")
    failed = False
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        root = Path(tmp).resolve()
        scenes = {}
        for objects in (10000, 100):
            fixture = run.options(["--mixar", exe, "--modes", "mixar", "--quick",
                                   "--objects", str(objects), "--polygons", str(objects * 12),
                                   "--out", str(root / f"fixture{objects}"), "--timeout", "60"])
            blend, _ = run.scene_file(fixture)
            scenes[objects] = blend.rename(blend.with_suffix(".mixar"))

        def replay(case):
            variant, extra = CASES[case]
            work, result = root / case, out / (case + ".json")
            flags = ["--background"] if variant == "background" else ["-p", "10", "10", "960", "640"]
            scene = scenes[100 if case == "small" else 10000]
            command = [exe, *flags, *extra, *run.flags(), "--python", str(Path(__file__).resolve()),
                       "--", "--census-child", variant, str(scene), str(result), case]
            try:
                run.launch(work, "mixar", command, TIMEOUT, gpu=True)
                return dict(json.loads(result.read_text(encoding="utf-8")), variant=case)
            finally:
                if (work / "app.log").exists():
                    shutil.copyfile(work / "app.log", out / (case + ".log"))

        # Private memory of one process does not depend on the other.
        with ThreadPoolExecutor(2) as pool:
            for case, job in [(case, pool.submit(replay, case)) for case in CASES]:
                try:
                    rate = report(job.result())
                    failed |= case.startswith("long") and rate >= LIMIT_KIB
                except Exception as exc:
                    print("FAIL", case, " ".join(str(exc).split())[:200])
                    failed = True
    return int(failed)


if __name__ == "__main__":
    if "--census-child" in sys.argv:
        # Blender replaces __main__ on load. Keep the timer and its globals in a module.
        import windows_open_memory_e2e as census
        census.probe.Census = census.Memory
        if sys.argv[-1].startswith("long"):
            census.probe.WARMUP, census.probe.OPENS = census.LONG
        census.probe.child(*sys.argv[sys.argv.index("--census-child") + 1:][:3])
    else:
        sys.exit(main())
