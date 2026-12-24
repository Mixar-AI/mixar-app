# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Orbit and select in one large scene with Vulkan, then with OpenGL.

Prints the frame times of both and the scopes that took the slow frames.
"""
from collections import Counter
import json
import sys

from windows_large_scene_bench_e2e import run
from windows_qa import binary, evidence

CASES = ["select_toggle", "orbit_solid"]


def scopes(folder):
    """Median milliseconds per scope over the slow frames of all runs."""
    values = {}
    for log in sorted(folder.glob("*/stalls.jsonl")):
        for line in log.read_text(encoding="utf-8", errors="replace").splitlines():
            row = json.loads(line)
            if "top" not in row:
                continue
            for name, ms in Counter({f"{x['k']}:{x['n']}"[:90]: x["ms"] for x in row["top"]}).items():
                values.setdefault(name, []).append(ms)
            values.setdefault("whole frame", []).append(row["ms"])
    rows = [(len(v), sorted(v)[len(v) // 2], name) for name, v in values.items()]
    return sorted(rows, reverse=True)[:14]


def main():
    exe, root = binary(), evidence("orbit")
    scene, failed = [], False
    for backend in ("vulkan", "opengl"):
        out = root / backend
        data = run(exe, out, CASES, "--gpu-backend", backend, *(scene or ["--objects", "30000"]))
        scene = ["--scene", data["scene"]]
        failed |= bool(data["failures"])
        print(backend, *data["failures"][:3], flush=True)
        for case in CASES:
            row = data["summary"].get(case, {}).get("mixar", {})
            print(f"   {case}: " + ", ".join(f"{k} {v:.1f}" for k, v in row.items() if v is not None), flush=True)
        for count, ms, name in scopes(out):
            print(f"   {count:4} slow frames, median {ms} ms  {name}", flush=True)
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
