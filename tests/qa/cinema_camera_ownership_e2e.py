# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later

"""Run against a fresh, isolated Mixar GUI with QA_HARNESS and QA_SCENARIO_OUT set."""

import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(os.environ["QA_HARNESS"]) / "scenarios"))
from lib import run_scenario

OUT = Path(os.environ["QA_SCENARIO_OUT"])


def run(qa):
    OUT.mkdir(parents=True, exist_ok=True)
    qa.click(op="MIXAR_OT_director_enter")
    qa.wait("drv.main_window().scene.mixar_director.is_directing")
    qa.eval("""
s = drv.main_window().scene
cam = s.camera
other = bpy.data.scenes.new("QA Other Scene")
other.collection.objects.link(cam)
other.camera = cam
cam.data.keyframe_insert(data_path="lens", frame=7)
result = True
""")
    qa.snap(str(OUT / "camera-list.png"))
    # Exercise execute after confirmation, including stale operator properties.
    protected = qa.eval("""
s = drv.main_window().scene
name = s.camera.name
try:
    bpy.ops.mixar.director_delete_camera(camera_name=name)
except RuntimeError:
    pass
other = bpy.data.scenes["QA Other Scene"]
result = bool(other.camera and other.camera == s.camera and s.mixar_director.shots[:])
""")
    assert protected, "Deleting a shared camera removed another scene's active camera"
    result = qa.eval("""
s = drv.main_window().scene
cam = s.camera
other = bpy.data.scenes["QA Other Scene"]
other.collection.objects.unlink(cam)
other.camera = None
twin = bpy.data.objects.new("QA Lens User", cam.data)
other.collection.objects.link(twin)
other.camera = twin
foreign = bpy.ops.mixar.director_pick_camera(camera_name=twin.name)
stale = bpy.ops.mixar.director_delete_camera(camera_name=twin.name)
deleted = bpy.ops.mixar.director_delete_camera(camera_name=cam.name)
from mixar.modules.director.core.anim_curves import assigned_fcurves
result = [sorted(foreign), sorted(stale), sorted(deleted), other.camera == twin,
          any(fc.data_path == "lens" and len(fc.keyframe_points) for fc in assigned_fcurves(twin.data))]
""")
    assert result == [["CANCELLED"], ["CANCELLED"], ["FINISHED"], True, True], result
    qa.snap(str(OUT / "after-delete.png"))
    return {"shared_camera_preserved": protected, "local_deletion": result}


if __name__ == "__main__":
    run_scenario("cinema_camera_ownership", run)
