#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Exercise Box, multi-loop Lasso and Magic Select from the shared mask popup.

No credits: replace only the segmentation manager boundary with deterministic PNG replies,
restoring it in finally. Real toolbar clicks, canvas gestures, native mask creation,
packed segments and result cards run in the app. Every mask lands as its own card
(the source stays clean); the card's view button switches it between Cut-out, Mask and
Original + Overlay through real clicks. Both drawer and editor are covered.
Set QA_HARNESS, MIXAR_QA_PORT and QA_SCENARIO_OUT; inspect the resulting PNGs.
"""

import hashlib
import os
from pathlib import Path
import sys
import time

sys.path.insert(0, str(Path(os.environ['QA_HARNESS']) / 'scenarios'))
from lib import run_scenario
sys.path.insert(0, str(Path(__file__).parent))
from moodboard_drawer_e2e import drop, geometry, png, point, target, toggle

OUT = Path(os.environ.get('QA_SCENARIO_OUT', '/tmp/moodboard-segmentation'))
SCENE = 'drv.main_window().scene'
STATE = f'{SCENE}.mixie_edit_tool_state'
IMAGES = f'{SCENE}.mixie_moodboard_images'

FIXTURE = '''
import io
from PIL import Image, ImageDraw
from mixar.modules.moodboard.core import scene_segment_manager as sam
drv._qa_original_sam = sam._scene_segment_manager
class FixtureSAM:
    def __init__(self):
        self.calls = []
        self.fail_next = False
        # Simulates a slow upload: the tool must accept a click meanwhile and
        # run it once the upload lands (one action, one wait).
        self.upload_delay = 0.0
        self.answer_delay = .35
        self.uploads = 0
    def is_ready(self, image): return self.upload_delay == 0.0
    def is_uploading(self, image): return False
    def get_uploaded_image_size(self, image): return tuple(image.size)
    def queue_upload(self, image, img_item=None, on_complete=None):
        self.uploads += 1
        if not on_complete: return True
        if self.upload_delay == 0.0:
            on_complete(True, 'QA fixture ready')
            return True
        def done():
            on_complete(True, 'QA fixture ready')
            return None
        bpy.app.timers.register(done, first_interval=self.upload_delay)
        return True
    def answer(self, kind, image, payload, callback):
        self.calls.append({'kind':kind, 'payload':payload if kind != 'lasso' else len(payload)})
        failed = self.fail_next
        self.fail_next = False
        if kind == 'lasso':
            data = payload
        else:
            mask = Image.new('L', tuple(image.size), 0)
            w,h = image.size
            ImageDraw.Draw(mask).rectangle((int(w*.25),int(h*.25),int(w*.7),int(h*.7)), fill=255)
            buffer = io.BytesIO()
            mask.save(buffer, format='PNG')
            data = buffer.getvalue()
        def done():
            callback(not failed, None if failed else data,
                     'No object detected in QA failure fixture' if failed else '')
            return None
        bpy.app.timers.register(done, first_interval=self.answer_delay)
        return True
    def request_box_segmentation(self, image, box, on_complete=None):
        return self.answer('box', image, box, on_complete)
    def request_mask_segmentation(self, image, mask_bytes, on_complete=None):
        return self.answer('lasso', image, mask_bytes, on_complete)
    def request_segmentation(self, image, points, on_complete=None):
        return self.answer('point', image, points, on_complete)
sam._scene_segment_manager = FixtureSAM()
drv._qa_sam = sam._scene_segment_manager
result = True
'''


def image_expr(node_id):
    return f'next(i for i in {IMAGES} if i.node_id == {node_id!r})'


def snapshot(qa, name, host):
    time.sleep(.2)
    return qa.cmd('snap', path=str(OUT / f'{name}.png'), area=host,
                  annotate={'surface': 'moodboard_media'})


def image_pixels(qa, node_id, host, name):
    # Crop strictly to the image target so changing toolbars/labels cannot
    # disguise a stale cached texture. Successive completed masks must paint.
    path = OUT / f'{host}-{name}-image.png'
    qa.cmd('snap', path=str(path), margin=0,
           target={'surface':'moodboard_media', 'text':node_id, 'area_type':host})
    return hashlib.sha256(path.read_bytes()).hexdigest()


def green_overlay_share(path):
    """Share of a crop's pixels carrying the old green mask tint (0 = clean source).

    Size-independent: landing a result card can zoom the board out, so crops of
    the same clean source differ in size and their hashes cannot be compared.
    """
    from PIL import Image

    with Image.open(path) as image:
        pixels = list(image.convert('RGB').getdata())
    tinted = sum(1 for r, g, b in pixels if g > r + 40 and g > b + 40)
    return tinted / max(1, len(pixels))


def activate(qa, tool, host):
    qa.click(area_type=host, text='Image mask selection tools')
    qa.wait(f"bool(drv.find(popup=True, op='MIXIE_OT_moodboard_{tool}_tool'))", timeout=4)
    qa.click(popup=True, op=f'MIXIE_OT_moodboard_{tool}_tool')
    expected = {'box_mask': 'BOX_MASK', 'lasso': 'LASSO', 'magic_select': 'MAGIC_SELECT'}[tool]
    qa.wait(f'{STATE}.active_tool == {expected!r}', timeout=4)
    qa.wait("not drv.find(popup=True, op='MIXIE_OT_moodboard_box_mask_tool')", timeout=4)


def gesture(qa, node_id, host, points, cancel=False):
    # Freeform gestures need a path; every point derives from the native media
    # target, and all actions remain real WM events with main-loop yields.
    return qa.eval(f'''
def draw():
    win=drv.main_window()
    media=drv.find_one(surface='moodboard_media', text={node_id!r}, area_type={host!r})
    x0,y0,x1,y1=media['rect']
    path=[(round(x0+fx*(x1-x0)),round(y0+fy*(y1-y0))) for fx,fy in {points!r}]
    x,y=path[0]
    drv.move_to(win,x,y)
    yield .08
    drv._sim(win,type='LEFTMOUSE',value='PRESS',x=x,y=y)
    yield .08
    for x,y in path[1:]:
        drv.move_to(win,x,y)
        yield .04
    if {cancel!r}:
        drv.press(win,'ESC')
        yield .08
    drv._sim(win,type='LEFTMOUSE',value='RELEASE',x=x,y=y)
    yield .2
    return True
result=draw()
''')


CARDS = f'[i for i in {IMAGES} if i.mask_view_mask]'


def card_count(qa):
    return qa.eval(f'result=len({CARDS})')


def assert_segments(qa, node_id, count, cards=None):
    item = image_expr(node_id)
    qa.wait(f'len({item}.segments) == {count}', timeout=8)
    if count:
        assert qa.eval(f'result=all(s.mask_image and s.mask_image.packed_file for s in {item}.segments)')
        # Results show on their own cards, never painted over the source.
        assert qa.eval(f'result=all(s.on_result_card for s in {item}.segments)')
        assert qa.eval(f'result=not {item}.display_image')
    if cards is not None:
        qa.wait(f'len({CARDS}) == {cards}', timeout=8)
        assert qa.eval(f"result=all(c.image == c.mask_view_cutout and c.mask_view_cutout.packed_file "
                       f"and c.mask_view_overlay for c in {CARDS})")


def switch_view(qa, host):
    """Select the newest result card and walk its view button through all three views."""
    card = f'{CARDS}[-1]'
    card_id = qa.eval(f'result={card}.node_id')
    qa.press('HOME')
    time.sleep(.35)
    qa.click(surface='moodboard_media', text=card_id, area_type=host)
    qa.wait(f'{card}.selected', timeout=4)
    for label, view in (('Mask', 'mask'), ('Original + Overlay', 'overlay'), ('Cut-out', 'cutout')):
        qa.click(area_type=host, op='MIXIE_OT_moodboard_mask_view_menu')
        qa.wait("bool(drv.find(popup=True, op='MIXIE_OT_moodboard_set_mask_view'))", timeout=4)
        qa.click(popup=True, text=label)
        qa.wait(f'{card}.image == {card}.mask_view_{view}', timeout=4)
        snapshot(qa, f'{host}-card-{view}', host)


def exercise(qa, node_id, host):
    qa.click(surface='moodboard_media', text=node_id, area_type=host)
    qa.press('HOME')  # Native Frame All, with the pointer in this canvas host.
    time.sleep(.35)
    item = image_expr(node_id)
    original = qa.eval(f'import hashlib; result=hashlib.sha256(bytes(int(v*255) for v in {item}.image.pixels)).hexdigest()')
    count = qa.eval(f'result=len({item}.segments)')
    cards = card_count(qa)
    snapshot(qa, f'{host}-before', host)

    activate(qa, 'box_mask', host)
    gesture(qa, node_id, host, [(.2,.2),(.3,.3),(.45,.45),(.7,.7)])
    assert_segments(qa, node_id, count+1, cards+1)
    qa.wait(f"{STATE}.active_tool == 'NONE'", timeout=4)
    box = qa.eval("result=drv._qa_sam.calls[-1]")
    assert box['kind'] == 'box', box
    snapshot(qa, f'{host}-box-result', host)
    image_pixels(qa, node_id, host, 'box')

    activate(qa, 'lasso', host)
    gesture(qa, node_id, host, [(.2,.2),(.4,.2),(.4,.4),(.2,.4),(.2,.2)])
    qa.wait(f'len({STATE}.lasso_loops) == 1', timeout=4)
    gesture(qa, node_id, host, [(.55,.55),(.8,.55),(.8,.8),(.55,.8),(.55,.55)])
    qa.wait(f'len({STATE}.lasso_loops) == 2', timeout=4)
    snapshot(qa, f'{host}-lasso-loops', host)
    qa.press('RET')
    assert_segments(qa, node_id, count+3, cards+3)
    qa.wait(f"{STATE}.active_tool == 'NONE'", timeout=4)
    snapshot(qa, f'{host}-lasso-result', host)
    image_pixels(qa, node_id, host, 'lasso')
    for name in ('box', 'lasso'):
        share = green_overlay_share(OUT / f'{host}-{name}-image.png')
        assert share < .01, f'A mask was painted over the source image ({name}: {share:.1%})'

    activate(qa, 'magic_select', host)
    qa.click(surface='moodboard_media', text=node_id, area_type=host)
    assert_segments(qa, node_id, count+4, cards+4)
    qa.wait(f'not {STATE}.magic_select_pending', timeout=4)
    snapshot(qa, f'{host}-magic-result', host)
    qa.eval('drv._qa_sam.fail_next=True; result=True')
    qa.click(surface='moodboard_media', text=node_id, area_type=host)
    qa.wait(f'not {STATE}.magic_select_pending', timeout=4)
    assert_segments(qa, node_id, count+4)
    assert not qa.eval(f'result={STATE}.magic_select_has_point'), 'marker survived a failure'
    assert qa.eval(f"result={STATE}.active_tool") == 'MAGIC_SELECT', 'a failure must keep the tool active for a retry'
    qa.press('ESC')
    qa.wait(f"{STATE}.active_tool == 'NONE'", timeout=4)

    # One action, one wait: a click that lands while the upload is still in
    # flight is KEPT (marker shown, pending) and runs once the upload lands.
    qa.eval('drv._qa_sam.upload_delay=1.2; result=True')
    uploads = qa.eval('result=drv._qa_sam.uploads')
    activate(qa, 'magic_select', host)
    qa.wait(f'drv._qa_sam.uploads == {uploads + 1}', timeout=4)
    qa.click(surface='moodboard_media', text=node_id, area_type=host)
    assert qa.eval(f'result={STATE}.magic_select_pending'), 'click during upload was dropped'
    assert qa.eval(f'result={STATE}.magic_select_has_point'), 'queued click has no marker'
    snapshot(qa, f'{host}-magic-queued-click', host)
    assert_segments(qa, node_id, count+5, cards+5)
    qa.wait(f'not {STATE}.magic_select_pending', timeout=6)
    assert not qa.eval(f'result={STATE}.magic_select_has_point')
    snapshot(qa, f'{host}-magic-queued-result', host)
    qa.press('ESC')
    qa.wait(f"{STATE}.active_tool == 'NONE'", timeout=4)
    qa.eval('drv._qa_sam.upload_delay=0.0; result=True')

    # A click off the image exits Magic Select, but the cut-out already in
    # flight still lands (it was paid for).
    qa.eval('drv._qa_sam.answer_delay=2.5; result=True')
    activate(qa, 'magic_select', host)
    qa.click(surface='moodboard_media', text=node_id, area_type=host)
    assert qa.eval(f'result={STATE}.magic_select_pending')
    x0, y0, x1, y1 = qa.eval(f"result=drv.find_one(surface='moodboard_media', "
                             f"text={node_id!r}, area_type={host!r})['rect']")
    qa.cmd('click_xy', x=max(2, x0 - 60), y=(y0 + y1) // 2)
    qa.wait(f"{STATE}.active_tool == 'NONE'", timeout=4)
    assert len(qa.eval(f'result=[0 for s in {image_expr(node_id)}.segments]')) == count + 5,         'the click off the image should exit before the cut-out lands'
    assert_segments(qa, node_id, count+6, cards+6)
    qa.eval('drv._qa_sam.answer_delay=.35; result=True')
    count, cards = count + 1, cards + 1

    activate(qa, 'box_mask', host)
    gesture(qa, node_id, host, [(.3,.3),(.5,.5)], cancel=True)
    assert_segments(qa, node_id, count+5)
    qa.wait(f"{STATE}.active_tool == 'NONE'", timeout=4)
    calls = qa.eval('result=len(drv._qa_sam.calls)')
    activate(qa, 'box_mask', host)
    qa.click(surface='moodboard_media', text=node_id, area_type=host)
    qa.wait(f"{STATE}.active_tool == 'NONE'", timeout=4)
    assert qa.eval('result=len(drv._qa_sam.calls)') == calls
    assert not qa.eval(f'result={STATE}.box_select_has_selection')
    after = qa.eval(f'import hashlib; result=hashlib.sha256(bytes(int(v*255) for v in {item}.image.pixels)).hexdigest()')
    assert after == original, 'Segmentation mutated the original artwork'
    switch_view(qa, host)


def run(qa):
    OUT.mkdir(parents=True, exist_ok=True)
    assert qa.eval("import os; result=os.environ.get('MIXAR_QA') == '1'")
    qa.dismiss_splash()
    qa.eval(FIXTURE)
    try:
        if geometry(qa)['workspace'] != 'Zen Mode':
            qa.click(area_type='TOPBAR', op='MIXAR_OT_set_ui_mode_ai')
        if geometry(qa)['amount'] < .02:
            toggle(qa, 1)
        path = png(OUT/'reference.png', (80,110,160), width=256, height=256)
        node_id = drop(qa, path, target={'surface':'moodboard_drawer_panel'})
        qa.step('drawer_mask_tools', exercise, qa, node_id, 'VIEW_3D')
        qa.cmd('ensure_moodboard', sidebar=False)
        qa.step('editor_mask_tools', exercise, qa, node_id, 'MIXIE')
        return {'screenshots':str(OUT), 'sam_boundary':'deterministic fixture; no provider call'}
    finally:
        qa.press('ESC')
        qa.eval('''
from mixar.modules.moodboard.core import scene_segment_manager as sam
sam._scene_segment_manager=drv._qa_original_sam
del drv._qa_original_sam
del drv._qa_sam
result=True
''')


if __name__ == '__main__':
    run_scenario('moodboard_segmentation_e2e', run)
