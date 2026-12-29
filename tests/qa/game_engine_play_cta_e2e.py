#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Play game: the button Mixie leaves in the chat and in a toast after making a game.

No sign-in, no backend and no generation. The turn is a stand-in (the session's
own state changes and stream-complete handler around a real build), and only the
last step, opening the web browser, is replaced: the address is recorded, so no
page opens on the machine. Notices, toasts, the island and every click are real.

    QA_HARNESS=/path/to/mixar-qa-harness MIXAR_QA_PORT=4777 \
        QA_SCENARIO_OUT=/tmp/game-play-cta-qa python3 tests/qa/game_engine_play_cta_e2e.py

Proves, in the real app: neither is there while the turn runs; both are there
once it ends; the toast plays the scene that made the game while another tab is
open; the chat's button is still there, and plays, after a tab switch and after
the island collapsed and opened again; a turn that built nothing shows neither.
Inspect every saved PNG.
"""
import os
from pathlib import Path
import sys
import time

sys.path.insert(0, str(Path(os.environ['QA_HARNESS']) / 'scenarios'))
from lib import run_scenario  # noqa: E402
from mixie_open_type_send_e2e import open_pill, warp  # noqa: E402

OUT = Path(os.environ.get('QA_SCENARIO_OUT', '/tmp/game-play-cta-qa'))
TITLE = 'QA Duck Dash'
CHAT_BUTTON = {'surface': 'chat_action', 'text': 'Play game', 'area_type': 'AGENT_BUBBLE'}
TOAST_BUTTON = {'surface': 'toast_action', 'value': 'mixar_game_ready'}
NOTICES = "[m for m in bpy.data.scenes['QA_Game'].mixie_chat_messages if m.bubble_id.startswith('local-notice:play-game:')]"
TOAST = ("[t for t in __import__('mixar.modules.common.notifications.store', fromlist=['x'])"
         ".get_notification_store().get_visible() if t.id == 'mixar_game_ready']")

SETUP = """
import bpy
from mixar.modules.game_engine.core import agent_api as game, api_preview
api_preview._qa_opened, api_preview._qa_open_url = [], api_preview._open_url
api_preview._open_url = lambda url: (api_preview._qa_opened.append(url), True)[1]
win = drv.main_window()
scene = win.scene
scene.name = 'QA_Game'
for obj in list(scene.objects):
    bpy.data.objects.remove(obj, do_unlink=True)
scene.pop('mixar_game', None)
scene.mixie_chat_messages.clear()
with bpy.context.temp_override(window=win):
    bpy.ops.mesh.primitive_plane_add(size=30)
    bpy.ops.mesh.primitive_cube_add(size=1, location=(0, 0, 1))
    bpy.ops.object.camera_add(location=(0, 9, 1.9), rotation=(1.5708, 0, 3.1416))
    scene.camera = bpy.context.object
    bpy.ops.object.light_add(type='SUN', location=(2, 6, 8))
    configured = game.configure_game({'title': %r, 'player': False,
        'camera': {'mode': 'fixed', 'node': scene.camera.name}, 'rules': {'mode': 'free', 'time_limit': 8}})
    world = game.setup_world()
assert configured['ok'] and world['ok'], (configured, world)
result = True
""" % TITLE

# As the chat does it: the state changes and the stream-complete handler are the session's own.
TURN = """
import bpy
from mixar.modules.game_engine.core import agent_api as game
from mixar.modules.space_mixie_chat.constants import SessionState
from mixar.modules.space_mixie_chat.core.queue_processor import get_event_processor
from mixar.modules.space_mixie_chat.core.session import SessionManager
scene = bpy.data.scenes['QA_Game']
SessionManager.set_state(scene, SessionState.IDLE)
SessionManager.set_state(scene, SessionState.BUSY)
reply = scene.mixie_chat_messages.add()
reply.sender, reply.message_type, reply.bubble_id = 'AGENT', 'AGENT', 'qa-reply'
reply.text = reply.content = 'Done.'
def turn():
    if %r:
        with bpy.context.temp_override(window=drv.main_window(), scene=scene):
            built = game.build_game()
        assert built['ok'], built
    yield .5
    early = [len(%s), len(%s)]
    get_event_processor()._handle_agent_complete_internal(scene)
    yield .5
    return early
