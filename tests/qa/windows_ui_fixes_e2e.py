# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Free Windows replays on a fresh, isolated Dev profile with event simulation.

Set QA_HARNESS, MIXAR_QA_PORT and QA_SCENARIO_OUT. Use a clean scene with
the QA window fully on screen. The keyboard case reloads the Blender preset
in this disposable profile. The Windows capture helper needs Pillow and NumPy.
"""

import json
import os
from pathlib import Path
import sys
import time

from PIL import Image, ImageChops

import windows_glass_fixture as native

sys.path.insert(0, str(Path(os.environ['QA_HARNESS']) / 'scenarios'))
from lib import run_scenario
from moodboard_drawer_e2e import drop, point, select, target, toggle
from moodboard_drawer_resize_links_e2e import reload_preset
from moodboard_media_chrome_e2e import OPS as MEDIA_ACTIONS
from windows_transcript_opacity_e2e import desktop_capture


OUT = Path(os.environ['QA_SCENARIO_OUT']).resolve()
ZEN = 'MIXAR_OT_set_ui_mode_ai'
ENGINE = 'MIXAR_OT_set_ui_mode_pro'
RULES = {'area_type': 'AGENT_BUBBLE', 'op': 'MIXIE_CHAT_OT_add_rules'}
HISTORY = {'area_type': 'AGENT_BUBBLE', 'op': 'MIXIE_CHAT_OT_show_history'}
SOUND = {'area_type': 'TOPBAR', 'op': 'MIXIE_CHAT_OT_toggle_completion_sound'}
SOUND_OFF = """
from mixar.modules.space_mixie_chat.ui.operators.notification_ops import _sound_off
result = _sound_off()
"""
TEXT_STATE = """
w = drv.main_window()
result = [len(w.scene.mixie_moodboard_textboxes),
          any(op.bl_idname == 'MIXIE_OT_moodboard_add_textbox' for op in w.modal_operators)]
"""


def text_preview(qa, label, x, y):
    qa.eval(f'drv.move_to(drv.main_window(), {x}, {y}); result=True')
    count, active = qa.eval(TEXT_STATE)
    assert not active
    qa.press('T', ctrl=True)
    time.sleep(.35)
    preview = qa.eval(TEXT_STATE)
    qa.snap(str(OUT / f'{label}.png'))
    qa.press('ESC')
    qa.wait(f'len(drv.main_window().scene.mixie_moodboard_textboxes) == {count}', timeout=3)
    return preview == [count + 1, True] and qa.eval(TEXT_STATE) == [count, False]


def shortcuts(qa):
    qa.cmd('ensure_moodboard')
    try:
        pos = point(target(qa, 'moodboard_drawer_panel'))
        first = text_preview(qa, 'drawer-fresh', **pos)
        reload_preset(qa)
        pos = point(target(qa, 'moodboard_drawer_panel'))
        reloaded = text_preview(qa, 'drawer-reloaded', **pos)
    finally:
        toggle(qa, 0)
    qa.click(area_type='TOPBAR', op=ENGINE)
    qa.wait("drv.main_window().workspace.name != 'Zen Mode'", timeout=10)
    try:
        qa.cmd('ensure_moodboard', how='split')
        xy = qa.eval("""
