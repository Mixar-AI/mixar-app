# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later

"""Real-scene native mesh overlap/conflict test. No worker executes Python.

The GIL stays on. This demonstrates the native mutation layer only, not the
requested full parallel bpy script feature. Run in an isolated background app.
"""

import json
import os
from pathlib import Path
import sys

import _bpy
import bpy
import numpy as np


def coordinates(mesh):
    result = np.empty((len(mesh.vertices), 3), dtype=np.float32)
    mesh.vertices.foreach_get("co", result.reshape(-1))
    return result


def main():
    args = sys.argv[sys.argv.index("--") + 1:]
    assert len(args) in (1, 2) and (len(args) == 1 or args[1] == 'transform')
    transform = len(args) == 2
    probe = lambda meshes, iterations: _bpy._mixar_task_mesh_probe(meshes, iterations, transform)
    output = Path(args[0]).resolve()
    output.mkdir(parents=True, exist_ok=False)
    assert sys._is_gil_enabled()
    assert bpy.app.background
    for obj in list(bpy.data.objects):
        bpy.data.objects.remove(obj, do_unlink=True)
    count, iterations = 250_000, 200
    initial = np.zeros((count, 3), dtype=np.float32)
    initial[:, 0] = np.arange(count) % 31
    initial[:, 1] = (np.arange(count) // 31) % 31
    objects, meshes = [], []
    for index in range(10):
        if index == 0:
            mesh = bpy.data.meshes.new(f"__mixar_mesh_probe_{index}")
            mesh.vertices.add(count)
            mesh.vertices.foreach_set("co", initial.reshape(-1))
        else:
            mesh = meshes[0].copy()
            mesh.name = f"__mixar_mesh_probe_{index}"
        obj = bpy.data.objects.new(f"NativeMeshProbe{index}", mesh)
        bpy.context.scene.collection.objects.link(obj)
        obj.location.x = index * 40
        objects.append(obj)
        meshes.append(mesh)

    independent = probe(meshes, iterations)
    # Distinct Mesh IDs initially share the position buffer through Blender's
    # implicit sharing; writes must separate their storage correctly.
    assert independent["initial_position_buffers"] == 1
    assert len({row["thread_id"] for row in independent["workers"]}) == 10
    assert all(row["completed"] == iterations and row["conflicts"] == 0
               for row in independent["workers"])
    expected = []
    for index, mesh in enumerate(meshes):
        reference = initial.copy()
        reference[:, 0] += np.float32(iterations * (index + 1) / 1024)
        np.testing.assert_array_equal(coordinates(mesh), reference)
        expected.append(reference)
    # CPU consumption above one core, with no internal worker pool in the loop.
    assert independent["cpu_over_wall"] > 1.25, independent

    # Two real scene objects share the exact same Mesh ID. All ten workers now
    # contend for that resource, and every update must survive.
    objects[1].data = meshes[0]
    shared = probe([objects[i % 2].data for i in range(10)], iterations)
    assert all(row["completed"] == iterations for row in shared["workers"])
    assert sum(row["conflicts"] for row in shared["workers"]) > 0
    expected[0][:, 0] += np.float32(iterations * sum(range(1, 11)) / 1024)
    expected[1] = expected[0]
    assert objects[0].data == objects[1].data
    for obj, reference in zip(objects, expected):
        np.testing.assert_array_equal(coordinates(obj.data), reference)

    # Unsupported geometry modes must reject before changing this mesh.
    def rejected_mode():
        try:
            probe([objects[0].data] * 10, 1)
        except RuntimeError:
            return
        raise AssertionError("Unsupported mesh mode was admitted")

    objects[0].shape_key_add(name="Basis")
    try:
        rejected_mode()
    finally:
        objects[0].shape_key_clear()
    np.testing.assert_array_equal(coordinates(objects[0].data), expected[0])
    bpy.context.view_layer.objects.active = objects[0]
    objects[0].select_set(True)
    bpy.ops.object.mode_set(mode="EDIT")
    try:
        rejected_mode()
    finally:
        bpy.ops.object.mode_set(mode="OBJECT")
    np.testing.assert_array_equal(coordinates(objects[0].data), expected[0])

    bpy.context.view_layer.update()
    names = [obj.name for obj in objects]
    filepath = str(output / "native-mesh-concurrency.blend")
    bpy.ops.wm.save_as_mainfile(filepath=filepath)
    bpy.ops.wm.open_mainfile(filepath=filepath)
    assert bpy.data.objects[names[0]].data == bpy.data.objects[names[1]].data
    assert len(bpy.context.scene.objects) == 10
    for name, reference in zip(names, expected):
        np.testing.assert_array_equal(coordinates(bpy.data.objects[name].data), reference)
    assert sys._is_gil_enabled()
    result = {"scope": "native_mesh_layer_not_parallel_bpy", "pid": os.getpid(),
              "gil_enabled": True, "matrix_transform": transform, "vertices_per_mesh": count, "iterations": iterations,
              "independent": independent, "shared_mesh": shared,
              "exact_geometry": True, "save_reopen": True, "scene_objects": 10,
              "edit_mode_rejected": True, "shape_keys_rejected": True}
    (output / "result.json").write_text(json.dumps(result, indent=2) + "\n")
    print("MIXAR_NATIVE_MESH_PROBE_PASSED", json.dumps(result))


if __name__ == "__main__":
    main()
