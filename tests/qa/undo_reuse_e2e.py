#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Saved-file bubble timing, repeated transform walks and tab isolation. Isolated Dev only."""

import os
from pathlib import Path
import sys
from uuid import uuid4

sys.path.insert(0, str(Path(os.environ["QA_HARNESS"]) / "scenarios"))
sys.path.insert(0, str(Path(__file__).parent))
from lib import run_scenario
from undo_keyboard_e2e import KEYMAP
from undo_turn_fixture import output_dir, reset, write_results

COUNT = int(os.environ.get("QA_UNDO_STATIC_OBJECTS", "512"))
SETUP = """
wm = bpy.context.window_manager
assert wm.mixar_per_tab_undo
w = drv.main_window()
s = w.scene
s.name = 'QA Primary'
obj = next(o for o in s.objects if o.type == 'MESH')
obj.name = 'QA Moving'
obj.location.x = -2
text = bpy.data.texts.new('QA Global')
text.write('initial')
for i in range(count):
    still = bpy.data.objects.new('Static%06d' % i, None)
    still.empty_display_size = 0.05
    still.location = (0, 0, -3)
    s.collection.objects.link(still)
if multi:
    b = bpy.data.scenes.new('QA Other')
    other = bpy.data.objects.new('QA Foreign', None)
    b.collection.objects.link(other)
w.view_layer.update()
assert wm.mixar_undo_push('QA seed', scene=s)
result = s.name
"""

PUSH = """
import json
w = drv.main_window()
s = w.scene
wm = bpy.context.window_manager
w.view_layer.update()
assert wm.mixar_undo_push('QA baseline', scene=s)
if multi:
    bpy.data.objects['QA Foreign'].location.x = 17
    assert wm.mixar_undo_push('QA foreign edit', scene=bpy.data.scenes['QA Other'])
bpy.data.texts['QA Global'].write(' kept')
bpy.data.objects['QA Moving'].location.x = 2
assert wm.mixar_undo_push('QA move', scene=s)
area = next(a for a in w.screen.areas if a.type == 'VIEW_3D')
region = next(r for r in area.regions if r.type == 'WINDOW')
drv.move_to(w, region.x + region.width // 2, region.y + region.height // 2)
result = json.loads(wm.mixar_undo_history)['steps'][0]
"""

STATE = """
import json
s = drv.main_window().scene
assert s.name == 'QA Primary'
assert bpy.data.texts['QA Global'].as_string() == 'initial kept'
assert sum(o.name.startswith('Static') for o in s.objects) == count
if multi:
    assert bpy.data.objects['QA Foreign'].location.x == 17
graph = bpy.context.evaluated_depsgraph_get()
obj = bpy.data.objects['QA Moving']
assert abs(obj.evaluated_get(graph).matrix_world.translation.x - obj.location.x) < 1e-5
history = json.loads(bpy.context.window_manager.mixar_undo_history)
result = next(step for step in history['steps'] if step['cursor'])
"""


MEMBERSHIP = """
s = drv.main_window().scene
if action == "add":
    obj = bpy.data.objects.new("QA Extra", None)
    s.collection.objects.link(obj)
elif action == "duplicate":
    obj = bpy.data.objects["QA Moving"].copy()
    obj.name = "QA Duplicate"
    s.collection.objects.link(obj)
else:
    bpy.data.objects.remove(bpy.data.objects["QA Extra"], do_unlink=True)
assert bpy.context.window_manager.mixar_undo_push("QA " + action, scene=s)
result = True
"""


def check_membership(qa, out, rows, bindings, prefix):
    previous = "QA move"
    for action, obj in (("add", "QA Extra"), ("duplicate", "QA Duplicate"), ("delete", "QA Extra")):
        qa.eval(f"action={action!r}\n" + MEMBERSHIP)
        for op, name in (("undo", previous), ("redo", "QA " + action)):
            exists = (action == "delete") == (op == "undo")
            qa.press("Z", **bindings["ed." + op])
            qa.wait(f"({obj!r} in bpy.data.objects) == {exists}", timeout=30)
            state = qa.eval(prefix + STATE)
            rows.append(state)
            write_results(out, rows)
            assert state["name"] == name and not state["translation_in_place"], state
            assert state["last_reused"] >= COUNT, state
        previous = "QA " + action


# The baseline push runs before the first load timer can create a bubble Screen.
SAVE = """
w = drv.main_window()
s = w.scene
s.sequence_editor_create()
obj = next(o for o in s.objects if o.type == 'MESH')
obj.name = 'QA Origin'
obj.modifiers.new('QA Bevel', 'BEVEL')
obj['unchanged'] = 42
s['qa_link'] = obj
s['qa_nested'] = {'weights': [0.0, 0.5, 1.0], 'label': 'opened'}
s['qa_level'] = 0
s['qa_rows'] = [{'value': 0}]
w.view_layer['qa_layer'] = 0
s.id_properties_ui('qa_level').update(min=0, max=50, description='opened')
obj.location.x = 0
obj.rotation_mode = 'XYZ'
obj.scale.z = 1
obj.delta_location.z = 0
for i in range(count):
    item = bpy.data.objects.new('QA Mesh%06d' % i, obj.data.copy())
    item.location = (0, 0, -5)
    s.collection.objects.link(item)
obj.data['qa_mesh'] = 0
w.view_layer.update()
assert bpy.ops.wm.save_as_mainfile(filepath=path, thumbnail=False, check_existing=False) == {'FINISHED'}
result = True
"""

