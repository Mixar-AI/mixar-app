#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Replace a dynamic topology redo branch in a running, isolated Dev QA app.

Use QA_HARNESS, MIXAR_QA_PORT and QA_SCENARIO_OUT as in undo-validation.md.
A discarded stroke must leave the topology log before the next stroke starts.
Otherwise undoing the new stroke lands on the discarded one, and the next
undo applies it a second time. No backend turns.
"""
import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(os.environ["QA_HARNESS"]) / "scenarios"))
sys.path.insert(0, str(Path(__file__).parent))
from lib import run_scenario
from undo_discarded_steps_e2e import COMMON
from undo_turn_fixture import output_dir, reset, write_results

SETUP = """
import bmesh
bpy.context.window_manager.mixar_per_tab_undo = per_tab
bpy.context.preferences.edit.undo_steps = 64
w = window()
mesh = bpy.data.meshes.new('QA dyntopo')
bm = bmesh.new()
bmesh.ops.create_uvsphere(bm, u_segments=32, v_segments=16, radius=2)
bm.to_mesh(mesh)
bm.free()
ob = bpy.data.objects.new('QA moving', mesh)
w.scene.collection.objects.link(ob)
w.view_layer.objects.active = ob
ob.select_set(True)
invoke(bpy.ops.ed.undo_push, message='QA dyntopo seed')
invoke(bpy.ops.object.mode_set, mode='SCULPT')
sculpt = window().scene.tool_settings.sculpt
sculpt.detail_type_method = 'CONSTANT'
sculpt.constant_detail_resolution = 12
invoke(bpy.ops.sculpt.dynamic_topology_toggle)
assert obj().use_dynamic_topology_sculpting
result = True
"""

STROKES = """
import hashlib
import struct

def shape():
    assert obj().mode == 'SCULPT' and obj().use_dynamic_topology_sculpting
    invoke(bpy.ops.ed.flush_edits)
    mesh = obj().data
    # Undo can reorder elements. Their coordinates are the state.
    points = sorted(tuple(round(c, 5) for c in v.co) for v in mesh.vertices)
    raw = b''.join(struct.pack('3d', *p) for p in points)
    return [len(mesh.vertices), len(mesh.polygons), hashlib.sha256(raw).hexdigest()]

def stroke(offset):
    w = window()
    area = next(a for a in w.screen.areas if a.type == 'VIEW_3D')
    region = next(r for r in area.regions if r.type == 'WINDOW')
    x, y = region.width / 2 + offset, region.height / 2
    points = [dict(name='', location=(0, 0, 0), mouse=(x + 5 * i, y + 3 * i),
                   mouse_event=(x + 5 * i, y + 3 * i), pressure=1.0, size=60,
                   time=float(i), is_start=i == 0, x_tilt=0.0, y_tilt=0.0)
              for i in range(8)]
    old = shape()
    invoke(bpy.ops.sculpt.brush_stroke, 'EXEC_DEFAULT', True, stroke=points,
           override_location=True)
    new = shape()
    assert new[0] != old[0] and new[2] != old[2], 'The stroke must change topology'
    return new

base = shape()
rows = []
for i in range(rounds):
    first = stroke(-40)
    discarded = stroke(40)
    invoke(bpy.ops.ed.undo)
    assert shape() == first, (i, 'undo of the discarded stroke')
    replacement = stroke(0 if i % 2 else 20)
    assert replacement not in (first, discarded)
    for action, expected in (('undo', first), ('undo', base), ('redo', first),
                             ('redo', replacement), ('undo', first), ('undo', base)):
        invoke(getattr(bpy.ops.ed, action))
        assert shape() == expected, (i, action, shape(), first, discarded, replacement, base)
    rows.append([base[:2], first[:2], discarded[:2], replacement[:2]])
result = rows
"""


def run(qa):
    out = output_dir("undo-dyntopo-redo")
    results = {}
    old = qa.eval("result = bpy.context.window_manager.mixar_per_tab_undo, "
                  "bpy.context.preferences.edit.undo_steps")
    try:
        for per_tab in (True, False):
            reset(qa)
            key = "tab" if per_tab else "document"
            qa.eval(f"per_tab = {per_tab}\n" + COMMON + SETUP)
            results[key] = qa.eval("rounds = 6\n" + COMMON + STROKES)
            qa.snap(str(out / f"{key}.png"))
            write_results(out, results)
    finally:
        qa.eval(f"""
wm, prefs = bpy.context.window_manager, bpy.context.preferences.edit
wm.mixar_per_tab_undo, prefs.undo_steps = {old!r}
result = True
""")
    return {"cases": list(results), "backend_turns": 0}


if __name__ == "__main__":
    run_scenario("undo_dyntopo_redo_e2e", run)
