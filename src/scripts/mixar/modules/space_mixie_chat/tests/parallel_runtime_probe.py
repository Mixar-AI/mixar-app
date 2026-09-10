# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later

"""Run inside the experimental app; this is a SERIAL ABI regression probe.

mixar --background --factory-startup --python-exit-code 1 --python <this> -- <out>
Uses a fresh output directory. Saves and reopens one scene, checks native mesh
and BMesh operations, RNA class registration and the intermediate startup gate.
It does not establish parallel bpy safety or GUI correctness.
"""

import importlib
import json
import os
from pathlib import Path
import sys
import sysconfig

import bmesh
import bpy
from mathutils import Matrix


def snapshot():
    objects = {}
    for obj in bpy.context.scene.objects:
        if obj.type != "MESH":
            continue
        mesh = obj.data
        objects[obj.name] = {
            "vertices": [list(vertex.co) for vertex in mesh.vertices],
            "faces": [list(face.vertices) for face in mesh.polygons],
            "location": list(obj.location),
            "materials": [material.name for material in mesh.materials],
            "task": obj["probe_task"],
        }
    return objects


def check_registration():
    class MIXAR_OT_parallel_abi_probe(bpy.types.Operator):
        bl_idname = "mixar.parallel_abi_probe"
        bl_label = "Parallel ABI Probe"

        def execute(self, context):
            context.scene["parallel_abi_registration_probe"] = 17
            return {"FINISHED"}

    bpy.utils.register_class(MIXAR_OT_parallel_abi_probe)
    try:
        assert bpy.ops.mixar.parallel_abi_probe() == {"FINISHED"}
        assert bpy.context.scene["parallel_abi_registration_probe"] == 17
    finally:
        bpy.utils.unregister_class(MIXAR_OT_parallel_abi_probe)
    assert not hasattr(bpy.types, "MIXAR_OT_parallel_abi_probe")


def check_native_dependencies():
    import aud
    import numpy as np
    import zstandard

    # Exercises Audaspace's compiled NumPy API without opening an audio device.
    expected = np.arange(32, dtype=np.float32).reshape(16, 2) / 32
    actual = aud.Sound.buffer(expected, 48000).data()
    np.testing.assert_array_equal(actual, expected)
    payload = b"mixar parallel ABI roundtrip" * 100
    compressed = zstandard.ZstdCompressor().compress(payload)
    assert zstandard.ZstdDecompressor().decompress(compressed) == payload
    assert bpy.app.build_options.fluid


def check_serial_from_pydata():
    # Outside worker admission, the legacy method still accepts non-exact
    # containers and numerical conversion instead of using the narrow snapshot.
    class Vertices(list):
        pass

    class Coordinate:
        def __float__(self):
            return 0.0

    mesh = bpy.data.meshes.new("SerialFromPyDataCompatibility")
    try:
        mesh.from_pydata(Vertices([(Coordinate(), 0, 0), (1, 0, 0), (0, 1, 0)]),
                         [], [(0, 1, 2)])
        assert len(mesh.vertices) == 3 and len(mesh.polygons) == 1
        assert list(mesh.polygons[0].vertices) == [0, 1, 2]
    finally:
        bpy.data.meshes.remove(mesh)


def main():
    output = Path(sys.argv[sys.argv.index("--") + 1]).resolve()
    output.mkdir(parents=True, exist_ok=False)
    gil_check = getattr(sys, "_is_gil_enabled", lambda: True)
    assert sysconfig.get_config_var("Py_GIL_DISABLED") == 1
    assert sys.abiflags == "t"
    assert gil_check(), "Intermediate build must retain the startup GIL gate"

    imports = {}
    for name in ("bpy", "bmesh", "mathutils", "gpu", "blf", "_cycles",
                 "keyring", "truststore", "websocket", "httpx", "mistune", "PIL",
                 "numpy", "requests", "zstandard", "aud"):
        module = importlib.import_module(name)
        imports[name] = getattr(module, "__file__", "built-in")

    check_registration()
    check_native_dependencies()
    check_serial_from_pydata()
    import numpy as np

    for obj in list(bpy.data.objects):
        bpy.data.objects.remove(obj, do_unlink=True)
    for task in range(10):
        mesh = bpy.data.meshes.new(f"ProbeMesh{task}")
        bm = bmesh.new()
        try:
            bmesh.ops.create_cube(bm, size=1.0)
            bm.transform(Matrix.Scale(1.0 + task / 10.0, 4))
            bm.to_mesh(mesh)
        finally:
            bm.free()
        coordinates = np.empty(len(mesh.vertices) * 3, dtype=np.float32)
        mesh.vertices.foreach_get("co", coordinates)
        coordinates *= 2.0
        mesh.vertices.foreach_set("co", coordinates)
        obj = bpy.data.objects.new(f"ProbeObject{task}", mesh)
        bpy.context.scene.collection.objects.link(obj)
        obj.location = (task % 5 * 3.0, task // 5 * 3.0, 0.0)
        obj["probe_task"] = task
        material = bpy.data.materials.new(f"ProbeMaterial{task}")
        material.diffuse_color = (task / 10.0, 0.4, 0.8, 1.0)
        mesh.materials.append(material)
        mesh.update()

    bpy.context.view_layer.update()
    before = snapshot()
    assert len(before) == 10
    for task in range(10):
        item = before[f"ProbeObject{task}"]
        assert len(item["vertices"]) == 8 and len(item["faces"]) == 6
        assert item["task"] == task
        expected = 1.0 + task / 10.0
        assert all(abs(abs(v) - expected) < 1e-5
                   for vertex in item["vertices"] for v in vertex)
        assert item["materials"] == [f"ProbeMaterial{task}"]

    blend = output / "serial-abi-baseline.blend"
    assert bpy.ops.wm.save_as_mainfile(filepath=str(blend)) == {"FINISHED"}
    assert bpy.ops.wm.open_mainfile(filepath=str(blend)) == {"FINISHED"}
    after = snapshot()
    assert before == after, "Saved/reopened scene differs"
    assert gil_check(), "A probe must not disable the startup GIL gate"
    result = {
        "scope": "serial_embedded_abi_only_not_parallel_bpy",
        "pid": os.getpid(),
        "python": sys.version,
        "abi": sys.abiflags,
        "gil_enabled": gil_check(),
        "imports": imports,
        "registration": "passed",
        "audio_numpy_roundtrip": "passed",
        "rna_numpy_coordinate_mutation": "passed",
        "zstandard_roundtrip": "passed",
        "fluid_compiled": True,
        "save_reopen": "passed",
        "objects": after,
    }
    (output / "result.json").write_text(json.dumps(result, indent=2) + "\n")
    print("MIXAR_SERIAL_ABI_PROBE_PASSED", output)


if __name__ == "__main__":
    main()
