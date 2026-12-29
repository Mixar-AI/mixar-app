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


VARIANTS = ("modifiers", "constraints", "hierarchy", "animation", "particles", "keys",
            "sequencer", "references", "duplicates", "bevel", "id_property")

# These histories still require full state equivalence on every walk.
READER_ALLOWED = {
    "constraints": "Moving the constraint target changes Object.constinv outside the channels.",
    "animation": "The driver value changes with its target outside the transform channels.",
    "particles": "ParticleSettings effector weights move outside the supported ID types.",
    "keys": "The Key reference block moves outside the supported ID types.",
    "sequencer": "The strip runtime pointer is outside the derived field list.",
    "varied": "Includes constraints, Actions, particle settings, shape keys and strips.",
}


def populate(case):
    data = bpy.data
    s = window().scene
    mover = data.objects["Still1"]
    mesh = mover.data
    for kind in VARIANTS if case == "varied" else (case,):
        obj = data.objects.new("Probe_" + kind, mesh.copy())
        s.collection.objects.link(obj)
        if kind == "modifiers":
            obj.modifiers.new("Shell", 'SOLIDIFY').thickness = .25
            obj.modifiers.new("Edge", 'BEVEL').width = .05
        elif kind == "bevel":
            bevel = obj.modifiers.new("Profile", 'BEVEL')
            bevel.profile_type = 'CUSTOM'
            bevel.segments = 4
            bevel.custom_profile.points.add(.4, .7)
            bevel.custom_profile.update()
        elif kind == "id_property":
            obj["peer"] = data.objects["Still0"]
        elif kind == "constraints":
            constraint = obj.constraints.new('COPY_LOCATION')
            constraint.target = mover
            constraint.influence = .5
        elif kind == "hierarchy":
            parent = data.collections.new("Parent")
            child = data.collections.new("Child")
            s.collection.children.link(parent)
            parent.children.link(child)
            child.objects.link(obj)
            s.collection.objects.unlink(obj)
            obj.parent = mover
            obj.location.y = 2
        elif kind == "animation":
            for frame, value in [(1, 2), (8, 5)]:
                obj.location.y = value
                assert obj.keyframe_insert(data_path="location", index=1, frame=frame)
            driver = obj.driver_add("location", 2).driver
            driver.type = 'AVERAGE'
            var = driver.variables.new()
            var.type = 'SINGLE_PROP'
            var.targets[0].id = mover
            var.targets[0].data_path = "location[0]"
            s.frame_set(1)
        elif kind == "particles":
            window().view_layer.update()
            window().view_layer.objects.active = obj
            operator(bpy.ops.object.particle_system_add)
            obj.particle_systems[0].settings.count = 8
        elif kind == "keys":
            obj.shape_key_add(name="Basis")
            key = obj.shape_key_add(name="Lift")
            key.data[0].co.z = 2
            key.value = .25
        elif kind == "sequencer":
            strip = s.sequence_editor_create().strips.new_effect(
                "Solid", 'COLOR', channel=1, frame_start=1, length=11)
            strip.color = (.25, .5, .75)
        elif kind == "references":
            obj["peer"] = mover
            obj["geometry"] = mesh
            s["probe"] = obj
        elif kind == "duplicates":
            copy = obj.copy()
            copy.name = "Probe_copy"
            copy.location.z = 4
            s.collection.objects.link(copy)


def disturb(case):
    obj = bpy.data.objects["Probe_" + case]
    if case == "modifiers":
        obj.modifiers["Shell"].thickness = .75
    elif case == "bevel":
        profile = obj.modifiers["Profile"].custom_profile
        profile.points.add(.7, .4)
        profile.update()
    elif case == "constraints":
        obj.constraints[0].target = bpy.data.objects["Cube"]
    elif case == "hierarchy":
        obj.parent = None
    elif case == "animation":
        obj.animation_data.drivers[0].driver.variables[0].targets[0].data_path = "location[1]"
    elif case == "particles":
        obj.particle_systems[0].settings.count = 12
    elif case == "keys":
        obj.data.shape_keys.key_blocks["Lift"].value = .75
    elif case == "sequencer":
        window().scene.sequence_editor.strips["Solid"].color = (.5, .25, .75)
    elif case in {"references", "id_property"}:
        obj["peer"] = bpy.data.objects["Cube"]
    elif case == "duplicates":
        bpy.data.objects["Probe_copy"].data = bpy.data.objects["Still1"].data


