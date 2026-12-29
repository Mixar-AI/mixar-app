#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""A scene becomes a shooting gallery: nobody to drive or walk, the mouse aims, the clock ends it.

No sign-in, no backend and no generation: a small scene, the agent's own
functions, and a hidden browser. Needs Chrome, Edge, Chromium or Brave on the
machine; without one the shooting part is SKIPPED by name, which is not a pass.

    QA_HARNESS=/path/to/mixar-qa-harness QA_PORT=4777 \
        QA_SCENARIO_OUT=/tmp/game-engine-gallery-qa python3 tests/qa/game_engine_shooting_gallery_e2e.py

Proves, in the real app: a game with no player is refused until it says
`"player": false`, and the refusal names that way out; with it, a fixed camera
and `"pointer": "aim"` the game is valid and builds with no player in its
manifest; a shot aimed at a target that a Blender action slides scores, so does
one at a target a `mover` carries, a shot at the sky does not; and when the
time is up the game ends as won on "Time's up" with the score kept as the best.
"""
import base64
import json
import os
from pathlib import Path
import sys
import time

sys.path.insert(0, str(Path(os.environ['QA_HARNESS']) / 'scenarios'))
from lib import QA  # noqa: E402

OUT = Path(os.environ.get('QA_SCENARIO_OUT', '/tmp/game-engine-gallery-qa'))
API = "from mixar.modules.game_engine.core import agent_api as game\n"
PLAYTEST_TIMEOUT = 180
SECONDS = 8

# The stall faces +Y; the camera stands 9 m in front of it and looks back along -Y.
FIXTURE = """
import bpy, math
win = drv.main_window()
scene = win.scene
for obj in list(scene.objects):
    bpy.data.objects.remove(obj, do_unlink=True)
scene.pop('mixar_game', None)

def box(name, location, scale):
    bpy.ops.mesh.primitive_cube_add(size=1, location=location)
    made = bpy.context.object
    made.name, made.scale = name, scale
    return made

with bpy.context.temp_override(window=win):
    bpy.ops.mesh.primitive_plane_add(size=30)
    bpy.context.object.name = 'QA_Floor'
    box('QA_Backdrop', (0, -1.2, 2.0), (12, 0.3, 4.0))
    box('QA_Counter', (0, 1.0, 0.45), (10, 0.8, 0.9))
    for index, x in enumerate((-3, 0, 3), start=1):
        duck = box(f'QA_Duck_{index}', (x, 0, 1.4), (0.7, 0.3, 0.6))
        duck.keyframe_insert('location', frame=1)
        duck.location.x = x + 1.5
        duck.keyframe_insert('location', frame=36)
        duck.location.x = x
        duck.keyframe_insert('location', frame=72)
        duck.animation_data.action.name = f'QA_Duck_{index}_Slide'
    for index, x in enumerate((-3, 0, 3), start=4):
        box(f'QA_Duck_{index}', (x, 0, 2.4), (0.7, 0.3, 0.6))
    bpy.ops.object.camera_add(location=(0, 9, 1.9), rotation=(math.radians(90), 0, math.radians(180)))
    bpy.context.object.name = 'QA_Camera'
    scene.camera = bpy.context.object
    bpy.ops.object.light_add(type='SUN', location=(2, 6, 8))
    scene.frame_start, scene.frame_end = 1, 72
    bpy.context.view_layer.update()
result = sorted(o.name for o in scene.objects)
"""

MANIFEST = API + """
from mixar.modules.game_engine.core import build
import json, os
info = build.current(drv.main_window().scene)
with open(os.path.join(info.folder, 'game.json'), encoding='utf-8') as handle:
    result = json.load(handle)
"""

# The recipe of the `workflow` guide, with a count of shots so a miss shows.
SCRIPT = """
import { System, registerSystem } from 'mixar';

class Gallery extends System {
	static id = 'gallery';
	down = [];
	fixedUpdate() {
		const { game } = this;
		const now = game.time.elapsed;
		for (const { target, at } of this.down) if (at <= now) target.setActive(true);
		this.down = this.down.filter(({ at }) => at > now);
		if (!game.input.pressed('fire')) return;
		game.vars.add('shots', 1);
		const hit = game.camera?.pick({ tag: 'target' });
		if (!hit) return;
		game.vars.add('score', 1);
		hit.entity.setActive(false);
		this.down.push({ target: hit.entity, at: now + 1.5 });
	}
}

