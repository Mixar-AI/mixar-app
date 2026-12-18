# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later
"""Christmas theme: snow in the Agent island and its resting pill, Santa hats on both pills.

QA_HARNESS=/path/to/harness MIXAR_QA_PORT=4777 python3 tests/qa/christmas_theme_e2e.py

Needs a QA app built from this checkout. No agent requests, no credits.

State and pixels, with the theme ON and then OFF:

* the compact status pill above the open island is 100 x 40 points with the
  hat (capsule 90 x 25 + headroom 15 + a 10-point left margin the hat hangs
  into) and back to 90 x 25 without it; the island tick
  makes that change, so it is waited for, never forced;
* the pill's own framebuffer has red hat pixels in its top band with the
  theme on, and none without it;
* two island captures 0.4 s apart differ in many more pixels with snow than
  without (flakes move; with no snow only a caret can blink);
* minimised, the resting pill is 318 x 65 points with the hat (capsule 304 x 44
  + headroom 21 + a 14-point right margin) with red hat pixels in its
  top-RIGHT corner and moving flakes;
  switching the theme off while it rests takes it back to 304 x 44 with no
  red and still frames.

Keeps ``pill_hat_on.png``, ``pill_hat_off.png``, ``rest_hat_on.png``,
``rest_snow_b.png``, ``rest_hat_off.png``, ``island_snow_a.png``,
``island_snow_b.png`` and ``island_no_snow.png`` for review. Restores the
user's switch at the end.
"""
import json
import os
from pathlib import Path
import sys
import time

_HARNESS = os.environ.get('QA_HARNESS')
sys.path.insert(0, str(Path(_HARNESS) / 'scenarios' if _HARNESS else Path(__file__).resolve().parent))
from lib import QA, ScenarioFail  # noqa: E402

OUT = Path(os.environ.get('QA_SCENARIO_OUT') or '/tmp/mixar-christmas-theme').resolve()

WINDOWS = r'''
def _bubble_windows():
    wm = bpy.context.window_manager
    pill = island = host = None
    for w in wm.windows:
        areas = w.screen.areas if w.screen else []
        if not areas or areas[0].type != 'AGENT_BUBBLE':
            host = host or w
            continue
        if any(r.type == 'WINDOW' for r in areas[0].regions):
            island = w
        else:
            pill = w
    return pill, island, host
'''

PILL_SIZE = WINDOWS + r'''
pill, island, host = _bubble_windows()
rect = list(pill.mixar_content_rect_in(host)) if pill and host else [0, 0, 0, 0]
result = rect[2:]
'''

CAPTURE = WINDOWS + r'''
import numpy as np
pill, island, host = _bubble_windows()
win = pill if WHICH == 'pill' else island
with bpy.context.temp_override(window=win):
    bpy.ops.screen.screenshot(filepath=PATH)
img = bpy.data.images.load(PATH)
w, h = img.size
px = np.array(img.pixels[:], dtype=np.float32).reshape(h, w, 4)
bpy.data.images.remove(img)
np.save(PATH + '.npy', px[..., :3])
result = [w, h]
'''

RED_IN_TOP = r'''
import numpy as np
px = np.load(PATH + '.npy')
h, w = px.shape[:2]
top = px[int(h * 0.62):, int(w * LEFT):, :]  # rows are bottom-up: the top 38 % of the window
red = (top[..., 0] > 0.55) & (top[..., 1] < 0.3) & (top[..., 2] < 0.3)
result = int(red.sum())
'''

DIFF = r'''
import numpy as np
a = np.load(A + '.npy')
b = np.load(B + '.npy')
if a.shape != b.shape:
    result = -1
else:
    result = int((np.abs(a - b).max(axis=2) > 0.04).sum())
'''


def _eval(qa, code, **names):
    prefix = ''.join(f'{k} = {json.dumps(v)}\n' for k, v in names.items())
    return qa.eval(prefix + code)


def _capture(qa, which, name):
    path = str(OUT / name)
    for _ in range(3):  # settle composites, as the harness snap does
        qa.eval("for w in bpy.context.window_manager.windows:\n"
                "    [a.tag_redraw() for a in w.screen.areas]\nresult = 1")
        time.sleep(0.05)
    return path, _eval(qa, CAPTURE, WHICH=which, PATH=path)


MINIMISE = WINDOWS + r'''
pill, island, host = _bubble_windows()
with bpy.context.temp_override(window=island):
    bpy.ops.mixar.bubble_minimise()
result = 1
'''


def _red(qa, path, left=0.0):
    return _eval(qa, RED_IN_TOP, PATH=path, LEFT=left)


def _wait_pill(qa, height, width=90, timeout=10.0):
    deadline = time.monotonic() + timeout
    size = None
    while time.monotonic() < deadline:
        size = qa.eval(PILL_SIZE)
        # Points round from pixels at fractional display scales: allow one.
        if size and abs(size[0] - width) <= 1 and abs(size[1] - height) <= 1:
            return size
        time.sleep(0.1)
    raise ScenarioFail(f'pill never reached {width}x{height}: last {size}')


