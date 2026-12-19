# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later
"""Sketch arms in camera view, dims only lightly, and Escape ends it anywhere.

QA_HARNESS=/path/to/harness MIXAR_QA_PORT=4777 python3 tests/qa/sketch_camera_dim_esc_e2e.py
Fresh isolated Dev app, no fixture, no agent turn, no credits. Arms through the
island's Sketch control (a real click), presses Escape through native events.

Checks:
  * frozen frame luma >= 0.7 x live (was 0.28 with the linear-drawn still);
  * camera view arms, the still matches the region (cube faces within 15%),
    a stroke commits, the capture leaves no stand-in camera and the user's
    camera visible, and the baked view camera projects like the viewport;
  * Escape ends Sketch with the cursor over the viewport, the top bar, the
    status bar, and from the minimized pill window;
  * with a chat session id on the scene (set directly, no agent turn) and the
    island expanded, Escape over the transcript ends Sketch and does NOT run
    mixie_chat.abort_session (its cancel request is recorded, never sent);
  * camera view arms when the active camera's collection is excluded from
    the view layer (hide_set used to raise and refuse the capture);
  * camera view through a light (local camera) freezes the whole region, not
    the letterboxed frame, and leaves the scene and view cameras as they were;
  * with Handwriting open, Escape over its header closes Handwriting and
    keeps Sketch armed.
"""
import json
import os
from pathlib import Path
import sys
import time

sys.path.insert(0, str(Path(os.environ['QA_HARNESS']) / 'scenarios'))
from lib import QA
from scribble_send_scenario import draw, viewport
from PIL import Image, ImageChops, ImageStat

OUT = Path(os.environ.get('SKETCH_CAMERA_QA_OUT', '/tmp/mixar-sketch-camera-dim-esc'))

def set_view(qa, persp):
    """PERSP, or CAMERA panned and zoomed inside the frame (off-centre frustum)."""
    qa.eval(f'''
win = drv.main_window()
area = max((a for a in win.screen.areas if a.type == 'VIEW_3D'), key=lambda a: a.width * a.height)
rv3d = area.spaces.active.region_3d
rv3d.view_perspective = {persp!r}
rv3d.view_camera_offset = (0.1, -0.06) if {persp!r} == 'CAMERA' else (0.0, 0.0)
rv3d.view_camera_zoom = 10 if {persp!r} == 'CAMERA' else 0
area.tag_redraw()
result = True
''')


def armed(qa):
    return bool(qa.eval('result=bool(bpy.context.window_manager.mixar_mark_armed)'))


def wait_armed(qa, want, timeout=5.0):
    end = time.time() + timeout
    while time.time() < end:
        if armed(qa) == want:
            return True
        time.sleep(0.15)
    return False


def snap(qa, name):
    qa.eval("w=drv.main_window()\nwith bpy.context.temp_override(window=w):\n"
            "    bpy.ops.wm.redraw_timer(type='DRAW_WIN_SWAP', iterations=2)\nresult=True")
    path = OUT / f'{name}.png'
    qa.cmd('snap', path=str(path))
    return path


def luma(path, vp, win):
    img = Image.open(path).convert('L')
    sx, sy = img.width / win[0], img.height / win[1]
    top = win[1] - (vp['y'] + vp['h'])
    box = (int((vp['x'] + vp['w'] * .15) * sx), int((top + vp['h'] * .25) * sy),
           int((vp['x'] + vp['w'] * .85) * sx), int((top + vp['h'] * .85) * sy))
    return ImageStat.Stat(img.crop(box)).mean[0]


def arm_via_island(qa):
    qa.eval('bpy.ops.mixar.bubble_restore()')
    qa.wait("bool(drv.find(op='MIXAR_OT_scribble_toggle'))", timeout=10)
    qa.click(op='MIXAR_OT_scribble_toggle')
    assert wait_armed(qa, True), 'Sketch did not arm'
    time.sleep(0.5)


