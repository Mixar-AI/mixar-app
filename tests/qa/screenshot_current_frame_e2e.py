# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later
"""The first screenshot after a viewport draw must contain the new background.

QA_HARNESS=/path/to/harness MIXAR_QA_PORT=4777 python3 tests/qa/screenshot_current_frame_e2e.py

Use an isolated QA app. No agent requests or scene edits. Skipped on Linux with
OpenGL, where X11 front buffer contents are undefined after a swap; the harness's
own capture draws first there.
"""
from itertools import permutations
import json
import os
from pathlib import Path
import sys
import tempfile

_HARNESS = os.environ.get('QA_HARNESS')
sys.path.insert(0, str(Path(_HARNESS) / 'scenarios' if _HARNESS else Path(__file__).resolve().parent))
from lib import QA, ensure_scenes_drawer  # noqa: E402

OUT = Path(os.environ.get('QA_SCENARIO_OUT') or
           Path(tempfile.gettempdir()) / 'mixar-screenshot-current-frame').resolve()
COLOURS = list(permutations((.006, .085, .42))) + list(permutations((.06, .29, .98)))

SETUP = r'''
win = drv.main_window()
area = max((a for a in win.screen.areas if a.type == 'VIEW_3D'), key=lambda a: a.width*a.height)
region = next(r for r in area.regions if r.type == 'WINDOW')
view = area.spaces.active
shading = view.shading
prefs = bpy.context.preferences.system
state = bpy.app.driver_namespace['qa_current_frame'] = {
    'area': area, 'region': region, 'draws': 0, 'saved': [],
}
def change(owner, key, value):
    state['saved'].append((owner, key, getattr(owner, key)))
    setattr(owner, key, value)

# Temporal AA requests more draws. Object filters keep the centre clear even with a startup cube.
change(prefs, 'viewport_aa', 'OFF')
change(shading, 'type', 'SOLID')
change(shading, 'background_type', 'VIEWPORT')
state['saved'].append((shading, 'background_color', tuple(shading.background_color)))
change(view.overlay, 'show_overlays', False)
change(view, 'show_gizmo', False)
for key in dir(view):
    if key.startswith('show_object_viewport_') and getattr(view, key):
        change(view, key, False)

def drawn():
    if bpy.context.region == region:
        state['draws'] += 1
state['handler'] = bpy.types.SpaceView3D.draw_handler_add(drawn, (), 'WINDOW', 'POST_PIXEL')
result = True
'''

CAPTURE = r'''
import time
def screenshot(window, path):
    with bpy.context.temp_override(window=window):
        status = bpy.ops.screen.screenshot(filepath=path)
    assert 'FINISHED' in status, (path, status)

def capture():
    state = bpy.app.driver_namespace['qa_current_frame']
    region = state['region']
    win = drv.main_window()
    area = state['area']
    island = next((w for w in bpy.context.window_manager.windows if w != win and w.screen and
                   any(a.type == 'AGENT_BUBBLE' and any(r.type == 'TOOLS' for r in a.regions)
                       for a in w.screen.areas)), None)
    before = state['draws']
    area.spaces.active.shading.background_color = COLOUR
    area.tag_redraw()
    deadline = time.monotonic() + 10
    while state['draws'] == before:
        assert time.monotonic() < deadline, 'Viewport did not draw'
        yield .001

    # Keep both reads in one tick. Harness snap would redraw the whole screen.
    if island:
        screenshot(island, ISLAND)
    screenshot(win, MAIN)
    return {'island': bool(island), 'draws': state['draws'] - before,
            'centre': [region.x + region.width // 2, region.y + region.height // 2]}
result = capture()
'''

RESTORE = r'''
state = bpy.app.driver_namespace.pop('qa_current_frame', None)
if state:
    if 'handler' in state:
        bpy.types.SpaceView3D.draw_handler_remove(state['handler'], 'WINDOW')
    for owner, key, value in reversed(state['saved']):
        setattr(owner, key, value)
    state['region'].tag_redraw()
result = True
'''

