# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Preserve compressed neighbors until walking them with the serial oracle."""
import os

import bpy


def run():
    assert bpy.app.background and __debug__
    bpy.context.window_manager.mixar_per_tab_undo = True
    bpy.context.view_layer.update()
    name = bpy.context.view_layer.objects.active.name
    os.environ["MIXAR_UNDO_VERIFY"] = "0"
    for i in range(5):
        bpy.data.objects[name].location.x = i
        assert bpy.ops.ed.undo_push(message=f"Move {i}") == {'FINISHED'}
    os.environ["MIXAR_UNDO_VERIFY"] = "1"
    for op, value in [(bpy.ops.ed.undo, 3), (bpy.ops.ed.redo, 4)]:
        assert op() == {'FINISHED'}
        assert bpy.context.window_manager.mixar_last_undo_restored
        assert bpy.data.objects[name].location.x == value
    print("PAGE_PROBE_OK", flush=True)


if __name__ == "__main__":
    run()
