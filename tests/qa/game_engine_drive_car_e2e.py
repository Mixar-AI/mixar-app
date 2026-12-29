#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""A scene becomes a driving game, and the car in it drives.

No sign-in, no backend and no generation: a small scene, the agent's own
functions, and a hidden browser. Needs Chrome, Edge, Chromium or Brave on the
machine; without one the driving part is SKIPPED by name, which is not a pass.

    QA_HARNESS=/path/to/mixar-qa-harness QA_PORT=4777 \
        QA_SCENARIO_OUT=/tmp/game-engine-qa python3 tests/qa/game_engine_drive_car_e2e.py

Proves, in the real app: setup_vehicle finds four wheel objects under a body;
setup_world, add_marker and configure_game make a valid game; build_game
exports it through the shared lane into a complete folder whose GLB holds every
node the manifest names; the scene is left as it was; the built car drives nose
first, stays upright and takes the coin; the Export menu offers the game.
"""
import base64
import json
import os
from pathlib import Path
import sys
import time

sys.path.insert(0, str(Path(os.environ['QA_HARNESS']) / 'scenarios'))
from lib import QA  # noqa: E402

OUT = Path(os.environ.get('QA_SCENARIO_OUT', '/tmp/game-engine-qa'))
API = "from mixar.modules.game_engine.core import agent_api as game\n"
PLAYTEST_TIMEOUT = 180

# The car faces -Y, Blender's front. Its wheels have names that say nothing, so they are found by shape.
FIXTURE = """
import bpy, math
win = drv.main_window()
scene = win.scene
for obj in list(scene.objects):
    bpy.data.objects.remove(obj, do_unlink=True)
scene.pop('mixar_game', None)

def paint(obj, color):
    mat = bpy.data.materials.new(obj.name)
    node = next(n for n in mat.node_tree.nodes if n.type == 'BSDF_PRINCIPLED')
    node.inputs['Base Color'].default_value = (*color, 1)
    obj.data.materials.append(mat)

with bpy.context.temp_override(window=win):
    bpy.ops.mesh.primitive_plane_add(size=400)
    ground = bpy.context.object
    ground.name = 'QA_Ground'
    paint(ground, (0.25, 0.35, 0.2))
    bpy.ops.mesh.primitive_cube_add(size=1, location=(0, 0, 0.75))
    car = bpy.context.object
    car.name = 'QA_Car'
    car.scale = (1.8, 4.2, 0.8)
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
    paint(car, (0.8, 0.1, 0.05))
    for index, (x, y) in enumerate(((0.85, -1.3), (-0.85, -1.3), (0.85, 1.3), (-0.85, 1.3))):
        bpy.ops.mesh.primitive_cylinder_add(radius=0.33, depth=0.24, location=(x, y, 0.33),
                                            rotation=(0, math.pi / 2, 0))
        wheel = bpy.context.object
        wheel.name = f'QA_Cylinder_{index}'
        paint(wheel, (0.02, 0.02, 0.02))
        wheel.parent = car
        wheel.matrix_parent_inverse = car.matrix_world.inverted()
    bpy.ops.object.light_add(type='SUN', rotation=(0.7, 0.2, 0))
    bpy.context.view_layer.update()
result = sorted(o.name for o in scene.objects)
"""

BUILD = API + """
from mixar.modules.game_engine.core import build
import json, os, struct
scene = drv.main_window().scene
state = lambda: {o.name: [round(v, 4) for row in o.matrix_world for v in row] for o in scene.objects}
before = state()
answer = game.build_game()
info = build.current(scene)
result = {'answer': answer, 'untouched': before == state(), 'scenes': len(bpy.data.scenes)}
if info is not None:
    with open(os.path.join(info.folder, 'game.json'), encoding='utf-8') as handle:
        result['manifest'] = json.load(handle)
    with open(os.path.join(info.folder, result['manifest']['scene']), 'rb') as handle:
        size = struct.unpack('<4sIIII', handle.read(20))[3]
        gltf = json.loads(handle.read(size))
    result['nodes'] = [node.get('name') for node in gltf['nodes']]
    result['listed'] = sorted(name for name, _size, _sha in info.files)
    result['missing'] = [name for name in result['listed'] if not os.path.isfile(os.path.join(info.folder, name))]
