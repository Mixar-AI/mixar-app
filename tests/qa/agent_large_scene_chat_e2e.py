# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""One real agent turn in a scene with 5,000 objects, with the longest pause.

Needs a signed-in app whose account can pay for a small turn. The message is
sent with the account as it is. A timer on the main thread measures the pauses.
"""
import json, os, sys, time
from pathlib import Path
sys.path.insert(0, str(Path(os.environ['QA_HARNESS']) / 'scenarios'))
from lib import run_scenario

MAX_PAUSE_MS = 500

SETUP = """
import bpy, time
scene = bpy.context.scene
mesh = bpy.data.meshes.new('QA mesh')
mesh.from_pydata([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [], [(0, 1, 2)])
for i in range(5000):
    ob = bpy.data.objects.new(f'QA {i:05d}', mesh)
    ob.location = (3 * (i % 80), 3 * (i // 80) + 8, 0)
    ob.scale = (.4, .4, .4)
    scene.collection.objects.link(ob)
ns = bpy.app.driver_namespace
ns['qa_gaps'] = []
ns['qa_last'] = time.perf_counter()
def tick():
    now = time.perf_counter()
    ns['qa_gaps'].append(now - ns['qa_last'])
    ns['qa_last'] = now
    return .02
ns['qa_tick'] = tick
bpy.app.timers.register(tick)
result = len(scene.objects)
"""


def run(qa):
    out = Path(os.environ['QA_SCENARIO_OUT'])
    out.mkdir(parents=True, exist_ok=True)
    deadline = time.monotonic() + 60
    while (state := qa.status()).get('state') != 'IDLE':
        assert time.monotonic() < deadline, state
        time.sleep(1)
    count = qa.eval(SETUP)
    time.sleep(3)
    idle = qa.eval("import bpy; g=bpy.app.driver_namespace['qa_gaps']; result=max(g[5:]); g.clear()")
    began = time.monotonic()
    qa.chat_send('Add one red sphere named QA Agent Ball at the world origin, '
                 'radius 1 metre. Nothing else.', access='off')
    turn = qa.wait_turn(timeout=300)
    seconds = time.monotonic() - began
    data = qa.eval("""
import bpy
g = sorted(bpy.app.driver_namespace['qa_gaps'], reverse=True)
bpy.app.timers.unregister(bpy.app.driver_namespace['qa_tick'])
ball = [o.name for o in bpy.data.objects if 'Agent Ball' in o.name]
result = {'gaps_ms': [round(1000 * v) for v in g[:8]], 'ticks': len(g), 'ball': ball,
          'objects': len(bpy.context.scene.objects)}
""")
    qa.snap(str(out / 'after.png'))
    result = {'before': count, 'idle_max_ms': round(1000 * idle),
              'turn_seconds': round(seconds, 1), 'reply': turn.get('last_agent_text'), **data}
    (out / 'chat.json').write_text(json.dumps(result, indent=1, default=str))
    assert data['ball'] and data['objects'] == count + 1, result
    assert data['gaps_ms'][0] <= MAX_PAUSE_MS, result
    return result


if __name__ == '__main__':
    run_scenario('agent_large_scene_chat', run)
