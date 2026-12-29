# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""GUI replay in a fresh QA profile. Check the revision inside the published autosave."""

import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(os.environ["QA_HARNESS"]) / "scenarios"))
from lib import run_scenario


START = """
import os, time, bpy
from mixar.modules.session_recovery.runtime import native_autosave_path
assert os.environ.get('MIXAR_QA') == '1' and not bpy.data.filepath
wm = bpy.context.window_manager
with bpy.context.temp_override(window=drv.main_window()):
    obj = bpy.data.objects.new('RetryWitness', None)
    bpy.context.scene.collection.objects.link(obj)
    for i in range(5):
        obj.location.x = i
        assert bpy.ops.ed.undo_push(message='Revision %d' % i) == {'FINISHED'}
    for _ in range(3):
        assert bpy.ops.ed.undo() == {'FINISHED'}
    assert bpy.data.objects['RetryWitness'].location.x == 1
    drv.retry_path = native_autosave_path()
    drv.retry_stamp = os.stat(drv.retry_path).st_mtime_ns if os.path.isfile(drv.retry_path) else -1
    # Hold an independent snapshot until after the operator returns. Completion
    # of the worker alone does not release the ticket.
    drv.retry_ticket = wm.mixar_snapshot_start(drv.retry_path + '.qa.part', turn=True)
    assert drv.retry_ticket > 0
    try:
        assert bpy.ops.wm.save_auto_save(wait=False) == {'CANCELLED'}
        drv.retry_begin = time.monotonic()
    finally:
        wm.mixar_snapshot_finish(drv.retry_ticket, filed=False)
result = True
"""

CHECK = """
import time
elapsed = time.monotonic() - drv.retry_begin
with bpy.data.libraries.load(drv.retry_path, link=False) as (src, dst):
    assert 'RetryWitness' in src.objects
    dst.objects = ['RetryWitness']
obj = dst.objects[0]
try:
    assert obj.location.x == 1 and elapsed < 5, (obj.location.x, elapsed)
finally:
    bpy.data.objects.remove(obj)
result = {'seconds': elapsed}
"""


def run(qa):
    qa.step("Undo three revisions and request autosave during capture", qa.eval, START)
    qa.wait("__import__('os').path.isfile(drv.retry_path) and "
            "__import__('os').stat(drv.retry_path).st_mtime_ns != drv.retry_stamp", timeout=5)
    result = qa.step("Read the restored revision from the autosave", qa.eval, CHECK)
    out = Path(os.environ["QA_SCENARIO_OUT"])
    out.mkdir(parents=True, exist_ok=True)
    qa.cmd("snap", path=str(out / "viewport.png"), area="VIEW_3D")
    return result


if __name__ == "__main__":
    run_scenario("undo_autosave_retry_e2e", run)
