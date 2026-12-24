# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Run matched walks in separate processes so allocator history cannot cross cases."""

import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
from types import SimpleNamespace

import bpy


def measure(count, force):
    api = SimpleNamespace(**runpy.run_path(str(Path(__file__).with_name("undo_relocation_e2e.py"))))
    fixture = runpy.run_path(str(Path(__file__).with_name("undo_population.py")))
    fixture["populate"](api, count, False)
    for step in range(3):
        bpy.data.objects["Mover"].location.x = step + 1
        api.push("Move")
    samples = []
    for cycle in range(3):
        for i, op in enumerate((bpy.ops.ed.undo,) * 3 + (bpy.ops.ed.redo,) * 3):
            decode = force and not cycle and not i
            with api.environment(MIXAR_UNDO_REREAD_ALL=str(int(decode))):
                api.operator(op)
            api.window().view_layer.update()
            rows = json.loads(bpy.context.window_manager.mixar_undo_history)["steps"]
            row = next(r for r in rows if r["cursor"])
            assert row["last_reread"] >= count if decode else not row["last_reread"], row
        assert bpy.data.objects["Mover"].location.x == 3
        samples.append(fixture["footprint"]())
    print("FOOTPRINT", json.dumps(samples), flush=True)


def run(count):
    results = []
    # macOS keeps freed pages in its malloc zones. Return them so growth means live memory.
    env = {**os.environ, "MallocSpaceEfficient": "1"}
    for force in (0, 1):
        cmd = [bpy.app.binary_path, "-b", "--factory-startup", "--offline-mode",
               "--python-exit-code", "1", "-P", __file__, "--", str(count), str(force)]
        output = subprocess.check_output(cmd, text=True, env=env)
        results.append(json.loads(next(row.split(" ", 1)[1] for row in output.splitlines()
                                       if row.startswith("FOOTPRINT "))))
    print("MEMORY", count, results, flush=True)
    control, reread = results
    assert max(reread[-2:]) <= max(control[-2:]) + 64 * 1024**2, results


if __name__ == "__main__":
    args = sys.argv[sys.argv.index("--") + 1:]
    if len(args) == 1:
        run(int(args[0]))
    else:
        measure(int(args[0]), bool(int(args[1])))
