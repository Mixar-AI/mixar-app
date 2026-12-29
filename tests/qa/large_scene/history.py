# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Background page lifetime replay on a disposable layered fixture."""
import bpy
import json


def run():
    assert bpy.app.background and __debug__
    ctx = bpy.context
    wm = ctx.window_manager
    wm.mixar_per_tab_undo = True
    ctx.preferences.edit.undo_steps = 5
    ctx.preferences.edit.undo_memory_limit = 0
    assert len(bpy.data.meshes) > 2048
    foreign = bpy.data.scenes.new("Other")
    marker = bpy.data.objects.new("Other marker", None)
    foreign.collection.objects.link(marker)
    name = ctx.view_layer.objects.active.name
    base = bpy.data.objects[name].location.x
    ctx.view_layer.update()

    def move(i):
        bpy.data.objects[name].location.x = base + i
        assert bpy.ops.ed.undo_push(message=f"move {i}") == {'FINISHED'}

    def walk(op, i, expected):
        assert op() == {'FINISHED'} and wm.mixar_last_undo_restored
        assert bpy.data.objects[name].location.x == base + i
        assert bpy.data.objects["Other marker"].location.z == expected

    for i in range(12):
        move(i)
    assert len(json.loads(wm.mixar_undo_history)["steps"]) < 12
    walk(bpy.ops.ed.undo, 10, 0)
    walk(bpy.ops.ed.undo, 9, 0)
    move(12)
    walk(bpy.ops.ed.undo, 9, 0)
    walk(bpy.ops.ed.redo, 12, 0)
    ctx.preferences.edit.undo_steps = 32
    move(13)
    bpy.data.objects["Other marker"].location.z = 8
    assert wm.mixar_undo_push("foreign", scene=bpy.data.scenes["Other"])
    move(14)
    walk(bpy.ops.ed.undo, 13, 8)
    move(15)
    walk(bpy.ops.ed.undo, 13, 8)
    walk(bpy.ops.ed.redo, 15, 8)
    mesh_name = bpy.data.objects[name].data.name
    x = bpy.data.meshes[mesh_name].vertices[0].co.x
    bpy.data.meshes[mesh_name].vertices[0].co.x += 1
    assert bpy.ops.ed.undo_push(message="detach") == {'FINISHED'}
    walk(bpy.ops.ed.undo, 15, 8)
    assert bpy.data.meshes[mesh_name].vertices[0].co.x == x
    walk(bpy.ops.ed.redo, 15, 8)
    assert bpy.data.meshes[mesh_name].vertices[0].co.x == x + 1
    print("PAGE_HISTORY_OK", flush=True)


if __name__ == "__main__":
    run()
