# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Launch a Windows Vulkan build twice with a fresh profile and verify cache reuse."""

import json
import subprocess
import sys
import time

from large_scene.run import flags
from qa_child import owned
from windows_qa import binary, evidence, profile, tail

PROBE = """
import bpy, gpu, time
assert gpu.platform.backend_type_get() == 'VULKAN'
assert getattr(__import__('sys'), 'large_scene_mode', None) == 'mixar'
bpy.context.preferences.view.show_splash = False
def done():
    print("QA_VIEWPORT_READY", time.perf_counter(), flush=True)
    bpy.types.SpaceView3D.draw_handler_remove(handle, 'WINDOW')
    bpy.ops.wm.quit_blender()
def drawn():
    if not bpy.app.timers.is_registered(done):
        bpy.app.timers.register(done, first_interval=0.25)
handle = bpy.types.SpaceView3D.draw_handler_add(drawn, (), 'WINDOW', 'POST_PIXEL')
"""


def check(exe, root):
    env = profile(root)
    home = root / 'fresh'
    roaming = home / 'AppData/Roaming'
    roaming.mkdir(parents=True)
    local = home / 'AppData/Local'
    assert not local.exists()
    env.update(USERPROFILE=str(home), HOME=str(home), APPDATA=str(roaming),
               LOCALAPPDATA=str(local), MIXAR_STALL_THRESHOLD_MS='5')
    cache = local / 'Mixar/Mixar/Cache/vk-pipeline-cache/static.bin'
    command = [exe, *flags(), '--gpu-backend', 'vulkan', '-p', '55', '120', '1280', '800',
               '--log', 'gpu.vulkan', '--log-level', 'info', '--python-expr', PROBE]
    results = {}
    for label in ('first', 'repeat'):
        log = root / (label + '.log')
        env['MIXAR_STALL_LOG'] = str(root / (label + '-stalls.jsonl'))
        start = time.perf_counter()
        with log.open('wb') as stream, owned(
                command, env=env, stdout=stream, stderr=subprocess.STDOUT) as app:
            status = app.wait(timeout=120)
        raw = log.read_text(encoding='utf8', errors='replace')
        assert status == 0 and 'QA_VIEWPORT_READY ' in raw, tail(log)
        ready = float(raw.split('QA_VIEWPORT_READY ')[-1].split()[0])
        results[label] = {
            'ready_ms': round(1000 * (ready - start)),
            'cache_bytes': cache.stat().st_size if cache.is_file() else 0,
            'loaded': f'Initialize static pipeline cache from disk [{cache}]' in raw,
        }
    print(results, flush=True)
    (root / 'results.json').write_text(json.dumps(results, indent=2), encoding='utf8')
    assert results['first']['cache_bytes'] > 0 and not results['first']['loaded'], results
    assert results['repeat']['loaded'], results
    return results


def run(qa):
    if sys.platform != 'win32':
        from common import NotApplicable
        raise NotApplicable('Requires Windows and Vulkan')
    if qa.eval("import gpu; result = gpu.platform.backend_type_get()") != 'VULKAN':
        from common import NotApplicable
        raise NotApplicable('Requires Vulkan')
    return check(binary(), evidence('vulkan-cache'))


if __name__ == '__main__':
    check(sys.argv[1] if len(sys.argv) > 1 else binary(), evidence('vulkan-cache'))
