# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Extend the loaded production fixture without modifying the file on disk."""
import json
import os
from pathlib import Path
import tempfile

import bpy


def populate():
    ctx, data = bpy.context, bpy.data
    collection = ctx.scene.collection
    active = ctx.view_layer.objects.active

    def add(name, block=None):
        obj = data.objects.new("QA " + name, block)
        collection.objects.link(obj)
        return obj

    rig = add("Rig", data.armatures.new("QA Skeleton"))
    ctx.view_layer.objects.active = rig
    rig.select_set(True)
    assert bpy.ops.object.mode_set(mode="EDIT") == {'FINISHED'}
    bone = rig.data.edit_bones.new("Joint")
    bone.tail.z = 1
    assert bpy.ops.object.mode_set(mode="OBJECT") == {'FINISHED'}
    rig.pose.bones["Joint"].rotation_mode = 'XYZ'
    rig.pose.bones["Joint"].rotation_euler.y = .2
    rig.select_set(False)
    ctx.view_layer.objects.active = active
    skin = add("Skin", active.data.copy())
    skin.vertex_groups.new(name="Joint").add([0], 1, 'REPLACE')
    skin.shape_key_add(name="Basis")
    skin.shape_key_add(name="Raised").data[0].co.z += .2
    skin.data.materials.append(data.materials[1])
    slot = skin.material_slots[1]
    slot.link = 'OBJECT'
    slot.material = data.materials[2]
    skin.modifiers.new("Deform", 'ARMATURE').object = rig
    skin.modifiers.new("Edges", 'BEVEL')
    skin.data.keyframe_insert(data_path="use_auto_texspace", frame=1)
    curve = add("Curve", data.curves.new("QA Path", 'CURVE'))
    camera = add("Camera", data.cameras.new("QA Lens"))
    camera.constraints.new('TRACK_TO').target = curve
    drawing = add("Drawing", data.grease_pencils.new("QA Lines"))
    drawing.data.layers.new("Ink")
    instance = add("Instance")
    instance.instance_type = 'COLLECTION'
    instance.instance_collection = bpy.data.collections.new("QA Source")
    instance.instance_collection.objects.link(data.objects.new("QA Source Mesh", skin.data))

    # Keep both a direct library user and a local override visible in the tree.
    path = str(Path(tempfile.mkdtemp()) / "payload.blend")
    names = ["QA External", "QA Override"]
    payload = {data.objects.new(n, data.cameras.new(n)) for n in names}
    data.libraries.write(path, payload)
    for ob in payload:
        data.objects.remove(ob)
    with data.libraries.load(path, link=True) as (_, dest):
        dest.objects = names.copy()
    for ob in dest.objects:
        collection.objects.link(ob)
    override = dest.objects[1].override_create(remap_local_usages=True)
    assert override.override_library and dest.objects[0].library
    ctx.view_layer.update()
    assert len(skin.material_slots) == 2 and slot.link == 'OBJECT'
    print("OUTLINER_MIXED", len(ctx.scene.objects), flush=True)


def invalidate(build):
    skin = bpy.data.objects["QA Skin"]
    print("BEGIN_CHILDREN", flush=True)
    skin.vertex_groups[0].name = "Different"
    build()
    skin.data.shape_keys.key_blocks[1].name = "Lower"
    build()
    skin.modifiers[1].name = "Round"
    build()
    skin.material_slots[1].material = bpy.data.materials[3]
    build()
    bpy.data.objects["QA Camera"].constraints.clear()
    build()
    bpy.data.objects["QA Drawing"].data.layers.new("Color")
    build()
    print("END_CHILDREN", flush=True)


def pose_rows(build):
    layer = bpy.context.view_layer
    active = layer.objects.active
    rig = bpy.data.objects["QA Rig"]
    layer.objects.active = rig
    rig.select_set(True)
    assert bpy.ops.object.mode_set(mode='POSE') == {'FINISHED'}
    build()
    print("BEGIN_POSE", flush=True)
    rig.pose.bones["Joint"].rotation_euler.x += .125
    layer.update()
    build()
    print("END_POSE", flush=True)
    assert bpy.ops.object.mode_set(mode='OBJECT') == {'FINISHED'}
    rig.select_set(False)
    layer.objects.active = active
    build()


def reallocated(build, push, walk):
    """Use Blender's complete reader and require fresh IDs on both history directions."""

    ctx = bpy.context
    prefs = ctx.preferences
    dev = prefs.view.show_developer_ui
    legacy = prefs.experimental.use_undo_legacy
    name = ctx.view_layer.objects.active.name
    other = next(o.name for o in ctx.scene.collection.objects if o.name != name)

    def stats():
        return json.loads(ctx.window_manager.mixar_outliner_retain_stats)

    def identity():
        obj = bpy.data.objects[name]
        ids = (ctx.scene, obj, obj.data, obj.active_material)
        return [(block.session_uid, block.as_pointer()) for block in ids]

    def state():
        obj = bpy.data.objects[name]
        return (obj.location.x, obj.active_material.diffuse_color[0],
                ctx.view_layer.objects.active.name, obj.hide_get())

    try:
        prefs.view.show_developer_ui = True
        prefs.experimental.use_undo_legacy = True
        # Stabilize the custom sort before establishing the first checkpoint.
        build()
        build()
        push("Full reader baseline")
        print("BEGIN_REALLOCATED", flush=True)
        for case in ("move", "material", "active", "hide", "show"):
            obj = bpy.data.objects[name]
            before = state()
            if case == "move":
                obj.location.x += .125
            elif case == "material":
                obj.active_material.diffuse_color[0] *= .95
            elif case == "active":
                ctx.view_layer.objects.active = bpy.data.objects[other]
            else:
                obj.hide_set(case == "hide")
            ctx.view_layer.update()
            after = state()
            assert before != after
            push(case)
            build()
            for direction, op, expected in (("undo", bpy.ops.ed.undo, before),
                                            ("redo", bpy.ops.ed.redo, after)):
                prior = identity()
                walk(op)
                current = identity()
                assert all(a == b and x != y for (a, x), (b, y) in zip(prior, current)), (prior, current)
                assert state() == expected, (case, direction, state(), expected)
                print("REALLOCATED", case, direction, flush=True)
                count = stats().get("retain", 0)
                build()
                if os.getenv("MIXAR_OUTLINER_RETAIN") != "0":
                    assert stats().get("retain", 0) == count + 1, stats()
        print("END_REALLOCATED", flush=True)
        ctx.view_layer.objects.active = bpy.data.objects[name]
        ctx.view_layer.update()
    finally:
        prefs.experimental.use_undo_legacy = legacy
        prefs.view.show_developer_ui = dev
