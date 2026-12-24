#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Free GUI replay: repeated file loads preserve the host and reopen the island.

Run on an isolated QA app built from this branch, with QA_HARNESS,
MIXAR_QA_PORT and QA_SCENARIO_OUT set. No agent requests or generations.
Only a generated fixture inside QA_SCENARIO_OUT is saved/read.
"""
import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(os.environ['QA_HARNESS']) / 'scenarios'))
from lib import run_scenario, wait_island, ensure_scenes_drawer


def run(qa):
    out = Path(os.environ['QA_SCENARIO_OUT']).resolve()
    out.mkdir(parents=True, exist_ok=True)
    fixture = str(out / 'window-lifetime.mixar')
    qa.eval("import os; assert os.environ.get('MIXAR_QA') == '1'; result=True")
    qa.wait("hasattr(bpy.types.Scene, 'mixie_chat_input')", timeout=30)
    qa.dismiss_splash()
    ensure_scenes_drawer(qa)
    wait_island(qa, 'pill', 30)
    # Data-only loads renew session UIDs even for retained screens. Compare
    # integer identities without keeping RNA wrappers across a file load.
    identities = '''result = sorted((w.as_pointer(), w.screen.as_pointer())
        for w in bpy.context.window_manager.windows
        if w.screen and any(a.type == 'AGENT_BUBBLE' for a in w.screen.areas))'''
    windows = qa.eval(identities)
    assert windows
    qa.eval("drv.main_window().scene['qa_window_lifetime']='saved'; result=True")
    qa.eval('with bpy.context.temp_override(window=drv.main_window()):\n'
            f'    result=sorted(bpy.ops.wm.save_as_mainfile(filepath={fixture!r}))')
    assert qa.eval(identities) == windows, 'Save replaced live island windows'
    wait_island(qa, 'pill', 30)
    qa.snap(str(out / 'before-load.png'))

    records = []
    for index, mode in enumerate(('pill', 'island', 'pill', 'island', 'keep_ui')):
        if mode == 'island':
            qa.open_chat()
            wait_island(qa, 'island', 15)
        qa.eval("drv.main_window().scene['qa_window_lifetime']='unsaved'; result=True")
        before = qa.eval('w=drv.main_window(); '
                         'result={"width":w.width,"height":w.height}')
        live = qa.eval(identities)
        qa.step(f'open_{index}_{mode}', qa.eval,
                'with bpy.context.temp_override(window=drv.main_window()):\n'
                f'    result=sorted(bpy.ops.wm.open_mainfile(filepath={fixture!r}, '
                f'load_ui={mode != "keep_ui"!r}))')
        qa.wait("drv.main_window().scene.get('qa_window_lifetime') == 'saved'", timeout=20)
        wait_island(qa, 'pill', 30)
        state = qa.eval('''
w = drv.main_window()
result = {'width': w.width, 'height': w.height,
          'main_windows': sum(any(a.type == 'VIEW_3D' for a in win.screen.areas)
                              for win in bpy.context.window_manager.windows)}
''')
        if mode == 'keep_ui':
            assert live and qa.eval(identities) == live, 'Data-only load replaced the live island'
        assert state['main_windows'] == 1, state
        assert state['width'] == before['width'] and state['height'] == before['height'], state
        qa.snap(str(out / f'after-{index}-{mode}.png'))
        qa.open_chat()
        assert qa.find(prop='mixie_chat_input', area_type='AGENT_BUBBLE')['widgets']
        qa.island_minimise()
        wait_island(qa, 'pill', 15)
        records.append({'mode': mode, **state})

    # Count synchronous evaluations on a clean graph. Do not include the next
    # window-open operation, other timers, or the previous fixture edit.
    purge = qa.eval('''
with bpy.context.temp_override(window=drv.main_window()):
    bpy.context.view_layer.update()
    host = bpy.context.screen.session_uid
    removed = {w.screen.session_uid for w in bpy.context.window_manager.windows
               if w.screen and any(a.type == 'AGENT_BUBBLE' for a in w.screen.areas)}
    evaluations = []
    def record_close_update(*args, counter=evaluations):
        counter.append(1)
    bpy.app.handlers.depsgraph_update_post.append(record_close_update)
    try:
        status = sorted(bpy.ops.mixar.agent_bubble_purge_windows())
    finally:
        bpy.app.handlers.depsgraph_update_post.remove(record_close_update)
    remaining = {s.session_uid for s in bpy.data.screens}
    result = dict(status=status, removed=len(removed), leaked=len(removed & remaining),
                  host=host in remaining, evaluations=len(evaluations))
''')
    assert purge['status'] == ['FINISHED'] and purge['host'], purge
    assert purge['removed'] and purge['leaked'] == purge['evaluations'] == 0, purge
    qa.snap(str(out / 'after-purge.png'))
    qa.step('new_file', qa.eval,
            'with bpy.context.temp_override(window=drv.main_window()):\n'
            "    result=sorted(bpy.ops.wm.read_homefile(app_template=''))")
    qa.wait("drv.main_window().scene.get('qa_window_lifetime') is None", timeout=20)
    qa.dismiss_splash()
    ensure_scenes_drawer(qa)
    wait_island(qa, 'pill', 30)
    windows = qa.eval(identities)
    assert windows
    wait_island(qa, 'pill', 30)
    qa.snap(str(out / 'after-new-file.png'))
    qa.open_chat()
    assert qa.find(prop='mixie_chat_input', area_type='AGENT_BUBBLE')['widgets']
    return {'file_reads': records, 'purge': purge, 'new_file': True,
            'composer_reopened_after_each_read': True, 'evidence': str(out)}


if __name__ == '__main__':
    run_scenario('file_read_window_lifetime_e2e', run)
