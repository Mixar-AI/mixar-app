#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Discard redo in a running, isolated Dev QA app. No backend turns.

Use QA_HARNESS, MIXAR_QA_PORT and QA_SCENARIO_OUT as in undo-validation.md.
Inspect the replacement and document rollback views, the moved vertex and
the sculpt mask. QA_UNDO_STATIC_OBJECTS=10000 matches the large reproduction.
"""
import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(os.environ["QA_HARNESS"]) / "scenarios"))
sys.path.insert(0, str(Path(__file__).parent))
from lib import run_scenario
from undo_turn_fixture import output_dir, reset, write_results


COMMON = """
import json
def window():
    return drv.main_window()

def history():
    return json.loads(bpy.context.window_manager.mixar_undo_history)['steps']

def invoke(op, *args, **kwargs):
    w = window()
    area = next(a for a in w.screen.areas if a.type == 'VIEW_3D')
    region = next(r for r in area.regions if r.type == 'WINDOW')
    with bpy.context.temp_override(window=w, area=area, region=region):
        returned = op(*args, **kwargs)
        assert returned == {'FINISHED'}, (op, returned)
    window().view_layer.update()

def walk(action):
    invoke(getattr(bpy.ops.ed, action))
    assert bpy.context.window_manager.mixar_last_undo_restored, action

def push(name, scene=None):
    window().view_layer.update()
    assert bpy.context.window_manager.mixar_undo_push(name, scene=scene or window().scene)

def obj():
    return bpy.data.objects['QA moving']

def sample():
    steps = history()
    return dict(length=len(steps), memory=bpy.app.memory_usage_undo(),
                live=steps[0]['name'], kind=steps[0]['type'],
                pre=sum(s['name'] == 'MemFile Internal (pre)' for s in steps))
"""

SETUP = """
prefs = bpy.context.preferences.edit
wm = bpy.context.window_manager
result = [prefs.use_global_undo, prefs.undo_steps, prefs.undo_memory_limit, wm.mixar_per_tab_undo]
prefs.use_global_undo = True
prefs.undo_steps = 4
prefs.undo_memory_limit = limit
wm.mixar_per_tab_undo = True
w = drv.main_window()
w.scene.name = 'QA A'
w.scene.mixie_session_id = 'qa-undo-discard-a'
moving = next(ob for ob in w.scene.objects if ob.type == 'MESH')
moving.name = 'QA moving'
moving.location.x = 0
for ob in w.view_layer.objects:
    ob.select_set(ob == moving, view_layer=w.view_layer)
w.view_layer.objects.active = moving
w.view_layer.update()
"""

OBJECTS = """
for i in range(count):
    still = bpy.data.objects.new('QA static %05d' % i, None)
    still.location.z = -4
    still.empty_display_size = .01
    window().scene.collection.objects.link(still)
push('QA start')
push('QA same topology')
result = sample()
"""

ROUND = """
# Repeat the same displacement. The replacement can borrow the discarded
# step's *owned* buffer. Redo must read that buffer after its transfer.
obj().location.x = 2
invoke(bpy.ops.ed.undo_push, message='QA move %03d' % i)
for action, expected in [('undo', 0), ('redo', 2), ('undo', 0)]:
    walk(action)
    assert obj().location.x == expected, (action, i, obj().location.x)
result = sample()
result['moves'] = sum(s['name'].startswith('QA move ') for s in history())
"""

ACCOUNTING = """
steps = history()
assert all(s['memfile'] for s in steps if s['name'].startswith('QA '))
assert steps[0]['owners'] >= count, steps[0]
# The first two pushes have the same topology and share one owner table.
base = next(s for s in steps if s['name'] == 'QA same topology')
first = next(s for s in steps if s['name'] == 'QA start')
assert base['owner_reused'], base
assert max(base['tab_bytes'], steps[0]['tab_bytes']) >= count * 8
assert first['tab_bytes'] < count * 8, first
assert sum(s['step_bytes'] for s in steps) == bpy.app.memory_usage_undo()
result = [s['tab_bytes'] for s in steps]
"""

PRESSURE = """
# Isolate the byte limit from the step limit and the eight-step tab reserve.
prefs = bpy.context.preferences.edit
prefs.undo_steps = 256
prefs.undo_memory_limit = 0
push('QA oldest under pressure')
for i in range(64):
    obj().location.x = i + 1
    push('QA pressure %d' % i)
    if i >= 9 and sum(s['step_bytes'] for s in history()[:i+1]) > 1024**2:
        break
else:
    raise AssertionError('fixture did not exceed one MiB')
