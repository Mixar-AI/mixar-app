# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Replay shared membership with a real View3D and draw each observer after the walk."""

import os
from pathlib import Path
import sys
import traceback

import bpy

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'undo_isolation'))
import undo_lab_shared_collection as lab


def replay(case):
    with lab.context():
        expected = lab.walk_or_dependency(case)
    for name in lab.observers():
        lab.show_observer(expected, name)
        yield
        with lab.context():
            assert bpy.context.scene.name == name
            graph = bpy.context.evaluated_depsgraph_get()
            assert lab.names(graph.objects) == sorted(expected[name]['objects'])
            path = Path(os.environ['MIXAR_UNDO_LAB_OUT']) / (name.lower() + '.png')
            assert bpy.ops.screen.screenshot(filepath=str(path)) == {'FINISHED'}
            assert path.stat().st_size > 0


def start():
    assert not bpy.app.background
    bpy.context.preferences.view.show_splash = False
    bpy.context.preferences.view.use_save_prompt = False
    bpy.app.use_userpref_skip_save_on_exit = True
    case = sys.argv[-1] if '--' in sys.argv else 'churn'
    steps = replay(case)

    def tick():
        try:
            next(steps)
            return 0.5
        except StopIteration:
            print('SHARED_OK', case, flush=True)
        except Exception:
            traceback.print_exc()
        bpy.ops.wm.quit_blender()
        return None

    bpy.app.timers.register(tick, first_interval=2.0)


if __name__ == '__main__':
    start()
