# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-2.0-or-later

"""Run against a fresh, isolated Mixar GUI with QA_HARNESS and QA_SCENARIO_OUT set."""

import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(os.environ["QA_HARNESS"]) / "scenarios"))
from lib import run_scenario

OUT = Path(os.environ["QA_SCENARIO_OUT"])


from director_auto_key_scenario import SCENE, STATE, key, snapshot, stage, walk


def run(qa):
    OUT.mkdir(parents=True, exist_ok=True)
    qa.click(op="MIXAR_OT_director_enter")
    qa.wait(STATE + ".is_directing")
    qa.eval(f"""
s={SCENE}
s.frame_end=240
cam=s.camera
second=bpy.data.objects.new("QA Second", bpy.data.cameras.new("QA Second"))
s.collection.objects.link(second)
cam.keyframe_insert(data_path="location", frame=1)
cam.location.x += 2
cam.keyframe_insert(data_path="location", frame=240)
s.frame_set(1)
result=True
""")
    qa.click(surface="director_auto_key", value="off")
    qa.wait(STATE + ".auto_key")
    walk(qa)
    before = snapshot(qa)
    qa.click(op="MIXAR_OT_director_preview")
    qa.wait("drv.main_window().screen.is_animation_playing and " + SCENE + ".frame_current >= 8")
    idle = snapshot(qa)
    assert not idle["recording"] and idle["keys"] == before["keys"], "Idle Walk overwrote previewed animation"
    stage(qa)
    key(qa, "W", "PRESS")
    try:
        qa.wait(STATE + ".recording", timeout=4)
    finally:
        key(qa, "W", "RELEASE")
    qa.wait("len(drv.find(surface='director_camera', value='QA Second')) > 0", timeout=5)
    assert qa.eval(f"result=drv.main_window().screen.is_animation_playing and {STATE}.recording")
    qa.click(surface="director_camera", value="QA Second")
    qa.wait(SCENE + ".camera.name == 'QA Second'")
    qa.wait("not drv.main_window().screen.is_animation_playing", timeout=8)
    after = snapshot(qa)
    assert not after["recording"] and not after["keys"] and not after["beats"], after
    original = qa.eval(f"result=[(b.frame,bool(b.image)) for sh in {STATE}.shots if sh.camera.name=='Camera' for b in sh.beats]")
    assert any(image for _, image in original), original
    qa.snap(str(OUT / "shot-switch.png"))
    return {"original_beats": original, "replacement_keys": after["keys"]}


if __name__ == "__main__":
    run_scenario("cinema_recording_ownership", run)
