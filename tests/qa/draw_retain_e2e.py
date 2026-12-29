# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Use a disposable, idle QA window. Replaces its document and tests file reload.

Set QA_HARNESS, MIXAR_QA_PORT and a fresh QA_SCENARIO_OUT directory.
Run once normally and again with MIXAR_DRAW_RETAIN=verify on the app process.
The app saves the composited viewport, including both Workbench and overlays.
"""
import json
import os
from pathlib import Path
import sys
import time
from draw_retain_cases import CASES, PRELUDE, REUSE_CASES, SETUP, png_rows


CASE = """
subjects()
orbit()
with override():
    exec(change,globals())
bind()
vl.update()
before = stats()
draw()
if name in ('instance','hook','fluid','texture'):
    reason = {'instance':'instance', 'texture':'shading'}.get(name,'object')
    assert stats()['refused'][reason] > before['refused'][reason], (name,before,stats())
if name not in ('pan','zoom','pick','offscreen','scale','cursor','depth'):
    assert stats()['full'] > before['full'], (name, before, stats())
pair(name)
if name in ('wire','cavity','material','in-front','selection','projection','overlay','theme'):
    orbit()
    pair(name+'-orbit')
with override():
    exec(reset,globals())
bind()
vl.update()
orbit()
result = stats()
"""


CHANGE = """
# Warm the slot at the restored view before changing exactly one input.
orbit()
with override():
    exec(change, globals())
if label != 'cpu-read':
    vl.update()
before = stats()
draw()
now = stats()
assert now['full'] > before['full'] and now[metric] == before[metric], (label, before, now)
assert not now['mismatches'], now
pair(label+'-change')
"""

REUSE = """
baseline = stats()
orbit()
pair(label, require_hit=True)
assert (stats()['gpu_subdiv_hits'] > baseline['gpu_subdiv_hits']) == gpu_expected, (label, stats())
"""

MOVING = """
start = rv.view_rotation.copy()
for step in range(steps):
    base = Quaternion((0,0,1), .37*step) @ start
    for arm in ('full', 'again', 'retained'):
        for angle in (.3, .1, 0):
            rv.view_rotation = Quaternion((0,0,1), angle) @ base
            if angle == 0 and arm != 'retained':
                wm.mixar_draw_retain_invalidate()
            before = stats()
            draw()
        assert (stats()[metric] > before[metric]) == (arm == 'retained'), (step, arm, before, stats())
        assert not stats()['mismatches'], stats()
        snap(f'moving-{label}-{step}-{arm}')
rv.view_rotation = start
"""


def run(qa):
    from lib import ensure_scenes_drawer
    out = Path(os.environ["QA_SCENARIO_OUT"]).resolve()
    out.mkdir(parents=True, exist_ok=True)
    prefix = PRELUDE + f"\nout=Path({str(out)!r})\n"

    def execute(code):
        return qa.cmd("eval", code=prefix + code, _sock_timeout=90)

    def compare(name):
        pair = [png_rows(out / f"{name}-{part}.png") for part in ("actual", "full")]
        assert pair[0] == pair[1], f"{name}: different pixels, see {out}"
        return pair[0]

    def compare_moving(label, steps):
        for step in range(steps):
            shots = [png_rows(out / f"moving-{label}-{step}-{arm}.png")
                     for arm in ("full", "again", "retained")]
            assert shots[0] == shots[1], f"moving {label} {step}: full syncs differ"
            assert shots[0] == shots[2], f"moving {label} {step}: retained frame differs"

    ensure_scenes_drawer(qa)
    previous = execute("""
result = [sys_prefs.viewport_aa,sys_prefs.vbo_time_out,sys_prefs.vbo_collection_rate,
          prefs.view.smooth_view,prefs.view.ui_scale,list(theme.object_active),sys_prefs.use_gpu_subdivision]
""")
    # Isolate the fixture from startup objects and their draw requirements.
    execute("w.scene=bpy.data.scenes.new('RetainMain')")
    start = time.monotonic()
    try:
        print("fixture", execute(SETUP), flush=True)
        reference = compare("orbit")
        # Match sample indices by restarting accumulation at exactly the same
        # two views. Consecutive accumulation frames cannot be compared.
        execute("""
sys_prefs.viewport_aa = '5'
# The first pass after changing the sample count differs, however it is synced.
for arm in ('full', 'actual', 'full'):
    rv.view_distance = 10
    draw()
    rv.view_distance = 12
    draw()
    before = stats()
    if arm == 'full':
        wm.mixar_draw_retain_invalidate()
    draw()
    assert (stats()[metric] > before[metric]) == (arm == 'actual'), stats()
    assert stats()['full' if arm == 'full' else metric] > before['full' if arm == 'full' else metric]
    snap('jitter-'+arm)
