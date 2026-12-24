# SPDX-FileCopyrightText: Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Run with MIXAR_PER_TAB_UNDO=1 --background --factory-startup --python-exit-code 1 -P.

Pass -- 10000 for a larger population. Each history is replayed from scratch
with the serial reference reader before testing the optimized walk.
"""
import hashlib
import json
from pathlib import Path
import runpy
import sys
import tempfile
from time import perf_counter

import bpy

environment = runpy.run_path(str(Path(__file__).with_name("undo_reader_differential.py")))["environment"]


def window():
    return bpy.context.window_manager.windows[0]


def operator(op, **kw):
    with bpy.context.temp_override(window=window()):
        assert op(**kw) == {'FINISHED'}, op


def push(name):
    window().view_layer.update()
    operator(bpy.ops.ed.undo_push, message=name)


def state():
    w = window()
    w.view_layer.update()
    s = w.scene
    data = bpy.data
    obj = data.objects["Still1"]
    assert obj.evaluated_get(w.view_layer.depsgraph).matrix_world.translation.x == obj.location.x

    def identity(item):
        weak = item.library_weak_reference
        return (item.name, item.users, getattr(item.library, "name", ""), weak.id_name if weak else "")

    members = {o.as_pointer() for o in s.objects}
    population = sorted((identity(o), o.mode, o.as_pointer() in members, tuple(o.location),
                         getattr(o.data, "name", ""), o.select_get()) for o in data.objects)
    return dict(
        population=hashlib.sha256(json.dumps(population).encode()).hexdigest(),
        active=getattr(w.view_layer.objects.active, "name", ""),
        meshes=sorted((identity(m), tuple(a.name if a else "" for a in m.materials),
                       len(m.vertices)) for m in data.meshes),
        lights=sorted((identity(lamp), lamp.energy) for lamp in data.lights),
        worlds=sorted((identity(m), tuple(m.color)) for m in data.worlds),
        world=s.world.name,
        groups=sorted((identity(t), sorted(n.name for n in t.nodes)) for t in data.node_groups),
        materials=sorted((identity(m), m.roughness,
                          sorted(n.node_tree.name for n in m.node_tree.nodes
                                 if n.type == 'GROUP' and n.node_tree) if m.node_tree else [])
                         for m in data.materials),
        libraries=sorted(lib.name for lib in data.libraries),
        brushes=sorted(identity(b) for b in data.brushes if b.library),
        sculpt_brush=getattr(getattr(s.tool_settings.sculpt, "brush", None), "name", ""),
        camera=s.camera.data.sensor_width,
        custom=s["test"].to_dict() if "test" in s else None,
        link=getattr(s.get("target"), "name", ""),
    )


def visit(mode):
    w = window()
    area = next(a for a in w.screen.areas if a.type == 'VIEW_3D')
    region = next(r for r in area.regions if r.type == 'WINDOW')
    cube = bpy.data.objects["Cube"]
    w.view_layer.objects.active = cube
    cube.select_set(True)
    with bpy.context.temp_override(window=w, area=area, region=region):
        for value in (mode, 'OBJECT'):
            assert bpy.ops.object.mode_set(mode=value) == {'FINISHED'}
            w.view_layer.update()


def setup(path, count, linked):
    bpy.ops.wm.read_factory_settings()
    s = window().scene
    mesh = bpy.data.meshes.new("Triangle")
    mesh.from_pydata([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [], [(0, 1, 2)])
    for i in range(count):
        s.collection.objects.link(bpy.data.objects.new(f"Still{i}", mesh))
    if linked:
        with bpy.data.libraries.load(path, link=True) as (_, dest):
            dest.materials = ["External"]
        mesh.materials.append(dest.materials[0])
    assert bool(bpy.data.libraries) == linked
    push("Original")
    push("Base")


def edit(case, path):
    s = window().scene
    data = bpy.data
    if case == "append":
        with data.libraries.load(path, link=False) as (_, dest):
            dest.objects = ["Payload"]
        s.collection.objects.link(dest.objects[0])
    elif case == "material":
        data.objects["Cube"].data.materials.append(data.materials.new("Surface"))
    elif case == "light":
        s.collection.objects.link(data.objects.new("Spot", data.lights.new("Spot", 'SPOT')))
    elif case == "world":
        s.world = data.worlds.new("Sky")
    elif case == "tree":
        tree = data.node_groups.new("Nodes", "ShaderNodeTree")
        tree.nodes.new("ShaderNodeValue")
        mat = data.materials.new("Host")
        mat.use_nodes = True
        mat.node_tree.nodes.new("ShaderNodeGroup").node_tree = tree
        data.objects["Cube"].data.materials.append(mat)
    elif case == "delete":
        data.objects.remove(data.objects["Still0"], do_unlink=True)
    elif case == "property":
        s["test"] = {"name": "content", "array": [2, 3, 5]}
        s["target"] = data.objects["Still1"]
    elif case in {"sculpt", "mode"}:
        visit("SCULPT" if case == "sculpt" else "EDIT")
    else:
        data.objects["Still1"].location.y += 1


def replay(case, path, count, linked, reference, expected, failures):
    setup(path, count, linked)
    label = f"{case} linked={linked}"
    rows = []

    def walk(action, check=False):
        start = perf_counter()
        operator(getattr(bpy.ops.ed, action))
        elapsed = round((perf_counter() - start) * 1000, 1)
        hist = json.loads(bpy.context.window_manager.mixar_undo_history)
        row = next(r for r in hist["steps"] if r["cursor"])
        snapshot = (action, row["name"], state())
        index = len(rows)
        if reference:
            expected.append(snapshot)
        else:
            assert snapshot == expected[index], (label, index, snapshot, expected[index])
            if check and (row["declined"] or row["last_reread"] or not row["translation_in_place"]):
                failures.append((label, index, row["declined"], row["read_types"]))
        rows.append((elapsed, row["declined"], row["last_reread"]))

    if case == "brush":
        # The saved step before this move predates both selection and the brush library.
        bpy.data.objects["Cube"].select_set(False)
        push("Before brush")
        visit("SCULPT")
        bpy.data.objects["Still1"].location.x += 1
        push("First move")
        for i in range(8):
            walk("redo" if i % 2 else "undo", check=i >= 2)
        window().scene["test"] = {"name": "silent"}
        walk("undo")
        assert "test" not in window().scene
        walk("redo")
    else:
        edit(case, path)
        push(case)
    if case == "document":
        walk("undo_whole_document")
    elif case != "brush":
        with environment(MIXAR_UNDO_REREAD_ALL="1" if case == "full" else "0"):
            walk("undo")
        if case == "full" and not reference:
            assert rows[-1][2] > 2048
        walk("redo")
        if case == "tree":
            assert bpy.data.node_groups["Nodes"].users
    x = bpy.data.objects["Still1"].location.x
    bpy.data.objects["Still1"].location.x = x + 1
    push("Move")
    for i in range(8):
        if case == "property":
            # Rebuild a nested allocation between every pair of walks.
            window().scene["test"] = {"name": "content", "array": [2, 3, 5]}
        walk("redo" if i % 2 else "undo", check=i >= 2)
        assert bpy.data.objects["Still1"].location.x == x + (i % 2)
    if not reference:
        print("REPRO", label, rows, flush=True)
    # Make one silent change at a time so a rejection for one cannot hide another.
    if case == "property":
        window().scene["test"]["array"][1] = 88
        walk("undo")
        assert window().scene["test"]["array"][1] == 3
        walk("redo")
        window().scene["target"] = bpy.data.objects["Cube"]
        walk("undo")
        assert window().scene["target"] == bpy.data.objects["Still1"]
        walk("redo")
    if case == "material":
        value = bpy.data.materials["Surface"].roughness
        bpy.data.materials["Surface"].roughness = 0.125
        walk("undo")
        assert bpy.data.materials["Surface"].roughness == value
        walk("redo")
    if case == "light":
        value = bpy.data.lights["Spot"].energy
        bpy.data.lights["Spot"].energy = value + 50
        walk("undo")
        assert bpy.data.lights["Spot"].energy == value
        walk("redo")
    if case == "world":
        value = tuple(window().scene.world.color)
        window().scene.world.color = (0.25, 0.125, 0.5)
        walk("undo")
        assert tuple(window().scene.world.color) == value
        walk("redo")
    if case == "tree":
        bpy.data.node_groups["Nodes"].nodes[0].name = "Unpushed"
        walk("undo")
        assert bpy.data.node_groups["Nodes"].nodes[0].name != "Unpushed"
        walk("redo")
    camera = window().scene.camera.data.sensor_width
    window().scene.camera.data.sensor_width += 4
    walk("undo")
    assert window().scene.camera.data.sensor_width == camera
    if not reference:
        assert len(expected) == len(rows)


def main():
    assert bpy.app.background and not bpy.data.filepath
    assert bpy.context.window_manager.mixar_per_tab_undo
    args = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    count = int(args[0]) if args else 512
    cases = args[1:] or ("brush", "material", "light", "world", "tree", "delete", "property",
                         "append", "mode", "sculpt", "document", "full")
    failures = []
    with tempfile.TemporaryDirectory() as tmp:
        path = str(Path(tmp) / "source.blend")
        mesh = bpy.data.meshes.new("PayloadMesh")
        mesh.materials.append(bpy.data.materials.new("Appended"))
        payload = bpy.data.objects.new("Payload", mesh)
        bpy.data.libraries.write(path, {payload, bpy.data.materials.new("External")})
        for linked in (False, True):
            for case in cases:
                if linked and case == "brush":
                    continue
                expected = []
                for ref in (True, False):
                    with environment(MIXAR_UNDO_REFERENCE=str(int(ref)), MIXAR_UNDO_SERIAL=str(int(ref))):
                        replay(case, path, max(count, 2050) if case == "full" else count,
                               linked, ref, expected, failures)
    assert not failures, failures[:5]
    print("REPRO passed", flush=True)


if __name__ == "__main__":
    main()
