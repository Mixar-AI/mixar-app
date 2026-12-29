#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""A scene becomes a walking game, and the character walks straight to the goal.

No sign-in, no backend and no generation: a small scene, the agent's own
functions, and a hidden browser. Needs Chrome, Edge, Chromium or Brave on the
machine; without one the walking part is SKIPPED by name, which is not a pass.

    QA_HARNESS=/path/to/mixar-qa-harness QA_PORT=4777 \
        QA_SCENARIO_OUT=/tmp/game-engine-walk-qa python3 tests/qa/game_engine_walk_e2e.py

Proves, in the real app: setup_character sizes a capsule to an unevenly scaled
object; a flat volume (zero thick) is a marker and still fires; a hazard hung
on a moving part is written under its parent; the built character walks
straight from the first step with forward held (it swerved while the view
glided in from the title), loses one life to the pad it crosses and none to
the hazard beside its path, and wins at the goal.
"""
import base64
import json
import os
from pathlib import Path
import sys
import time

sys.path.insert(0, str(Path(os.environ['QA_HARNESS']) / 'scenarios'))
from lib import QA  # noqa: E402

OUT = Path(os.environ.get('QA_SCENARIO_OUT', '/tmp/game-engine-walk-qa'))
API = "from mixar.modules.game_engine.core import agent_api as game\n"
PLAYTEST_TIMEOUT = 180
# How far off its line the character may end, in metres. It was 2.2 m before controls stopped following the glide.
STRAIGHT = 0.1

# The hero faces -Y, Blender's front, and is scaled unevenly on purpose. The saw stands 3 m to its left.
FIXTURE = """
import bpy
win = drv.main_window()
scene = win.scene
for obj in list(scene.objects):
    bpy.data.objects.remove(obj, do_unlink=True)
scene.pop('mixar_game', None)
with bpy.context.temp_override(window=win):
    bpy.ops.mesh.primitive_plane_add(size=200)
    bpy.context.object.name = 'QA_Floor'
    bpy.ops.mesh.primitive_cylinder_add(radius=0.5, depth=1, location=(0, 0, 0.9))
    hero = bpy.context.object
    hero.name = 'QA_Hero'
    hero.scale = (0.6, 0.6, 1.8)
    bpy.ops.mesh.primitive_cube_add(size=1, location=(3, -6, 0.5))
    bpy.context.object.name = 'QA_Saw'
    bpy.ops.object.light_add(type='SUN', rotation=(0.7, 0.2, 0))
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


def snap(qa, name):
    qa.cmd('snap', path=str(OUT / f'{name}.png'))


def call(qa, expression):
    """One agent function; it has to answer ``ok``."""
    answer = qa.eval(f"{API}result = {expression}")
    assert answer['ok'], (expression, answer)
    return answer


def walk(qa, verdict):
    """Forward held from the first step, in a hidden browser. False when there is none."""
    steps = "[{'set': {'move_y': 1}, 'seconds': 3}, {'set': {'move_y': 1, 'run': 1}, 'seconds': 4}]"
    started = call(qa, f"game.start_playtest({steps}, browser='headless')")
    deadline, status = time.monotonic() + PLAYTEST_TIMEOUT, {}
    while time.monotonic() < deadline:
        status = qa.eval(f"{API}result = game.playtest_status({started['playtest_id']!r})")
        if status.get('status') in ('done', 'failed'):
            break
        time.sleep(1)
    if status.get('status') == 'failed' and 'No Chrome' in str(status.get('error')):
        verdict['skipped'].append('walking: no Chrome, Edge, Chromium or Brave on this machine')
        return False
    assert status.get('status') == 'done', status
    result = status['result']
    verdict['playtest'] = {key: result.get(key) for key in ('summary', 'errors', 'state', 'stopped')}
    for frame in result.get('frames') or []:
        shot = call(qa, f"game.playtest_frame({started['playtest_id']!r}, {frame['name']!r})")
        suffix = shot['mime'].split('/')[-1]
        (OUT / f"game-{frame['name']}.{suffix}").write_bytes(base64.b64decode(shot['base64']))

    assert not result['errors'], result['errors']
    views = [sample['entities']['QA_Hero'] for sample in result['samples'] if 'QA_Hero' in sample['entities']]
    # glTF space: Blender's -Y is +z, and x is the way off the line.
    drift = max(abs(view['position'][0]) for view in views)
    forward = views[-1]['position'][2] - views[0]['position'][2]
    assert forward > 10 and drift < STRAIGHT, (forward, drift)
    entered = [event['entity'] for event in result['events'] if event.get('event') == 'trigger_enter']
    assert 'QA_Lava' in entered, entered
    assert 'QA_Teeth' not in entered, entered
    final = result['final']
    assert final['state'] == 'won' and final['vars']['health'] == 2, (final['state'], final['vars'])
    verdict['steps'].append(f'the hero walked {forward:.1f} m, at most {drift:.3f} m off its line, '
                            'lost one life to the flat pad, none to the saw, and won')
    return True


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    qa = QA(port=int(os.environ.get('QA_PORT', '4777')))
    verdict = {'passed': False, 'steps': [], 'skipped': []}
    try:
        qa.cmd('reset_state')
        names = qa.eval(FIXTURE)
        assert names == ['QA_Floor', 'QA_Hero', 'QA_Saw', 'Sun'], names

        hero = call(qa, "game.setup_character('QA_Hero')")
        assert abs(hero['height'] - 1.8) < 0.01 and abs(hero['radius'] - 0.3) < 0.01, hero
        world = call(qa, "game.setup_world()")
        assert world['objects'] == ['QA_Floor', 'QA_Saw'], world
        # Zero thick: the engine gives every volume some thickness.
        call(qa, "game.add_marker('hazard', 'QA_Lava', [0, -5, 0], size=[3, 1.2, 0], damage=1)")
        call(qa, "game.add_marker('hazard', 'QA_Teeth', [3, -6, 1.2], size=[1.2, 1.2, 0.6], damage=1)")
        qa.eval("import bpy\nteeth, saw = bpy.data.objects['QA_Teeth'], bpy.data.objects['QA_Saw']\n"
                "teeth.parent = saw\nteeth.matrix_parent_inverse = saw.matrix_world.inverted()\nresult = True")
        call(qa, "game.add_marker('goal', 'QA_Exit', [0, -18, 1], size=[6, 1, 2])")
        call(qa, "game.set_entities([{'object': 'QA_Hero', 'components': "
                 "{'health': {'max': 3, 'on_zero': [{'do': 'respawn'}]}}}])")
        call(qa, "game.configure_game({'title': 'QA Walk', 'rules': {'mode': 'reach_goal'}})")
        checked = call(qa, "game.validate_game()")
        assert checked['ready'], checked
        snap(qa, '00-set-up')

        built = call(qa, "game.build_game()")
        entities = {entity['id']: entity for entity in qa.eval(MANIFEST)['entities']}
        assert entities['QA_Teeth'].get('parent') == 'QA_Saw', entities['QA_Teeth']
        assert entities['QA_Hero']['components']['character']['height'] == hero['height'], entities['QA_Hero']
        verdict['build'] = {key: built.get(key) for key in ('files', 'bytes', 'entities', 'warnings')}
        verdict['steps'].append('hero, floor, flat pad, carried hazard and goal set up; the game is valid and built')

        verdict['passed'] = walk(qa, verdict)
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