OPEN = """
assert bpy.ops.wm.open_mainfile(filepath=path) == {'FINISHED'}
w = drv.main_window()
wm = bpy.context.window_manager
assert wm.mixar_per_tab_undo
s = w.scene
s.sequence_editor_create()
obj = bpy.data.objects['QA Origin']
obj.select_set(True, view_layer=w.view_layer)
bpy.data.objects['QA Mesh000000'].select_set(False, view_layer=w.view_layer)
w.view_layer.objects.active = obj
w.view_layer.update()
drv._qa_users = obj.users
drv._qa_width = s.render.resolution_x
s.mixie_asset_training.match_threshold = 0.0
s.mixie_asset_training.search_message = 'opened'
# The first ownership projection may miss after loading. Only its content matters.
w.view_layer.update()
assert wm.mixar_undo_push('QA opened', scene=s)
result = [screen.session_uid for screen in bpy.data.screens]
"""

TIMER = """
def tick():
    w = drv.main_window()
    scene = w.scene
    state = scene.mixie_asset_training
    state.search_message = 'timer' + str(step) * (step * 50)
    state.match_threshold = step / 10.0
    scene['qa_nested']['weights'] = [float(step), 0.25, 1.0]
    scene['qa_rows'] = [{'value': i} for i in range(step + 1)]
    w.view_layer['qa_layer'] = step
    scene.render.resolution_x = drv._qa_width + step
    scene['qa_level'] = step
    scene.id_properties_ui('qa_level').update(description='step ' + str(step))
    bpy.data.objects['QA Origin'].data['qa_mesh'] = step
    if step == 9:
        scene['qa_live_only'] = True
        scene.cursor.location.x = 7.0
        drv._qa_old_tree = (state, scene['qa_nested'], scene['qa_nested']['weights'],
                            scene['qa_rows'][0], scene.id_properties_ui('qa_level'))
    w.view_layer.update()
    return None
bpy.app.timers.register(tick, first_interval=0.01)
result = True
"""


def property_tick(qa, step):
    qa.eval(f"step={step}\n" + TIMER)
    qa.wait(f"drv.main_window().scene.get('qa_level') == {step}", timeout=15)


MOVE = """
import json
w = drv.main_window()
s = w.scene
wm = bpy.context.window_manager
obj = bpy.data.objects['QA Origin']
other = bpy.data.objects['QA Mesh000000']
if step == 1:
    obj.select_set(False, view_layer=w.view_layer)
    other.select_set(True, view_layer=w.view_layer)
    w.view_layer.objects.active = other
else:
    for item in s.objects:
        if item.name.startswith('QA Mesh'):
            item.location.y = 3
    obj.rotation_mode = 'QUATERNION'
    obj.rotation_quaternion = (0.8, 0, 0, 0.6)
    obj.scale.z = 1.5
    obj.delta_location.z = 1
obj.location.x = step
w.view_layer.update()
assert wm.mixar_undo_push('QA move %d' % step, scene=s)
area = next(a for a in w.screen.areas if a.type == 'VIEW_3D')
region = next(r for r in area.regions if r.type == 'WINDOW')
drv.move_to(w, region.x + region.width // 2, region.y + region.height // 2)
result = json.loads(wm.mixar_undo_history)['steps'][0]
"""

HELD = """
old_state, old_group, old_array, old_row, old_ui = drv._qa_old_tree
del drv._qa_old_tree
for access in (lambda: old_state.search_message, lambda: old_group['label'], lambda: old_array[0],
               lambda: old_row['value'], lambda: old_ui.as_dict()):
    try:
        access()
    except ReferenceError:
        continue
    raise AssertionError('held property wrapper survived undo')
"""

CHECK = """
import json
w = drv.main_window()
obj = bpy.data.objects['QA Origin']
other = bpy.data.objects['QA Mesh000000']
w.view_layer.update()
assert obj.select_get(view_layer=w.view_layer) == (step == 0)
assert other.select_get(view_layer=w.view_layer) == (step != 0)
assert w.view_layer.objects.active == (other if step else obj)
assert obj['unchanged'] == 42 and obj.modifiers.get('QA Bevel')
scene = w.scene
assert scene['qa_link'] == obj and 'qa_live_only' not in scene
assert obj.users == drv._qa_users
assert scene.render.resolution_x == drv._qa_width + step
assert [row['value'] for row in scene['qa_rows']] == list(range(step + 1))
assert w.view_layer['qa_layer'] == step
assert scene['qa_nested']['weights'][0] == float(step)
assert scene['qa_level'] == step and obj.data['qa_mesh'] == step
assert scene.id_properties_ui('qa_level').as_dict()['description'] == (
    'step ' + str(step) if step else 'opened')
assert scene.cursor.location.x == 7.0
state = scene.mixie_asset_training
assert abs(state.match_threshold - step / 10.0) < 1e-5
assert state.search_message == ('timer' + str(step) * (step * 50) if step else 'opened')
""" + HELD + """
assert obj.rotation_mode == ('QUATERNION' if step == 2 else 'XYZ')
assert obj.scale.z == (1.5 if step == 2 else 1)
assert obj.delta_location.z == int(step == 2)
graph = w.view_layer.depsgraph
assert abs(obj.evaluated_get(graph).matrix_world.translation.x - step) < 1e-5
meshes = [o for o in w.scene.objects if o.name.startswith('QA Mesh')]
assert len(meshes) == count
y = 3 if step == 2 else 0
assert all(o.location.y == y for o in meshes)
assert meshes[-1].evaluated_get(graph).matrix_world.translation.y == y
steps = json.loads(bpy.context.window_manager.mixar_undo_history)['steps']
result = next(item for item in steps if item['cursor'])
"""


