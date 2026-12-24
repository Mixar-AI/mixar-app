# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Two paid agent turns in a 30,000-object scene, the second during a render.

Run against a disposable signed-in QA app. A timer in the app records every
pause of its main thread. Set LARGE_CHAT_BASELINE=1 to report without limits.
"""
import json
import os
from pathlib import Path
import sys
import time

sys.path.insert(0, str(Path(os.environ["QA_HARNESS"]) / "scenarios"))
from lib import QA  # noqa: E402

OBJECTS = int(os.environ.get("LARGE_CHAT_OBJECTS", "30000"))
LIMIT_MS = 1000

BUILD = """
import sys, time, types
scene = drv.main_window().scene
meshes = []
for i in range(1500):
    mesh = bpy.data.meshes.new(f"Part mesh {i}")
    mesh.from_pydata([(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0), (0, 0, 1)], [],
                     [(0, 1, 2, 3), (0, 1, 4), (1, 2, 4)])
    meshes.append(mesh)
for c in range(60):
    group = bpy.data.collections.new(f"Part {c}")
    scene.collection.children.link(group)
    for i in range(COUNT // 60):
        ob = bpy.data.objects.new(f"P{c}_{i}", meshes[(c * 97 + i) % 1500])
        ob.location = (c * 2, i * 2 % 200, i // 100 * 2)
        group.objects.link(ob)
probe = bpy.data.objects.new("Probe", meshes[0])
probe.location = (0, 0, 50)
scene.collection.objects.link(probe)
state = types.SimpleNamespace(last=time.perf_counter(), gaps=[], on=True)
sys.modules["_large_chat_gaps"] = state
def tick():
    gap = time.perf_counter() - state.last - .02
    if gap > .05:
        state.gaps.append(round(gap * 1000))
    state.last = time.perf_counter()
    return .02 if state.on else None
bpy.app.timers.register(tick)
result = len(bpy.data.objects)
"""

RENDER = """
scene = drv.main_window().scene
scene.render.engine = "CYCLES"
scene.cycles.device = "CPU"
scene.cycles.samples = 4096
scene.cycles.use_adaptive_sampling = False
scene.render.resolution_x, scene.render.resolution_y = 1920, 1080
if not scene.camera:
    camera = bpy.data.objects.new("Camera", bpy.data.cameras.new("Camera"))
    camera.location = (50, -60, 60)
    scene.collection.objects.link(camera)
    scene.camera = camera
window = drv.main_window()
with bpy.context.temp_override(window=window, screen=window.screen, area=window.screen.areas[0]):
    result = str(bpy.ops.render.render("INVOKE_DEFAULT"))
"""


STALLS = """
from mixar.modules.common.utils import stall_log
rows = stall_log.read_stalls()
state = drv.__dict__.setdefault("large_chat_stalls", {"seq": 0})
new = [r for r in rows if r.get("pid", os.getpid()) == os.getpid() and r["seq"] > state["seq"]]
state["seq"] = max([r["seq"] for r in new] or [state["seq"]])
new.sort(key=lambda r: -r["ms"])
result = [{"what": stall_log.culprit(r), "frame": stall_log.python_frame(r),
           "row": {k: v for k, v in r.items() if k != "stacks"}} for r in new[:4]]
"""


def main():
    qa, report = QA(), {}

    def stalls(label):
        # Diagnostics only, on stderr, so a missing monitor never fails the test.
        try:
            for row in qa.eval("import os\n" + STALLS):
                print(f"[{label}]", json.dumps(row)[:700], file=sys.stderr, flush=True)
        except Exception as error:  # noqa: BLE001
            print(f"[{label}] no stall log: {error}", file=sys.stderr, flush=True)

    def gaps():
        return qa.eval("import sys\nstate = sys.modules['_large_chat_gaps']\n"
                       "result = list(state.gaps)\nstate.gaps.clear()")

    def turn(label, text, timeout):
        start = time.monotonic()
        qa.chat_send(text, access="credits")
        time.sleep(3)
        qa.wait_turn(timeout=timeout)
        found = gaps()
        report[label] = dict(seconds=round(time.monotonic() - start, 1), pauses=len(found),
                             longest_ms=max(found, default=0))
        stalls(label)

    assert qa.eval("import os\nresult = os.environ.get('MIXAR_QA') == '1' and not bpy.data.filepath")
    before = qa.eval(BUILD.replace("COUNT", str(OBJECTS)))
    try:
        time.sleep(6)
        gaps()
        stalls("setup")
        time.sleep(5)
        report["idle"] = dict(longest_ms=max(gaps(), default=0))
        turn("edit", 'Move the object named "Probe" up by exactly 1 metre. Change nothing else.', 300)
        report["probe_z"] = qa.eval("result = round(bpy.data.objects['Probe'].location.z, 3)")
        report["objects_added"] = qa.eval("result = len(bpy.data.objects)") - before
        qa.eval(RENDER)
        time.sleep(4)
        running = "result = bpy.app.is_job_running('RENDER')"
        report["render_before"] = qa.eval(running)
        gaps()
        stalls("render start")
        turn("during_render", "Say only the word hello.", 120)
        report["render_after"] = qa.eval(running)
    finally:
        qa.eval("import sys\nsys.modules['_large_chat_gaps'].on = False")
        print(json.dumps(report, indent=1, default=str), flush=True)
    bad = []
    if report["probe_z"] != 51 or report["objects_added"]:
        bad.append("the edit is wrong")
    if not (report["render_before"] and report["render_after"]):
        bad.append("the render did not keep running")
    if os.environ.get("LARGE_CHAT_BASELINE") != "1":
        bad += [f"{key} froze for {report[key]['longest_ms']} ms" for key in ("edit", "during_render")
                if report[key]["longest_ms"] > LIMIT_MS]
    print("FAIL " + ", ".join(bad) if bad else "PASS")
    return int(bool(bad))


if __name__ == "__main__":
    sys.exit(main())
