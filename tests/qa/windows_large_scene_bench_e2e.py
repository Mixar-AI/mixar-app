# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Repeat the same deterministic generator on each build. Never borrow another build's file."""
import json
import os
from pathlib import Path
import subprocess
import sys

from large_scene.bench_metrics import CASES
from qa_child import owned
from windows_qa import HERE, binary, evidence, tail

METRICS = ("longest_gap_ms", "p50_ms", "cpu_pct", "rss_mb", "landed_ms")
MAIN = [case for case in CASES if case != "mouse_move"]


def run(exe, out, cases, *options):
    command = [sys.executable, "-u", str(HERE / "large_scene" / "run.py"),
               "--mixar", exe, "--modes", "mixar", "--gpu", "--repeat", "2",
               "--out", str(out), *options, "--cases", *cases]
    log = out.with_suffix(".log")
    env = dict(os.environ, PYTHONUTF8="1", PYTHONIOENCODING="utf-8")
    with log.open("wb") as output:
        with owned(command, env=env, stdout=output, stderr=subprocess.STDOUT) as proc:
            status = proc.wait(timeout=5600 if len(cases) > 1 else 1300)
    report = out / "results.json"
    if not report.is_file():
        raise RuntimeError(f"Runner exit {status}\n" + "\n".join(tail(log)))
    data = json.loads(report.read_text(encoding="utf-8"))
    if status != int(bool(data["failures"])) or data["repeat"] != 2 or data["cases"] != cases:
        raise RuntimeError(f"Invalid runner result (exit {status})")
    return data


def cuda_skip(out, data):
    # Never downgrade a crash, timeout, delivery assertion, or partial measurement.
    if data["rows"] or len(data["failures"]) != 2:
        return None
    for n, failure in enumerate(data["failures"], 1):
        name = f"{n:02d}-mixar-input"
        if not failure.startswith(name + " invalid (app exited with 2)"):
            return None
        log = (out / name / "app.log").read_text(encoding="utf-8", errors="replace")
        if "bench_actions.py" not in log or "AssertionError: no CUDA device" not in log:
            return None
    return "no CUDA device exposed by Cycles (check bundled CUDA kernels)"


def missing_kernels(exe):
    # A device can enumerate even when this build ships no CUDA kernels.
    cycles = Path(exe).parent / "5.3" / "scripts" / "addons_core" / "cycles"
    lib = cycles / "lib"
    return cycles.is_dir() and not (any(lib.glob("kernel_sm_*.cubin.zst")) or
                                    any(lib.glob("kernel_compute_*.ptx.zst")))


def table(summary, skipped):
    print(f"{'case':21} {'longest_gap_ms':>14} {'p50_ms':>10} {'cpu%':>10} {'rss_MiB':>10} {'landed_ms':>10}")
    failed = False
    for case in CASES:
        if case == "mouse_move" and skipped:
            print("SKIP mouse_move", skipped)
            continue
        row = summary.get(case, {}).get("mixar", {})
        if row.get("runs") != 2:
            print("FAIL", case, "incomplete repeats")
            failed = True
            continue
        print(f"{case:21}    ", " ".join(f"{row[k]:10.2f}" if row[k] is not None else f"{'-':>10}"
                                     for k in METRICS))
    return failed


def main():
    exe, root = binary(), evidence("bench")
    primary, mouse = root / "main", root / "mouse"
    data = run(exe, primary, MAIN, "--objects", "30000")
    failures, summary = data["failures"], data["summary"]
    skipped = None
    if "scene" in data:
        # Only the rendered gesture needs CUDA. Give it a separate input group
        # so a failed setup cannot invalidate undo, selection, or solid orbit.
        if os.name == "nt" and missing_kernels(exe):
            skipped = "Windows build has no precompiled CUDA kernels"
        else:
            try:
                extra = run(exe, mouse, ["mouse_move"], "--scene", data["scene"], "--rendered")
                skipped = cuda_skip(mouse, extra)
                if not skipped:
                    failures.extend(extra["failures"])
                    summary.update(extra["summary"])
            except Exception as error:
                failures.append(str(error))
    (root / "medians.json").write_text(json.dumps(dict(summary=summary, failures=failures,
        skipped={"mouse_move": skipped} if skipped else {}), indent=2), encoding="utf-8")
    for error in failures:
        print("FAIL", error[:220])
    incomplete = table(summary, skipped)
    return int(bool(failures or incomplete))


if __name__ == "__main__":
    sys.exit(main())
