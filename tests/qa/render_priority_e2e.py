# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""CPU render responsiveness in a disposable Windows or Linux QA document.

Use rendered viewport sampling for concurrent captures. F12 excludes new
captures, so check its busy result and require publication after cancellation.
Run without arguments. Step limits and measured durations are in milliseconds.
"""
import os
from pathlib import Path
import sys
import tempfile
import time

sys.path.insert(0, str(Path(os.environ["QA_HARNESS"]) / "scenarios"))
from lib import QA, ensure_scenes_drawer  # noqa: E402
from large_scene_chat_e2e import BUILD  # noqa: E402

SETUP = """
import os, re, time, types
from mathutils import Vector
if not __debug__ or os.getenv("MIXAR_QA") != "1" or bpy.data.filepath or bpy.data.is_dirty:
    raise RuntimeError("A fresh QA document with assertions enabled is required")
assert not bpy.app.is_job_running('RENDER') and not hasattr(drv, '_priority')
""" + BUILD.split("state = types.SimpleNamespace")[0].replace("COUNT", "30000") + """
w = drv.main_window()
area = next(a for a in w.screen.areas if a.type == 'VIEW_3D')
view = area.spaces.active
prefs = bpy.context.preferences.view
state = drv._priority = types.SimpleNamespace(
    display=prefs.render_display_type, shading=view.shading.type, samples=[], cancelled=False)
def stats(text):
    match = re.search(r'Sample ([0-9]+)/4096', text)
    if match:
        state.samples.append((time.monotonic(), int(match[1])))
def cancel(*args):
    state.cancelled = True
state.stats, state.cancel = stats, cancel
bpy.app.handlers.render_stats.append(stats)
bpy.app.handlers.render_cancel.append(cancel)
prefs.render_display_type = 'NONE'
scene.render.engine = 'CYCLES'
scene.cycles.device = 'CPU'
scene.cycles.samples = scene.cycles.preview_samples = 4096
scene.cycles.use_adaptive_sampling = scene.cycles.use_preview_adaptive_sampling = False
scene.cycles.use_preview_denoising = False
scene.render.resolution_x, scene.render.resolution_y = 1920, 1080
scene.render.resolution_percentage = 100
# A lost render must end by itself: it uses every core of the test machine.
scene.cycles.time_limit = 90
scene.render.threads_mode = 'AUTO'
scene.render.use_lock_interface = False
camera = bpy.data.objects.new('Priority Camera', bpy.data.cameras.new('Priority Camera'))
scene.collection.objects.link(camera)
camera.location = (60, -62, 75)
camera.rotation_euler = (Vector((60, 70, 3)) - camera.location).to_track_quat('-Z', 'Y').to_euler()
scene.camera = camera
w.view_layer.update()
view.region_3d.view_perspective = 'CAMERA'
view.shading.type = 'RENDERED'
area.tag_redraw()
result = [len(scene.objects), bpy.context.preferences.system.gpu_backend]
"""

CONTEXT = """
import time, threading
from pathlib import Path
from unittest.mock import patch
w = drv.main_window()
area = next(a for a in w.screen.areas if a.type == 'VIEW_3D')
wm = bpy.context.window_manager
state = drv._priority
running = lambda: bpy.app.is_job_running('RENDER')
rows = []
def timed(label, limit, call):
    begin = time.perf_counter()
    value = call()
    rows.append([label, (time.perf_counter()-begin)*1000, limit])
    return value
def starts():
    for i in range(5):
        t = threading.Thread(target=lambda: None, daemon=True)
        timed('Thread.start ' + str(i+1), 200, t.start)
def draw():
    for kind in ('DRAW', 'DRAW_WIN_SWAP'):
        result = timed(kind, 2000, lambda: bpy.ops.wm.redraw_timer(type=kind, iterations=1))
        assert 'FINISHED' in result, result
def save(name):
    path = root / (name + '.mixar')
    status = timed(name, 5000, lambda: bpy.ops.wm.save_as_mainfile(
        filepath=str(path), copy=True, compress=True, relative_remap=False,
        check_existing=False, thumbnail=False))
    assert 'FINISHED' in status and path.stat().st_size and not bpy.data.filepath
