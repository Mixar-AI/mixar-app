# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later

"""Run against a fresh, isolated Mixar GUI with QA_HARNESS and QA_SCENARIO_OUT set."""

import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(os.environ["QA_HARNESS"]) / "scenarios"))
from lib import run_scenario

OUT = Path(os.environ["QA_SCENARIO_OUT"])


VIEW = "next(a.spaces.active for a in drv.main_window().screen.areas if a.type == 'VIEW_3D')"


def run(qa):
    OUT.mkdir(parents=True, exist_ok=True)
    qa.eval(f"""
sp = {VIEW}
sp.region_3d.view_perspective = 'CAMERA'
sp.region_3d.view_camera_offset = (0.17, -0.09)
sp.region_3d.view_camera_zoom = 18.5
sp.show_gizmo_object_translate = False
sp.show_gizmo_object_rotate = False
result = True
""")
    read = f"sp={VIEW}; result=[list(sp.region_3d.view_camera_offset), sp.region_3d.view_camera_zoom, sp.show_gizmo_object_translate, sp.show_gizmo_object_rotate]"
    before = qa.eval(read)
    qa.click(op="MIXAR_OT_director_enter")
    qa.wait("drv.main_window().scene.mixar_director.is_directing")
    qa.snap(str(OUT / "cinema-gate.png"))
    qa.eval(f"sp={VIEW}; sp.show_gizmo_object_translate=True; sp.show_gizmo_object_rotate=True; result=True")
    qa.click(op="MIXAR_OT_director_finish")
    qa.wait("not drv.main_window().scene.mixar_director.is_directing")
    after = qa.eval(read)
    qa.snap(str(OUT / "camera-view-restored.png"))
    assert before == after, (before, after)
    qa.eval("""
w=drv.main_window()
a=next(a for a in w.screen.areas if a.type=='VIEW_3D')
r=next(r for r in a.regions if r.type=='WINDOW')
with bpy.context.temp_override(window=w, area=a, region=r):
    bpy.ops.screen.screen_full_area(use_hide_panels=True)
result=True
""")
    qa.wait("drv.main_window().screen.show_fullscreen")
    # Fullscreen hides the header. Invoke the same operators in its View3D.
    for op in ("director_enter", "director_finish"):
        qa.eval(f"""
w=drv.main_window()
a=next(a for a in w.screen.areas if a.type=='VIEW_3D')
r=next(r for r in a.regions if r.type=='WINDOW')
with bpy.context.temp_override(window=w, area=a, region=r):
    result=sorted(bpy.ops.mixar.{op}())
assert result == ['FINISHED']
""")
    assert qa.eval("result=drv.main_window().screen.show_fullscreen")
    qa.snap(str(OUT / "fullscreen-restored.png"))
    return {"before": before, "after": after, "fullscreen_preserved": True}


if __name__ == "__main__":
    run_scenario("cinema_viewport_roundtrip", run)