before = history()
assert any(s['name'] == 'QA oldest under pressure' for s in before)
prefs.undo_memory_limit = 1
push('QA enforce byte limit')
after = history()
assert not any(s['name'] == 'QA oldest under pressure' for s in after)
assert len(after) >= 8
result = [len(before), len(after)]
"""

TAB_HELPERS = """
from mixar.modules.space_mixie_chat.ui.operators.scene_tab_ops import switch_scene_tab
b = bpy.data.scenes.new('QA B')
b.mixie_session_id = 'qa-undo-discard-b'
b.collection.objects.link(bpy.data.objects.new('QA other', None))

def values():
    return [obj().location.x, bpy.data.objects['QA other'].location.x]

def show(tab):
    if window().scene.name != 'QA ' + tab:
        switch_scene_tab(bpy.data.scenes['QA ' + tab])
    assert window().scene.name == 'QA ' + tab

def edit(tab, x, label, worker=False):
    target = obj() if tab == 'A' else bpy.data.objects['QA other']
    target.location.x = x
    scene = bpy.data.scenes['QA worker' if worker else 'QA ' + tab]
    push(label, scene)
    assert history()[0]['tab_uid'] == bpy.data.scenes['QA ' + tab].session_uid

rows = []
def check(tab, action, a, b):
    show(tab)
    walk(action)
    assert values() == [a, b], (tab, action, values(), a, b)
    assert window().scene.name == 'QA ' + tab
    assert 'QA worker' not in bpy.data.scenes
    rows.append([tab, action, *values()])

"""

CURSOR = """
edit('A', 0, 'A0')
edit('B', 0, 'B0')
edit('A', 1, 'P')
edit('A', 2, 'D1')
edit('A', 3, 'D2')
check('A', 'undo', 2, 0)
edit('B', 10, 'F')
check('A', 'undo', 1, 10)
edit('A', 4, 'replacement')
assert not any(s['name'] in ('D1', 'D2') for s in history())
check('A', 'undo_whole_document', 2, 10)
assert next(s for s in history() if s['active'])['name'] == 'F'
check('A', 'undo', 1, 10)
assert next(s for s in history() if s['cursor'])['name'] == 'P'
check('A', 'redo', 4, 10)
result = rows
"""

TABS = """
edit('A', 0, 'A0')
edit('B', 0, 'B0')
edit('A', 1, 'A1')
edit('B', 10, 'B1')
lane = bpy.data.scenes.new('QA worker')
lane.mixie_session_id = 'agentlane:qa-undo-discard-a:1'
lane['mixar_workspace_main_session'] = 'qa-undo-discard-a'
edit('A', 90, 'discard A2', worker=True)
bpy.data.scenes.remove(lane)
edit('B', 20, 'B2')
edit('A', 91, 'discard A3')
edit('B', 30, 'B3')
check('A', 'undo', 90, 30)
check('A', 'undo', 1, 30)
check('B', 'undo', 1, 20)
# Push on A while B is behind. Preserve B's redo and
# snapshot its cursor even though two intervening memfiles disappear.
show('A')
edit('A', 2, 'A replacement')
assert not any(s['name'].startswith('discard ') for s in history())
check('B', 'redo', 2, 30)
check('A', 'undo', 1, 30)
check('B', 'undo', 1, 20)
check('A', 'undo', 0, 20)
check('B', 'undo', 0, 10)
check('B', 'undo', 0, 0)
check('A', 'redo', 1, 0)
check('B', 'redo', 1, 10)
check('B', 'redo', 1, 20)
check('A', 'redo', 2, 20)
check('B', 'redo', 2, 30)
# Return to the saved B2 cursor via an actual document walk.
show('A')
edit('A', 3, 'A after redo')
check('A', 'undo_whole_document', 2, 20)
check('B', 'redo', 2, 30)
# B snapshots A's shared edit but never edits it. Removing A's step
# must not make B the author of that change.
show('A')
shared = bpy.data.objects.new('QA shared', None)
for tab in ('QA A', 'QA B'):
    bpy.data.scenes[tab].collection.objects.link(shared)
push('A shared seed')
push('B shared seed', bpy.data.scenes['QA B'])
shared.location.z = 8
push('A shared discard')
edit('B', 40, 'B after shared')
check('A', 'undo', 2, 40)
assert bpy.data.objects['QA shared'].location.z == 0
edit('A', 4, 'A shared replacement')
check('B', 'undo', 4, 30)
check('B', 'redo', 4, 40)
assert bpy.data.objects['QA shared'].location.z == 0
result = rows
"""

MODE = """
import bmesh
push('QA mode seed')
# A discarded global step below the new mode checkpoint.
obj().location.x = 9
push('QA dead global')
walk('undo')
invoke(bpy.ops.object.mode_set, mode=mode)
def value():
    assert obj().mode == mode, obj().mode
    mesh = obj().data
    if mode == 'EDIT':
        return max(v.co.x for v in bmesh.from_edit_mesh(mesh).verts)
    mask = mesh.attributes.get('.sculpt_mask')
    values = {v.value for v in mask.data}
    assert len(values) == 1, values
    return values.pop()