sys_prefs.viewport_aa = 'OFF'
orbit()
w.event_simulate(type='MOUSEMOVE',value='NOTHING',x=r.x+r.width//2,y=r.y+r.height//2)
""")
        compare("jitter")
        execute("""
draw()
pair('hover')
orbit()
handler = bpy.types.SpaceView3D.draw_handler_add(stroke, (), 'WINDOW', 'POST_PIXEL')
try:
    draw()
    pair('callback')
finally:
    bpy.types.SpaceView3D.draw_handler_remove(handler, 'WINDOW')
orbit()
from mixar.modules.scribble_mark.core import overlay as ink
assert not wm.mixar_feedback_armed
x, y = r.width//2, r.height//2
ink.install()
try:
    ink.set_target(a.as_pointer(),r.as_pointer())
    ink.set_live_strokes([[(x-55,y),(x,y+40),(x+55,y)]])
    wm.mixar_feedback_armed = True
    draw()
    pair('scribble')
finally:
    wm.mixar_feedback_armed = False
    ink.reset()
    ink.remove()
orbit()
""")
        # Moving frames: reach one view along one path, changing only how the last
        # frame is built. Two full arms prove that the comparison is repeatable.
        for aa in ("OFF", "8"):
            execute(f"sys_prefs.viewport_aa=label={aa!r}\nsteps=3\n" + MOVING)
            compare_moving(aa, 3)
        execute("sys_prefs.viewport_aa='OFF'\ndraw()\norbit()")
        compare("hover")
        compare("callback")
        compare("scribble")
        for name, change, reset in CASES:
            counts = execute(f"name,change,reset={((name, change, reset))!r}\n" + CASE)
            pixels = compare(name)
            if name in ("wire","cavity","material","in-front","selection","projection","overlay","theme"):
                compare(name+"-orbit")
            if name == "filter":
                assert pixels != reference, "no visible geometry change"
            print("PASS", name, counts["reused"], counts["verified"], flush=True)
        for setup, changes, reset in REUSE_CASES:
            code = ["subjects()", "with override():", f"    exec({setup!r}, globals())",
                    "vl.update()", "draw()", "steps=1"]
            for index, (label, change, gpu) in enumerate(changes):
                code.append(f"label, change, gpu_expected = {(label, change, gpu)!r}")
                if index:
                    code.append(CHANGE)
                code.extend([REUSE, MOVING])
            code.extend(["with override():", f"    exec({reset!r}, globals())",
                         "vl.update()", "orbit()", "result=stats()"])
            counts = execute("\n".join(code))
            for label, change, _ in changes:
                if change:
                    compare(label+"-change")
                compare(label)
                compare_moving(label, 1)
                print("PASS", label, counts["reused"], counts["verified"], flush=True)
        # The event loop lays out the new regions, so toggle in a call of its own.
        toggle = "with override():\n    assert ops.screen.region_quadview()=={'FINISHED'}"
        execute("orbit()\n" + toggle)
        execute("draw()\npair('quad')\norbit(4)\npair('quad-orbit')\n" + toggle)
        compare("quad")
        compare("quad-orbit")
        execute("draw()\npair('closed')\norbit()")
        compare("closed")
        execute("""
subjects()
with override():
    assert ops.ed.undo_push(message='Retention baseline')=={'FINISHED'}
    ob.location.x=1.5
    assert ops.ed.undo_push(message='Retention move')=={'FINISHED'}
""")
        for action, x in (("undo", 0), ("redo", 1.5)):
            execute(f"""
orbit()
with override():
    assert ops.ed.{action}()=={{'FINISHED'}}
bind()
vl.update()
assert abs(s.objects['RetainMesh'].location.x-{x}) < .001
draw()
pair('{action}')
orbit()
""")
            compare(action)
        execute("""
path=str(out/'reload.blend')
with override():
    assert ops.wm.save_as_mainfile(filepath=path,copy=True,check_existing=False)=={'FINISHED'}
orbit()
""")
        execute("ops.wm.open_mainfile(filepath=str(out/'reload.blend'),load_ui=False)")
        ensure_scenes_drawer(qa)
        execute("draw()\npair('load')\norbit()")
        compare("load")
        # Leave the split until the disposable app closes. Unlike quad view,
        # these two areas have independent View3D settings on the same graph.
        execute("""
with override():
    assert ops.screen.area_split(direction='VERTICAL',factor=.6)=={'FINISHED'}
draw()
""")
        counts = execute("""
other, = [x for x in w.screen.areas if x.type=='VIEW_3D' and x != a]
side = other.spaces.active
side.region_3d.view_rotation = Quaternion((1,0,0),.4)
side.shading.color_type = 'SINGLE'
side.shading.single_color = (.1,.85,.3)
side.overlay.show_overlays = False
draw()
orbit(2)
pair('split')
before = stats()
side.show_object_viewport_mesh = False
draw()
assert stats()['full'] > before['full']
pair('split-filter')
orbit(2)
result=stats()
""")
        for pane in ("split0", "split1"):
            compare(pane)
            compare(pane + "-filter")
        assert counts["mismatches"] == 0
        return {"seconds": round(time.monotonic()-start, 2), "stats": counts}
    finally:
        execute(f"""
(sys_prefs.viewport_aa,sys_prefs.vbo_time_out,sys_prefs.vbo_collection_rate,
 prefs.view.smooth_view,prefs.view.ui_scale,theme.object_active,sys_prefs.use_gpu_subdivision)={previous!r}
""")


if __name__ == "__main__":
    sys.path.insert(0, str(Path(os.environ["QA_HARNESS"]) / "scenarios"))
    from lib import QA
    print(json.dumps(run(QA()), indent=2))
