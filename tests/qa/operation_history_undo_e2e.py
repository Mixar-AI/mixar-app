#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Keep one history across real undo keys and capture an immediate transform.

Use event simulation with QA_HARNESS, MIXAR_QA_PORT and QA_SCENARIO_OUT.
"""
import json
import os
from pathlib import Path
import sys
import time

STATE = '''
import os, time, bpy
from mixar.modules.operation_history.core import store, scene_key
from mixar.modules.operation_history.constants import SCENE_HISTORY_ID_PROP
base = store._base_dir()
dirs = sorted(d for d in os.listdir(base) if os.path.isdir(os.path.join(base, d))) if os.path.isdir(base) else []
scene = bpy.context.window.scene
result = {
    'base': base, 'dirs': dirs,
    'prop': getattr(scene, SCENE_HISTORY_ID_PROP, ''),
    'sid': getattr(scene, SCENE_HISTORY_ID_PROP, '') or scene_key.remembered_id(scene),
    'cleanup_thread': getattr(getattr(store, '_cleanup_thread', None), 'name', None),
    'pruned_today': store._pruned_today(int(time.time() // 86400), base),
    'objects_in_scene': len(scene.objects),
}
'''


def state(qa):
    return qa.eval(STATE)


def press_z(qa, win, *, redo=False):
    """A real undo / redo key over the viewport (the undo keymap needs a live
    screen): Cmd+Z / Cmd+Shift+Z on macOS, Ctrl+Z / Ctrl+Shift+Z elsewhere."""
    mods = {'oskey': True} if sys.platform == 'darwin' else {'ctrl': True}
    qa.press('Z', window=win, shift=redo, **mods)


def records(qa, sid):
    return qa.eval(f'from mixar.modules.operation_history.core import store\n'
                   f'result = store.read_operations({sid!r}, limit=0)')


def check_refreshes(walks):
    """Only a quiet refresh before redo can split the burst."""
    assert len(walks) == 2, walks
    undo, redo = walks
    assert len(undo["primes"]) <= 1 and len(redo["primes"]) == 1, walks
    if undo["primes"]:
        assert undo["primes"][0] >= undo["deadline"], walks


def burst_then_edit(qa, sid, out):
    """Attribute each baseline refresh to its most recent walk on the app clock."""
    qa.snap(str(out / "before.png"))
    name = qa.eval('''
from mixar.modules.operation_history.core import capture_service as history
target = drv.find_one(area_type='VIEW_3D')
window = target['_win']
active = window.view_layer.objects.active
assert active.select_get() and active.location.z == 5
result = active.name
history._qa_walks = []
history._qa_queue = history._queue_restore
history._qa_original = history._prime_scene_baseline
uid = window.scene.session_uid
def queued(scene, history=history, uid=uid):
    if scene.session_uid == uid:
        history._qa_walks.append(dict(primes=[]))
    history._qa_queue(scene)
    if scene.session_uid == uid:
        history._qa_walks[-1]["deadline"] = history._restore_deadline
def observed(scene, history=history, uid=uid):
    if scene.session_uid == uid and history._qa_walks:
        history._qa_walks[-1]["primes"].append(history.time.monotonic())
    history._qa_original(scene)
history._queue_restore = queued
history._prime_scene_baseline = observed
''')
    try:
        qa.eval('''
import sys
target = drv.find_one(area_type='VIEW_3D')
window = target['_win']
area = next(a for a in window.screen.areas if a.type == 'VIEW_3D')
region = next(r for r in area.regions if r.type == 'WINDOW')
x, y = region.x + region.width // 2, region.y + region.height // 2
mods = {'oskey': True} if sys.platform == 'darwin' else {'ctrl': True}
for key, flags in [('Z', mods), ('Z', dict(mods, shift=True)), ('G', {'alt': True})]:
    for value in ('PRESS', 'RELEASE'):
        window.event_simulate(type=key, value=value, x=x, y=y, **flags)
result = True
''')
        qa.wait(f"bpy.context.window.scene.objects.get({name!r}) is not None and "
                f"bpy.context.window.scene.objects[{name!r}].location.z == 0", timeout=10)
        qa.wait("not any(w.modal_operators.get('MIXAR_OT_history_before_edit') "
                "for w in bpy.context.window_manager.windows)", timeout=10)
        deadline = time.monotonic() + 10
        rows = records(qa, sid)
        while len(rows) < 7 and time.monotonic() < deadline:
            time.sleep(0.1)
            rows = records(qa, sid)
        walks = qa.eval('''
from mixar.modules.operation_history.core import capture_service as history
result = history._qa_walks
''')
        check_refreshes(walks)
        assert [r["op_idname"] for r in rows[:-1]] == ["ed.undo", "ed.redo"] * 3, rows
        delta = rows[-1]["scene_delta"]
        assert delta["modified"] == [name] and not delta["created"] and not delta["deleted"], rows
        assert delta["object_changes"][name]["fields"] == ["transform"], delta
        qa.snap(str(out / "after.png"))
        return walks
    finally:
        qa.eval('''
from mixar.modules.operation_history.core import capture_service as history
history._prime_scene_baseline = history._qa_original
history._queue_restore = history._qa_queue
del history._qa_original, history._qa_queue, history._qa_walks
result = True
''')


def run(qa):
    out = Path(os.environ.get('QA_SCENARIO_OUT', '/tmp/operation-history-undo'))
    out.mkdir(parents=True, exist_ok=True)
    qa.wait("hasattr(bpy.types.Scene, 'mixar_op_history_id')", timeout=30)
    qa.dismiss_splash()
    # Push the fresh scene before capture assigns its persistent id.
    qa.eval("import bpy\nwin = bpy.context.window\n"
            "with bpy.context.temp_override(window=win, screen=win.screen):\n"
            "    bpy.ops.scene.new('EXEC_DEFAULT', True, type='NEW')\n"
            "with bpy.context.temp_override(window=win, screen=win.screen, scene=win.scene):\n"
            "    bpy.ops.mesh.primitive_cube_add('EXEC_DEFAULT', True, location=(0, 0, 5))\n"
            "result = True")
    start = state(qa)
    assert start['objects_in_scene'] == 1 and start['prop'] == '', start
    win = qa.find(area_type='VIEW_3D')['widgets'][0]['window']
    qa.eval("w = drv.find_one(area_type='VIEW_3D'); x, y = drv.pick_click_point(w); "
            "w['_win'].cursor_warp(x, y); result = True")
    time.sleep(0.3)
    steps = []
    for i in range(4):
        redo = bool(i % 2)
        press_z(qa, win, redo=redo)
        qa.wait(f"len(bpy.context.window.scene.objects) == {1 if redo else 0}", timeout=10)
        time.sleep(0.4)
        steps.append(state(qa))
    sid = steps[0]['sid']
    assert sid and sid != '_nosession', steps[0]
    assert all(s['sid'] == sid and s['prop'] == sid for s in steps), [(s['sid'], s['prop']) for s in steps]
    new_dirs = sorted(set(steps[-1]['dirs']) - set(start['dirs']))
    assert new_dirs == [sid], new_dirs                      # one folder, not one per undo
    recs = records(qa, sid)
    marks = [r.get('op_idname') for r in recs if r.get('category') == 'UNDO']
    assert marks == ['ed.undo', 'ed.redo', 'ed.undo', 'ed.redo'], marks
    assert len(recs) == len(marks), recs
    # The prune runs on its worker once a day: a second launch that day finds the marker.
    assert (steps[-1]['cleanup_thread'] == 'mixar-operation-history-cleanup'
            or steps[-1]['pruned_today']), steps[-1]
    walks = burst_then_edit(qa, sid, out)
    (out / 'state.json').write_text(json.dumps({'start': start, 'steps': steps, 'burst': walks}, indent=1))
    return {'undo_redo_steps': 6, 'folders_added': len(new_dirs), 'records_in_scene_folder': len(records(qa, sid)),
            'prune_thread': steps[-1]['cleanup_thread'], 'evidence': str(out)}


if __name__ == '__main__':
    sys.path.insert(0, str(Path(os.environ['QA_HARNESS']) / 'scenarios'))
    from lib import run_scenario

    run_scenario('operation_history_undo_e2e', run)
