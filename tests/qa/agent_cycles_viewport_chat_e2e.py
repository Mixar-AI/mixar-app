# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later
"""Four paid agent turns in a 30,000-object scene while the viewport renders with Cycles.

Run against a disposable signed-in QA app. A timer in the app records every
pause of its main thread. The viewport keeps sampling for the whole run.
Set LARGE_CHAT_BASELINE=1 to report without limits, CYCLES_VIEW_DEVICE=CPU to
keep the viewport off the graphics card.
"""
import json
import os
from pathlib import Path
import sys
import time
import uuid

sys.path.insert(0, str(Path(os.environ["QA_HARNESS"]) / "scenarios"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from lib import QA  # noqa: E402
from large_scene_chat_e2e import BUILD, STALLS  # noqa: E402

OBJECTS = int(os.environ.get("LARGE_CHAT_OBJECTS", "30000"))
LIMIT_MS = 1000

MATERIALS = """
scene = drv.main_window().scene
paint = bpy.data.materials.new("Paint")
paint.use_nodes = True
names = []
for i in range(24):
    mat = bpy.data.materials.new(f"Part material {i}")
    mat.use_nodes = True
    names.append(mat.name)
for i, mesh in enumerate(m for m in bpy.data.meshes if m.name.startswith("Part mesh")):
    mesh.materials.append(bpy.data.materials[names[i % 24]])
probe = bpy.data.objects["Probe"]
probe.data = probe.data.copy()
probe.data.materials.clear()
probe.data.materials.append(paint)
light = bpy.data.objects.new("Key", bpy.data.lights.new("Key", "SUN"))
scene.collection.objects.link(light)
result = len(bpy.data.materials)
"""

RENDERED = """
scene = drv.main_window().scene
scene.render.engine = "CYCLES"
prefs = bpy.context.preferences.addons["cycles"].preferences
device = "CPU"
if WANT != "CPU":
    for kind in ("OPTIX", "CUDA", "METAL", "HIP", "ONEAPI"):
        try:
            prefs.compute_device_type = kind
        except TypeError:
            continue
        prefs.get_devices()
        cards = [d for d in prefs.devices if d.type != "CPU"]
        if cards:
            for d in prefs.devices:
                d.use = d.type != "CPU"
            device = kind
            break
scene.cycles.device = "CPU" if device == "CPU" else "GPU"
scene.cycles.preview_samples = 0
shown = 0
for area in drv.main_window().screen.areas:
    if area.type == "VIEW_3D":
        area.spaces.active.shading.type = "RENDERED"
        shown += 1
result = [device, shown]
"""

SHADING = """
result = [a.spaces.active.shading.type for a in drv.main_window().screen.areas if a.type == "VIEW_3D"]
"""

COLOUR = """
node = next(n for n in bpy.data.materials["Paint"].node_tree.nodes if n.type == "BSDF_PRINCIPLED")
result = [round(v, 2) for v in node.inputs["Base Color"].default_value[:3]]
"""


ROUGHNESS = """
node = next(n for n in bpy.data.materials["Paint"].node_tree.nodes if n.type == "BSDF_PRINCIPLED")
result = round(node.inputs["Roughness"].default_value, 2)
"""


VISIBILITY = """
import sys
import numpy as np
objects = bpy.data.objects
mask = np.empty((2, len(objects)), dtype=bool)
objects.foreach_get("hide_render", mask[0])
objects.foreach_get("hide_viewport", mask[1])
state = sys.modules["_large_chat_gaps"]
layer = drv.main_window().view_layer
active = layer.objects.active
snapshot = (mask.tobytes(), active.session_uid if active else None,
            tuple(obj.session_uid for obj in objects),
            {(obj.session_uid, obj.select_get(view_layer=layer), obj.hide_get(view_layer=layer))
             for obj in layer.objects},
            tuple(tuple(item.session_uid for item in group)
                  for group in (bpy.data.scenes, bpy.data.cameras, bpy.data.lights, bpy.data.worlds)))
if not hasattr(state, "visibility"):
    state.visibility = snapshot
result = state.visibility == snapshot
"""


DIRECT = """
import json
win = drv.main_window()
with bpy.context.temp_override(window=win):
    bpy.ops.mixie_chat.agent_preview_render(job_key=KEY, inspection_json=json.dumps(PARAMS),
                                            max_faces=40000000)
reply = bpy.app.driver_namespace['mixie_agent_preview_response']
result = [reply['job_id'], reply['status']]
"""

POLL = """
from mixar.modules.space_mixie_chat.core import preview_render
r = preview_render.poll(KEY)
result = dict(status=r.get("status"), engine=r.get("engine"), error=r.get("error"),
              capture=r.get("capture_method"), pixels=bool(r.get("image_base64")),
              focus=[obj["name"] for obj in (r.get("focus") or {}).get("objects", [])])
"""


def direct(qa, report, gaps, shading, focus):
    key = uuid.uuid4().hex
    label = shading + ("_focus" if focus else "_scene")
    params = dict(view="hero", shading=shading, width=1024, height=768)
    if focus:
        params["focus_objects"] = ["Probe"]
    assert qa.eval(VISIBILITY), label
    gaps()
    start = time.monotonic()
    reply = qa.eval(DIRECT.replace("KEY", repr(key)).replace("PARAMS", repr(params)))
    assert reply == [key, "running"], (label, reply)
    while True:
        time.sleep(.25)
        result = qa.eval(POLL.replace("KEY", repr(key)))
        if result["status"] != "running":
            break
        assert time.monotonic() - start < 300, label
    # Include the heartbeat immediately after finalization, before the ID audit.
    time.sleep(.1)
    found = gaps()
    result.update(seconds=round(time.monotonic() - start, 1), pauses=len(found),
                  longest_ms=max(found, default=0), frozen_ms=sum(found),
                  unchanged=qa.eval(VISIBILITY), shading=qa.eval(SHADING),
                  private=qa.eval("result = [s.name for s in bpy.data.scenes "
                                  "if s.get('mixar_internal_render_scene')]"))
    report[label] = result
    if os.environ.get("QA_SCENARIO_OUT"):
        out = Path(os.environ["QA_SCENARIO_OUT"])
        out.mkdir(parents=True, exist_ok=True)
        qa.snap(str(out / (label + ".png")))
    expected = "CYCLES" if shading == "material" else "BLENDER_WORKBENCH"
    assert result["status"] == "done" and result["pixels"], (label, result)
    assert result["engine"] == expected and result["capture"] == "native_async", label
    assert result["focus"] == (["Probe"] if focus else []), label
    assert result["unchanged"] and not result["private"], label
    assert set(result["shading"]) == {"RENDERED"}, label


def main():
    qa, report = QA(), {}

    def stalls(label):
        # Diagnostics only, on stderr, so a missing monitor never fails the test.
        try:
            for row in qa.eval("import os\n" + STALLS):
                print(f"[{label}]", json.dumps(row)[:900], file=sys.stderr, flush=True)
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
                             frozen_ms=sum(found), longest_ms=max(found, default=0))
        stalls(label)

    assert qa.eval("import os\nresult = os.environ.get('MIXAR_QA') == '1' and not bpy.data.filepath")
    before = qa.eval(BUILD.replace("COUNT", str(OBJECTS)))
    try:
        qa.eval(MATERIALS)
        before = qa.eval("result = len(bpy.data.objects)")
        time.sleep(6)
        gaps()
        want = os.environ.get("CYCLES_VIEW_DEVICE", "GPU")
        report["viewport"] = qa.eval(RENDERED.replace("WANT", repr(want)))
        time.sleep(20)
        found = gaps()
        report["start_rendered"] = dict(pauses=len(found), frozen_ms=sum(found), longest_ms=max(found, default=0))
        stalls("rendered start")
        time.sleep(10)
        found = gaps()
        report["idle_rendered"] = dict(pauses=len(found), frozen_ms=sum(found), longest_ms=max(found, default=0))
        stalls("rendered idle")
        turn("hello", "Say only the word hello.", 180)
        turn("edit", 'Move the object named "Probe" up by exactly 1 metre. Change nothing else.', 300)
        report["probe_z"] = qa.eval("result = round(bpy.data.objects['Probe'].location.z, 3)")
        turn("material", 'Set the base colour of the material named "Paint" to pure red (1, 0, 0). '
             "Change nothing else.", 300)
        report["colour"] = qa.eval(COLOUR)
        previous = qa.eval("result = list(bpy.app.driver_namespace.get('mixie_agent_preview', {}))")
        qa.eval(VISIBILITY)
        gaps()
        turn("inspect", 'Set the roughness of the material named "Paint" to 0.2. Then look at the object '
             'named "Probe" with one material-shaded viewport render and tell me in one sentence '
             "whether it looks glossy. Change nothing else.", 420)
        report["roughness"] = qa.eval(ROUGHNESS)
        report["visibility_preserved"] = qa.eval(VISIBILITY)
        report["captures"] = qa.eval(
            "records = bpy.app.driver_namespace.get('mixie_agent_preview', {})\n"
            "result = [[r.get('status'), r.get('engine'), r.get('capture_method')] "
            f"for k, r in records.items() if k not in {previous!r}]")
        report["private_scenes"] = qa.eval(
            "result = sum(bool(s.get('mixar_internal_render_scene')) for s in bpy.data.scenes)")
        report["objects_added"] = qa.eval("result = len(bpy.data.objects)") - before
        report["shading_after"] = qa.eval(SHADING)
        for shading in ("solid", "material"):
            for focus in (False, True):
                direct(qa, report, gaps, shading, focus)
                stalls(shading + (" focus" if focus else " scene"))
    finally:
        qa.eval("import sys\nsys.modules['_large_chat_gaps'].on = False")
        print(json.dumps(report, indent=1, default=str), flush=True)
    bad = []
    if report.get("probe_z") != 51 or report.get("objects_added"):
        bad.append("the move is wrong")
    if report.get("colour") != [1.0, 0.0, 0.0]:
        bad.append("the colour is wrong")
    if report.get("captures") != [["done", "CYCLES", "native_async"]] or report.get("private_scenes"):
        bad.append("expected one completed material inspection and no remaining private scene")
    if not report.get("visibility_preserved"):
        bad.append("inspection changed visibility or selection")
    if report.get("roughness") != 0.2:
        bad.append("the roughness is wrong")
    if set(report.get("shading_after") or ["?"]) != {"RENDERED"}:
        bad.append("the viewport left rendered mode")
    if os.environ.get("LARGE_CHAT_BASELINE") != "1":
        bad += [f"{key} froze for {report[key]['longest_ms']} ms" for key in (
                    "hello", "edit", "material", "inspect", "solid_scene", "solid_focus",
                    "material_scene", "material_focus")
                if report.get(key, {}).get("longest_ms", 0) > LIMIT_MS]
    print("FAIL " + ", ".join(bad) if bad else "PASS")
    return int(bool(bad))


if __name__ == "__main__":
    sys.exit(main())