"""


def snap(qa, name):
    qa.cmd('snap', path=str(OUT / f'{name}.png'))


def call(qa, expression):
    """One agent function; it has to answer ``ok``."""
    answer = qa.eval(f"{API}result = {expression}")
    assert answer['ok'], (expression, answer)
    return answer


def drive(qa, verdict):
    """Full throttle for three seconds in a hidden browser. False when there is none."""
    started = call(qa, "game.start_playtest([{'set': {'throttle': 1}, 'seconds': 3}], browser='headless')")
    deadline, status = time.monotonic() + PLAYTEST_TIMEOUT, {}
    while time.monotonic() < deadline:
        status = qa.eval(f"{API}result = game.playtest_status({started['playtest_id']!r})")
        if status.get('status') in ('done', 'failed'):
            break
        time.sleep(1)
    if status.get('status') == 'failed' and 'No Chrome' in str(status.get('error')):
        verdict['skipped'].append('driving: no Chrome, Edge, Chromium or Brave on this machine')
        return False
    assert status.get('status') == 'done', status
    result = status['result']
    verdict['playtest'] = {key: result.get(key) for key in ('summary', 'errors', 'state', 'stopped')}
    for frame in result.get('frames') or []:
        shot = call(qa, f"game.playtest_frame({started['playtest_id']!r}, {frame['name']!r})")
        suffix = shot['mime'].split('/')[-1]
        (OUT / f"game-{frame['name']}.{suffix}").write_bytes(base64.b64decode(shot['base64']))

    assert not result['errors'], result['errors']
    views = [sample['entities']['QA_Car'] for sample in result['samples'] if 'QA_Car' in sample['entities']]
    first, last = views[0]['position'], views[-1]['position']
    # glTF space: Blender's -Y is +z.
    forward, sideways = last[2] - first[2], abs(last[0] - first[0])
    assert forward > 5 and sideways < 3, (first, last)
    assert not any('upside down' in line or 'tilted' in line for line in result['summary']), result['summary']
    assert any(event.get('event') == 'collected' for event in result['events']), result['events']
    verdict['steps'].append(f'the car drove {forward:.1f} m nose first, upright, and took the coin')
    return True


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    qa = QA(port=int(os.environ.get('QA_PORT', '4777')))
    verdict = {'passed': False, 'steps': [], 'skipped': []}
    try:
        qa.cmd('reset_state')
        names = qa.eval(FIXTURE)
        assert len(names) == 7, names
        snap(qa, '00-scene')

        car = call(qa, "game.setup_vehicle('QA_Car', front='-Y', preset='sport')")
        assert car['method'] == 'children' and len(set(car['wheels'].values())) == 4, car
        assert abs(car['wheel_radius'] - 0.33) < 0.01 and abs(car['wheelbase'] - 2.6) < 0.02, car
        # The front left wheel is at -Y (ahead) and +X (the driver's left).
        assert car['wheels']['fl'] == 'QA_Cylinder_0', car
        world = call(qa, "game.setup_world()")
        assert world['objects'] == ['QA_Ground'], world
        call(qa, "game.add_marker('collectible', 'QA_Coin', [0, -12, 0.8], value=5)")
        call(qa, "game.configure_game({'title': 'QA Drive', 'rules': {'mode': 'free'}})")
        checked = call(qa, "game.validate_game()")
        assert checked['ready'], checked
        verdict['steps'].append('car, ground, coin and rules set up; the game is valid')
        snap(qa, '01-set-up')

        built = qa.eval(BUILD)
        assert built['answer']['ok'], built
        assert built['untouched'], 'the build moved something in the scene'
        assert not built['missing'] and 'index.html' in built['listed'], built['listed']
        manifest = built['manifest']
        entities = {entity['id']: entity for entity in manifest['entities']}
        assert set(entities) == {'QA_Car', 'QA_Ground', 'QA_Coin'}, entities
        assert manifest['title'] == 'QA Drive' and manifest['player'] == 'QA_Car', manifest
        wheels = entities['QA_Car']['components']['vehicle']['wheels']
        assert {'QA_Car', 'QA_Ground', *wheels.values()} <= set(built['nodes']), built['nodes']
        position = entities['QA_Coin']['transform']['position']
        assert all(abs(a - b) < 1e-3 for a, b in zip(position, (0, 0.8, 12))), position
        verdict['build'] = {key: built['answer'].get(key) for key in ('files', 'bytes', 'entities', 'warnings')}
        verdict['steps'].append('the build is complete and its GLB holds every node the manifest names')

        status = call(qa, "game.game_status()")
        assert status['build'] and status['build']['stale'] is False, status['build']
        call(qa, "game.configure_game({'title': 'QA Drive 2'})")
        assert call(qa, "game.game_status()")['build']['stale'] is True
        verdict['steps'].append('a change makes the build stale')

        drove = drive(qa, verdict)

        qa.click(text='Export', region_type='HEADER')
        qa.wait("bool(drv.find(op='MIXAR_OT_game_play'))", timeout=10)
        snap(qa, '02-export-menu')
        qa.cmd('press', key='ESC')
        verdict['steps'].append('the Export menu offers the game')
        verdict['passed'] = drove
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
