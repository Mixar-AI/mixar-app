# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Exercise a retained Outliner across chained leaf patches and ID replacement."""
import json

import bpy

ctx = bpy.context
ctx.window_manager.mixar_per_tab_undo = True
ctx.preferences.view.show_developer_ui = True
ctx.preferences.experimental.use_undo_legacy = True
screen = bpy.data.screens["Layout"]
area = next(a for a in screen.areas if a.type == 'OUTLINER')
region = next(r for r in area.regions if r.type == 'WINDOW')


def build(kind=None):
    def count():
        return json.loads(ctx.window_manager.mixar_outliner_retain_stats).get(kind, 0)
    ctx.view_layer.update()
    before = count()
    assert bpy.ops.outliner.mixar_benchmark() == {'FINISHED'}
    assert not kind or count() == before + 1, ctx.window_manager.mixar_outliner_retain_stats


with ctx.temp_override(screen=screen, area=area, region=region):
    material = bpy.data.materials.new("Repeated")
    for i in range(3):
        mesh = bpy.data.meshes.new("User")
        mesh.materials.append(material)
        bpy.data.collections["Collection"].objects.link(bpy.data.objects.new("User", mesh))
    build()
    build()
    for i in range(2):
        ob = bpy.data.objects.new(f"Leaf {i}", bpy.data.meshes.new("Leaf mesh"))
        bpy.data.collections["Collection"].objects.link(ob)
        build("patch")
    for blocks in (bpy.data.texts, bpy.data.meshes):
        unused = blocks.new("Unused")
        build("retain")
        unused.name += " changed"
        build("retain")
        blocks.remove(unused)
    assert bpy.ops.ed.undo_push(message="Base") == {'FINISHED'}
    bpy.data.objects["Cube"].location.x += 1
    assert bpy.ops.ed.undo_push(message="Moved") == {'FINISHED'}
    for op in (bpy.ops.ed.undo, bpy.ops.ed.redo):
        address = bpy.data.objects["Cube"].as_pointer()
        assert op() == {'FINISHED'}
        assert bpy.data.objects["Cube"].as_pointer() != address
        build("retain")
    bpy.data.objects["Cube"].data.name += " changed"
    build("full")