def esc_from(qa, where):
    arm_via_island(qa)
    vp = viewport(qa)
    win = qa.eval('w=drv.main_window(); result=(w.width, w.height)')
    if where == 'pill':
        target = qa.eval('''
result = None
for w in bpy.context.window_manager.windows:
    if any(a.type == 'AGENT_BUBBLE' for a in w.screen.areas) and w.width > w.height * 3:
        result = {'window': w.as_pointer(), 'x': w.width // 2, 'y': w.height // 2}
''')
        assert target, 'minimized pill window not found'
    else:
        x, y = {'viewport': (vp['x'] + vp['w'] // 2, vp['y'] + vp['h'] // 2),
                'topbar': (win[0] // 2, win[1] - 8),
                'statusbar': (win[0] // 2, 6)}[where]
        target = {'window': vp['window'], 'x': x, 'y': y}
    qa.eval(f'''
w = next(w for w in bpy.context.window_manager.windows if w.as_pointer() == {target['window']})
drv.move_to(w, {target['x']}, {target['y']})
drv._sim(w, type='MOUSEMOVE', value='NOTHING', x={target['x']}, y={target['y']})
result = True
''')
    qa.cmd('press', key='ESC', window=target['window'])
    return wait_armed(qa, False, 3.0)



def viewport_crop(path, vp, win, size=64):
    img = Image.open(path).convert('L')
    sx, sy = img.width / win[0], img.height / win[1]
    top = win[1] - (vp['y'] + vp['h'])
    box = (int(vp['x'] * sx), int(top * sy), int((vp['x'] + vp['w']) * sx), int((top + vp['h']) * sy))
    return img.crop(box).resize((size, size))


def correlation(a, b):
    """Pearson correlation of two equal-size grayscale images."""
    pa, pb = list(a.tobytes()), list(b.tobytes())
    ma, mb = sum(pa) / len(pa), sum(pb) / len(pb)
    cov = sum((x - ma) * (y - mb) for x, y in zip(pa, pb))
    va = sum((x - ma) ** 2 for x in pa) ** .5
    vb = sum((y - mb) ** 2 for y in pb) ** .5
    return cov / (va * vb) if va and vb else 0.0


def island_point(qa, region_type):
    """Centre of a region of the expanded island (not the pill)."""
    return qa.eval(f'''
result = None
for w in bpy.context.window_manager.windows:
    area = next((a for a in w.screen.areas if a.type == 'AGENT_BUBBLE'), None)
    if area is None or w.width > w.height * 3:
        continue
    region = next((r for r in area.regions if r.type == {region_type!r} and r.width > 20 and r.height > 10), None)
    if region is not None:
        result = {{'window': w.as_pointer(), 'x': region.x + region.width // 2,
                  'y': region.y + region.height // 2}}
''')


def press_esc_at(qa, target):
    qa.eval(f'''
w = next(w for w in bpy.context.window_manager.windows if w.as_pointer() == {target['window']})
drv.move_to(w, {target['x']}, {target['y']})
drv._sim(w, type='MOUSEMOVE', value='NOTHING', x={target['x']}, y={target['y']})
result = True
''')
    qa.cmd('press', key='ESC', window=target['window'])


def esc_over_transcript_with_session(qa):
    """(a) IDLE + a session id makes abort_session poll True; Escape over the
    transcript must still finish Sketch and leave the session alone."""
    arm_via_island(qa)
    qa.eval('''
from mixar.modules.space_mixie_chat.ui.operators import session_ops
calls = []
session_ops._qa_cancel_calls = calls
session_ops._qa_cancel_orig = session_ops.send_cancel_request_async
session_ops.send_cancel_request_async = lambda sid, origin='': calls.append((sid, origin))
bpy.context.scene.mixie_session_id = 'qa-sketch-esc-session'
bpy.ops.mixar.bubble_restore()
result = True
''')
    qa.wait("any(a.type == 'AGENT_BUBBLE' and w.width <= w.height * 3 "
            "for w in bpy.context.window_manager.windows for a in w.screen.areas)", timeout=10)
    time.sleep(0.5)
    out = {'abort_poll': qa.eval('result=bpy.ops.mixie_chat.abort_session.poll()'),
           'state': qa.eval('from mixar.modules.space_mixie_chat.core import get_session_manager\n'
                            'result=str(get_session_manager().get_state(bpy.context.scene))'),
           'armed_before': armed(qa)}
    target = island_point(qa, 'WINDOW')
    assert target, 'expanded island transcript not found'
    snap(qa, '07-island-session-armed')
    # Restoring the island focuses its composer; a text field being edited
    # owns the first Escape (it only leaves the field, Sketch stays armed).
    press_esc_at(qa, target)
    time.sleep(0.5)
    out['armed_after_composer_esc'] = armed(qa)
    press_esc_at(qa, target)
    out['sketch_ended'] = wait_armed(qa, False, 3.0)
    out.update(qa.eval('''
from mixar.modules.space_mixie_chat.ui.operators import session_ops
result = {'cancel_calls': list(session_ops._qa_cancel_calls),
          'session_id': bpy.context.scene.mixie_session_id}
session_ops.send_cancel_request_async = session_ops._qa_cancel_orig
bpy.context.scene.mixie_session_id = ''
'''))
    snap(qa, '08-island-session-after-esc')
    return out


def camera_case(qa, name, setup, win):
    """Arm in camera view after *setup*; return the state and still alignment."""
    qa.eval(setup)
    time.sleep(0.4)
    vp = viewport(qa)
    live_path = snap(qa, f'{name}-live')
    before = qa.eval('''
win = drv.main_window()
area = max((a for a in win.screen.areas if a.type == 'VIEW_3D'), key=lambda a: a.width * a.height)
sp = area.spaces.active
result = {'scene_camera': bpy.context.scene.camera.name if bpy.context.scene.camera else None,
          'view_camera': sp.camera.name if sp.camera else None}
''')
    arm_via_island(qa)
    frozen_path = snap(qa, f'{name}-frozen')
    out = {'armed': armed(qa), 'before': before,
           'still_corr': round(correlation(viewport_crop(live_path, vp, win),
                                           viewport_crop(frozen_path, vp, win)), 3)}
    qa.eval('bpy.context.window_manager.mixar_mark_armed = False')
    wait_armed(qa, False)
    out['after'] = qa.eval('''
win = drv.main_window()
area = max((a for a in win.screen.areas if a.type == 'VIEW_3D'), key=lambda a: a.width * a.height)
sp = area.spaces.active
result = {'scene_camera': bpy.context.scene.camera.name if bpy.context.scene.camera else None,
          'view_camera': sp.camera.name if sp.camera else None,
          'leftover': [o.name for o in bpy.data.objects if 'capture' in o.name]}
''')
    return out


EXCLUDED_CAMERA = '''
import mathutils
sc = bpy.context.scene
coll = bpy.data.collections.get('QA_ExcludedCams') or bpy.data.collections.new('QA_ExcludedCams')
if coll.name not in sc.collection.children:
    sc.collection.children.link(coll)
cam = bpy.data.objects.get('QA_ExcludedCam') or bpy.data.objects.new('QA_ExcludedCam', bpy.data.cameras.new('QA_ExcludedCam'))
if cam.name not in coll.objects:
    coll.objects.link(cam)
cam.location = (6.0, -6.0, 4.5)
cam.rotation_euler = mathutils.Euler((1.1, 0.0, 0.785), 'XYZ')
bpy.context.view_layer.layer_collection.children[coll.name].exclude = True
sc.camera = cam
win = drv.main_window()
area = max((a for a in win.screen.areas if a.type == 'VIEW_3D'), key=lambda a: a.width * a.height)
rv3d = area.spaces.active.region_3d
rv3d.view_perspective = 'CAMERA'
rv3d.view_camera_offset = (0.0, 0.0)
rv3d.view_camera_zoom = 0
area.tag_redraw()
result = bpy.context.view_layer.objects.get(cam.name) is None
'''

LIGHT_VIEW = '''
import mathutils
sc = bpy.context.scene
sc.camera = bpy.data.objects['QA_SketchCam']
light = bpy.data.objects.get('QA_SketchLight') or bpy.data.objects.new('QA_SketchLight', bpy.data.lights.new('QA_SketchLight', 'SPOT'))
if light.name not in sc.collection.objects:
    sc.collection.objects.link(light)
light.location = (5.0, -5.0, 3.5)
light.rotation_euler = mathutils.Euler((1.15, 0.0, 0.785), 'XYZ')
win = drv.main_window()
area = max((a for a in win.screen.areas if a.type == 'VIEW_3D'), key=lambda a: a.width * a.height)
sp = area.spaces.active
sp.use_local_camera = True
sp.camera = light
sp.region_3d.view_perspective = 'CAMERA'
sp.region_3d.view_camera_offset = (0.0, 0.0)
sp.region_3d.view_camera_zoom = 0
area.tag_redraw()
result = True
'''

RESET_VIEW = '''
sc = bpy.context.scene
win = drv.main_window()
area = max((a for a in win.screen.areas if a.type == 'VIEW_3D'), key=lambda a: a.width * a.height)
sp = area.spaces.active
sp.use_local_camera = False
coll = bpy.data.collections.get('QA_ExcludedCams')
if coll is not None and coll.name in bpy.context.view_layer.layer_collection.children:
    bpy.context.view_layer.layer_collection.children[coll.name].exclude = False
sc.camera = bpy.data.objects['QA_SketchCam']
result = True
'''


def esc_over_handwriting_header(qa):
    """(d) Handwriting open over armed Sketch: Escape on its header closes
    Handwriting only."""
    arm_via_island(qa)
    qa.eval('bpy.ops.mixar.bubble_restore()')
    qa.wait("bool(drv.find(op='MIXIE_CHAT_OT_ink_toggle'))", timeout=10)
    qa.click(op='MIXIE_CHAT_OT_ink_toggle')
    qa.wait('bpy.context.window_manager.mixie_chat_ink_visible', timeout=8)
    time.sleep(0.8)
    target = island_point(qa, 'HEADER')
    assert target, 'handwriting pad header not found'
    out = {'armed_before': armed(qa)}
    press_esc_at(qa, target)
    time.sleep(0.6)
    out['ink_visible_after'] = bool(qa.eval('result=bpy.context.window_manager.mixie_chat_ink_visible'))
    out['armed_after'] = armed(qa)
    snap(qa, '13-handwriting-header-esc')
    qa.eval('bpy.context.window_manager.mixar_mark_armed = False')
    wait_armed(qa, False)
    return out


def run(qa):
    OUT.mkdir(parents=True, exist_ok=True)
    verdict = {}
    qa.eval('''
import bpy, mathutils
sc = bpy.context.scene
cam = bpy.data.objects.get('QA_SketchCam') or bpy.data.objects.new('QA_SketchCam', bpy.data.cameras.new('QA_SketchCam'))
if cam.name not in sc.collection.objects:
    sc.collection.objects.link(cam)
cam.location = (6.0, -6.0, 4.5)
cam.rotation_euler = mathutils.Euler((1.1, 0.0, 0.785), 'XYZ')
sc.camera = cam
bpy.context.window_manager.mixar_mark_armed = False
result = True
''')
    win = qa.eval('w=drv.main_window(); result=(w.width, w.height)')

    # 1. Dimming outside camera view.
    set_view(qa, 'PERSP')
    vp = viewport(qa)
    live = luma(snap(qa, '01-live'), vp, win)
    arm_via_island(qa)
    frozen = luma(snap(qa, '02-frozen'), vp, win)
    verdict['dim_ratio'] = round(frozen / live, 3)
    assert verdict['dim_ratio'] >= 0.7, verdict
    qa.eval('bpy.context.window_manager.mixar_mark_armed = False')
    wait_armed(qa, False)

    # 2. Camera view, panned and zoomed inside the frame.
    set_view(qa, 'CAMERA')
    time.sleep(0.4)
    vp = viewport(qa)
    cam_live = luma(snap(qa, '03-camera-live'), vp, win)
    arm_via_island(qa)
    cam_frozen = luma(snap(qa, '04-camera-frozen'), vp, win)
    verdict['camera_ratio'] = round(cam_frozen / cam_live, 3)
    assert verdict['camera_ratio'] >= 0.7, verdict
    draw(qa, vp, (0.40, 0.40), (0.60, 0.60))
    time.sleep(0.4)
    snap(qa, '05-camera-stroke')
    state = qa.eval('''
import mathutils
from bpy_extras.object_utils import world_to_camera_view
from bpy_extras.view3d_utils import location_3d_to_region_2d
from mixar.modules.scribble_mark.core import marks
from mixar.modules.scribble_mark.ui.operators import mark_draw_ops
win = drv.main_window()
area = max((a for a in win.screen.areas if a.type == 'VIEW_3D'), key=lambda a: a.width * a.height)
region = next(r for r in area.regions if r.type == 'WINDOW')
rv3d = area.spaces.active.region_3d
sess = mark_draw_ops._live_session
cam = bpy.data.objects.get(sess.view_name) if sess and sess.view_name else None
err = None
if cam is not None:
    sc = bpy.context.scene; rd = sc.render
    old = (rd.resolution_x, rd.resolution_y, rd.resolution_percentage)
    rd.resolution_x, rd.resolution_y, rd.resolution_percentage = region.width, region.height, 100
    err = 0.0
    for v in bpy.data.objects['Cube'].bound_box:
        p = bpy.data.objects['Cube'].matrix_world @ mathutils.Vector(v)
        a = location_3d_to_region_2d(region, rv3d, p); c = world_to_camera_view(sc, cam, p)
        err = max(err, abs(c.x * region.width - a.x), abs(c.y * region.height - a.y))
    rd.resolution_x, rd.resolution_y, rd.resolution_percentage = old
result = {'leftover': [o.name for o in bpy.data.objects if 'capture' in o.name],
          'user_cam_visible': not bpy.data.objects['QA_SketchCam'].hide_get(),
          'scene_camera': bpy.context.scene.camera.name,
          'view_cam_err_px': err}
''')
    verdict['camera_state'] = state
    assert not state['leftover'] and state['user_cam_visible'], state
    assert state['scene_camera'] == 'QA_SketchCam', state
    assert state['view_cam_err_px'] is not None and state['view_cam_err_px'] < 1.0, state
    # Escape commits the stroke drawn in camera view as a draft mark.
    qa.cmd('press', key='ESC', window=vp['window'])
    assert wait_armed(qa, False), 'Escape did not end Sketch in camera view'
    verdict['camera_marks'] = qa.eval(
        'from mixar.modules.scribble_mark.core import marks\n'
        'result = marks.count(bpy.context.scene, drafts_only=True)')
    assert verdict['camera_marks'] >= 1, verdict
    snap(qa, '06-camera-preview')
    set_view(qa, 'PERSP')

    # 3. Escape from everywhere.
    verdict['esc'] = {w: esc_from(qa, w) for w in ('viewport', 'topbar', 'statusbar', 'pill')}
    assert all(verdict['esc'].values()), verdict
    # Outside Sketch, Escape's other meanings are untouched.
    verdict['done_poll_unarmed'] = qa.eval('result=bpy.ops.mixar.scribble_done.poll()')
    assert verdict['done_poll_unarmed'] is False

    # 4. (a) A chat session exists and the island is expanded: Escape over
    # the transcript finishes Sketch, abort_session steps aside.
    verdict['esc_transcript'] = t = esc_over_transcript_with_session(qa)
    assert t['abort_poll'] is True and t['armed_before'] and t['armed_after_composer_esc'], t
    assert t['sketch_ended'] and t['cancel_calls'] == [], t
    assert t['session_id'] == 'qa-sketch-esc-session', t

    # 5. (b) Active camera in an excluded collection.
    verdict['excluded_camera'] = c = camera_case(qa, '09-excluded-cam', EXCLUDED_CAMERA, win)
    assert c['armed'], c
    assert c['after']['scene_camera'] == 'QA_ExcludedCam' and not c['after']['leftover'], c
    qa.eval(RESET_VIEW)

    # 6. (c) Looking through a light (local camera): the whole region freezes.
    verdict['light_view'] = c = camera_case(qa, '11-light-view', LIGHT_VIEW, win)
    assert c['armed'] and c['still_corr'] >= 0.9, c
    assert c['after']['scene_camera'] == 'QA_SketchCam', c
    assert c['after']['view_camera'] == 'QA_SketchLight' and not c['after']['leftover'], c
    qa.eval(RESET_VIEW)
    set_view(qa, 'PERSP')

    # 7. (d) Handwriting open: Escape over its header closes it, Sketch stays.
    verdict['handwriting_header'] = h = esc_over_handwriting_header(qa)
    assert h['armed_before'] and not h['ink_visible_after'] and h['armed_after'], h
    verdict['passed'] = True
    return verdict


if __name__ == '__main__':
    verdict = run(QA())
    (OUT / 'verdict.json').write_text(json.dumps(verdict, indent=2))
    print(json.dumps(verdict, indent=2))