def _resting_phase(qa, out):
    """Theme on: minimise, check the resting hat and snow, switch off while
    resting, check both are gone, then bring the island back."""
    qa.eval(MINIMISE)
    qa.step('island_minimised', qa.wait, "drv.island_state()['mode'] == 'pill'", timeout=20)
    out['rest_on'] = qa.step('rest_wears_hat', _wait_pill, qa, 65, 318)
    a, _ = _capture(qa, 'pill', 'rest_hat_on.png')
    # Top-right only: the hat sits over Mixie's chip, not the preview text.
    red_right = _red(qa, a, left=0.75)
    red_left = _red(qa, a) - red_right
    if red_right < 20 or red_left > 0:
        raise ScenarioFail(f'resting hat not top-right: {red_right} right, {red_left} left')
    out['rest_hat_red_px'] = red_right
    time.sleep(0.4)
    b, _ = _capture(qa, 'pill', 'rest_snow_b.png')
    rest_snow = _eval(qa, DIFF, A=a, B=b)

    qa.eval('bpy.context.window_manager.mixar_christmas_theme = False\nresult = 1')
    out['rest_off'] = qa.step('rest_hat_off', _wait_pill, qa, 44, 304)
    a, _ = _capture(qa, 'pill', 'rest_hat_off.png')
    if _red(qa, a) > 0:
        raise ScenarioFail('hat pixels on the resting pill without the theme')
    time.sleep(0.4)
    b, _ = _capture(qa, 'pill', 'rest_still_b.png')
    rest_still = _eval(qa, DIFF, A=a, B=b)
    out.update(rest_snow_changed_px=rest_snow, rest_still_changed_px=rest_still)
    # The idle cat may blink; flakes must still move clearly more.
    if rest_snow < 30 or rest_snow < 2 * max(rest_still, 1):
        raise ScenarioFail(f'resting snow does not move: {rest_snow} px vs {rest_still} px')
    qa.eval('bpy.context.window_manager.mixar_christmas_theme = True\nresult = 1')
    qa.step('restore_island', qa.open_chat)
    qa.step('island_back', qa.wait, "drv.island_state()['mode'] == 'island'", timeout=20)
    qa.step('compact_hat_back', _wait_pill, qa, 40, 100)


def run(qa: QA):
    OUT.mkdir(parents=True, exist_ok=True)
    qa.step('ui_registered', qa.wait,
            "hasattr(bpy.types.WindowManager, 'mixar_christmas_theme') and "
            "hasattr(bpy.types.Scene, 'mixie_chat_messages')", timeout=90)
    try:
        qa.dismiss_splash()
    except Exception:
        pass
    original = qa.eval('result = bpy.context.window_manager.mixar_christmas_theme')
    out = {'original_switch': original}
    try:
        qa.eval('bpy.context.window_manager.mixar_christmas_theme = True\nresult = 1')
        qa.step('open_island', qa.open_chat)
        qa.step('island_up', qa.wait, "drv.island_state()['mode'] == 'island'", timeout=20)

        out['pill_on'] = qa.step('pill_wears_hat', _wait_pill, qa, 40, 100)
        path, _ = _capture(qa, 'pill', 'pill_hat_on.png')
        red_on = _red(qa, path)
        if red_on < 20:
            raise ScenarioFail(f'no hat pixels on the pill: {red_on}')
        out['hat_red_px'] = red_on

        a, _ = _capture(qa, 'island', 'island_snow_a.png')
        time.sleep(0.4)
        b, _ = _capture(qa, 'island', 'island_snow_b.png')
        snow_diff = _eval(qa, DIFF, A=a, B=b)

        _resting_phase(qa, out)

        qa.eval('bpy.context.window_manager.mixar_christmas_theme = False\nresult = 1')
        out['pill_off'] = qa.step('hat_comes_off', _wait_pill, qa, 25)
        path, _ = _capture(qa, 'pill', 'pill_hat_off.png')
        red_off = _red(qa, path)
        if red_off > 0:
            raise ScenarioFail(f'hat pixels without the theme: {red_off}')

        a, _ = _capture(qa, 'island', 'island_no_snow.png')
        time.sleep(0.4)
        b, _ = _capture(qa, 'island', 'island_no_snow_b.png')
        still_diff = _eval(qa, DIFF, A=a, B=b)
        out.update(snow_changed_px=snow_diff, still_changed_px=still_diff)
        if snow_diff < 200 or snow_diff < 4 * max(still_diff, 1):
            raise ScenarioFail(f'snow does not move: {snow_diff} px vs {still_diff} px still')
    finally:
        qa.eval(f'bpy.context.window_manager.mixar_christmas_theme = {bool(original)!r}\nresult = 1')
    return out


if __name__ == '__main__':
    qa = QA()
    try:
        result = run(qa)
        print(json.dumps({'ok': True, **result}, indent=2))
    except Exception as exc:  # noqa: BLE001
        print(json.dumps({'ok': False, 'failure': str(exc), 'log': qa.log}, indent=2))
        sys.exit(1)
