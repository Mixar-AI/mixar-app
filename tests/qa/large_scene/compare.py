# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Compare two complete runs. Exit 1 for regressions, 2 for invalid or incomparable runs."""
import argparse
import json
import math
from pathlib import Path
import sys

from bench_metrics import METRICS


def compare(old, new, threshold, metrics):
    for key in ("quick", "rendered", "fixture"):
        if old[key] != new[key]:
            raise ValueError(f"different {key}")
    for key in ("cases", "modes"):
        if set(old[key]) != set(new[key]) or not old[key]:
            raise ValueError(f"different or missing {key}")
    for run in (old, new):
        if run["failures"]:
            raise ValueError(f"failed cases: {run['failures']}")
        for case in run["cases"]:
            for mode in run["modes"]:
                if run["summary"][case][mode]["runs"] != run["repeat"] or run["repeat"] < 1:
                    raise ValueError(f"incomplete {case} {mode}")
    regressions = 0
    for case in old["cases"]:
        for mode in old["modes"]:
            a, b = (r["summary"][case][mode] for r in (old, new))
            for metric in metrics:
                if metric == "cpu_pct" and case not in ("idle", "idle_after_edit"):
                    continue
                x, y = a[metric], b[metric]
                if metric == "landed_ms" and x is None and y is None:
                    continue
                if not all(isinstance(v, (int, float)) and math.isfinite(v) and v >= 0 for v in (x, y)):
                    raise ValueError(f"invalid {case} {mode} {metric}")
                failed = y > x * (1 + threshold / 100)
                regressions += failed
                change = f"{(y / x - 1) * 100:+.1f}%" if x else ("new" if y else "0%")
                print(f"{'REGRESSION' if failed else 'ok':10} {mode:6} {case:21} {metric:16} "
                      f"{x:10.2f} -> {y:10.2f} {change}")
    print(f"{regressions} regressions above {threshold:g}%")
    return int(regressions > 0)


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("old", type=Path)
    p.add_argument("new", type=Path)
    p.add_argument("--threshold", type=float, default=10, help="percent increase allowed")
    p.add_argument("--metrics", nargs="+", choices=METRICS,
                   default=["longest_gap_ms", "frozen_ms", "p95_ms", "cpu_pct", "peak_rss_mb", "landed_ms"])
    args = p.parse_args(argv)
    if not math.isfinite(args.threshold) or args.threshold < 0:
        p.error("threshold must be finite and nonnegative")
    try:
        runs = [json.loads((path / "results.json").read_text(encoding="utf-8")) for path in (args.old, args.new)]
        return compare(*runs, args.threshold, args.metrics)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(f"INVALID comparison: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
