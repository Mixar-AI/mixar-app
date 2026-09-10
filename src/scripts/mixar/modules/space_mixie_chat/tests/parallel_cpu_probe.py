# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later

"""Standalone Python CPU-overlap evidence. This does NOT test bpy or Blender.

Run with an isolated free-threaded interpreter before attempting the Blender ABI
migration. No NumPy, native geometry kernel, sleep, or subprocess does the work.
"""

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import platform
import sys
import sysconfig
import threading
import time


def _work(task, iterations, first_wave, worker_count):
    if task < worker_count:
        first_wave.wait(timeout=30)
    started = time.perf_counter()
    cpu_started = time.thread_time()
    value = task + 1
    for _ in range(iterations):
        value = (value * 1664525 + 1013904223) & 0xFFFFFFFF
    cpu_seconds = time.thread_time() - cpu_started
    finished = time.perf_counter()
    return {
        "task": task,
        "pid": os.getpid(),
        "native_thread_id": threading.get_native_id(),
        "started": started,
        "finished": finished,
        "cpu_seconds": cpu_seconds,
        "checksum": value,
    }


def _trial(worker_count, task_count, iterations):
    gate = threading.Barrier(worker_count)
    started = time.perf_counter()
    with ThreadPoolExecutor(max_workers=worker_count) as pool:
        futures = [
            pool.submit(_work, task, iterations, gate, worker_count)
            for task in range(task_count)
        ]
        tasks = [future.result() for future in futures]
    elapsed = time.perf_counter() - started
    cpu = sum(task["cpu_seconds"] for task in tasks)
    return {
        "workers": worker_count,
        "wall_seconds": elapsed,
        "sum_thread_cpu_seconds": cpu,
        "cpu_to_wall_ratio": cpu / elapsed,
        "tasks": tasks,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--iterations", type=int, default=1_000_000)
    args = parser.parse_args()
    if args.iterations <= 0:
        parser.error("iterations must be positive")
    # Exclusive creation prevents a diagnostic run from overwriting old evidence.
    with args.output.open("x", encoding="utf-8") as output:
        gil_probe = getattr(sys, "_is_gil_enabled", lambda: True)
        before = gil_probe()
        trials = [_trial(workers, 10, args.iterations) for workers in (1, 2, 4, 10)]
        after = gil_probe()
        reference = [task["checksum"] for task in trials[0]["tasks"]]
        consistent = all(
            [task["checksum"] for task in trial["tasks"]] == reference
            for trial in trials
        )
        same_process = all(
            task["pid"] == os.getpid() for trial in trials for task in trial["tasks"]
        )
        ten_threads = len({task["native_thread_id"] for task in trials[-1]["tasks"]}) == 10
        parallel_cpu = max(trial["cpu_to_wall_ratio"] for trial in trials[1:]) > 1.2
        passed = consistent and same_process and ten_threads and parallel_cpu and not before and not after
        report = {
            "scope": "standalone_python_cpu_only_not_bpy",
            "python": sys.version,
            "executable": sys.executable,
            "platform": platform.platform(),
            "logical_cpus": os.cpu_count(),
            "Py_GIL_DISABLED": sysconfig.get_config_var("Py_GIL_DISABLED"),
            "gil_before": before,
            "gil_after": after,
            "iterations_per_task": args.iterations,
            "same_process": same_process,
            "ten_native_threads": ten_threads,
            "serial_checksums_match": consistent,
            "parallel_cpu_observed": parallel_cpu,
            "passed": passed,
            "trials": trials,
        }
        json.dump(report, output, indent=2)
        output.write("\n")
    for trial in trials:
        print(
            f"workers={trial['workers']} wall={trial['wall_seconds']:.3f}s "
            f"thread_cpu/wall={trial['cpu_to_wall_ratio']:.2f}"
        )
    print(f"standalone_python_cpu_passed={passed}; bpy_tested=False")
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