a = next(a for a in drv.main_window().screen.areas if a.type == 'MIXIE')
r = next(r for r in a.regions if r.type == 'WINDOW')
result = [r.x + r.width // 2, r.y + r.height // 2]
""")
        editor = text_preview(qa, 'editor-reloaded', *xy)
        count = qa.eval("""
km = bpy.context.window_manager.keyconfigs.user.keymaps['Mixie']
result = sum(1 for k in km.keymap_items if k.active and k.idname == 'mixie.moodboard_add_textbox')
""")
    finally:
        qa.click(area_type='TOPBAR', op=ZEN)
        qa.wait("drv.main_window().workspace.name == 'Zen Mode'", timeout=10)
    return dict(first=first, reloaded=reloaded, editor=editor, bindings=count)


def anchor(pid, label):
    time.sleep(.55)
    windows = desktop_capture(pid, OUT / label)['windows']
    main = max(windows, key=lambda w: w['rect'][2] - w['rect'][0])
    island = next(w['rect'] for w in windows if w.get('role') == 'island')
    pill = next(w['rect'] for w in windows if w.get('role') == 'capsule')
    return dict(host=main['rect'][:2], island=island,
                margin=[pill[0] - island[0], island[1] - pill[3]])


def painted_row(path, rects, cx, cy, half_width, edge):
    """Check the actual pixels, including the old in-image row."""
    with Image.open(path) as image:
        shot = image.convert('RGB')

    def ink(rect):
        x0, y0, x1, y1 = (round(v) for v in rect)
        crop = shot.crop((x0 + 1, shot.height - y1 + 1, x1 - 1, shot.height - y0 - 1))
        r, g, b = crop.split()
        return sum(ImageChops.darker(r, ImageChops.darker(g, b)).histogram()[160:])

    # Find the blue reference below its selection border using image data.
    blue = []
    for y in range(round(edge) - 14, round(edge) + 15):
        r, g, b = shot.getpixel((round(cx), shot.height - y - 1))
        if b - g > 40 and g - r > 40:
            blue.append(y)
    assert blue and abs(blue[-1] - edge) < 7, (edge, blue)
    interior = (cx - half_width + 8, 2 * cy - edge + 8, cx + half_width - 8, edge - 8)
    assert ink(interior) == 0, 'lettering or controls painted inside the rotated image'
    pixels = [ink(rect) for rect in rects]
    assert all(count > 5 for count in pixels), (rects, pixels)
    return dict(ink=pixels, painted_top=blue[-1],
                clearance=min(r[1] for r in rects) - blue[-1])


def rotation(qa):
    """The R shortcut swaps the displayed width and height around the centre."""
    qa.cmd('ensure_moodboard')
    try:
        # A solid tile makes any misplaced white text inside it unambiguous.
        fixture = str(OUT / 'tile.png')
        Image.new('RGB', (192, 128), (70, 145, 210)).save(fixture)
        pos = point(target(qa, 'moodboard_drawer_panel'), .55, .45)
        node = drop(qa, fixture, **pos)
        select(qa, node)
        left, bottom, right, top = target(qa, 'moodboard_media', text=node)['rect']
        assert right - left > top - bottom
        qa.press('R')
        time.sleep(.4)
        angle = qa.eval('result=drv.main_window().scene.mixie_moodboard_images[0].rotation')
        qa.snap(str(OUT / 'rotated.png'))
        buttons = [qa.find(area_type='VIEW_3D', op=op)['widgets'][0]['rect']
                   for op in MEDIA_ACTIONS]
        title = target(qa, 'moodboard_media_title', text=node)['rect']
        edge = (bottom + top + right - left) / 2
        measured = painted_row(OUT / 'rotated.png', [title, *buttons], (left + right) / 2,
                               (bottom + top) / 2, (top - bottom) / 2, edge)
        return dict(angle=angle, **measured)
    finally:
        toggle(qa, 0)


def tracking(qa, pid):
    native.foreground(pid)
    parent = max(native.windows(pid), key=lambda w: w['rect'][2] - w['rect'][0])
    hwnd = parent['hwnd']
    maximized = parent['style'] & 0x01000000
    if maximized:
        native._api().ShowWindow(hwnd, 9)
    theme = qa.eval('result=bpy.context.window_manager.mixar_christmas_theme')
    x, y = next(w['rect'][:2] for w in native.windows(pid) if w['hwnd'] == hwnd)
    try:
        # Offline and guest sessions can put a notice in the startup chat.
        # The automatic height check needs a new, empty island in the QA scene.
        assert qa.eval("""
import os
assert os.environ['MIXAR_QA'] == '1' and not bpy.data.filepath
window = drv.main_window()
with bpy.context.temp_override(window=window):
    bpy.ops.mixar.agent_bubble_purge_windows()
    window.scene.mixie_chat_messages.clear()
    bpy.context.window_manager.mixar_christmas_theme = True
    result = 'FINISHED' in bpy.ops.mixar.agent_bubble_show_window(start_minimised=True)
""")
        qa.wait("bool(drv.find(surface='pill_cat'))", timeout=8)
        qa.open_chat()
        initial = anchor(pid, 'agent-open')
        assert qa.eval('result=len(drv.main_window().scene.mixie_chat_messages)') == 0
        qa.click(**RULES)
        qa.wait("bool(drv.find(surface='chat_rules_close'))", timeout=5)
        grown = anchor(pid, 'rules-open')
        native.move(hwnd, x + 10, y)
        moved = anchor(pid, 'rules-moved')
        qa.click(surface='chat_rules_close')
        qa.wait("not drv.find(surface='chat_rules_close')", timeout=5)
        closed = anchor(pid, 'rules-closed')
        qa.click(**HISTORY)
        qa.wait('bpy.context.window_manager.mixie_chat_history_visible', timeout=5)
        history = anchor(pid, 'history-open')
        x0, y0, x1, y1 = history['island']
        island = next(w for w in native.windows(pid) if list(w['rect']) == history['island'])
        native.resize(island['hwnd'], x1 - x0, y1 - y0 + 32)
        manual = anchor(pid, 'history-resized')
        qa.click(**HISTORY)
        qa.wait('not bpy.context.window_manager.mixie_chat_history_visible', timeout=5)
        kept = anchor(pid, 'history-closed')
    finally:
        native.move(hwnd, x, y)
        qa.cmd('dismiss_chat')
        qa.eval(f'bpy.context.window_manager.mixar_christmas_theme={theme}; result=True')
        if maximized:
            native._api().ShowWindow(hwnd, 3)
    return dict(initial=initial, grown=grown, moved=moved, closed=closed,
                history=history, manual=manual, kept=kept)


def topbar(qa):
    """Compare the visible native slider halves at typical Windows UI scales."""
    width, scale, pref = qa.eval("""
p = bpy.context.preferences
result = [drv.main_window().width, p.system.ui_scale, p.view.ui_scale]
""")
    results = {}

    def logical_width(px):
        value = width * pref / (scale * px)
        qa.eval(f'bpy.context.preferences.view.ui_scale={value}; result=True')
        time.sleep(.5)

    def measure(label):
        qa.eval('drv.move_to(drv.main_window(), 32, 60); result=True')
        controls = qa.find(area_type='TOPBAR', region_type='HEADER')['widgets']
        rects = {w['op']: w['rect'] for w in controls if w.get('op') in (ZEN, ENGINE)}
        # wm_window.cc rounds 18 * (dpi / 72) in float32. Compute the same
        # quarter-DPI unit exactly so 106 dpi gives 27 px instead of 26.
        dpi, pixels = qa.eval('s=bpy.context.preferences.system\nresult=[s.dpi,s.pixel_size]')
        expected = 5.5 * ((dpi + 2) // 4 + 2 * pixels)
        halves = [rects[op][2] - rects[op][0] for op in (ZEN, ENGINE)]
        results[label] = dict(offset=(rects[ZEN][0] + rects[ENGINE][2] - width) / 2,
                              widths=halves, expected=expected)
        qa.cmd('snap', area='TOPBAR', path=str(OUT / f'{label}.png'))

    try:
        for mode in ('zen', 'engine'):
            logical_width(1280)
            if mode == 'engine':
                qa.click(area_type='TOPBAR', op=ENGINE)
                qa.wait("drv.main_window().workspace.name != 'Zen Mode'", timeout=10)
            for factor in (1, 1.5, 2):
                logical_width(1280 / factor)
                measure(f'{mode}-{int(factor * 100)}')
            if mode == 'engine':
                qa.click(area_type='TOPBAR', op='MIXAR_OT_director_enter')
                qa.wait('drv.main_window().scene.mixar_director.is_directing', timeout=6)
                measure('cinema-200')
                qa.click(area_type='TOPBAR', op='MIXAR_OT_director_finish')
                qa.wait('not drv.main_window().scene.mixar_director.is_directing', timeout=6)
                logical_width(1024)
            muted = qa.eval(SOUND_OFF)
            if not muted:
                qa.click(**SOUND)
            qa.click(**SOUND)
            qa.wait("__import__('mixar.modules.space_mixie_chat.core.sound_feedback', "
                    "fromlist=['expansion']).expansion() == 1.0", timeout=2)
            assert not qa.eval(SOUND_OFF)
            measure(f'{mode}-sound')
            if muted:
                qa.click(**SOUND)
            time.sleep(1.6)
    finally:
        logical_width(1280)
        if qa.eval("result=drv.main_window().workspace.name != 'Zen Mode'"):
            qa.click(area_type='TOPBAR', op=ZEN)
            qa.wait("drv.main_window().workspace.name == 'Zen Mode'", timeout=10)
        qa.eval(f'bpy.context.preferences.view.ui_scale={pref}; result=True')
    return results


def run(qa):
    pid = qa.eval("import os; assert os.environ['MIXAR_QA']=='1'; result=os.getpid()")
    OUT.mkdir(parents=True, exist_ok=True)
    qa.dismiss_splash()
    qa.cmd('set_mode', mode='zen')
    qa.cmd('dismiss_chat')
    keys = qa.step('canvas_shortcuts', shortcuts, qa)
    anchors = qa.step('agent_tracking', tracking, qa, pid)
    offsets = qa.step('topbar', topbar, qa)
    row = qa.step('rotated_reference', rotation, qa)
    report = dict(shortcuts=keys, tracking=anchors, topbar=offsets, rotation=row)
    (OUT / 'checks.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    initial, grown, moved, closed, history, manual, kept = anchors.values()
    assert grown['island'][1] < initial['island'][1], anchors
    assert grown['island'][3] == initial['island'][3], anchors
    assert moved['host'] == [grown['host'][0] + 10, grown['host'][1]], anchors
    assert closed['island'] == [v + (10 if i % 2 == 0 else 0)
                                for i, v in enumerate(initial['island'])], anchors
    assert moved['island'] == [v + (10 if i % 2 == 0 else 0)
                               for i, v in enumerate(grown['island'])], anchors
    assert initial['margin'][0] < 0 and initial['margin'][1] > 0, anchors
    assert all(a['margin'] == initial['margin'] for a in (grown, moved, closed)), anchors
    assert history['island'] == moved['island'], anchors
    assert manual['island'][3] - manual['island'][1] > history['island'][3] - history['island'][1], anchors
    assert kept['island'] == manual['island'], anchors
    assert keys == dict(first=True, reloaded=True, editor=True, bindings=1), keys
    for label, measured in offsets.items():
        assert abs(measured['offset']) <= 2, (label, measured)
        assert all(abs(half - measured['expected']) <= 3
                   for half in measured['widths']), (label, measured)
    assert row['angle'] == 90 and row['clearance'] >= 0, row
    return report


if __name__ == '__main__':
    run_scenario('windows_ui_fixes', run)
