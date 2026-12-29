# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later
"""Run in a fresh disposable QA profile. Allow three full one-minute native intervals."""

import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(os.environ["QA_HARNESS"]) / "scenarios"))
from lib import run_scenario


START = """
import os, time, numpy as np
from mixar.modules.session_recovery import runtime as rt
assert os.environ.get('MIXAR_QA') == '1' and not bpy.data.filepath
assert not rt._busy() and not rt._state['journal'].seq
path = rt.native_autosave_path()
assert not os.path.exists(path)
# Real, poorly compressible geometry without viewport drawing overhead.
mesh = bpy.data.meshes.new("QA_Autosave")
mesh.use_fake_user = True
mesh.vertices.add(3000000)
mesh.vertices.foreach_set("co", np.random.default_rng(7).random(9000000, dtype=np.float32))
mesh.update()
mesh['revision'] = 1
bpy.ops.mesh.primitive_cube_add(location=(3,0,0))
bpy.ops.ed.undo_push(message="QA autosave")
assert bpy.data.is_dirty
prefs = bpy.context.preferences.filepaths
drv.auto_prefs = (prefs.auto_save_time, prefs.use_auto_save_temporary_files)
bpy.app.timers.unregister(rt._tick)
stats = drv.auto_stats = {}
def collide(rt=rt, path=path, data=stats, geo=mesh, clock=time.monotonic, fs=os.path):
    data['native_before'] = fs.isfile(path)
    geo['revision'] = 2
    sched = rt._state['scheduler']
    sched.last_save_at = rt._mono() - 180
    sched.note_change()
    begin = clock()
    rt._tick()
    data['recovery_ms'] = round((clock() - begin)*1000, 1)
    if not rt.snapshots._queue:
        return .2
    data['done'] = True
drv.auto_callback = collide
prefs.use_auto_save_temporary_files = True
prefs.auto_save_time = 1
bpy.app.timers.register(collide, first_interval=60.2)
result = True
"""

SECOND = """
import os, time
from mixar.modules.session_recovery import runtime as rt
jr = rt._state['journal']
assert jr.seq == 1
path = rt.native_autosave_path()
stats = drv.auto_stats
stats['native_after'] = os.path.exists(path)
stats['journal_path'] = jr.data['save_points'][0]['file']
bpy.data.meshes['QA_Autosave']['revision'] = 3
assert bpy.data.is_dirty
drv.auto_path = path
bpy.context.preferences.filepaths.auto_save_time = 1
drv.auto_start = time.monotonic()
result = True
"""

FAIL_WRITE = """
import os, time
from mixar.modules.session_recovery import runtime as rt
stats = drv.auto_stats
stats['fallback_s'] = round(time.monotonic()-drv.auto_start, 2)
def revision(path, api=bpy):
    with api.data.libraries.load(path, link=False) as (src, dst):
        assert 'QA_Autosave' in src.meshes
        dst.meshes = ['QA_Autosave']
    loaded = dst.meshes[0]
    try:
        assert len(loaded.vertices) == 3000000
        return loaded['revision']
    finally:
        api.data.meshes.remove(loaded)
drv.read_revision = revision
stats['fallback_revision'] = revision(drv.auto_path)
drv.auto_stamp = os.stat(drv.auto_path).st_mtime_ns
geo = bpy.data.meshes['QA_Autosave']
geo['revision'] = 4
def fail_once(runtime=rt, state=stats, fs=os):
    # The worker must not truncate an existing staging name. Hold it until
    # the result comes back and verify the native fallback stays armed.
    jr = runtime._state['journal']
    blocked = fs.path.join(jr.dir, "blocked.part")
    if "blocked" not in state:
        fs.mkdir(blocked)
        state["blocked"] = True
    if "accepted" not in state:
        result = runtime.snapshots.start(blocked, reasons=["timer"])
        if result == 0:
            return .2
        assert result == 1
        state["accepted"] = True
    if runtime.snapshots._queue:
        return .1
    fs.rmdir(blocked)
    state["failed"] = jr.seq == 1 and runtime._state["scheduler"].last_failed_at > 0
drv.auto_callback = fail_once
bpy.context.preferences.filepaths.auto_save_time = 1
drv.auto_start = time.monotonic()
bpy.app.timers.register(fail_once, first_interval=60.2)
result = True
"""

