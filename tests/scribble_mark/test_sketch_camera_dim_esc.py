# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Sketch in camera view, the light scrim, and Escape from every window."""

import ast
import pathlib

from mixar.modules.scribble_mark import constants
from mixar.modules.scribble_mark.core import view_bake

ROOT = pathlib.Path(__file__).resolve().parents[2] / "src" / "scripts" / "mixar" / "modules"


def _read(rel):
    return (ROOT / rel).read_text(encoding="utf-8")


class TestShiftFromWindowMatrix:
    """Blender moves a HORIZONTAL-fit frame by ``shift * width`` px on both
    axes, so NDC offsets are ``2*shift_x`` and ``2*shift_y*width/height``."""

    def test_centred_perspective_has_no_shift(self):
        m = [[1.5, 0, 0, 0], [0, 2.4, 0, 0], [0, 0, -1, -0.2], [0, 0, -1, 0]]
        assert view_bake.shift_from_window_matrix(m, True, 1600, 1000) == (0.0, 0.0)

    def test_perspective_offset_round_trips(self):
        sx, sy, w, h = 0.16, -0.06, 1680, 912
        m = [[1.5, 0, 2 * sx, 0], [0, 2.7, 2 * sy * w / h, 0],
             [0, 0, -1, -0.2], [0, 0, -1, 0]]
        got = view_bake.shift_from_window_matrix(m, True, w, h)
        assert abs(got[0] - sx) < 1e-9 and abs(got[1] - sy) < 1e-9

    def test_orthographic_offset_is_negated_fourth_column(self):
        sx, sy, w, h = 0.1, 0.05, 800, 400
        m = [[0.2, 0, 0, -2 * sx], [0, 0.4, 0, -2 * sy * w / h],
             [0, 0, -0.01, 0], [0, 0, 0, 1]]
        got = view_bake.shift_from_window_matrix(m, False, w, h)
        assert abs(got[0] - sx) < 1e-9 and abs(got[1] - sy) < 1e-9

    def test_degenerate_region_is_unshifted(self):
        m = [[1, 0, 0.3, 0], [0, 1, 0.3, 0], [0, 0, -1, 0], [0, 0, -1, 0]]
        assert view_bake.shift_from_window_matrix(m, True, 0, 0) == (0.0, 0.0)


def test_baked_and_capture_cameras_share_one_builder():
    text = _read("scribble_mark/core/view_bake.py")
    create = text[text.index("def _create_camera"):]
    assert "camera_data_for_region(" in create
    assert "camera_data_for_region" in _read("scribble_mark/core/freeze.py")


def test_scrim_stays_minimal():
    assert 0.15 <= constants.MARK_SCRIM_COLOR[3] <= 0.3


def test_still_is_drawn_through_the_display_transform():
    """The sRGB still samples linear; the plain IMAGE shader darkened it."""
    text = _read("scribble_mark/core/overlay.py")
    still = text[text.index("def _draw_still"):]
    still = still[:still.index("\ndef ", 1)]
    assert "IMAGE_SCENE_LINEAR_TO_REC709_SRGB" in still
    assert "from_builtin('IMAGE')" not in still


def test_done_operator_polls_on_armed_and_matches_the_toggle():
    text = _read("scribble_mark/ui/operators/mark_arm_ops.py")
    tree = ast.parse(text)
    cls = next(n for n in tree.body if isinstance(n, ast.ClassDef)
               and n.name == "MIXAR_OT_scribble_done")
    body = ast.get_source_segment(text, cls)
    assert 'bl_idname = "mixar.scribble_done"' in body
    assert "scribble_mode.is_armed(context.window_manager)" in body
    assert "_finish_sketch(context)" in body
    toggle = text[text.index("class MIXAR_OT_scribble_toggle"):text.index("def _finish_sketch")]
    assert "_finish_sketch(context)" in toggle
    assert "MIXAR_OT_scribble_done," in text


def test_escape_finishes_sketch_from_any_window():
    """The pill is a header-only OS window: only a Window-keymap item reaches
    it (Agent Chat is a WINDOW-region keymap). Addon keyconfig, so it survives
    a keyconfig preset reload."""
    text = _read("space_mixie_chat/ui/keymap.py")
    block = text[text.index("km_window = kc.keymaps.new"):text.index("km_mixie = kc.keymaps.new")]
    assert "'mixar.scribble_done'" in block
    assert "type='ESC'" in block
    assert "kc = wm.keyconfigs.addon" in text
