#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Subdivision Surface runs out of memory and the app keeps going (mixar-backend#2131).

QA_HARNESS=/path/to/mixar-qa-harness MIXAR_QA_PORT=4777 QA_SCENARIO_OUT=/tmp/subdiv-oom \
python tests/qa/subdivision_oom_e2e.py [worker,app,viewport,normal]

Linux only: a real shortage, made by lowering the soft RLIMIT_AS of the running
process to its current size plus HEADROOM_MB, again for every attempt. That is
enough for the coarse mesh and the render, and well below the 1.9 GB that
OpenSubdiv needs here, so its tables run out as in the production reports.
There is no backend call and no fault switch in the product. Needs about 4 GB
of free memory.

The object is a grid of cubes, so a picture tells the coarse mesh (cubes) from
the subdivided one (balls). Legs:

- ``normal``: no limit. Hashes the evaluated meshes, to compare two builds.
- ``worker``: a Cycles preview in the background render worker. The job must
  finish on its first attempt, in the same worker.
- ``viewport``: evaluation for the viewport, including the retry on the cached
  topology once memory is back, a modifier after Subsurf, and Apply.
- ``app``: an EEVEE render in the app's own process, repeated under the limit.

Unfixed build: ``worker`` needs a second attempt after a crash, and ``viewport``
and ``app`` close the app (connection closed), all with ``std::bad_alloc``.
"""
import base64
import json
import os
import re
import resource
import sys
import time
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(os.environ["QA_HARNESS"]) / "scenarios"))
from lib import ScenarioFail, run_scenario  # noqa: E402

OUT = Path(os.environ.get("QA_SCENARIO_OUT", "/tmp/subdiv-oom")).resolve()
LEGS = (sys.argv[1] if len(sys.argv) > 1 else os.environ.get("QA_LEGS", "worker,app,viewport,normal")).split(",")
HEADROOM_MB = int(os.environ.get("QA_HEADROOM_MB", "1000"))
GRID = int(os.environ.get("QA_GRID", "40"))
QUALITY = int(os.environ.get("QA_QUALITY", "6"))
REPEATS = int(os.environ.get("QA_REPEATS", "4"))

SETUP = """
import bpy, numpy as np
from mathutils import Vector
scene = bpy.context.scene
for obj in list(scene.objects):
    bpy.data.objects.remove(obj, do_unlink=True)