def change(x):
    if mode == 'EDIT':
        mesh = obj().data
        verts = bmesh.from_edit_mesh(mesh).verts
        if x == base:
            for v in verts:
                v.co.x -= 4
        max(verts, key=lambda v: v.co.x).co.x = x
        bmesh.update_edit_mesh(mesh)
        invoke(bpy.ops.ed.undo_push, message='QA vertex')
    else:
        invoke(bpy.ops.paint.mask_flood_fill, 'EXEC_DEFAULT', True, value=x)
    assert value() == x

base = 0.125
change(base)
kind = 'EDIT_MESH' if mode == 'EDIT' else 'SCULPT'
assert history()[0]['type'] == kind, history()[:4]
assert not any(s['name'] == 'QA dead global' for s in history())
if mode == 'EDIT':
    assert any(s['skip'] and s['name'] == 'MemFile Internal (pre)' for s in history())
rows = []
for i in range(16):
    x = (2 + i % 4) if mode == 'EDIT' else (.5 + (i % 4) / 8)
    change(x)
    assert history()[0]['type'] == kind
    for action, expected in [('undo', base), ('redo', x), ('undo', base)]:
        walk(action)
        assert value() == expected, (i, action, value(), expected)
    rows.append(sample())
walk('redo')
assert value() == x
result = rows
"""


def flat(rows):
    steady = rows[3:]
    assert len({r["length"] for r in steady}) == 1, steady
    assert len({r["pre"] for r in steady}) == 1, steady
    # The app can save a little more of its own state once. Kept steps would
    # add to every round, so count the rounds that grow instead of the total.
    sizes = [r["memory"] for r in steady]
    grew = [b - a for a, b in zip(sizes, sizes[1:]) if b - a > 4096]
    assert len(grew) <= 2 and sum(grew) <= 1024 ** 2, sizes


def run(qa):
    out = output_dir("undo-discarded-steps")
    count = max(512, int(os.environ.get("QA_UNDO_STATIC_OBJECTS", "1024")))
    results = {}
    for limit in (0, 256):
        for case in ("objects", "tabs", "cursor", "EDIT", "SCULPT"):
            reset(qa)
            key = f"{case}-{limit}"
            old = qa.eval(f"limit={limit}\n" + SETUP)
            try:
                if case == "objects":
                    start = qa.eval(f"count={count}\n" + COMMON + OBJECTS)
                    rows = results[key] = []
                    for i in range(40):
                        rows.append(qa.eval(f"i={i}\n" + COMMON + ROUND))
                    write_results(out, results)
                    flat(rows)
                    assert all(r["moves"] == 1 and r["length"] <= start["length"] + 1
                               for r in rows), rows
                    results[key + "-bytes"] = qa.eval(f"count={count}\n" + COMMON + ACCOUNTING)
                    qa.eval(COMMON + """
obj().location.x = -2
push('QA replacement')
assert not any(s['name'].startswith('QA move ') for s in history())
result = True
""")
                    qa.snap(str(out / f"replacement-{limit}.png"))
                    qa.eval(COMMON + """
walk('undo_whole_document')
assert obj().location.x == 0
assert next(s for s in history() if s['active'])['name'] == 'QA same topology'
result = True
""")
                elif case in ("tabs", "cursor"):
                    results[key] = qa.eval(COMMON + TAB_HELPERS + (TABS if case == "tabs" else CURSOR))
                else:
                    rows = results[key] = qa.eval(f"mode={case!r}\n" + COMMON + MODE)
                    write_results(out, results)
                    flat(rows)
                qa.snap(str(out / f"{key}.png"))
                if case == "objects" and limit == 256:
                    results["pressure-1"] = qa.eval(COMMON + PRESSURE)
                write_results(out, results)
            finally:
                qa.eval(f"""
p = bpy.context.preferences.edit
p.use_global_undo, p.undo_steps, p.undo_memory_limit, bpy.context.window_manager.mixar_per_tab_undo = {old!r}
result = True
""")
    return {"cases": list(results), "backend_turns": 0}


if __name__ == "__main__":
    run_scenario("undo_discarded_steps_e2e", run)
