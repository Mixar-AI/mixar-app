#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""Check checkpoint refusal and a native undo of an agent-edited pose and mesh."""

import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(os.environ["QA_HARNESS"]) / "scenarios"))
from lib import run_scenario


STATE = '''
rig = bpy.data.objects["QA_Pose_Rig"]
mesh = bpy.data.objects["QA_Pose_Mesh"]
result = {"angle": round(rig.pose.bones[0].rotation_euler.z, 3),
          "vertex_x": round(mesh.data.vertices[0].co.x, 3),
          "vertices": len(mesh.data.vertices),
          "active": drv.main_window().view_layer.objects.active.name}
'''


def run(qa):
    directory = Path(os.environ["QA_SCENARIO_OUT"])
    directory.mkdir(parents=True, exist_ok=True)
    qa.press("ESC")
    qa.step("refused-checkpoint-is-visible", qa.eval, '''
from mixar.modules.space_mixie_chat.core.executor import ScriptExecutor
executor = ScriptExecutor()
executor.begin_agent_turn("qa-refusal")
executor._push_undo_checkpoint = lambda *args, **kwargs: False
report = executor.execute("print('tool result')", session_id="qa-refusal")
assert report.success and "Undo checkpoint unavailable" not in report.output
assert executor._turns["qa-refusal"] == [0, False, False]
report = executor.execute("bpy.context.scene.frame_start = 2\\nprint('tool result')", session_id="qa-refusal")
assert report.success and "Undo checkpoint unavailable" in report.output, report
assert "tool result" in report.output and executor._turns["qa-refusal"][0] == 0
executor.end_agent_turn()
result = True
''')
    before = qa.step("create-pose-fixture", qa.eval, '''
import os
assert os.environ.get("MIXAR_QA") == "1"
w = drv.main_window()
with bpy.context.temp_override(window=w):
    bpy.ops.object.select_all(action="SELECT")
    bpy.ops.object.delete(use_global=False)
    bpy.ops.object.armature_add()
    bpy.context.object.name = "QA_Pose_Rig"
    bpy.context.object.show_in_front = True
    bpy.context.object.pose.bones[0].rotation_mode = "XYZ"
    bpy.ops.mesh.primitive_cube_add(location=(3, 0, 0))
    bpy.context.object.name = "QA_Pose_Mesh"
    w.scene.mixie_session_id = "qa-pose-undo"
    assert bpy.ops.ed.undo_push(message="QA pose fixture") == {"FINISHED"}
''' + STATE)
    edited = qa.step("execute-agent-pose-and-mesh-edit", qa.eval, '''
from mixar.modules.space_mixie_chat.core.executor import ScriptExecutor
w = drv.main_window()
executor = ScriptExecutor()
session_id = w.scene.mixie_session_id
script = """rig = bpy.data.objects['QA_Pose_Rig']
rig.pose.bones[0].rotation_euler.z = 0.5
mesh = bpy.data.objects['QA_Pose_Mesh'].data
mesh.vertices[0].co.x -= 1.5
mesh.update()
"""
with bpy.context.temp_override(window=w):
    executor.begin_agent_turn(session_id)
    response = executor.execute(script, session_id=session_id, tool_name="execute_bpy_script")
    assert response.success and "Undo checkpoint unavailable" not in response.output, response
    executor.end_agent_turn(session_id, checkpoint=True)
''' + STATE)
    assert edited == {**before, "angle": 0.5, "vertex_x": before["vertex_x"] - 1.5}
    qa.snap(str(directory / "edited.png"))
    restored = qa.step("native-undo-restores-pose-and-mesh", qa.eval, '''
w = drv.main_window()
area = next(a for a in w.screen.areas if a.type == "VIEW_3D")
region = next(r for r in area.regions if r.type == "WINDOW")
with bpy.context.temp_override(window=w, area=area, region=region):
    assert bpy.ops.ed.undo() == {"FINISHED"}
''' + STATE)
    assert restored == before, (restored, before)
    qa.snap(str(directory / "restored.png"))
    return {"undo_refusal_reported": True, "pose_mesh_and_selection_restored": True}


if __name__ == "__main__":
    run_scenario("agent_undo_checkpoint_refusal_e2e", run)