bpy.context.preferences.system.use_gpu_subdivision = False
n = GRID
v = np.array([(x, y, z) for x in (-.4, .4) for y in (-.4, .4) for z in (-.4, .4)], np.float32)
f = np.array([(0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1), (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3)], np.int32)
g = np.array([(i % n - n / 2, i // n - n / 2, 0) for i in range(n * n)], np.float32)
co = (v[None] + g[:, None]).reshape(-1, 3)
corners = (f[None] + (np.arange(n * n, dtype=np.int32) * 8)[:, None, None]).ravel()
me = bpy.data.meshes.new('QA_Cubes')
me.vertices.add(len(co))
me.vertices.foreach_set('co', co.ravel())
me.loops.add(len(corners))
me.loops.foreach_set('vertex_index', corners)
me.polygons.add(len(corners) // 4)
me.polygons.foreach_set('loop_start', np.arange(len(corners) // 4, dtype=np.int32) * 4)
me.update(calc_edges=True)
uv = me.uv_layers.new(name='UVMap')
uv.data.foreach_set('uv', np.tile(np.array([0, 0, 1, 0, 1, 1, 0, 1], np.float32), len(corners) // 4))
ob = bpy.data.objects.new('QA_Cubes', me)
scene.collection.objects.link(ob)
mod = ob.modifiers.new('Subdivision', 'SUBSURF')
mod.levels = mod.render_levels = 2
mod.quality = QUALITY
mod.show_viewport = mod.show_render = False
cam = bpy.data.objects.new('QA_Cam', bpy.data.cameras.new('QA_Cam'))
scene.collection.objects.link(cam)
cam.location = (0, -5, 4)
cam.rotation_euler = (Vector((0, 0, 0)) - cam.location).to_track_quat('-Z', 'Y').to_euler()
scene.camera = cam
sun = bpy.data.objects.new('QA_Sun', bpy.data.lights.new('QA_Sun', 'SUN'))
sun.rotation_euler = (.7, .3, 0)
sun.data.energy = 3
scene.collection.objects.link(sun)
scene.render.resolution_x, scene.render.resolution_y, scene.render.resolution_percentage = 640, 480, 100
scene.render.image_settings.file_format = 'PNG'
result = {'faces': len(me.polygons)}
"""

NORMALS = """
import bpy, numpy as np
ob = bpy.data.objects['QA_Cubes']
me = ob.data
if ON:
    # Tilted face normals: custom corner normals the modifier has to carry over.
    normals = np.zeros(len(me.loops) * 3, np.float32)
    me.corner_normals.foreach_get('vector', normals)
    normals = normals.reshape(-1, 3) + (.3, 0, 0)
    me.normals_split_custom_set((normals / np.linalg.norm(normals, axis=1)[:, None]).tolist())
ob.modifiers['Subdivision'].use_custom_normals = ON
result = me.has_custom_normals
"""

EVALUATE = """
import bpy, hashlib, numpy as np
ob = bpy.data.objects['QA_Cubes']
ob.modifiers['Subdivision'].show_viewport = SHOW
ob.data.update_tag()
ob.update_tag()
depsgraph = bpy.context.evaluated_depsgraph_get()
evaluated = ob.evaluated_get(depsgraph)
me = evaluated.to_mesh()
digest = hashlib.sha256()
for data, name, width, kind in ((me.vertices, 'co', 3, np.float32), (me.loops, 'vertex_index', 1, np.int32),
                                (me.edges, 'vertices', 2, np.int32), (me.uv_layers[0].data, 'uv', 2, np.float32),
                                (me.corner_normals, 'vector', 3, np.float32)):
    values = np.zeros(len(data) * width, kind)
    data.foreach_get(name, values)
    digest.update(values.tobytes())
result = {'faces': len(me.polygons), 'sha256': digest.hexdigest()}
evaluated.to_mesh_clear()
"""

RENDER = """
import bpy
scene = bpy.context.scene
ob = bpy.data.objects['QA_Cubes']
ob.modifiers['Subdivision'].show_render = SHOW
engines = {e.identifier for e in scene.render.bl_rna.properties['engine'].enum_items}
scene.render.engine = 'BLENDER_EEVEE' if 'BLENDER_EEVEE' in engines else 'BLENDER_EEVEE_NEXT'
scene.eevee.taa_render_samples = 4
scene.render.filepath = PNG
result = sorted(bpy.ops.render.render(write_still=True))
"""

WORKER_START = """
import bpy
from mixar.modules.space_mixie_chat.core import preview_render as pr
bpy.data.objects['QA_Cubes'].modifiers['Subdivision'].show_render = SHOW
bpy.data.objects['QA_Cubes'].update_tag()
pr.note_shader_write()
result = pr.start(bpy.context, KEY, width=640, height=480, engine='cycles')
"""

WORKER_POLL = """
from mixar.modules.space_mixie_chat.core import preview_render as pr
result = dict(pr.poll(KEY), worker=dict(pr.last_worker_job()))
"""


DIFFERENCE = """
import bpy, numpy as np
pictures = []
for path in PATHS:
    image = bpy.data.images.load(path)
    pixels = np.empty(len(image.pixels), np.float32)
    image.pixels.foreach_get(pixels)
    pictures.append(pixels.reshape(-1, image.channels)[:, :3])
    bpy.data.images.remove(image)
result = round(float(np.abs(pictures[0] - pictures[1]).mean()) * 255, 3)
"""


TRIM = """
import ctypes, gc
gc.collect()
command = ctypes.CDLL('libtbbmalloc.so.2').scalable_allocation_command
command.argtypes = [ctypes.c_int, ctypes.c_void_p]
result = command(0, None)  # TBBMALLOC_CLEAN_ALL_BUFFERS
"""


def setup(qa, custom_normals):
    """A new object each time: an evaluator built before the shortage would be reused."""
    qa.eval(fill(SETUP, GRID=GRID, QUALITY=QUALITY))
    return qa.eval(fill(NORMALS, ON=custom_normals))


def require(ok, message):
    if not ok:
        raise ScenarioFail(message)


def fill(code, **values):
    for name, value in values.items():
        code = re.sub(rf"\b{name}\b", lambda _match: repr(value), code)
    return code


def size_mb(pid, field="VmSize"):
    status = Path(f"/proc/{pid}/status").read_text()
    return int(re.search(rf"{field}:\s+(\d+)", status).group(1)) // 1024


class Shortage:
    """Leaves ``pid`` HEADROOM_MB more address space than it has now.

    ``qa`` is given for the app: memory its allocator kept from earlier work
    is returned first, or it would hide the shortage."""

    def __init__(self, pid, qa=None):
        self.pid = pid
        if qa is not None:
            qa.eval(TRIM)

    def __enter__(self):
        self.before = resource.prlimit(self.pid, resource.RLIMIT_AS)
        limit = (size_mb(self.pid) + HEADROOM_MB) * 1024 * 1024
        resource.prlimit(self.pid, resource.RLIMIT_AS, (limit, self.before[1]))

    def __exit__(self, *_error):
        try:
            resource.prlimit(self.pid, resource.RLIMIT_AS, self.before)
        except ProcessLookupError:
            pass  # the unfixed build is gone


def difference(qa, a, b):
    """Mean absolute difference of two pictures, 0 to 255."""
    return qa.eval(fill(DIFFERENCE, PATHS=[str(OUT / a), str(OUT / b)]))


def check_pictures(qa, coarse, short, full):
    found = {"short_vs_coarse": difference(qa, short, coarse),
             "short_vs_subdivided": difference(qa, short, full)}
    require(found["short_vs_coarse"] < 1 < 3 < found["short_vs_subdivided"],
            f"{short} is not the mesh without subdivision: {found}")
    return found


def worker_render(qa, show, name):
    key = uuid.uuid4().hex
    started = qa.eval(fill(WORKER_START, SHOW=show, KEY=key))
    require(started.get("status") == "running", f"{name}: preview did not start: {started}")
    deadline = time.monotonic() + 280
    while True:
        reply = qa.eval(fill(WORKER_POLL, KEY=key))
        if reply["status"] != "running":
            break
        require(time.monotonic() < deadline, f"{name}: preview did not finish")
        time.sleep(.5)
    image = reply.pop("image_url", "")
    require(reply["status"] == "done" and image, f"{name}: {reply}")
    (OUT / f"{name}.png").write_bytes(base64.b64decode(image.split(",", 1)[1]))
    require(reply["worker"].get("pid"), f"{name}: rendered in the app, not in a worker (too little free memory?)")
    return {k: reply["worker"].get(k) for k in ("attempts", "pid", "retried_after_crash", "elapsed_s")}


def leg_normal(qa, _pid):
    found = {}
    for custom in (False, True):
        setup(qa, custom)
        found["custom_normals" if custom else "plain"] = qa.eval(fill(EVALUATE, SHOW=True))
    return found


def leg_worker(qa, _pid):
    found = {}
    for custom in (False, True):
        tag = "worker-normals" if custom else "worker"
        setup(qa, custom)
        qa.eval("from mixar.modules.common.render_worker import supervisor\nsupervisor.shutdown_all()\nresult = True")
        found[f"{tag}-coarse"] = first = worker_render(qa, False, f"{tag}-coarse")
        with Shortage(first["pid"]):
            found[f"{tag}-short"] = short = worker_render(qa, True, f"{tag}-short")
        require(short["attempts"] == 1 and short["pid"] == first["pid"],
                f"{tag}: the worker did not survive the shortage: {short}")
        found[f"{tag}-full"] = worker_render(qa, True, f"{tag}-full")
        found[f"{tag}-pictures"] = check_pictures(qa, f"{tag}-coarse.png", f"{tag}-short.png", f"{tag}-full.png")
    return found


def leg_viewport(qa, pid):
    coarse = GRID * GRID * 6
    found = {}
    for custom in (False, True):
        tag = "custom_normals" if custom else "plain"
        setup(qa, custom)
        sizes = []
        for _ in range(REPEATS):
            with Shortage(pid, qa):
                short = qa.eval(fill(EVALUATE, SHOW=True))
            require(short["faces"] == coarse, f"{tag}: expected the coarse mesh, got {short}")
            qa.eval(TRIM)
            sizes.append(size_mb(pid))
        # Same settings and topology: this reuses the refiner of the failed attempts.
        full = qa.eval(fill(EVALUATE, SHOW=True))
        require(full["faces"] == coarse * 16, f"{tag}: subdivision did not come back: {full}")
        found[tag] = {"size_mb_after_each_failure": sizes, "after_memory_is_back": full}
    setup(qa, False)
    qa.eval("import bpy\nob = bpy.data.objects['QA_Cubes']\nob.modifiers.new('After', 'TRIANGULATE')\nresult = True")
    with Shortage(pid, qa):
        after = qa.eval(fill(EVALUATE, SHOW=True))
        applied = qa.eval(
            "import bpy\nob = bpy.data.objects['QA_Cubes']\nbpy.context.view_layer.objects.active = ob\n"
            "bpy.ops.object.modifier_apply(modifier='Subdivision')\n"
            "result = {'modifiers': [m.name for m in ob.modifiers], 'faces': len(ob.data.polygons)}")
    require(after["faces"] == coarse * 2, f"the next modifier did not get the coarse mesh: {after}")
    require(applied == {"modifiers": ["Subdivision", "After"], "faces": coarse},
            f"Apply did not leave the object as it was: {applied}")
    return dict(found, followed_by_triangulate=after, apply=applied)


def leg_app(qa, pid):
    found = {}
    for custom in (False, True):
        tag = "app-normals" if custom else "app"
        setup(qa, custom)
        qa.eval(fill(RENDER, SHOW=False, PNG=str(OUT / f"{tag}-coarse.png")))
        sizes = []
        for _ in range(REPEATS):
            with Shortage(pid, qa):
                qa.eval(fill(RENDER, SHOW=True, PNG=str(OUT / f"{tag}-short.png")))
            qa.eval(TRIM)
            sizes.append(size_mb(pid))
        qa.eval(fill(RENDER, SHOW=True, PNG=str(OUT / f"{tag}-full.png")))
        found[tag] = dict(check_pictures(qa, f"{tag}-coarse.png", f"{tag}-short.png", f"{tag}-full.png"),
                          size_mb_after_each_failure=sizes)
    return found


def run(qa):
    OUT.mkdir(parents=True, exist_ok=True)
    qa.step("reset", qa.cmd, "reset_state")
    pid = qa.eval("import os\nresult = os.getpid()")
    evidence, failures = {"headroom_mb": HEADROOM_MB}, []
    for leg in LEGS:
        try:
            evidence[leg] = qa.step(leg, globals()[f"leg_{leg}"], qa, pid)
        except Exception as error:  # the other legs still run while the app lives
            failures.append(f"{leg}: {error}")
        try:  # not /proc: the process is still listed there while it goes down
            evidence["app_alive"] = qa.eval("result = True")
        except Exception:
            evidence["app_alive"] = False
        (OUT / "evidence.json").write_text(json.dumps(dict(evidence, failures=failures), indent=1))
        if not evidence["app_alive"]:
            break
    require(not failures, "; ".join(failures))
    qa.step("window", qa.snap, str(OUT / "window.png"))
    return evidence


if __name__ == "__main__":
    run_scenario("subdivision_oom_e2e", run)
