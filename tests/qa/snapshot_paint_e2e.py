# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
# SPDX-License-Identifier: GPL-3.0-or-later
"""Unrun app scenario. Fresh disposable QA profile, no backend turns, about one minute."""

import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(os.environ["QA_HARNESS"]) / "scenarios"))
from lib import ensure_scenes_drawer, run_scenario


START = """
import os, bpy
from mixar.modules.session_recovery import runtime as rt
assert os.environ.get("MIXAR_QA") == "1" and not bpy.data.filepath
bpy.data.use_autopack = False
source = bpy.data.images.new("QA_Source", width=8, height=8)
source.filepath_raw = drv.paint_root + "/source.png"
source.file_format = "PNG"
source.pixels[:4] = [0, 0, 0, 1]
source.save()
image = bpy.data.images.load(source.filepath_raw, check_existing=False)
image.name = "QA_Paint"
image.use_fake_user = True
image.pixels[:4] = [1, 0, 0, 1]
image.update()
assert image.is_dirty
drv.paint_journal = rt._state["journal"]
drv.paint_seq = drv.paint_journal.seq
rt.write_save_point(["qa_paint"])
result = True
"""

SAVE = """
import bpy, os, uuid
from unittest.mock import patch
from mixar.modules.space_mixie_chat.core import checkpoint_store as store, turn_checkpoints as cp
from mixar.modules.session_recovery import snapshots
scene = drv.main_window().scene
scene.mixie_session_id = str(uuid.uuid4())
image = bpy.data.images["QA_Paint"]
paths = {}
with bpy.context.temp_override(window=drv.main_window()):
    project = drv.paint_root + "/project.mixar"
    assert bpy.ops.wm.save_as_mainfile(filepath=project, thumbnail=False) == {"FINISHED"}
    assert not drv.paint_journal.data["save_points"] and image.is_dirty
    paths["project"] = project
    bpy.data.use_autopack = True
    events = []
    def before(path, *_args, scene=scene, events=events):
        scene["qa_stage"] = 42
        events.append("pre")
    def after(path, *_args, scene=scene, events=events):
        events.append("post")
        del scene["qa_stage"]
    bpy.app.handlers.save_pre.append(before)
    bpy.app.handlers.save_post.append(after)
    try:
        with patch.object(store, "checkpoints_root", lambda: drv.paint_root), patch.object(
                cp, "checkpoints_root", lambda: drv.paint_root):
            for kind in ("turn", "tip"):
                row = cp.capture(scene, "Paint", kind=kind)
                assert row
                snapshots.drain()
                paths[kind] = cp._file_path(row)
        assert events == ["pre", "post"] * 2 and "qa_stage" not in scene
    finally:
        bpy.app.handlers.save_pre.remove(before)
        bpy.app.handlers.save_post.remove(after)
    bpy.data.use_autopack = False
    image.pixels[:4] = [0, 0, 1, 1]
    image.update()
    image.save()
    assert not image.is_dirty
    paths["clean"] = drv.paint_root + "/clean.mixar"
    assert bpy.ops.wm.save_as_mainfile(filepath=paths["clean"], thumbnail=False) == {"FINISHED"}
result = paths
"""

READ = """
with bpy.context.temp_override(window=drv.main_window()):
    assert bpy.ops.wm.open_mainfile(filepath=path, load_ui=False, use_scripts=False) == {"FINISHED"}
image = bpy.data.images["QA_Paint"]
red, green, blue, _ = image.pixels[:4]
if kind == "clean":
    assert blue > .9 and red < .1 and not image.is_dirty
else:
    assert red > .9 and blue < .1 and image.is_dirty
if kind in ("tip", "turn"):
    assert drv.main_window().scene["qa_stage"] == 42
result = [red, green, blue, image.is_dirty]
"""


def run(qa):
    ensure_scenes_drawer(qa)
    out = Path(os.environ["QA_SCENARIO_OUT"]).resolve()
    out.mkdir(parents=True, exist_ok=True)
    qa.eval(f"drv.paint_root = {str(out)!r}\n" + START)
    qa.wait("drv.paint_journal.seq > drv.paint_seq", timeout=20)
    paths = qa.step("Save the project, turn, tip and clean image", qa.eval, SAVE)
    checks = {}
    for kind, path in paths.items():
        qa.eval("from mixar.modules.agent_bubble.core.bubble_windows import prepare_file_read_window\n"
                "prepare_file_read_window()\nresult = True")
        checks[kind] = qa.step(f"Reopen {kind}", qa.eval, f"path={path!r}\nkind={kind!r}\n" + READ)
        qa.cmd("snap", path=str(out / f"{kind}.png"), area="VIEW_3D")
    return checks


if __name__ == "__main__":
    run_scenario("snapshot_paint_e2e", run)