export default () => registerSystem(Gallery);
"""

GAME = {
    'title': 'QA Duck Stall', 'player': False,
    'camera': {'mode': 'fixed', 'node': 'QA_Camera'},
    'input': {'pointer': 'aim'},
    'rules': {'mode': 'free', 'time_limit': SECONDS, 'on_time_up': 'win'},
    'hud': {'score': {'label': 'Ducks'}, 'timer': True, 'vars': {'best_score': 'Best'}},
}
TARGETS = (
    [{'object': f'QA_Duck_{index}', 'tags': ['target'],
      'components': {'animation': {'clip': f'QA_Duck_{index}_Slide'}}} for index in (1, 2, 3)]
    + [{'object': f'QA_Duck_{index}', 'tags': ['target'],
        'components': {'mover': {'to': [-1.5, 0, 0], 'speed': 1.5}}} for index in (4, 5, 6)])
# A slid duck, a carried duck, the sky, another slid duck, then the rest of the time.
SHOTS = ['QA_Duck_1', 'QA_Duck_5', [0.95, 0.95], 'QA_Duck_2']


def snap(qa, name):
    qa.cmd('snap', path=str(OUT / f'{name}.png'))


def call(qa, expression):
    """One agent function; it has to answer ``ok``."""
    answer = qa.eval(f"{API}result = {expression}")
    assert answer['ok'], (expression, answer)
    return answer


def shoot(qa, verdict):
    """Four shots and the clock, in a hidden browser. False when there is none."""
    steps = []
    for index, aim in enumerate(SHOTS):
        last = index == len(SHOTS) - 1
        steps += [{'aim': aim, 'set': {'fire': 1}, 'seconds': 0.2},
                  {'set': {'fire': 0}, 'seconds': SECONDS if last else 0.4}]
    started = call(qa, f"game.start_playtest({steps!r}, capture='steps', browser='headless')")
    deadline, status = time.monotonic() + PLAYTEST_TIMEOUT, {}
    while time.monotonic() < deadline:
        status = qa.eval(f"{API}result = game.playtest_status({started['playtest_id']!r})")
        if status.get('status') in ('done', 'failed'):
            break
        time.sleep(1)
    if status.get('status') == 'failed' and 'No Chrome' in str(status.get('error')):
        verdict['skipped'].append('shooting: no Chrome, Edge, Chromium or Brave on this machine')
        return False
    assert status.get('status') == 'done', status
    result = status['result']
    verdict['playtest'] = {key: result.get(key) for key in ('summary', 'errors', 'aims')}
    for frame in result.get('frames') or []:
        shot = call(qa, f"game.playtest_frame({started['playtest_id']!r}, {frame['name']!r})")
        suffix = shot['mime'].split('/')[-1]
        (OUT / f"game-{frame['name']}.{suffix}").write_bytes(base64.b64decode(shot['base64']))

    assert not result['errors'], result['errors']
    under = [aim.get('under') for aim in result['aims']]
    assert under == ['QA_Duck_1', 'QA_Duck_5', None, 'QA_Duck_2'], result['aims']
    final = result['final']
    assert final['player'] is None, final['player']
    assert final['state'] == 'won', final['state']
    assert final['vars']['shots'] == 4 and final['vars']['score'] == 3, final['vars']
    assert final['vars']['best_score'] == 3, final['vars']
    ends = [event for event in result['events'] if event.get('event') == 'state' and event.get('state') == 'won']
    assert ends and ends[-1].get('reason') == 'time' and ends[-1].get('message') == "Time's up", result['events']
    verdict['steps'].append(f"four shots: three ducks hit, the sky missed; the game ended on \"Time's up\" "
                            f"after {SECONDS} s as won, with 3 as the best score")
    return True


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    qa = QA(port=int(os.environ.get('QA_PORT', '4777')))
    verdict = {'passed': False, 'steps': [], 'skipped': []}
    try:
        qa.cmd('reset_state')
        names = qa.eval(FIXTURE)
        assert names == sorted(['QA_Backdrop', 'QA_Camera', 'QA_Counter', 'QA_Floor', 'Sun']
                               + [f'QA_Duck_{index}' for index in range(1, 7)]), names

        refused = call(qa, "game.validate_game()")
        assert not refused['ready'] and any('"player": false' in error for error in refused['errors']), refused
        verdict['steps'].append('with no player and nothing said, the game is refused and told about "player": false')

        call(qa, f"game.configure_game({GAME!r})")
        call(qa, f"game.write_script('gallery', {SCRIPT!r})")
        call(qa, f"game.set_entities({TARGETS!r})")
        call(qa, "game.setup_world()")
        checked = call(qa, "game.validate_game()")
        assert checked['ready'] and not checked['errors'], checked
        snap(qa, '00-set-up')

        built = call(qa, "game.build_game()")
        manifest = qa.eval(MANIFEST)
        assert manifest['player'] is None and manifest['input']['pointer'] == 'aim', (
            manifest['player'], manifest['input'])
        assert manifest['rules']['on_time_up'] == 'win', manifest['rules']
        entities = {entity['id']: entity for entity in manifest['entities']}
        assert entities['QA_Duck_1']['components']['animation']['clip'] == 'QA_Duck_1_Slide', entities['QA_Duck_1']
        assert entities['QA_Duck_5']['tags'] == ['target'], entities['QA_Duck_5']
        verdict['build'] = {key: built.get(key) for key in ('files', 'bytes', 'entities', 'warnings')}
        verdict['steps'].append('six targets, a fixed camera and a mouse that aims; valid, and built with no player')

        verdict['passed'] = shoot(qa, verdict)
    except Exception as exc:
        verdict['error'] = str(exc)
        snap(qa, '99-failure')
        raise
    finally:
        try:
            qa.eval(f"{API}result = game.stop_preview()")
        except Exception:  # the verdict matters more
            pass
        (OUT / 'verdict.json').write_text(json.dumps(verdict, indent=2))
    print(json.dumps(verdict, indent=2))
    if not verdict['passed']:
        print('SKIPPED: ' + '; '.join(verdict['skipped']))
        return 77
    return 0


if __name__ == '__main__':
    sys.exit(main())
