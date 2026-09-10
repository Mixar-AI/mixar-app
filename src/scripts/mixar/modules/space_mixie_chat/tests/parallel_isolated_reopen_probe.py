# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later

"""Independently reopen both isolated diagnostic outputs in normal GIL-on Mixar.

Run with --python-exit-code 1 --python THIS_FILE -- FRESH_OUTPUT GIL_DIR NOGIL_DIR.
This checks persistence and geometry; it does not establish GUI or general bpy safety.
"""

from array import array
import json
import os
from pathlib import Path
import sys
from math import sin, pi

import _bpy
import bpy
from mathutils import Matrix


def verify(source, expected_gil):
    receipt = json.loads((source / "result.json").read_text())
    assert receipt["gil_enabled"] is expected_gil
    assert receipt["exact_geometry"] and receipt["startup_scripts_skipped"]
    assert len(receipt["workers"]) == 10
    bpy.ops.wm.open_mainfile(filepath=str(source / "parallel-python-diagnostic.blend"))
    assert len(bpy.context.scene.objects) == 10
    assert len(bpy.data.scenes) == 1
    bpy.context.view_layer.update()
    checked = 0
    for index in range(10):
        obj = bpy.context.scene.objects[f"ParallelPython{index}"]
        assert obj.type == "MESH" and not obj.hide_viewport
        assert obj.data.users == 1
        assert obj.rotation_mode == ('XYZ', 'XZY', 'YXZ', 'YZX', 'ZXY', 'ZYX')[index % 6]
        expected_transform = ((index * 0.02, index * 0.01, index * 0.06),
                              (0, 0, index * 0.01),
                              (0.92 + index * 0.01, 0.96 + index * 0.005, 1))
        for name, expected in zip(('location', 'rotation_euler', 'scale'), expected_transform):
            assert array('f', getattr(obj, name)) == array('f', expected)
        matrix = (Matrix.Translation(obj.location) @ obj.rotation_euler.to_matrix().to_4x4()
                  @ Matrix.Diagonal((*obj.scale, 1)))
        assert all(abs(obj.matrix_world[row][col] - matrix[row][col]) < 1e-5
                   for row in range(4) for col in range(4))
        assert len(obj.data.vertices) == 4096
        values = array("f", [0]) * (4096 * 3)
        obj.data.vertices.foreach_get("co", values)
        expected = array("f", (v for y in range(64) for x in range(64) for v in
                              (index % 5 * 3 + x / 63 * 2,
                               index // 5 * 3 + y / 63 * 2,
                               sin(pi * x / 63) * sin(pi * y / 63) * (0.35 + index * 0.03))))
        expected[0] += 0.005
        assert values == expected
        assert len(obj.data.polygons) == 3969
        assert len(obj.data.edges) == 8064 and len(obj.data.loops) == 15876
        indices = array("i", [0]) * len(obj.data.loops)
        obj.data.loops.foreach_get("vertex_index", indices)
        expected_indices = array("i", (v for y in range(63) for x in range(63) for v in
                                       (y * 64 + x, y * 64 + x + 1,
                                        (y + 1) * 64 + x + 1, (y + 1) * 64 + x)))
        assert indices == expected_indices
        assert all(poly.loop_start == i * 4 and poly.loop_total == 4
                   for i, poly in enumerate(obj.data.polygons))
        checked += len(values)
    bpy.context.view_layer.update()
    assert sys._is_gil_enabled()
    return {"source": str(source), "source_gil_enabled": expected_gil,
            "objects": 10, "coordinates_checked": checked, "faces_checked": 39690, "object_transforms_and_matrices_verified": True, "euler_orders_verified": True,
            "python_cpu_over_wall": receipt["python_cpu_over_wall"]}


def main():
    args = sys.argv[sys.argv.index("--") + 1:]
    assert len(args) == 3
    output, gil, nogil = (Path(arg).resolve() for arg in args)
    output.mkdir(parents=True, exist_ok=False)
    assert sys._is_gil_enabled()
    assert not _bpy._mixar_parallel_diagnostic
    assert "bootstrap" in sys.modules
    try:
        _bpy._mixar_task_launch_probe(lambda *args: (_ for _ in ()).throw(AssertionError('callback ran')))
    except RuntimeError:
        pass
    else:
        raise AssertionError('Normal startup admitted launch fault injection')
    results = [verify(gil, True), verify(nogil, False)]
    for directory in (gil, nogil):
        for case in ('success', 'cancel', 'exception', 'after-cancel', 'main-access'):
            source = directory / 'source-host' / case
            receipt = json.loads((source / 'result.json').read_text())
            bpy.ops.wm.open_mainfile(filepath=str(source / 'parallel-scripts.blend'),
                                     use_scripts=False, load_ui=False)
            count = 1 if case == 'after-cancel' else 10
            assert len(bpy.context.scene.objects) == count
            assert receipt['mesh_objects'] == count and receipt['undo_recorded']
            objects = sorted(bpy.context.scene.objects, key=lambda obj: obj.location.x)
            for index, obj in enumerate(objects):
                assert tuple(obj.location) == (index * 2 + (0.25 if case == 'main-access' else 0),
                                              0, 3 if case == 'main-access' else 0)
                assert tuple(obj.scale) == (1, 1, 1 + index / 8)
                assert len(obj.data.vertices) == 8 and len(obj.data.polygons) == 6
                assert set(v.co.z for v in obj.data.vertices) == {-0.5, 0.5}
            if case in ('cancel', 'exception', 'main-access'):
                assert all(row['error']['type'] == 'InterruptedError' for row in receipt['tasks'])
        for count in (0, 1, 3):
            source = directory / f'launch-failure-{count}'
            receipt = json.loads((source / 'result.json').read_text())
            assert receipt['launch_error'] and receipt['undo_recorded']
            assert receipt['scope'] == 'native_launch_fault_probe_shared_scene'
            bpy.ops.wm.open_mainfile(filepath=str(source / 'parallel-scripts.blend'))
            mesh = bpy.data.objects['__MixarLaunchRecovery'].data
            assert len(mesh.vertices) == 10 and len(bpy.context.scene.objects) == 11
            for index, row in enumerate(receipt['tasks']):
                value = tuple(mesh.vertices[index].co)
                assert value[:2] == (index, 0)
                if index >= count:
                    assert row['status'] == 'not_started' and value[2] == 0
                    assert row['native_thread_id'] is None and not row['execution_started']
                elif row['status'] == 'success':
                    assert value[2] == index + 1 and row['result'] == index + 100
                else:
                    assert row['status'] == 'error' and value[2] in (0, index + 1)
            if count:
                assert receipt['tasks'][0]['status'] == 'success' and mesh.vertices[0].co.z == 1
    result = {"pid": os.getpid(), "normal_startup_gil_enabled": True,
              "save_reopen": True, "launch_failure_reopen_cases": 6,
              "source_host_reopen_cases": 10, "conditions": results}
    (output / "result.json").write_text(json.dumps(result, indent=2) + "\n")
    print("MIXAR_ISOLATED_REOPEN_PROBE_PASSED", json.dumps(result))


if __name__ == "__main__":
    main()
