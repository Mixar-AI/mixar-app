# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later
"""Fresh isolated QA profile. Read a checkpoint after deleting its packed source."""

import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(os.environ["QA_HARNESS"]) / "scenarios"))
from lib import run_scenario


START = """
import bpy, hashlib, os, time, uuid
from mixar.modules.space_mixie_chat.core import checkpoint_store as store, turn_checkpoints as cp
from mixar.modules.session_recovery import runtime as rt
assert os.environ.get('MIXAR_QA') == '1' and not bpy.data.filepath
assert hasattr(bpy.context.window_manager, "mixar_snapshot_start")
assert not rt._busy()
scene = drv.main_window().scene
scene.mixie_session_id = str(uuid.uuid4())
drv.original_roots = (store.checkpoints_root, cp.checkpoints_root)
store.checkpoints_root = cp.checkpoints_root = lambda root=drv.snap_root: root
image = bpy.data.images.new('QA_Pinned', width=16, height=16)
image.use_fake_user = True
payload = os.urandom(32 << 20)
image.pack(data=payload, data_len=len(payload))
drv.packed_digest = hashlib.sha256(payload).hexdigest()
mesh = bpy.data.meshes.new('QA_Copied')
mesh.use_fake_user = True
mesh.vertices.add(100000)
mesh.vertices[0].co.x = 3.0
# Decode both buffers through the real file reader. One leaks a writable
# pointer before capture. The second must detach on the subsequent edit.
untouched = mesh.copy()
untouched.name = 'QA_Unexposed'
untouched.use_fake_user = True
os.makedirs(drv.snap_root, exist_ok=True)
source = os.path.join(drv.snap_root, "geometry.mixar")
bpy.data.libraries.write(source, {mesh, untouched})
bpy.data.meshes.remove(mesh)
bpy.data.meshes.remove(untouched)
with bpy.data.libraries.load(source, link=False) as (src, dst):
    dst.meshes = ['QA_Copied', 'QA_Unexposed']
mesh, untouched = dst.meshes
mesh.use_fake_user = untouched.use_fake_user = True
vertex = mesh.vertices[0]
assert vertex.co.x == 3.0
windows = [w.as_pointer() for w in bpy.context.window_manager.windows]
start = time.perf_counter()
rec = drv.snap_receipt = cp.capture(scene, 'QA capture')
drv.snap_ms = round(1000 * (time.perf_counter()-start), 1)
assert rec and rec['_pending'] and cp.get_checkpoint(scene.mixie_session_id, rec['id']) is None
assert sorted(windows) == sorted(w.as_pointer() for w in bpy.context.window_manager.windows)
cp.bind_request(rec, 'qa-request')
vertex.co.x = 77.0
untouched.vertices[0].co.x = 99.0
bpy.data.images.remove(image, do_unlink=True)
assert not cp.can_restore(scene)[0]
result = drv.snap_ms
"""

CHECK = """
import bpy, hashlib, os
from mixar.modules.space_mixie_chat.core import turn_checkpoints as cp
from mixar.modules.session_recovery import runtime as rt
rec = drv.snap_receipt
assert rec == cp.get_checkpoint(rec['session_id'], rec['id'])
assert rec['request_id'] == 'qa-request'
path = cp._file_path(rec)
points = rt._state['journal'].data['save_points']
linked = any(os.path.samefile(p['file'], path) for p in points)
assert linked or any(s['file'] == path for s in rt._state['journal'].data['snapshots'])
with bpy.data.libraries.load(path, link=False) as (src, dst):
    dst.images = ['QA_Pinned']
    dst.meshes = ['QA_Copied', 'QA_Unexposed']
assert dst.meshes[1].vertices[0].co.x == 3.0
assert bpy.data.meshes['QA_Unexposed'].vertices[0].co.x == 99.0
image, mesh = dst.images[0], dst.meshes[0]
assert hashlib.sha256(image.packed_file.data).hexdigest() == drv.packed_digest
assert mesh.vertices[0].co.x == 3.0
assert bpy.data.meshes['QA_Copied'].vertices[0].co.x == 77.0
assert not bpy.data.filepath
result = dict(capture_ms=drv.snap_ms, linked=linked, size=rec['bytes'])
"""


def run(qa):
    out = Path(os.environ["QA_SCENARIO_OUT"])
    out.mkdir(parents=True, exist_ok=True)
    qa.eval(f"drv.snap_root = {str(out / 'checkpoints')!r}; result = True")
    try:
        qa.step("Capture and mutate immediately", qa.eval, START)
        qa.wait("not drv.snap_receipt.get('_pending')", timeout=90)
        stats = qa.step("Read captured image bytes and original mesh", qa.eval, CHECK)
        qa.cmd("snap", path=str(out / "after.png"), area="VIEW_3D")
        return stats
    finally:
        qa.eval("from mixar.modules.space_mixie_chat.core import checkpoint_store as cs, "
                "turn_checkpoints as cp\n"
                "if hasattr(drv, 'original_roots'):\n"
                "    cs.checkpoints_root, cp.checkpoints_root = drv.original_roots\nresult=True")


if __name__ == "__main__":
    run_scenario("async_snapshot_e2e", run)
