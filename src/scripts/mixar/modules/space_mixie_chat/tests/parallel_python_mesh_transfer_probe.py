# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later

"""Ten real Python workers exercise scoped bpy foreach_get/foreach_set bindings.

The worker program is fixed in the experimental app. This does not admit
arbitrary bpy scripts or prove GIL-free Python CPU execution.
"""

import json
import os
from pathlib import Path
import sys

import _bpy
import bpy
import numpy as np
from mathutils import Matrix


def snapshot(mesh):
    values = np.empty(len(mesh.vertices) * 3, dtype=np.float32)
    mesh.vertices.foreach_get("co", values)
    return values


def main():
    output = Path(sys.argv[sys.argv.index("--") + 1]).resolve()
    output.mkdir(parents=True, exist_ok=False)
    assert sys._is_gil_enabled()
    for obj in list(bpy.data.objects):
        bpy.data.objects.remove(obj, do_unlink=True)
    meshes, names = [], []
    count = 4096
    for index in range(10):
        if index == 0:
            mesh = bpy.data.meshes.new(f"__mixar_transfer_probe_{index}")
            mesh.vertices.add(count)
            normals = mesh.attributes.new(name="custom_normal", type="FLOAT_VECTOR", domain="POINT")
            normal_values = np.tile(np.array((0.6, 0.8, 0), dtype=np.float32), count)
            normals.data.foreach_set("vector", normal_values)
        else:
            mesh = meshes[0].copy()
            mesh.name = f"__mixar_transfer_probe_{index}"
        obj = bpy.data.objects.new(f"PythonTransferProbe{index}", mesh)
        bpy.context.scene.collection.objects.link(obj)
        meshes.append(mesh)
        names.append(obj.name)

    serial = meshes[0].copy()
    serial.transform(Matrix.Identity(4))
    serial.transform(Matrix(((0, -2, 0, 0.5), (1, 0, 0, 0.25),
                             (0, 0, 0.5, 0.125), (0, 0, 0, 1))))
    serial.transform(Matrix(((0, 1, 0, -0.25), (-0.5, 0, 0, 0.25),
                             (0, 0, 2, -0.25), (0, 0, 0, 1))))
    normal_reference = np.empty(count * 3, dtype=np.float32)
    serial.attributes['custom_normal'].data.foreach_get('vector', normal_reference)
    bpy.data.meshes.remove(serial)
    def check_normals(mesh):
        values = np.empty(count * 3, dtype=np.float32)
        mesh.attributes['custom_normal'].data.foreach_get('vector', values)
        np.testing.assert_array_equal(values, normal_reference)
    result = _bpy._mixar_python_mesh_transfer_probe(meshes)
    assert result["simultaneously_detached"] == 10
    assert len({row["native_thread_id"] for row in result["workers"]}) == 10
    expected = []
    for index, (mesh, row) in enumerate(zip(meshes, result["workers"])):
        reference = index + (np.arange(count * 3) % 8).astype(np.float32) / 8
        reference[0] += 0.5
        np.testing.assert_array_equal(snapshot(mesh), reference)
        assert row["checksum"] == float(reference.sum(dtype=np.float64))
        assert row["snapshot_preserved"] and row["invalid_inputs_rejected"]
        assert row["ordinary_bpy_methods"] and row["native_transform_verified"]
        check_normals(mesh)
        expected.append(reference)

    bpy.context.view_layer.update()
    filepath = str(output / "python-native-transfers.blend")
    bpy.ops.wm.save_as_mainfile(filepath=filepath)
    bpy.ops.wm.open_mainfile(filepath=filepath)
    assert len(bpy.context.scene.objects) == 10
    for name, reference in zip(names, expected):
        np.testing.assert_array_equal(snapshot(bpy.data.objects[name].data), reference)
        check_normals(bpy.data.objects[name].data)
    assert sys._is_gil_enabled()
    result.update(pid=os.getpid(), gil_enabled=True, exact_geometry=True, save_reopen=True, custom_normals_match_serial=True)
    (output / "result.json").write_text(json.dumps(result, indent=2) + "\n")
    print("MIXAR_PYTHON_MESH_TRANSFER_PROBE_PASSED", json.dumps(result))


if __name__ == "__main__":
    main()