def variant_state(w, identity):
    from bpy_extras.anim_utils import animdata_get_channelbag_for_assigned_slot

    s = w.scene
    probes = {}
    for name in (*VARIANTS, "copy"):
        obj = bpy.data.objects.get("Probe_" + name)
        if obj is None:
            continue
        evaluated = obj.evaluated_get(w.view_layer.depsgraph)
        entry = probes[name] = dict(
            position=tuple(evaluated.matrix_world.translation),
            mesh=identity(obj.data), vertices=len(evaluated.data.vertices),
            parent=getattr(obj.parent, "name", ""),
            collections=sorted(c.name for c in obj.users_collection),
            modifiers=[(m.type, m.name, getattr(m, "width", None), getattr(m, "thickness", None))
                       for m in obj.modifiers],
            constraints=[(c.type, c.target.name, c.influence) for c in obj.constraints],
            particles=[(p.name, identity(p.settings), p.settings.count) for p in obj.particle_systems],
            links=sorted((k, identity(obj[k])) for k in ("peer", "geometry") if k in obj))
        if name == "bevel":
            bevel = obj.modifiers["Profile"]
            entry.update(profile=bevel.profile_type, segments=bevel.segments,
                         points=[tuple(p.location) for p in bevel.custom_profile.points])
        if obj.animation_data:
            anim = obj.animation_data
            bag = animdata_get_channelbag_for_assigned_slot(anim)
            entry.update(action=identity(anim.action), curves=[
                (c.data_path, c.array_index, [(tuple(k.co), k.interpolation) for k in c.keyframe_points])
                for c in bag.fcurves], drivers=[
                    (c.data_path, c.array_index, c.driver.type,
                     [(v.type, v.targets[0].id.name, v.targets[0].data_path) for v in c.driver.variables])
                    for c in anim.drivers])
        if obj.data.shape_keys:
            keys = obj.data.shape_keys
            entry.update(keys=identity(keys), shapes=[
                (k.name, k.value, [tuple(p.co) for p in k.data]) for k in keys.key_blocks])
    return dict(probes=probes, link=getattr(s.get("probe"), "name", ""),
                collections=sorted((identity(c), sorted(child.name for child in c.children))
                                   for c in bpy.data.collections),
                strips=[(st.name, st.type, st.channel, st.frame_start, st.frame_final_end,
                         tuple(st.color)) for st in s.sequence_editor.strips] if s.sequence_editor else [])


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
        variants=variant_state(w, identity),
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


def setup(path, count, linked, case):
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
    if case in (*VARIANTS, "varied"):
        populate(case)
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
    elif case in {"delete", "id_property"}:
        data.objects.remove(data.objects["Still0"], do_unlink=True)
    elif case == "property":
        s["test"] = {"name": "content", "array": [2, 3, 5]}
        s["target"] = data.objects["Still1"]
    elif case in {"sculpt", "mode"}:
        visit("SCULPT" if case == "sculpt" else "EDIT")
    else:
        data.objects["Still1"].location.y += 1


def replay(case, path, count, linked, reference, expected, failures):
    varied = case in (*VARIANTS, "varied")
    setup(path, count, linked, case)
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
        window().view_layer.objects.active = bpy.data.objects["Still0"]
        bpy.data.objects["Cube"].select_set(False)
        bpy.data.objects["Still1"].location.y += 1
        push("Before brush")
        visit("SCULPT")
        bpy.data.objects["Still1"].location.x += 1
        push("First move")
        for i in range(8):
            walk("redo" if i % 2 else "undo", check=i >= 2)
        walk("undo")
        walk("undo")
        if not reference:
            print("DEEPER pre-Sculpt", rows[-1], flush=True)
        walk("redo")
        walk("redo")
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
        with environment(MIXAR_UNDO_REREAD_ALL="1" if case == "full" or varied else "0"):
            walk("undo")
        if varied and not reference:
            assert rows[-1][2] >= count
        if case == "full" and not reference:
            assert rows[-1][2] > 2048
        if case == "id_property":
            # Branch from the restored step while its saved peer still has the old address.
            assert bpy.data.objects["Probe_id_property"]["peer"] == bpy.data.objects["Still0"]
        else:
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
        walk("redo" if i % 2 else "undo", check=i >= 2 and case not in READER_ALLOWED)
        assert bpy.data.objects["Still1"].location.x == x + (i % 2)
    if not reference:
        settled = all(reads == 0 for _, _, reads in rows[-6:])
        print("REPRO", label, "zero_rereads=" + str(settled), rows, flush=True)
        if case not in READER_ALLOWED:
            assert settled, (label, rows[-6:])
    # Make one silent change at a time so a rejection for one cannot hide another.
    if case in VARIANTS:
        before = state()["variants"]
        disturb(case)
        walk("undo")
        walk("redo")
        assert state()["variants"] == before, case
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
                         "append", "mode", "sculpt", "document", "full", *VARIANTS, "varied")
    if len(args) < 2 or "population" in cases:
        from types import SimpleNamespace
        runpy.run_path(str(Path(__file__).with_name("undo_population.py")))["run"](
            SimpleNamespace(**globals()), count)
        cases = [case for case in cases if case != "population"]
        bpy.ops.wm.read_factory_settings()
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
