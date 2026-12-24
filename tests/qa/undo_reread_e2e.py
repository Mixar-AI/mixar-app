# SPDX-FileCopyrightText: Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Check evaluated geometry after adjacent tab walks with silent and mixed edits."""

import bpy


def push(label):
    bpy.context.view_layer.update()
    assert bpy.ops.ed.undo_push(message=label) == {'FINISHED'}


def snapshot():
    cube = bpy.data.objects["Cube"]
    evaluated = cube.evaluated_get(bpy.context.evaluated_depsgraph_get())
    return (cube.modifiers[0].show_viewport, evaluated.matrix_world.translation.x,
            len(evaluated.data.vertices))


def replay(mixed):
    bpy.ops.wm.read_factory_settings()
    assert bpy.context.window_manager.mixar_per_tab_undo
    cube = bpy.data.objects["Cube"]
    cube.modifiers.new("Smooth", 'SUBSURF').levels = 1
    push("Initial")
    cube.location.y = 1
    push("Visible")
    assert snapshot() == (True, 0, 26)

    # A tagged transform on the same owner must not mask a silent geometry edit.
    cube.modifiers.foreach_set("show_viewport", [False])
    if mixed:
        cube.location.x = 2
    push("Hidden")

    # Establish the changed evaluated copy in a separate step.
    cube.location.y = 2
    cube.update_tag(refresh={'OBJECT', 'DATA'})
    cube.data.update_tag()
    push("Refresh")
    hidden = (False, 2 if mixed else 0, 8)
    assert snapshot() == hidden
    results = []
    for op in (bpy.ops.ed.undo, bpy.ops.ed.undo, bpy.ops.ed.redo, bpy.ops.ed.undo):
        assert op() == {'FINISHED'}
        results.append(snapshot())
    print("REREAD", "mixed" if mixed else "silent", results, flush=True)
    return results == [hidden, (True, 0, 26), hidden, (True, 0, 26)]


if __name__ == "__main__":
    assert bpy.app.background and not bpy.data.filepath
    assert all([replay(False), replay(True)])