"""

# Background snapshots. A build without them runs PLAIN_* instead.
SNAPSHOTS = """
from mixar.modules.session_recovery import snapshots
from mixar.modules.space_mixie_chat.core import turn_checkpoints, checkpoint_store
def checkpoint(name, busy=None):
    return timed(name, 1500, lambda: turn_checkpoints.capture(
        w.scene, 'QA', session_id=name, busy=busy))
def publish(row):
    timed('urgent checkpoint publication', 5000, snapshots.drain)
    saved = checkpoint_store.get_checkpoint(row['session_id'], row['id'])
    path = Path(checkpoint_store._file_path(saved))
    assert path.parent.parent == root and path.stat().st_size == saved['bytes'] > 0
"""

SCOPE = """
with bpy.context.temp_override(window=w, screen=w.screen, area=area), \\
     patch.object(checkpoint_store, 'checkpoints_root', lambda: str(root)), \\
     patch.object(turn_checkpoints, 'checkpoints_root', lambda: str(root)):
"""

OVERLAP = SCOPE + """
    assert w.scene.cycles.device == "CPU" and w.scene.render.engine == "CYCLES"
    assert area.spaces.active.shading.type == 'RENDERED' and wm.mixar_snapshot_ready()
    assert not snapshots._queue
    status = timed('native autosave', 1500, lambda: bpy.ops.wm.save_auto_save(wait=False))
    assert status == {'FINISHED'}, status
    save('interrupt autosave with Save Copy')
    row = checkpoint('viewport')
    assert row and row.get('_pending')
    try:
        ticket = snapshots._queue[-1].ticket
        assert wm.mixar_snapshot_poll(ticket) == 0, 'checkpoint finished before urgent wait'
        publish(row)
    finally:
        snapshots.drain()
    row = checkpoint('redraw')
    assert row and row.get('_pending')
    try:
        assert wm.mixar_snapshot_poll(snapshots._queue[-1].ticket) == 0
        starts()
        draw()
        timed('cancel viewport sampling', 3000, lambda: setattr(area.spaces.active.shading, 'type', 'SOLID'))
        draw()
        publish(row)
    finally:
        snapshots.drain()
result = rows
"""

F12 = SCOPE + """
    # Start the render while an immutable capture is still being written.
    row = checkpoint('launch')
    assert row and row.get('_pending')
    try:
        assert wm.mixar_snapshot_poll(snapshots._queue[-1].ticket) == 0
        assert 'RUNNING_MODAL' in bpy.ops.render.render('INVOKE_DEFAULT')
        assert running()
        publish(row)
    finally:
        snapshots.drain()
result = rows
"""

DURING = SCOPE + """
    assert running() and not wm.mixar_snapshot_ready()
    assert w.scene.cycles.device == 'CPU' and w.scene.render.engine == 'CYCLES'
    assert timed('F12 autosave busy', 250, lambda: bpy.ops.wm.save_auto_save(wait=False)) == {'CANCELLED'}
    busy = []
    assert checkpoint('F12 checkpoint busy', busy) is None and busy
    starts()
    draw()
    save('F12 Save Copy')
    assert running()
result = rows
"""

PLAIN_SCOPE = """
with bpy.context.temp_override(window=w, screen=w.screen, area=area):
"""

PLAIN_OVERLAP = PLAIN_SCOPE + """
    assert area.spaces.active.shading.type == 'RENDERED'
    save('Save Copy during viewport render')
    starts()
    draw()
    timed('cancel viewport sampling', 3000, lambda: setattr(area.spaces.active.shading, 'type', 'SOLID'))
    draw()
result = rows
"""

PLAIN_F12 = PLAIN_SCOPE + """
    assert 'RUNNING_MODAL' in bpy.ops.render.render('INVOKE_DEFAULT')
    assert running()
result = rows
"""

PLAIN_DURING = PLAIN_SCOPE + """
    assert running()
    starts()
    draw()
    save('F12 Save Copy')
    assert running()
result = rows
"""

RETRY = SCOPE + """
    assert state.cancelled and not running()
    row = checkpoint('retry')
    assert row and row.get('_pending')
    publish(row)
