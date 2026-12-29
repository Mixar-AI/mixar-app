# SPDX-FileCopyrightText: Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Check moves across a full read with two meshes sharing large arrays."""

import json
from pathlib import Path
import runpy
from types import SimpleNamespace

import bpy


def main():
    assert bpy.app.background and not bpy.data.filepath
    assert bpy.context.window_manager.mixar_per_tab_undo
    api = SimpleNamespace(**runpy.run_path(str(Path(__file__).with_name("undo_relocation_e2e.py"))))
    bpy.ops.mesh.primitive_grid_add(x_subdivisions=999, y_subdivisions=499)
    grid = bpy.context.object
    other = grid.copy()
    other.name = "Copy"
    other.data = grid.data.copy()
    bpy.context.scene.collection.objects.link(other)
    assert len(other.data.vertices) == 500_000
    api.push("Initial")
    api.push("Base")
    api.visit("SCULPT")
    for x in range(1, 5):
        other.location.x = x
        api.push("Move")

    def walk(direction, x):
        api.operator(getattr(bpy.ops.ed, direction))
        view = api.window().view_layer
        view.update()
        obj = bpy.data.objects["Copy"].evaluated_get(view.depsgraph)
        assert obj.matrix_world.translation.x == x and len(obj.data.vertices) == 500_000
        rows = json.loads(bpy.context.window_manager.mixar_undo_history)["steps"]
        row = next(r for r in rows if r["cursor"])
        print("SHARED", direction, x, row["last_reread"], row["declined"], flush=True)
        return row

    with api.environment(MIXAR_UNDO_REREAD_ALL="1"):
        assert walk("undo", 3)["read_types"]["ME"] >= 2
    def moves(direction, positions):
        for x in positions:
            row = walk(direction, x)
            assert row["translation_in_place"] and not row["last_reread"] and not row["declined"], row

    moves("undo", (2, 1))
    moves("redo", (2, 3, 4))
    for x in (5, 6):
        bpy.data.objects["Copy"].location.x = x
        api.push("Move again")
    moves("undo", (5, 4))
    moves("redo", (5, 6))

    # A detached array must restore its saved content, including the last vertex.
    bpy.data.objects["Copy"].data.vertices[-1].co.z = 9
    walk("undo", 5)
    assert bpy.data.objects["Copy"].data.vertices[-1].co.z == 0


if __name__ == "__main__":
    main()
