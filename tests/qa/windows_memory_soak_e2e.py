# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Check post-warm-up process growth during repeated large-scene work in isolated offline windows.

Set QA_HARNESS, MIXAR_QA_PORT and QA_SCENARIO_OUT. MIXAR_SOAK_CASES accepts comma
or space separated case names. MIXAR_SOAK_OBJECTS and MIXAR_SOAK_ROUNDS set the load.
"""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time

from large_scene import run
from large_scene.bench_metrics import GROUPS
from large_scene.soak_metrics import (LIMIT_KIB, OPEN_WARMUP, STEP_KIB, UNDO_MIB, UNDO_STEPS, WARMUP,
                                      WINDOW_HANDLES, WINDOWS, check)
from windows_qa import binary, evidence

CASES = ("undo_redo", "duplicate_delete", "select_toggle", "orbit_solid", "autosave",
         "prompt_checkpoint", "agent_script_single", "open_file", "scene_tabs")


def options(argv):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cases", nargs="+", choices=CASES)
    parser.add_argument("--objects", type=int, default=os.getenv("MIXAR_SOAK_OBJECTS", "10000"))
    parser.add_argument("--rounds", type=int, default=os.getenv("MIXAR_SOAK_ROUNDS", "36"),
                        help="includes 16 warm-up rounds, then four equal windows (minimum 24)")
    args = parser.parse_args(argv)
    if not args.cases:
        chosen = os.getenv("MIXAR_SOAK_CASES", "").replace(",", " ").split()
        args.cases = chosen or list(CASES)
    if set(args.cases) - set(CASES) or len(set(args.cases)) != len(args.cases):
        parser.error("choose distinct cases from " + ", ".join(CASES))
    if args.objects < 2:
        parser.error("at least two objects required")
    width, extra = divmod(args.rounds - WARMUP, WINDOWS)
    if extra or width < 2:
        parser.error(f"rounds must be {WARMUP} + 4 times a window size of at least 2")
    return args


def preserve(source, target):
    target.mkdir(exist_ok=True)
    for pattern in ("app.log", "command.json", "job.json", "stalls.jsonl", "*.crash.txt", "samples.jsonl"):
        for path in source.glob(pattern):
            shutil.copyfile(path, target / path.name)


def replay(args, scene, root, case, rounds):
    group = "input" if case in GROUPS["input"] else "loop"
    result = dict(case=case, rounds=rounds, samples=[], failures=[])
    start = time.monotonic()
    try:
        # Keep profiles, checkpoint stores and quit copies out of the evidence bundle.
        # Windows can hold a driver cache open for a moment after the app is gone.
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            work = Path(tmp).resolve() / case
            try:
                run.windowed(args, scene, work, group, "mixar", [case], soak=rounds, objects=args.objects)
                if not (work / "complete").is_file():
                    result["failures"].append("missing completion marker")
            finally:
                preserve(work, root)
    except subprocess.TimeoutExpired:
        result["failures"].append(f"timeout after {args.timeout:g}s")
    except Exception as exc:
        result["failures"].append(str(exc) or type(exc).__name__)
    try:
        with (root / "samples.jsonl").open(encoding="utf-8") as stream:
            for line in stream:
                result["samples"].append(json.loads(line))
        samples = result["samples"]
        known = WINDOW_HANDLES if case == "open_file" and sys.platform == "win32" else 0
        stats = check(samples, rounds, sys.platform, known,
                      OPEN_WARMUP if case == "open_file" else WARMUP)
        if len({row["pid"] for row in samples}) != 1:
            raise ValueError("app process changed")
        result["failures"].extend(stats.pop("failures"))
        result.update(stats)
    except Exception as exc:
        result["failures"].append(str(exc) or type(exc).__name__)
    result["seconds"] = round(time.monotonic() - start, 2)
    return result


def table(results):
    print(f"{'case':20} rounds memory  start MiB   end MiB  KiB/round  handles +/-  verdict")
    for row in results:
        metrics = f"{'-':7} {'-':>9} {'-':>9} {'-':>10} {'-':>12}"
        if "medians" in row:
            # Prefer the counter responsible for a failure over a larger one-off jump.
            rates = row["kib_per_round"]
            key = max(rates, key=lambda k: (k in row["failures"], rates[k]))
            memory = row["medians"][key]
            handles = row["medians"]["handles"]
            metrics = (f"{key:7} {memory[0] / 2**20:9.1f} {memory[-1] / 2**20:9.1f} "
                       f"{rates[key]:10.1f} {handles[-1] - handles[0]:+12g}")
        status = "FAIL" if row["failures"] else "PASS"
        print(f"{row['case']:20} {len(row['samples']):6} {metrics}  {status}")
        if row["failures"]:
            print("  " + " ".join(", ".join(row["failures"]).split())[:160])


def main(argv=None):
    config = options(argv)
    root = evidence("soak")
    report = dict(platform=sys.platform, objects=config.objects, warmup=WARMUP, windows=WINDOWS,
                  undo_steps=UNDO_STEPS, undo_mib=UNDO_MIB, limit_kib=LIMIT_KIB, step_kib=STEP_KIB,
                  memory_unit="bytes", results=[])
    output = root / "results.json"
    with tempfile.TemporaryDirectory() as tmp:
        # Keep object count high but limit geometry and packed data for repeated writes and opens.
        try:
            args = run.options(["--mixar", binary(), "--modes", "mixar", "--quick", "--gpu",
                                "--out", str(Path(tmp) / "fixture"), "--objects", str(config.objects),
                                "--polygons", str(config.objects * 12), "--timeout", "60"])
            try:
                scene, report["fixture"] = run.scene_file(args)
            finally:
                preserve(args.out / "generate", root / "generate")
        except Exception as exc:
            report["error"] = str(exc) or type(exc).__name__
            output.write_text(json.dumps(report, indent=2), encoding="utf-8")
            print("FAIL fixture", " ".join(report["error"].split())[:160])
            return 1

        for case in config.cases:
            opens = case == "open_file"
            width = (config.rounds - WARMUP) // WINDOWS * (2 if opens else 1)
            rounds = (OPEN_WARMUP if opens else WARMUP) + WINDOWS * width
            # Includes startup and shutdown.
            args.timeout = max(72, rounds * (5 if opens else 2.5))
            report["results"].append(replay(args, scene, root / case, case, rounds))
            output.write_text(json.dumps(report, indent=2, allow_nan=False), encoding="utf-8")
    table(report["results"])
    return int(any(row["failures"] for row in report["results"]))


if __name__ == "__main__":
    sys.exit(main())
