# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Compare a populated scene to an independent replay with forced geometry updates."""

from contextlib import contextmanager
import ctypes
import json
import os
import sys
import tempfile

import bpy


def footprint():
    if sys.platform == "darwin":
        values = (ctypes.c_uint64 * 64)()
        assert ctypes.CDLL(None).proc_pid_rusage(os.getpid(), 2, ctypes.byref(values)) == 0
        return values[9]
    if sys.platform.startswith("linux"):
        with open("/proc/self/status") as status:
            return next(int(line.split()[1]) * 1024 for line in status if line.startswith("RssAnon:"))
    if sys.platform == "win32":
        counters = (ctypes.c_size_t * 12)()
        counters[0] = ctypes.sizeof(counters)
        assert ctypes.windll.psapi.GetProcessMemoryInfo(
            ctypes.windll.kernel32.GetCurrentProcess(), counters, ctypes.sizeof(counters))
        return counters[2]


def populate(api, count, driven):
    bpy.ops.wm.read_factory_settings()
    data = bpy.data
    scene = api.window().scene
    parent = data.collections.new("Parent")
    scene.collection.children.link(parent)
    collections = [data.collections.new("Parts") for _ in range(4)]
    for child in collections:
        parent.children.link(child)
    image = data.images.new("Texture", 32, 32)
    image.pixels.foreach_set([.5, .3, .1, 1.] * 1024)
    image.update()
    image.pack()
    assert image.packed_file
    group = data.node_groups.new("Shader", "ShaderNodeTree")
    group.nodes.new("ShaderNodeTexImage").image = image
    group.interface.new_socket(name="Tint", in_out='INPUT', socket_type="NodeSocketColor")
    paint = data.materials.new("Paint")
    paint.use_nodes = True
    paint.node_tree.nodes.new("ShaderNodeGroup").node_tree = group
    paint["settings"] = {"roughness": .125, "colors": [2, 3, 5]}
    trim = data.materials.new("Trim")
    trim["texture"] = image
    mesh = data.objects["Cube"].data.copy()
    mesh.materials.clear()
    mesh.materials.append(paint)
    mesh.materials.append(trim)
    mover = data.objects.new("Mover", mesh)
    parent.objects.link(mover)
    shared = mesh.copy()
    for i in range(count):
        part = data.objects.new(f"Part{i}", shared if i % 8 == 0 else mesh.copy())
        collections[i % 4].objects.link(part)
        part.material_slots[1].link = 'OBJECT'
        part.material_slots[1].material = paint
        if i % 4:
            part.parent = data.objects[f"Part{i - 1}"]
        if i < 48:
            mod = part.modifiers.new("Surface", ('BEVEL', 'SOLIDIFY', 'SUBSURF')[i % 3])
            if i % 3 == 0:
                mod.profile_type = 'CUSTOM'
                mod.segments = 3
                mod.custom_profile.points.add(.4, .6)
                mod.custom_profile.update()
    for name in ("Child", "Mirror", "Driven", "Animated"):
        obj = data.objects.new(name, mesh)
        parent.objects.link(obj)
    data.objects["Child"].parent = mover
    data.objects["Mirror"].modifiers.new("Reflection", 'MIRROR').mirror_object = mover
    if driven:
        obj = data.objects.new("Procedural", mesh)
        parent.objects.link(obj)
        tree = data.node_groups.new("Positions", "GeometryNodeTree")
        for direction in ("INPUT", "OUTPUT"):
            tree.interface.new_socket(name="Geometry", in_out=direction, socket_type="NodeSocketGeometry")
        source = tree.nodes.new("NodeGroupInput")
        result = tree.nodes.new("NodeGroupOutput")
        info = tree.nodes.new("GeometryNodeObjectInfo")
        info.inputs["Object"].default_value = mover
        shift = tree.nodes.new("GeometryNodeSetPosition")
        tree.links.new(source.outputs[0], shift.inputs["Geometry"])
        tree.links.new(info.outputs["Location"], shift.inputs["Offset"])
        tree.links.new(shift.outputs[0], result.inputs[0])
        obj.modifiers.new("Offset", 'NODES').node_group = tree
    shell = data.objects["Driven"].modifiers.new("Shell", 'SOLIDIFY')
    driver = shell.driver_add("thickness").driver
    driver.type = 'AVERAGE'
    var = driver.variables.new()
    var.type = 'SINGLE_PROP'
    var.targets[0].id = mover
    var.targets[0].data_path = "location[0]" if driven else "location[1]"
    animated = data.objects["Animated"]
    for frame in (1, 5):
        animated.location.y = frame
        assert animated.keyframe_insert(data_path="location", index=1, frame=frame)
    scene.frame_set(1)
    api.push("Initial")
    api.push("Base")