CHECK = """
import time
stats = drv.auto_stats
stats['retry_s'] = round(time.monotonic()-drv.auto_start, 2)
stats['journal_revision'] = drv.read_revision(stats.pop('journal_path'))
stats['native_revision'] = drv.read_revision(drv.auto_path)
# Publication must happen on a later tick even for a fast worker. The
# previous complete autosave remains readable until the atomic rename.
import os
geo = bpy.data.meshes["QA_Autosave"]
geo["revision"] = 5
drv.auto_stamp = os.stat(drv.auto_path).st_mtime_ns
begin = time.monotonic()
assert bpy.ops.wm.save_auto_save() == {"FINISHED"}
stats["explicit_capture_ms"] = round(1000 * (time.monotonic() - begin), 2)
assert os.stat(drv.auto_path).st_mtime_ns == drv.auto_stamp
assert bpy.ops.wm.save_auto_save() == {"CANCELLED"}
geo["revision"] = 6
result = stats
"""

RESTORE = """
from mixar.modules.session_recovery import runtime as rt
prefs = bpy.context.preferences.filepaths
prefs.auto_save_time, prefs.use_auto_save_temporary_files = drv.auto_prefs
if bpy.app.timers.is_registered(drv.auto_callback):
    bpy.app.timers.unregister(drv.auto_callback)
if not bpy.app.timers.is_registered(rt._tick):
    bpy.app.timers.register(rt._tick, first_interval=rt.TICK_S, persistent=True)
result = True
"""


def run(qa):
    out = Path(os.environ["QA_SCENARIO_OUT"])
    out.mkdir(parents=True, exist_ok=True)
    qa.step("Align native and recovery timers", qa.eval, START)
    try:
        qa.wait("drv.auto_stats.get('done')", timeout=80)
        qa.eval("import time; drv.auto_deadline = time.monotonic() + 2; result = True")
        qa.step("Wait past fallback deadline", qa.wait,
                "__import__('time').monotonic() > drv.auto_deadline", timeout=6)
        qa.wait("__import__('mixar.modules.session_recovery.runtime', fromlist=['_state'])"
                "._state['journal'].seq == 1", timeout=30)
        qa.step("Leave next interval to native autosave", qa.eval, SECOND)
        qa.wait("__import__('os').path.isfile(drv.auto_path)", timeout=75)
        qa.step("Block one recovery write", qa.eval, FAIL_WRITE)
        qa.wait("'failed' in drv.auto_stats and "
                "__import__('os').stat(drv.auto_path).st_mtime_ns != drv.auto_stamp", timeout=75)
        stats = qa.step("Read recovery revisions and capture explicit autosave", qa.eval, CHECK)
        qa.wait("__import__('os').stat(drv.auto_path).st_mtime_ns != drv.auto_stamp", timeout=90)
        assert qa.eval("result = drv.read_revision(drv.auto_path)") == 5
    finally:
        qa.eval(RESTORE)
    qa.cmd("snap", path=str(out / "viewport.png"), area="VIEW_3D")
    assert stats["journal_revision"] == 2 and stats["native_revision"] == 4, stats
    assert stats["fallback_revision"] == 3, stats
    assert stats["failed"] and 59 <= stats["retry_s"] < 70, stats
    assert 59 <= stats["fallback_s"] < 70, stats
    assert not stats["native_before"] and not stats["native_after"], stats
    return stats


if __name__ == "__main__":
    run_scenario("autosave_overlap_e2e", run)
