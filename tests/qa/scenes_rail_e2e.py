#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later
"""Scene tab rail: the shut Scenes drawer's vertical tabs on the viewport's left edge.

QA_HARNESS=/path/to/mixar-qa-harness MIXAR_QA_PORT=4777 \\
  python3 tests/qa/scenes_rail_e2e.py

No agent requests, no credits. Real clicks on live semantic targets:

* the rail shows one tab per scene with a "+" tab below the last, flush with
  the viewport's left edge, and no Scenes toggle in the Zen toolbar;
* "+" adds a scene, which becomes the active (grey) tab; the others are a
  darker grey;
* clicking another tab switches every viewport to its scene;
* double-clicking a tab opens the rename dialog; a tab's x asks "Delete this
  scene?" (No keeps it, Yes deletes it);
* the rail floats over the viewport (which runs under it to the area's
  edge, visible between the tabs); the transform tools stay at the edge until
  enough tabs reach their rows, then move right of the rail.

Keeps ``rail_one.png`` and ``rail_three.png`` for review; removes the scenes it
added.
"""
import json
import os
from pathlib import Path
import sys
import time

_HARNESS = os.environ.get('QA_HARNESS')
sys.path.insert(0, str(Path(_HARNESS) / 'scenarios' if _HARNESS else Path(__file__).resolve().parent))
from lib import QA, ScenarioFail  # noqa: E402

OUT = Path(os.environ.get('QA_SCENARIO_OUT') or '/tmp/mixar-scenes-rail').resolve()

SCENES = ("result = [s.name for s in bpy.data.scenes "
          "if not s.get('mixar_internal_render_scene')]")
ACTIVE = "result = bpy.context.window.scene.name"
TABS = "result = [[t['text'], t['rect'], bool(t.get('sel'))] for t in drv.find(surface='scenes_rail_tab')]"

PIXELS = r'''
import numpy as np
win = drv.main_window()
with bpy.context.temp_override(window=win):
    bpy.ops.screen.screenshot(filepath=PATH)
img = bpy.data.images.load(PATH)
w, h = img.size
px = np.array(img.pixels[:], dtype=np.float32).reshape(h, w, 4)
bpy.data.images.remove(img)
out = {}
for name, rect in RECTS.items():
    x0, y0, x1, y1 = rect
    cx = (x0 + x1) // 2
    # Sample a column clear of the label: just inside the tab's outer edge.
    sx = x0 + 4
    col = px[y0 + 4:y1 - 4, sx, :3]
    out[name] = [round(float(v), 3) for v in np.median(col, axis=0)]
result = out
'''


TOOLS_STATE = r'''
a = next(a for a in bpy.context.window.screen.areas if a.type == 'VIEW_3D')
regions = {r.type: r for r in a.regions}
rail, tools, window = regions['NAVIGATION_BAR'], regions['TOOLS'], regions['WINDOW']
items = drv.find(surface='scenes_rail_tab') + drv.find(surface='scenes_rail_new')
buttons = [w['rect'] for w in drv.find(area_type='VIEW_3D', region_type='TOOLS')]
result = {
    'rail_x': rail.x, 'tools_x': tools.x, 'window_x': window.x,
    'pushed': tools.x > rail.x,
    'rail_bottom': min(w['rect'][1] for w in items) if items else None,
    'tools_top': max(r[3] for r in buttons) if buttons else None,
}
'''


def _tools_follow_rule(qa, timeout=5.0):
    """Pushed exactly when the rail's lowest item is level with the tools."""
    deadline = time.monotonic() + timeout
    state = None
    while time.monotonic() < deadline:
        state = qa.eval(TOOLS_STATE)
        if state['window_x'] > state['rail_x']:
            raise ScenarioFail(f'the viewport does not run under the rail: {state}')
        if state['rail_bottom'] is not None and state['tools_top'] is not None:
            margin = 8  # two UI-scaled pixels of air, at any scale this harness uses
            reach = state['rail_bottom'] <= state['tools_top'] + margin
            clear = state['rail_bottom'] > state['tools_top'] + 2
            if (state['pushed'] and reach) or (not state['pushed'] and clear):
                return state
        time.sleep(0.15)
    raise ScenarioFail(f'tools do not follow the rail: {state}')