result = rows
"""

CLEANUP = """
if hasattr(drv, '_priority'):
    state = drv._priority
    for callbacks, fn in ((bpy.app.handlers.render_stats, state.stats),
                          (bpy.app.handlers.render_cancel, state.cancel)):
        if fn in callbacks:
            callbacks.remove(fn)
    bpy.context.preferences.view.render_display_type = state.display
    area = next(a for a in drv.main_window().screen.areas if a.type == 'VIEW_3D')
    area.spaces.active.shading.type = state.shading
    del drv._priority
"""


class Client(QA):
    def __init__(self):
        super().__init__()
        self.deadline = time.monotonic() + 110

    def cmd(self, cmd, **args):
        remaining = self.deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("scenario deadline")
        return super().cmd(cmd, _sock_timeout=min(remaining, 30), **args)


def stop_render(qa, seconds=20):
    """Cancel a running F12 render and wait until its job has gone."""
    if qa.eval("result = bpy.app.is_job_running('RENDER')"):
        qa.click(text="Stop this job")
        qa.wait("not bpy.app.is_job_running('RENDER')", timeout=seconds)


def main():
    if not __debug__:
        raise RuntimeError("Enable assertions")
    qa = Client()
    out = Path(os.environ["QA_SCENARIO_OUT"]).resolve()
    out.mkdir(parents=True, exist_ok=True)
    root = Path(tempfile.mkdtemp(prefix="render-priority-", dir=out))
    snapshots = qa.eval("import importlib.util\nresult = importlib.util.find_spec("
                        "'mixar.modules.session_recovery.snapshots') is not None")
    prefix = CONTEXT + (SNAPSHOTS if snapshots else "") + f"\nroot = Path({str(root)!r})\n"
    overlap, f12, during = (OVERLAP, F12, DURING) if snapshots else (PLAIN_OVERLAP, PLAIN_F12, PLAIN_DURING)
    failures = []

    def record(label, ms, limit, detail=""):
        slow = ms > limit
        if slow:
            failures.append(label)
        print(f"{'FAIL' if slow else 'PASS'} {label} {ms:.1f} ms (limit {limit}) {detail}", flush=True)

    def step(label, limit, call):
        start = time.monotonic()
        try:
            value = call()
        except Exception as error:
            print(f"FAIL {label} {(time.monotonic()-start)*1000:.1f} ms (limit {limit}) "
                  f"{(str(error) or type(error).__name__).splitlines()[-1][:240]}", flush=True)
            raise
        record(label, (time.monotonic()-start)*1000, limit, value if not isinstance(value, list) else "")
        if isinstance(value, list):
            for row in value:
                record(*row)

    def wait(expr, seconds):
        qa.wait(expr, timeout=seconds)

    def throughput():
        wait("drv._priority.samples and drv._priority.samples[-1][1] > 0", 20)
        begin, first = qa.eval("result = drv._priority.samples[-1]")
        time.sleep(8)
        last = qa.eval(f"result = max(n for t,n in drv._priority.samples if t <= {begin+8!r})")
        assert last > first, "no samples completed"
        return f"{first} to {last}, {(last-first)/8:.2f} samples/s over 8000 ms"

    def screenshot():
        path = root / "during.png"
        qa.snap(str(path))
        assert path.stat().st_size > 0

    def cancel():
        qa.click(text="Stop this job")
        wait("drv._priority.cancelled and not bpy.app.is_job_running('RENDER')", 8)

    launched = False
    try:
        step("scene and CPU viewport", 20000, lambda: str(qa.eval(SETUP)))
        step("drawer", 10000, lambda: ensure_scenes_drawer(qa))
        time.sleep(4)
        step("viewport snapshot overlap", 20000, lambda: qa.eval(prefix + overlap))
        launched = True
        step("F12 launch and publication", 8000, lambda: qa.eval(prefix + f12))
        step("F12 progress", 30000, throughput)
        step("F12 interactions", 12000, lambda: qa.eval(prefix + during))
        step("screenshot", 5000, screenshot)
        step("cancel through job release", 5000, cancel)
        launched = False
        if snapshots:
            step("checkpoint after release", 7000, lambda: qa.eval(prefix + RETRY))
    finally:
        try:
            if launched:
                stop_render(qa)
        finally:
            qa.eval(CLEANUP)
    return int(bool(failures))


if __name__ == "__main__":
    sys.exit(main())
