#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later
"""Replay on an isolated QA app with a converged Cycles viewport.

Set QA_HARNESS, MIXAR_QA_PORT and QA_SCENARIO_OUT. Use the same file and
viewport settings on both builds. No render setting changes or saves.
"""

import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(os.environ["QA_HARNESS"]) / "scenarios"))
from lib import ensure_scenes_drawer, run_scenario

INSTALL = """
import os
assert os.environ.get('MIXAR_QA') == '1'
win = drv.main_window()
area = max((a for a in win.screen.areas if a.type == 'VIEW_3D'), key=lambda a:a.width*a.height)
assert win.scene.render.engine == 'CYCLES' and area.spaces.active.shading.type == 'RENDERED'
reg = next(r for r in area.regions if r.type == 'WINDOW')
ns = bpy.app.driver_namespace
state = ns['qa_redraw'] = dict(region=reg.as_pointer(), draws=0, composites=0, handles=[])
def count(key):
    if bpy.context.region.as_pointer() == state['region']:
        state[key] += 1
for phase,key in [('POST_PIXEL','draws'), ('BACKDROP','composites')]:
    state['handles'].append(bpy.types.SpaceView3D.draw_handler_add(count,(key,),'WINDOW',phase))
reg.tag_redraw()
result = True
"""

SAMPLE = """
def run():
    from mixar.modules.common.notifications import toast_renderer as tr
    from mixar.modules.common.notifications.store import get_notification_store
    state = bpy.app.driver_namespace['qa_redraw']
    w = drv.main_window()
    r = next(r for a in w.screen.areas for r in a.regions if r.as_pointer()==state['region'])
    x, y = r.x+r.width//2, r.y+r.height//2
    def move(x,y):
        drv._sim(w,type='MOUSEMOVE',value='NOTHING',x=x,y=y)
    move(x,y)
    yield .5
    start = state['draws']
    yield 1.2
    assert state['draws']==start, 'Wait for Cycles convergence and an idle scene'
    for i in range(20):
        move(x+i, y)
        yield .04
    yield .2
    plain = state['draws']-start
    start = state['draws']
    count = state['composites']
    store = get_notification_store()
    store.push('info','Viewport redraw test','Hover the close button.',id='qa-redraw',ttl_ms=0)
    yield .4
    target = next(t for t in drv.find(surface='toast_close', value='qa-redraw')
                  if any(r.as_pointer()==state['region'] for r in t['_area'].regions)
                  and t['_win']==w)
    cx, cy = target['center']
    hover = []
    for i in range(6):
        move(cx,cy)
        yield .12
        hover.append(tr.toast_hover_state['key']==('close','qa-redraw'))
        move(x,y)
        yield .12
        hover.append(tr.toast_hover_state['key'] is None)
    store.push('info','Viewport redraw test','Fade and retire.',id='qa-redraw',ttl_ms=700)
    yield 1.1
    return dict(plain=plain, toast=state['draws']-start, composites=state['composites']-count,
                hover=hover, expired=not store.contains('qa-redraw'))
result = run()
"""

CLEAN = """
from mixar.modules.common.notifications.store import get_notification_store
get_notification_store().dismiss('qa-redraw')
state = bpy.app.driver_namespace.pop('qa_redraw', {})
for handle in state.get('handles', []):
    bpy.types.SpaceView3D.draw_handler_remove(handle, 'WINDOW')
result = True
"""


def run(qa):
    out = Path(os.environ["QA_SCENARIO_OUT"]).resolve()
    out.mkdir(parents=True, exist_ok=True)
    qa.step("ready", qa.cmd, "wait_login", timeout=60)
    ensure_scenes_drawer(qa)
    try:
        qa.eval(INSTALL)
        qa.wait("bpy.app.driver_namespace['qa_redraw']['draws']>0", timeout=60)
        qa.snap(str(out / "before.png"))
        result = qa.step("move_hover_expire", qa.eval, SAMPLE)
        qa.snap(str(out / "expired.png"))
        # Evidence outside the measured interval. snap can force a redraw.
        qa.eval("from mixar.modules.common.notifications.store import get_notification_store\n"
                "get_notification_store().push('info','Viewport redraw test',"
                "'Hover the close button.',id='qa-redraw',ttl_ms=0)\nresult=True")
        qa.wait("bool(drv.find(surface='toast_close', value='qa-redraw'))", timeout=8)
        qa.snap(str(out / "visible.png"))
        assert result["plain"] == result["toast"] == 0, result
        assert result["composites"] >= 12 and all(result["hover"]) and result["expired"], result
        return result
    finally:
        qa.eval(CLEAN)


if __name__ == "__main__":
    run_scenario("viewport_redraw_e2e", run)