# Use bundled Pillow after capture. Region coordinates are native pixels from the bottom left.
MEASURE = r'''
from PIL import Image, ImageStat
import sys
with Image.open(MAIN) as frame:
    x, y = CENTRE[0], frame.height - 1 - CENTRE[1]
    assert 8 <= x < frame.width - 8 and 8 <= y < frame.height - 8, (CENTRE, frame.size)
    patch = frame.crop((x-8, y-8, x+9, y+9)).convert('RGB')
    result = {'rgb': ImageStat.Stat(patch).median}
if ISLAND:
    with Image.open(ISLAND) as frame:
        result['island_max'] = max(hi for lo, hi in frame.convert('RGB').getextrema())
        if sys.platform == 'darwin' and 'A' in frame.getbands():
            result['island_alpha_min'] = frame.getchannel('A').getextrema()[0]
'''


def check(rows):
    # A display transform can change absolute values. Require distinct channel ranks
    # and a brighter second pass for every permutation.
    assert len(rows) == len(COLOURS)
    for i, row in enumerate(rows):
        if row['island']:
            assert row['island_max'] > 0, ('black island', row)
            assert row.get('island_alpha_min', 255) == 255, ('transparent island', row)
        rgb = row['rgb']
        low, mid, high = sorted(range(3), key=row['colour'].__getitem__)
        assert rgb[low] + 8 < rgb[mid] and rgb[mid] + 8 < rgb[high], ('wrong frame', row)
        if i >= 6:
            darker = rows[i - 6]
            assert all(a + 8 < b for a, b in zip(darker['rgb'], rgb)), (darker, row)


def run(qa, rows):
    qa.eval("import os\nassert os.environ.get('MIXAR_QA') == '1'\nresult=True")
    if qa.eval("import gpu, sys\nresult=[sys.platform, gpu.platform.backend_type_get()]") == ['linux', 'OPENGL']:
        return 'Linux OpenGL front buffer reads are undefined'
    qa.cmd('dismiss_splash')
    ensure_scenes_drawer(qa)
    mode = qa.island_state()['mode']
    try:
        if mode == 'pill':
            qa.eval("result=str(bpy.ops.mixar.bubble_restore())")
            qa.wait("drv.island_state()['mode'] == 'island'", timeout=15)
        qa.eval(SETUP)
        qa.wait("bpy.app.driver_namespace['qa_current_frame']['draws'] > 0", timeout=15)
        for i, colour in enumerate(COLOURS, 1):
            main = str(OUT / f'{i:02}-main.png')
            island = str(OUT / f'{i:02}-island.png')
            header = f'MAIN={main!r}\nISLAND={island!r}\nCOLOUR={colour!r}\n'
            row = qa.eval(header + CAPTURE)
            row.update(colour=colour, file=main)
            rows.append(row)
            if mode in ('island', 'pill'):
                assert row['island'], 'Agent island window missing'
            if not row['island']:
                island = None
            row.update(qa.eval(f'MAIN={main!r}\nISLAND={island!r}\n'
                               f'CENTRE={row["centre"]!r}\n' + MEASURE))
    finally:
        qa.eval(RESTORE)
        if mode == 'pill':
            qa.eval("result=str(bpy.ops.mixar.bubble_minimise())")
    check(rows)


if __name__ == '__main__':
    OUT.mkdir(parents=True, exist_ok=True)
    verdict = {'passed': False, 'frames': []}
    try:
        verdict['skipped'] = run(QA(), verdict['frames'])
        verdict['passed'] = True
    except Exception as exc:
        verdict['error'] = repr(exc)
    finally:
        report = json.dumps(verdict, indent=2)
        (OUT / 'verdict.json').write_text(report, encoding='utf-8')
        print(report)
    sys.exit(0 if verdict['passed'] else 1)
