# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Navigate stays on when a camera is added.

"+ Add Camera" (`mixar.director_new_shot`) makes the new camera the directed
one. The Cinema walk re-resolved the shot camera before every write and ENDED
when it was a different one, so the director dropped out of Navigate the
moment they added the camera they meant to fly. The walk now adopts the
camera the session directs, from that camera's own pose, and ends only when
there is nothing to move: a deleted camera or a locked take.
"""

from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
VIEW3D = ROOT / "src/source/blender/editors/space_view3d"
WALK = (VIEW3D / "view3d_director_walk.cc").read_text(encoding="utf-8")
MOVE = (VIEW3D / "view3d_director_camera_move.cc").read_text(encoding="utf-8")
MOVE_HH = (VIEW3D / "view3d_director_camera_move.hh").read_text(encoding="utf-8")
FOLLOW = "director_follow_move_camera(CTX_data_scene(C), data->camera, data->matrix)"
CAMERA_OPS = ROOT / "src/scripts/mixar/modules/director/ui/operators/camera_ops.py"


def _block(source: str, start: str) -> str:
    body = source[source.index(start) :]
    return body[: body.index("\n}\n") + 3]


def test_a_different_shot_camera_is_adopted_from_its_own_pose():
    """One resolver, beside the one every native camera writer uses."""
    assert "Object *&camera" in MOVE_HH and "float4x4 &matrix" in MOVE_HH
    follow = _block(MOVE, "Object *director_follow_move_camera(")
    assert "director_move_camera(scene, &locked)" in follow
    assert "if (directed == nullptr || locked) {\n    return nullptr;" in follow
    adopt = follow[follow.index("if (directed != camera) {") :]
    assert "camera = directed;" in adopt
    assert "matrix = directed->object_to_world();" in adopt


def test_no_writer_ends_the_walk_on_a_camera_change():
    """Every path that writes the camera resolves it through `director_follow_move_camera`, so
    none of them can still treat a new camera as a reason to stop."""
    assert "camera != data->camera" not in WALK
    assert "director_move_camera(" not in WALK.split("director_walk_invoke(", 1)[0]
    tick = _block(WALK, "wmOperatorStatus director_walk_tick(")
    assert f"Object *camera = {FOLLOW};" in tick
    modal = _block(WALK, "wmOperatorStatus director_walk_modal(")
    motion = modal[modal.index("if (event->type == MOUSEMOVE) {") :]
    assert motion.index(FOLLOW) < motion.index("walk_look(")
    resync = _block(WALK, "bool walk_resync(")
    assert FOLLOW in resync


def test_the_walk_still_ends_with_nothing_to_move():
    tick = _block(WALK, "wmOperatorStatus director_walk_tick(")
    after = tick[tick.index(f"Object *camera = {FOLLOW};") :]
    assert after.index("if (camera == nullptr) {") < after.index("return director_walk_finish(C, op);")
    modal = _block(WALK, "wmOperatorStatus director_walk_modal(")
    motion = modal[modal.index("if (event->type == MOUSEMOVE) {") :]
    assert motion.index("if (camera == nullptr) {") < motion.index("return director_walk_finish(C, op);")


def _navigate_methods() -> dict[str, ast.FunctionDef]:
    tree = ast.parse(CAMERA_OPS.read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.ClassDef) and node.name == "MIXAR_OT_director_navigate":
            return {f.name: f for f in node.body if isinstance(f, ast.FunctionDef)}
    raise AssertionError("MIXAR_OT_director_navigate not found")


def test_the_supervisor_follows_the_adopted_camera():
    """Auto Key captures on exit only when the supervised camera is still the
    shot's; a supervisor left on the old camera would skip that capture for
    the camera the director actually flew."""
    source = CAMERA_OPS.read_text(encoding="utf-8")
    modal = source[source.index("    def modal(self, context, event):") :]
    modal = modal[: modal.index("    def cancel(")]
    assert modal.index("if self._walk_running():") < modal.index("self._on_walk_tick(context)")
    methods = _navigate_methods()
    assert "_follow_shot_camera" in ast.unparse(methods["_on_walk_tick"])
    follow = ast.unparse(methods["_follow_shot_camera"])
    assert "self._camera = camera" in follow
    assert "self._start_pose = (camera.matrix_world.copy(), float(camera.data.lens))" in follow
