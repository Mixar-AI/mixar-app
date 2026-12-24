#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Unrun GUI scenario. Isolated startup scene, no backend turns, about one minute.

Inspect the saved views for the anchor's move and absence of the discarded triangle.
"""
import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(os.environ['QA_HARNESS']) / 'scenarios'))
sys.path.insert(0, str(Path(__file__).parent))
from lib import run_scenario
from undo_turn_fixture import output_dir, write_results


BRANCH = '''
import bmesh, json
w = drv.main_window()
wm = bpy.context.window_manager
wm.mixar_per_tab_undo = True
s = w.scene
s.mixie_session_id = "qa-undo-branch"
anchor = next(ob for ob in s.objects if ob.type == 'MESH')
anchor.name = "QA Anchor"
anchor.location.x = -2
w.view_layer.update()
assert wm.mixar_undo_push("QA baseline", scene=s)
mesh = bpy.data.meshes.new("QA triangle")
mesh.from_pydata([(0,0,0),(0,1,0),(0,0,1)], [], [(0,1,2)])
ob = bpy.data.objects.new("QA Discard", mesh)
s.collection.objects.link(ob)
w.view_layer.update()
for item in w.view_layer.objects:
    item.select_set(item == ob, view_layer=w.view_layer)
w.view_layer.objects.active = ob
assert wm.mixar_undo_push("QA add", scene=s)
with bpy.context.temp_override(window=w, screen=w.screen):
    assert bpy.ops.object.mode_set(mode='EDIT') == {'FINISHED'}
    bm = bmesh.from_edit_mesh(mesh)
    next(iter(bm.verts)).co.x = 3
    bmesh.update_edit_mesh(mesh)
    assert bpy.ops.ed.undo_push(message="QA edit") == {'FINISHED'}
assert json.loads(wm.mixar_undo_history)['steps'][0]['type'] == 'EDIT_MESH'
for _ in range(5):
    w = drv.main_window()
    with bpy.context.temp_override(window=w, screen=w.screen):
        assert bpy.ops.ed.undo() == {'FINISHED'}
    if "QA Discard" not in bpy.data.objects:
        break
assert "QA Discard" not in bpy.data.objects
w = drv.main_window()
bpy.data.objects["QA Anchor"].location.x = 2
w.view_layer.update()
wm = bpy.context.window_manager
assert wm.mixar_undo_push("QA replacement", scene=w.scene)
history = json.loads(wm.mixar_undo_history)['steps']
assert any(s['name']=='QA edit' and s['skip'] for s in history), history[:8]
result = True
'''

WALK = '''
w = drv.main_window()
bpy.context.window_manager.mixar_per_tab_undo = per_tab
events = []
hooks = []
try:
    for name in ('undo_pre','undo_post','redo_pre','redo_post'):
        handlers = getattr(bpy.app.handlers, name)
        fn = lambda *args, event=name: events.append(event)
        hooks.append((handlers, fn))
        handlers.append(fn)
    with bpy.context.temp_override(window=w, screen=w.screen):
        status = getattr(bpy.ops.ed, action)()
    assert status == {'FINISHED'}, status
finally:
    for handlers, fn in hooks:
        handlers.remove(fn)
prefix = 'redo' if action == 'redo' else 'undo'
assert events == [prefix+'_pre', prefix+'_post'], events
drv.main_window().view_layer.update()
assert "QA Discard" not in bpy.data.objects
result = dict(events=events, x=bpy.data.objects["QA Anchor"].location.x)
'''


def run(qa):
    out = output_dir("undo-discarded-mode")
    qa.cmd('reset_state')
    qa.cmd('wait_login', timeout=30)
    original = qa.eval('result = bpy.context.window_manager.mixar_per_tab_undo')
    rows = []
    try:
        qa.eval(BRANCH)
        qa.snap(str(out / "replacement.png"))
        for action, expected in [('undo_whole_document', -2), ('redo', 2), ('undo', -2)]:
            args = f"action={action!r}\nper_tab={action == 'undo_whole_document'}\n"
            row = qa.eval(args + WALK)
            rows.append(dict(action=action, **row))
            write_results(out, rows)
            assert row['x'] == expected, rows
            qa.snap(str(out / f"{action}.png"))
    finally:
        qa.eval(f'bpy.context.window_manager.mixar_per_tab_undo = {original!r}\nresult=True')
    return {'cases': rows, 'backend_turns': 0}


if __name__ == '__main__':
    run_scenario('undo_discarded_mode_e2e', run)
