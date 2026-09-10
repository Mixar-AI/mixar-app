# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later

"""Real-app serial RNA lifetime regression. No concurrent bpy is enabled here."""

import gc
import json
from pathlib import Path
import sys
import weakref

import bpy


def expect_removed(read):
    try:
        read()
    except ReferenceError:
        return 1
    raise AssertionError("Removed RNA memory remained accessible")


def create(index):
    mesh = bpy.data.meshes.new(f"LifetimeMesh{index}")
    mesh.from_pydata([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [], [(0, 1, 2)])
    obj = bpy.data.objects.new(f"LifetimeObject{index}", mesh)
    bpy.context.scene.collection.objects.link(obj)
    return obj, mesh


def main():
    output = Path(sys.argv[sys.argv.index("--") + 1]).resolve()
    output.mkdir(parents=True, exist_ok=False)
    assert getattr(sys, "_is_gil_enabled", lambda: True)()
    stale = []
    weak_refs = []
    native_addresses = set()
    reused_addresses = 0
    deleted_owners = 0
    rejected_reads = 0
    for index in range(200):
        obj, mesh = create(index)
        address = obj.as_pointer()
        reused_addresses += address in native_addresses
        native_addresses.add(address)
        vertex = mesh.vertices[0]
        collection = mesh.vertices
        location = obj.location
        coordinate = vertex.co
        # Keep wrappers alive after ID deletion; weakref callbacks can run later.
        readers = [lambda value=obj: value.name, lambda value=mesh: value.name,
                   lambda value=vertex: value.index, lambda value=collection: len(value),
                   lambda value=location: value.x, lambda value=coordinate: value.x]
        weak_refs.extend((weakref.ref(obj), weakref.ref(mesh), weakref.ref(vertex)))
        bpy.data.objects.remove(obj, do_unlink=True)
        bpy.data.meshes.remove(mesh)
        deleted_owners += 2
        for read in readers:
            rejected_reads += expect_removed(read)
        stale.extend(readers)
        if index % 11 == 0:
            gc.collect()

    current, current_mesh = create("Current")
    bpy.context.view_layer.update()
    for read in stale:
        rejected_reads += expect_removed(read)
    assert current.name == "LifetimeObjectCurrent"
    assert len(current_mesh.vertices) == 3
    saved_vertex = current_mesh.vertices[1]
    saved_collection = current_mesh.vertices
    blend = output / "lifetime-baseline.blend"
    assert bpy.ops.wm.save_as_mainfile(filepath=str(blend)) == {"FINISHED"}
    assert bpy.ops.wm.open_mainfile(filepath=str(blend)) == {"FINISHED"}
    for read in (lambda: current.name, lambda: current_mesh.name,
                 lambda: saved_vertex.index, lambda: len(saved_collection)):
        rejected_reads += expect_removed(read)
    assert len(bpy.data.objects["LifetimeObjectCurrent"].data.vertices) == 3

    del readers, read, obj, mesh, vertex, collection, location, coordinate
    stale.clear()
    for _ in range(3):
        gc.collect()
    assert all(ref() is None for ref in weak_refs), "Registry retained deleted wrappers"
    result = {"scope": "serial_rna_invalidation_not_parallel_bpy",
              "deleted_owners": deleted_owners, "stale_reads_rejected": rejected_reads,
              "reused_object_addresses": reused_addresses,
              "wrappers_collected": len(weak_refs), "save_reopen": "passed"}
    (output / "result.json").write_text(json.dumps(result, indent=2) + "\n")
    print("MIXAR_RNA_LIFETIME_PROBE_PASSED", json.dumps(result))


if __name__ == "__main__":
    main()