def saved_walk(qa, out, rows):
    reset(qa)
    qa.cmd('dismiss_chat')
    path = str((out / f'reuse-{uuid4().hex}.mixar').resolve())
    prefix = f'count={COUNT}\npath={path!r}\n'
    qa.eval(prefix + SAVE)
    screens = qa.eval(prefix + OPEN)
    qa.wait(f"any(win.screen.session_uid not in {screens!r} and "
            "any(area.type == 'AGENT_BUBBLE' for area in win.screen.areas) "
            "for win in bpy.context.window_manager.windows)", timeout=30)
    bindings = qa.eval(KEYMAP)
    for step in (1, 2):
        property_tick(qa, step)
        push = qa.eval(f'step={step}\n' + MOVE)
        rows.append(push)
        assert push['name'] == f'QA move {step}', push
    qa.snap(str(out / 'opened-moved.png'))
    for op, step in (('undo', 1), ('undo', 0), ('redo', 1), ('redo', 2)):
        property_tick(qa, 9)
        window = qa.eval('result=drv.main_window().as_pointer()')
        qa.press('Z', window=window, **bindings['ed.' + op])
        qa.wait(f"bpy.data.objects['QA Origin'].location.x == {step}", timeout=45)
        state = qa.eval(prefix + f'step={step}\n' + CHECK)
        rows.append(state)
        write_results(out, rows)
        qa.snap(str(out / f'opened-{op}-{step}.png'))
        assert state['name'] == (f'QA move {step}' if step else 'QA opened'), state
        assert state['last_reused'] >= COUNT, state
        assert state['translation_in_place'] and not state['declined'], state
        assert state['last_reread'] == 0, state

    # Membership forces a reader swap at the existing Scene address.
    qa.eval("""
w = drv.main_window()
s = w.scene
s.collection.objects.link(bpy.data.objects.new('QA Force Reader', None))
w.view_layer.update()
assert bpy.context.window_manager.mixar_undo_push('QA reader', scene=s)
result = True
""")
    for op, exists in (('undo', False), ('redo', True)):
        property_tick(qa, 9)
        qa.press('Z', window=window, **bindings['ed.' + op])
        qa.wait(f"('QA Force Reader' in bpy.data.objects) == {exists}", timeout=45)
        row = qa.eval(HELD + """
import json
assert drv.main_window().scene['qa_level'] == 2
steps = json.loads(bpy.context.window_manager.mixar_undo_history)['steps']
result = next(step for step in steps if step['cursor'])
""")
        rows.append(row)
        write_results(out, rows)
        assert not row['translation_in_place'] and row['last_reread'] > 0, row


def run(qa):
    out = output_dir("undo-reuse")
    rows = []
    assert COUNT > 0
    saved_walk(qa, out, rows)
    for multi in (False, True):
        reset(qa)
        qa.cmd("dismiss_chat")
        prefix = f"multi={multi!r}\ncount={COUNT}\n"
        case = "interleaved" if multi else "single"
        qa.eval(prefix + SETUP)
        bindings = qa.eval(KEYMAP)
        move = qa.eval(prefix + PUSH)
        rows.append(move)
        write_results(out, rows)
        assert move["name"] == "QA move" and move["owner_reused"], move
        qa.snap(str(out / f"{case}-before.png"))
        for op, x, name in (("undo", -2, "QA baseline"), ("redo", 2, "QA move")):
            qa.press("Z", **bindings["ed." + op])
            qa.wait(f"bpy.data.objects['QA Moving'].location.x == {x}", timeout=30)
            state = qa.eval(prefix + STATE)
            rows.append(state)
            write_results(out, rows)
            qa.snap(str(out / f"{case}-{op}.png"))
            assert state["name"] == name, state
            assert state["last_reused"] >= COUNT, state
            assert state["translation_in_place"] == (not multi), state
            if multi:
                assert 0 < state["last_reread"] < COUNT, state
            else:
                assert state["last_reread"] == 0, state
        if not multi:
            check_membership(qa, out, rows, bindings, prefix)
    return {"cases": rows, "backend_turns": 0}


if __name__ == "__main__":
    run_scenario("undo_reuse_e2e", run)