def _wait_scenes(qa, count, timeout=10.0):
    deadline = time.monotonic() + timeout
    names = []
    while time.monotonic() < deadline:
        names = qa.eval(SCENES)
        tabs = qa.eval(TABS)
        if len(names) == count and len(tabs) == count:
            return names, tabs
        time.sleep(0.15)
    raise ScenarioFail(f'expected {count} scenes and tabs, got {names}')


def run(qa: QA):
    OUT.mkdir(parents=True, exist_ok=True)
    qa.step('ui_registered', qa.wait,
            "hasattr(bpy.types.Scene, 'mixie_chat_messages') and "
            "hasattr(bpy.types.WindowManager, 'mixar_scene_tabs')", timeout=90)
    try:
        qa.dismiss_splash()
    except Exception:
        pass
    out = {}
    start = qa.eval(SCENES)
    original_active = qa.eval(ACTIVE)
    added = []
    try:
        qa.step('rail_shown', qa.wait, "bool(drv.find(surface='scenes_rail_new'))", timeout=15)
        if qa.eval("result = bool(drv.find(op='VIEW3D_OT_scenes_drawer_toggle'))"):
            raise ScenarioFail('the toolbar still carries the Scenes toggle')
        plus = qa.eval("result = drv.find_one(surface='scenes_rail_new')['rect']")
        tabs = qa.eval(TABS)
        out['plus'] = plus
        if not tabs or plus[3] >= tabs[-1][1][1]:
            raise ScenarioFail(f'"+" is not below the scene tabs: {plus} vs {tabs}')
        qa.snap(str(OUT / 'rail_one.png'))

        for n in range(2):
            qa.click(surface='scenes_rail_new')
            names, tabs = qa.step(f'scene_added_{n + 1}', _wait_scenes, qa, len(start) + n + 1)
        added = [n for n in names if n not in start]
        active = qa.eval(ACTIVE)
        out['after_add'] = {'scenes': names, 'active': active}
        sel = [t[0] for t in tabs if t[2]]
        if sel != [active] or active != added[-1]:
            raise ScenarioFail(f'the new scene is not the one active tab: {sel}, {active}')
        # Tabs flush on the viewport's left edge, stacked top to bottom.
        tops = [t[1][3] for t in tabs]
        if tops != sorted(tops, reverse=True) or any(t[1][0] > 2 for t in tabs):
            raise ScenarioFail(f'tabs not stacked on the left edge: {tabs}')

        rects = {t[0]: t[1] for t in tabs}
        path = str(OUT / 'rail_three.png')
        colors = qa.eval(f'PATH = {path!r}\nRECTS = {json.dumps(rects)}\n' + PIXELS)
        out['tab_rgb'] = colors
        lum = {k: sum(v) for k, v in colors.items()}
        if lum[active] <= max(v for k, v in lum.items() if k != active) + 0.08:
            raise ScenarioFail(f'the active tab is not the lighter grey: {colors}')

        qa.click(surface='scenes_rail_tab', text=start[0])
        qa.step('switched', qa.wait, f"bpy.context.window.scene.name == {start[0]!r}", timeout=10)
        tabs = qa.eval(TABS)
        if [t[0] for t in tabs if t[2]] != [start[0]]:
            raise ScenarioFail(f'the switched-to tab is not marked active: {tabs}')

        # Double-click a tab: the rename dialog (cancelled here).
        # event_simulate never synthesises a double-click: click, then queue the
        # native DBL_CLICK a real second press makes (as scenes_panel_edit_e2e).
        qa.click(surface='scenes_rail_tab', text=start[0])
        time.sleep(0.1)
        qa.eval(f"w = drv.find_one(surface='scenes_rail_tab', text={start[0]!r})\n"
                "x, y = drv.pick_click_point(w)\n"
                "w['_win'].mixar_qa_double_click(x=x, y=y)\nresult = [x, y]")
        time.sleep(0.1)
        qa.eval(f"w = drv.find_one(surface='scenes_rail_tab', text={start[0]!r})\n"
                "x, y = drv.pick_click_point(w)\n"
                "drv._sim(w['_win'], type='LEFTMOUSE', value='RELEASE', x=x, y=y)\nresult = 1")
        qa.step('rename_dialog', qa.wait,
                "bool(drv.find(area_type='POPUP', text='Rename Scene'))", timeout=5)
        qa.snap(str(OUT / 'rail_rename.png'))
        qa.click(text='Cancel', area_type='POPUP')
        qa.step('rename_closed', qa.wait,
                "not drv.find(area_type='POPUP', text='Rename Scene')", timeout=5)

        # The x on a tab: the Yes/No confirmation; No keeps the scene.
        victim = added[0]
        qa.click(surface='scenes_rail_close', text=victim)
        qa.step('delete_confirm', qa.wait,
                "bool(drv.find(area_type='POPUP', text='Delete this scene?'))", timeout=5)
        qa.snap(str(OUT / 'rail_delete.png'))
        qa.click(text='No', area_type='POPUP')
        time.sleep(0.5)
        if victim not in qa.eval(SCENES):
            raise ScenarioFail('"No" deleted the scene')
        qa.click(surface='scenes_rail_close', text=victim)
        qa.step('delete_confirm_again', qa.wait,
                "bool(drv.find(area_type='POPUP', text='Delete this scene?'))", timeout=5)
        qa.click(text='Yes', area_type='POPUP')
        qa.step('deleted', qa.wait,
                f"{victim!r} not in [s.name for s in bpy.data.scenes]", timeout=10)
        added.remove(victim)

        # The viewport runs under the rail. The tools stay at the viewport's
        # edge unless the rail's lowest item reaches their buttons' rows; then
        # they sit right of the rail. Checked both ways: down to one scene
        # (the x deletes above) and after adding tabs until they reach.
        for name in list(added):
            qa.eval(f"bpy.ops.mixie_chat.close_scene_tab(scene_name={name!r})\nresult = 1")
            added.remove(name)
        qa.step('one_scene', _wait_scenes, qa, len(start))
        time.sleep(0.5)
        qa.snap(str(OUT / 'rail_few.png'))
        out['layout_few'] = qa.step('tools_rule_few', _tools_follow_rule, qa)
        for _ in range(6):
            if qa.eval(TOOLS_STATE)['pushed']:
                break
            qa.click(surface='scenes_rail_new')
            time.sleep(0.8)
        added = [n for n in qa.eval(SCENES) if n not in start]
        out['layout_many'] = qa.step('tools_rule_many', _tools_follow_rule, qa)
        if not out['layout_many']['pushed']:
            raise ScenarioFail(f'tabs never reached the tools: {out["layout_many"]}')
        qa.snap(str(OUT / 'rail_many.png'))
    finally:
        if added:
            qa.eval(f"bpy.ops.mixie_chat.switch_scene_tab(scene_name={original_active!r})\nresult = 1")
            for name in added:
                qa.eval(f"bpy.ops.mixie_chat.close_scene_tab(scene_name={name!r})\nresult = 1")
    return out


if __name__ == '__main__':
    qa = QA()
    try:
        result = run(qa)
        print(json.dumps({'ok': True, **result}, indent=2))
    except Exception as exc:  # noqa: BLE001
        print(json.dumps({'ok': False, 'failure': str(exc), 'log': qa.log}, indent=2))
        sys.exit(1)
