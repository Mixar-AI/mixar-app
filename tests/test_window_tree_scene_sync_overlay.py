# SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""Pins the MIXAR-2168 window-tree scene sync (mixar-backend#2168).

Dialog windows keep their real parent, so the agent pill (a dialog child of the
agent island) is a grandchild of the main window. Upstream's
`WM_window_set_active_scene` / `WM_window_set_active_view_layer` only synced the
direct children of `win->parent`, and `ED_scene_replace_active_for_deletion` only
moved main windows. Switching the main window's scene and deleting the old one
left the pill with a null scene and view layer; its next redraw, or any
window-context lookup (`screen_ctx_active_object` -> `BKE_view_layer_synced_ensure`),
crashed the app.

- `src/source/blender/windowmanager/intern/wm_window.cc` walks to the tree root and
  syncs every descendant window.
- `src/source/blender/editors/scene/scene_edit.cc` moves any child or grandchild still
  showing a deleted scene to its main window's scene. The file is upstream plus that
  fenced hunk and the MIXAR-2135 one, which replaces upstream's playback stop (see
  `test_scene_remove_scrubbing.py`).

Delete the hunks once upstream syncs nested dialog windows itself."""

import os
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
WM_WINDOW = ROOT / "src" / "source/blender/windowmanager/intern/wm_window.cc"
SCENE_EDIT_REL = "source/blender/editors/scene/scene_edit.cc"
SCENE_EDIT = ROOT / "src" / SCENE_EDIT_REL
UPSTREAM_CANDIDATES = (
    *([Path(os.environ['MIXAR_UPSTREAM_DIR']) / SCENE_EDIT_REL]
      if os.environ.get('MIXAR_UPSTREAM_DIR') else []),
    ROOT / "upstream" / SCENE_EDIT_REL,
    ROOT.parents[1] / "upstream" / SCENE_EDIT_REL,
    ROOT.parent / "mixar-texture-painting" / "upstream" / SCENE_EDIT_REL,
)
MIXAR_SPDX = " * SPDX-FileCopyrightText: 2026 Adeveda Enterprises Private Limited\n"
MARKED = re.compile(r"[ \t]*/\* MIXAR-2168 begin \*/\n.*?[ \t]*/\* MIXAR-2168 end \*/\n\n", re.S)
# MIXAR-2135 replaces upstream lines instead of adding to them: put the originals back.
MARKED_2135 = re.compile(
    r"  /\* MIXAR-2135 begin \*/\n.*?  /\* MIXAR-2135 end \*/\n\n  /\* Kill running jobs\. \*/\n", re.S)
UPSTREAM_2135 = """\
  /* Cancel animation playback. */
  if (bScreen *screen = ED_screen_animation_playing(CTX_wm_manager(&C))) {
    ScreenAnimData *sad = static_cast<ScreenAnimData *>(screen->animtimer->customdata);
    if (sad->scene == &scene) {
#ifdef WITH_PYTHON
      BPy_BEGIN_ALLOW_THREADS;
#endif
      ED_screen_animation_play(&C, 0, 0);
#ifdef WITH_PYTHON
      BPy_END_ALLOW_THREADS;
#endif
    }
  }

  /* Kill running jobs. */
  wmWindowManager *wm = bmain.wm.first();
"""
ONE_LEVEL = "(win->parent) ? win->parent : win"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8").replace("\r\n", "\n")


def _function(text: str, name: str) -> str:
    """The definition: a column-0 signature line followed by an opening brace line."""
    match = re.search(rf"^[A-Za-z][^\n;]*\b{re.escape(name)}\([^;{{]*?\)\n\{{\n", text, re.M)
    assert match, f"definition of {name} not found"
    start = match.start()
    return text[start:text.index("\n}\n", start) + 3]


@pytest.mark.parametrize("name", ["WM_window_set_active_scene", "WM_window_set_active_view_layer"])
def test_scene_and_view_layer_follow_the_whole_window_tree(name):
    body = _function(_read(WM_WINDOW), name)
    assert ONE_LEVEL not in body, "only resolves one parent level: the pill is a grandchild"
    assert "wm_window_tree_root(win)" in body
    assert "wm_window_in_tree(&win_" in body


def test_tree_helpers_walk_every_parent_level():
    text = _read(WM_WINDOW)
    root = _function(text, "wm_window_tree_root")
    assert "while (win->parent) {" in root
    in_tree = _function(text, "wm_window_in_tree")
    assert "iter = iter->parent" in in_tree


def test_deleted_scene_moves_nested_windows_to_their_main_window_scene():
    body = _function(_read(SCENE_EDIT), "ED_scene_replace_active_for_deletion")
    hunk = body[body.index("/* MIXAR-2168 begin */"):body.index("/* MIXAR-2168 end */")]
    assert "win.parent == nullptr || win.scene != &scene" in hunk
    assert "while (root->parent)" in hunk
    # The main window keeps the scene it shows; the replacement is only a fallback.
    assert "(root->scene && root->scene != &scene) ? root->scene : scene_new" in hunk
    assert "ED_screen_scene_change(&C, &win, target, true);" in hunk


def test_scene_edit_overlay_is_upstream_plus_the_marked_hunks():
    upstream = next((p for p in UPSTREAM_CANDIDATES if p.exists()), None)
    if upstream is None:
        pytest.skip("upstream submodule not checked out")
    ov = _read(SCENE_EDIT)
    for issue in ("MIXAR-2135", "MIXAR-2168"):
        assert ov.count(f"/* {issue} begin */") == ov.count(f"/* {issue} end */") == 1
    assert MIXAR_SPDX in ov
    unpatched = MARKED.sub("", ov.replace(MIXAR_SPDX, "", 1))
    unpatched = MARKED_2135.sub(lambda _match: UPSTREAM_2135, unpatched)
    up = _read(upstream)
    if unpatched != up:
        old, new = unpatched.splitlines(), up.splitlines()
        line = next((i for i, pair in enumerate(zip(old, new)) if pair[0] != pair[1]), min(len(old), len(new)))
        pytest.fail(
            "upstream scene_edit.cc changed (first difference at upstream line "
            f"{line + 1}), or an overlay edit is not fenced: re-copy the upstream file and "
            "re-apply the MIXAR-2135 and MIXAR-2168 hunks",
            pytrace=False,
        )
