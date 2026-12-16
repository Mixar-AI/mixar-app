#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""The Build-mas present in the real app (Dev build, local preview offer).

Opens the present with ``mixar.buildmas_preview``, proves the rendered gift
frames (not the drawn fallback) are on screen, tugs it open with real clicks
on the box and Space, rides the rumble → burst → reveal, then
proves each exit: Start building, Build it with Mixie (fills the composer),
the failed-claim path (Try again, Later) and Esc. Screenshots of every phase.

QA_HARNESS=/path/to/mixar-qa-harness python3 tests/qa/buildmas_present_e2e.py
Screenshots go to QA_SCENARIO_OUT (default /tmp/buildmas-present).
"""
import json
import os
import time
from pathlib import Path
import sys

sys.path.insert(0, str(Path(os.environ['QA_HARNESS']) / 'scenarios'))
from lib import run_scenario

OUT = Path(os.environ.get('QA_SCENARIO_OUT', '/tmp/buildmas-present'))
WM = "bpy.data.window_managers[0]"
PHASE = f"{WM}.mixar_buildmas_phase"
STALLS = """
import json, os
p = os.path.join(bpy.utils.user_resource('CONFIG'), 'mixar', 'stalls.jsonl')
rows = []
if os.path.exists(p):
    with open(p) as f:
        rows = [json.loads(l) for l in f if l.strip()]
result = json.dumps(rows)
"""


def snap(qa, name):
    path = OUT / f'{name}.png'
    qa.snap(str(path))
    return str(path)


def settle(qa, seconds):
    qa.eval(f"def settle():\n yield {seconds}\n return True\nresult=settle()")


def targets(qa):
    return {t['name']: t['rect'] for t in json.loads(qa.eval(
        f"result = {WM}.mixar_buildmas_targets"))}


def click(qa, name):
    x0, y0, x1, y1 = targets(qa)[name]
    qa.cmd("click_xy", x=(x0 + x1) / 2, y=(y0 + y1) / 2)


def open_preview(qa, fail=False):
    qa.eval(f"""
win = drv.main_window()
with bpy.context.temp_override(window=win):
    assert bpy.ops.mixar.buildmas_preview(fail={fail}) == {{'FINISHED'}}
result = True""")
    qa.wait(f"{PHASE} == 'IDLE'", timeout=10)
    qa.wait(f"'box' in {WM}.mixar_buildmas_targets", timeout=5)


def wrapped(qa):
    OUT.mkdir(parents=True, exist_ok=True)
    before = len(json.loads(qa.eval(STALLS)))
    open_preview(qa)
    settle(qa, 0.8)
    qa.wait(f"{WM}.mixar_buildmas_renderer == 'frames'", timeout=5)
    shot = snap(qa, '1-wrapped')
    t = targets(qa)
    assert {'box', 'close'} <= set(t), t
    showing = qa.eval("from mixar.modules.buildmas.core import flow\nresult = flow.is_showing()")
    assert showing is True, showing
    return {'wrapped_shot': shot, 'stalls_before': before}


def tug_open_reveal(qa):
    click(qa, 'box')
    qa.wait(f"{WM}.mixar_buildmas_clicks == 1", timeout=5)
    settle(qa, 0.12)
    shake = snap(qa, '2-tug')
    click(qa, 'box')
    qa.wait(f"{WM}.mixar_buildmas_clicks == 2", timeout=5)
    qa.press('SPACE')
    qa.wait(f"{PHASE} == 'OPENING'", timeout=5)
    settle(qa, 0.5)
    rumble = snap(qa, '3-rumble')
    qa.wait(f"{PHASE} == 'BURST'", timeout=10)
    settle(qa, 0.55)
    burst = snap(qa, '4-burst')
    settle(qa, 1.0)
    rising = snap(qa, '4b-card-rising')
    qa.wait(f"{PHASE} == 'REVEAL'", timeout=10)
    settle(qa, 0.9)
    reveal = snap(qa, '5-reveal')
    amount = qa.eval(f"result = {WM}.mixar_buildmas_amount")
    assert amount == '$50', amount
    assert {'build', 'start'} <= set(targets(qa))
    renderer = qa.eval(f"result = {WM}.mixar_buildmas_renderer")
    assert renderer == 'frames', renderer
    return {'tug_shot': shake, 'rumble_shot': rumble, 'burst_shot': burst,
            'rising_shot': rising, 'reveal_shot': reveal}


def start_building_closes(qa):
    click(qa, 'start')
    qa.wait(f"{PHASE} == 'CLOSED'", timeout=5)
    showing = qa.eval("from mixar.modules.buildmas.core import flow\nresult = flow.is_showing()")
    assert showing is False, showing
    # Wait outside the app: an in-app settle holds the main loop, and the
    # snapshot would show the last frame drawn before the close.
    time.sleep(0.5)
    return {'closed_shot': snap(qa, '6-closed')}


def build_prompt_fills_composer(qa):
    saved = qa.eval("result = bpy.context.scene.mixie_chat_input")
    open_preview(qa)
    for _ in range(3):
        qa.press('SPACE')
    qa.wait(f"{PHASE} == 'REVEAL'", timeout=15)
    settle(qa, 0.6)
    click(qa, 'build')
    qa.wait(f"{PHASE} == 'CLOSED'", timeout=5)
    text = qa.eval("result = bpy.context.scene.mixie_chat_input")
    qa.eval(f"bpy.context.scene.mixie_chat_input = {saved!r}\nresult = True")
    assert text.startswith('Build-mas: make me a game.'), text
    return {'composer_text': text}


def failed_claim_retry_later(qa):
    open_preview(qa, fail=True)
    for _ in range(3):
        qa.press('SPACE')
    qa.wait(f"{PHASE} == 'ERROR'", timeout=10)
    settle(qa, 0.4)
    shot = snap(qa, '7-error')
    click(qa, 'retry')
    qa.wait(f"{PHASE} == 'OPENING'", timeout=5)
    qa.wait(f"{PHASE} == 'ERROR'", timeout=10)
    settle(qa, 0.3)
    click(qa, 'later')
    qa.wait(f"{PHASE} == 'CLOSED'", timeout=5)
    return {'error_shot': shot}


def escape_closes(qa):
    open_preview(qa)
    qa.press('ESC')
    qa.wait(f"{PHASE} == 'CLOSED'", timeout=5)
    return {}


def no_stalls(qa, before):
    rows = json.loads(qa.eval(STALLS))[before:]
    mine = [r for r in rows if 'buildmas' in json.dumps(r).lower()]
    assert not mine, f'stalls attributed to the present: {mine[:3]}'
    return {'stalls_during_run': len(rows)}


def run(qa):
    out = {}
    try:
        out.update(qa.step('wrapped', wrapped, qa))
        out.update(qa.step('tug_open_reveal', tug_open_reveal, qa))
        out.update(qa.step('start_building_closes', start_building_closes, qa))
        out.update(qa.step('build_prompt_fills_composer', build_prompt_fills_composer, qa))
        out.update(qa.step('failed_claim_retry_later', failed_claim_retry_later, qa))
        out.update(qa.step('escape_closes', escape_closes, qa))
        out.update(qa.step('no_stalls', no_stalls, qa, out['stalls_before']))
        return out
    finally:
        qa.eval("from mixar.modules.buildmas.core import flow\nflow.clear()\nresult = True")


if __name__ == '__main__':
    run_scenario('buildmas_present', run)