result = turn()
"""


def turn(qa, build):
    return qa.eval(TURN % (build, NOTICES, TOAST))


def count(qa, what):
    return qa.eval(f'result = len({what})')


def opened(qa):
    return qa.eval('from mixar.modules.game_engine.core import api_preview\nresult = list(api_preview._qa_opened)')


def served_title(qa):
    return qa.eval('import json, os\nfrom mixar.modules.game_engine.core import build\n'
                   "info = build.current(bpy.data.scenes['QA_Game'])\nresult = info.title")


def snap(qa, name):
    qa.cmd('snap', path=str(OUT / f'{name}.png'))


def snap_island(qa, name):
    time.sleep(.4)  # past the island's entrance animation
    qa.cmd('snap', path=str(OUT / f'{name}.png'), target=CHAT_BUTTON, margin=1500)


def press(qa, target, times_opened):
    qa.wait(f'bool(drv.find(**{target!r}))', timeout=10)
    if target is CHAT_BUTTON:
        warp(qa, target)
    qa.click(**target)
    qa.wait("len(__import__('mixar.modules.game_engine.core.api_preview', fromlist=['x'])._qa_opened) "
            f'== {times_opened}', timeout=60)


def switch_tab(qa, name):
    qa.eval(f'result = list(bpy.ops.mixie_chat.switch_scene_tab(scene_name={name!r}))')
    qa.wait(f'drv.main_window().scene.name == {name!r}', timeout=5)


def run(qa):
    OUT.mkdir(parents=True, exist_ok=True)
    qa.cmd('reset_state')
    qa.eval(SETUP)
    try:
        qa.eval('result = str(bpy.ops.mixar.bubble_minimise())')
        early = turn(qa, build=True)
        assert early == [0, 0], ('shown while the turn ran', early)
        assert (count(qa, NOTICES), count(qa, TOAST)) == (1, 1)
        assert served_title(qa) == TITLE and opened(qa) == []
        qa.wait(f'bool(drv.find(**{TOAST_BUTTON!r}))', timeout=10)
        snap(qa, '01-toast-over-the-collapsed-island')

        # The toast, with another tab open.
        qa.eval("result = list(bpy.ops.mixie_chat.new_scene_tab(name='QA_Other'))")
        qa.wait("drv.main_window().scene.name == 'QA_Other'", timeout=5)
        press(qa, TOAST_BUTTON, 1)
        assert qa.eval('result = drv.main_window().scene.name') == 'QA_Other', 'the tab was switched'
        served = qa.eval('from mixar.modules.game_engine.core import build, preview_server\n'
                         "result = [preview_server.current().url in %r, "
                         "build.current(bpy.data.scenes['QA_Other']) is None]" % opened(qa)[0])
        assert served == [True, True], served
        qa.wait(f'not drv.find(**{TOAST_BUTTON!r})', timeout=5)
        snap(qa, '02-pressed-from-another-tab')

        # The chat's button, back on its own tab.
        open_pill(qa)
        assert not qa.find(**CHAT_BUTTON)['total'], 'the other tab has its own chat'
        switch_tab(qa, 'QA_Game')
        qa.wait(f'bool(drv.find(**{CHAT_BUTTON!r}))', timeout=10)
        snap_island(qa, '03-chat-button')
        press(qa, CHAT_BUTTON, 2)
        open_pill(qa)  # collapses first, then opens
        qa.wait(f'bool(drv.find(**{CHAT_BUTTON!r}))', timeout=10)
        snap_island(qa, '04-after-the-island-reopened')
        press(qa, CHAT_BUTTON, 3)

        # A turn that built nothing.
        qa.eval("bpy.data.scenes['QA_Game'].mixie_chat_messages.clear(); result = True")
        assert turn(qa, build=False) == [0, 0]
        assert (count(qa, NOTICES), count(qa, TOAST)) == (0, 0)
        snap(qa, '05-nothing-built-nothing-shown')
        return {'opened': len(opened(qa)), 'agent_backend_calls': 0}
    finally:
        qa.eval('from mixar.modules.game_engine.core import agent_api, api_preview\n'
                'api_preview._open_url = api_preview._qa_open_url\nresult = agent_api.stop_preview()')


if __name__ == '__main__':
    run_scenario('game_engine_play_cta_e2e', run)