def evaluated(api, fresh):
    data = bpy.data
    view = api.window().view_layer
    names = ["Mover", "Child", "Mirror", "Driven", "Animated", *(f"Part{i}" for i in range(48))]
    if "Procedural" in data.objects:
        names.append("Procedural")
    if fresh:
        for group in data.node_groups:
            group.update_tag()
        for name in names:
            obj = data.objects[name]
            obj.data.update_tag()
            obj.update_tag()
        api.window().scene.frame_set(1)
    view.update()
    values = []
    for name in names:
        obj = data.objects[name].evaluated_get(view.depsgraph)
        values.append((tuple(map(tuple, obj.matrix_world)),
                       tuple(tuple(v.co) for v in obj.data.vertices),
                       tuple(tuple(p.vertices) for p in obj.data.polygons),
                       tuple((slot.link, slot.material.name) for slot in obj.material_slots)))
    if "Procedural" in data.objects:
        x = data.objects["Mover"].location.x
        assert abs(values[-1][1][0][0] - values[0][1][0][0] - x) < 1e-5
    assert data.materials["Trim"]["texture"] == data.images["Texture"]
    assert data.images["Texture"].packed_file
    assert data.materials["Paint"]["settings"]["colors"][2] == 5
    return values


@contextmanager
def geometry_trace():
    # A sync-only mesh update can also set the public geometry-update flag.
    # Count actual object data evaluations, with a positive control at setup.
    previous = bpy.app.debug_depsgraph_eval
    sys.stdout.flush()
    fd = os.dup(1)
    with tempfile.TemporaryFile() as log:
        def calls():
            log.seek(0)
            rows = [line.split(b" on OB", 1)[1].split()[0]
                    for line in log if b"BKE_object_eval_uber_data on OB" in line]
            log.seek(0)
            log.truncate()
            return [name for name in rows if name.startswith(b"Part")]
        try:
            os.dup2(log.fileno(), 1)
            bpy.app.debug_depsgraph_eval = True
            yield calls
        finally:
            bpy.app.debug_depsgraph_eval = previous
            os.dup2(fd, 1)
            os.close(fd)


def replay(api, count, force, fresh, expected, calls):
    populate(api, count, force == 2)
    if not force:
        api.visit('SCULPT')
    for step in range(1, 5):
        bpy.data.objects["Mover"].location.x = step / 10
        api.push("Move")
    history = []
    if calls:
        assert b"Part0" in calls(), "Missing geometry evaluation trace"
    for index, direction in enumerate((("undo",) * 4 + ("redo",) * 4) * 2):
        with api.environment(MIXAR_UNDO_REREAD_ALL=str(int(force and index == 0))):
            api.operator(getattr(bpy.ops.ed, direction))
        api.window().view_layer.update()
        steps = json.loads(bpy.context.window_manager.mixar_undo_history)["steps"]
        row = next(r for r in steps if r["cursor"])
        updates = calls() if calls else []
        history.append((direction, row["last_reread"], row["declined"], len(updates)))
        if not fresh:
            assert not updates, (history, sorted(updates)[:5])
            if force and not index:
                assert row["last_reread"] >= count
            elif force == 1 or (not force and index != 3):
                assert row["last_reread"] == 0 and row["translation_in_place"], history
        result = evaluated(api, fresh)
        if fresh:
            expected.append(result)
        else:
            assert result == expected[index], (history, [i for i, pair in enumerate(
                zip(result, expected[index])) if pair[0] != pair[1]])
    return history


def run(api, count):
    for force in (0, 1, 2):
        expected = []
        for fresh in (True, False):
            with api.environment(MIXAR_UNDO_REFERENCE=str(int(fresh)), MIXAR_UNDO_SERIAL=str(int(fresh))):
                if fresh:
                    replay(api, count, force, fresh, expected, None)
                else:
                    with geometry_trace() as calls:
                        history = replay(api, count, force, fresh, expected, calls)
                    print("POPULATION", count, force, history, flush=True)
